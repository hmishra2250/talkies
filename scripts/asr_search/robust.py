"""Public Nano adaptation with deterministic quiet augmentation and reserved days."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import adapt as a  # noqa: E402

SETTINGS = ((1e-4, False), (1e-4, True), (3e-4, False), (3e-4, True))
QUIET = 0.04


def partitions(rows):
    prior = a.partitions(rows)
    old = [r for group in prior.values() for r in group]
    excluded = [r for r in rows if r.get("cluster") == "2026-10-27"]
    groups, seen = {}, set()

    def keys(r):
        return {
            ("id", r["id"]),
            ("prompt", r["prompt_id"]),
            ("audio", r["audio"]),
            ("reference", " ".join(r["reference"].casefold().split())),
        }

    forbidden = set().union(*(keys(r) for r in excluded))
    for split, days, count in [
        ("train", ("2026-11-08",), 100),
        ("dev", ("2026-11-01",), 24),
        ("test", ("2026-10-25", "2026-11-06"), 30),
    ]:
        pool = sorted(rows, key=lambda r: a.hashlib.sha256(r["id"].encode()).hexdigest())
        group = []
        reject = forbidden | (set().union(*(keys(r) for r in old)) if split == "test" else set())
        for row in pool:
            if (
                row.get("cluster") not in days
                or row.get("label") != "public"
                or row.get("language") != "en"
                or not 0.2 <= row.get("duration", 0) <= 12
                or "Tech-Sentences@2031b9db" not in row.get("source", "")
                or "train-" not in row.get("source", "")
            ):
                continue
            tokens = keys(row)
            if tokens & (seen | reject):
                continue
            group.append(row)
            seen |= tokens
            if len(group) == count:
                break
        if len(group) != count:
            raise ValueError(f"Insufficient disjoint {split} examples: {len(group)} < {count}")
        groups[split] = group
    return groups, old + excluded


@contextlib.contextmanager
def attenuate(pilot, ids=None, factor=1.0):
    source = pilot.samples
    pilot.samples = lambda row: source(row) * (factor if ids is None or row["id"] in ids else 1.0)
    try:
        yield
    finally:
        pilot.samples = source


def critical(rows, before, after, scoring, g):
    lost = recovered = 0
    for row, b, v in zip(rows, before, after, strict=True):
        terms = [(t, g.classify(t)[0]) for t in scoring.critical_tokens(row["reference"])]
        terms = [(t, c) for t, c in terms if c in ("NUM", "NEG", "CODE")]
        for x, y in zip(g.judge(terms, b), g.judge(terms, v), strict=True):
            lost += x["crit"] is True and y["crit"] is False
            recovered += x["crit"] is False and y["crit"] is True
    return {"new_critical_misses": lost, "critical_recovered": recovered}


def run(exp, output, device="mps"):
    if not exp.is_absolute() or not output.is_absolute():
        raise ValueError("Expected absolute paths")
    source = exp / "run11-nano/data/dev/cases.jsonl"
    card = exp / "cache/run2-data/techsent/README.md"
    if "license: cc-by-4.0" not in card.read_text():
        raise ValueError("Expected cached CC BY 4.0 card")
    groups, prior = partitions([json.loads(line) for line in source.read_text().splitlines()])
    hashes = {r["audio"]: a.digest(r["audio"]) for rows in groups.values() for r in rows}
    if len(set(hashes.values())) != sum(map(len, groups.values())):
        raise ValueError("Duplicate waveforms")
    old_hashes = {a.digest(r["audio"]) for r in prior}
    if old_hashes & {hashes[r["audio"]] for r in groups["test"]}:
        raise ValueError("Reserved test repeats prior waveform")
    bases = [
        p
        for p in (
            exp / "cache/hub/models--CohereLabs--cohere-transcribe-2.0-nano/snapshots"
        ).iterdir()
        if (p / "config.json").is_file() and list(p.glob("*.safetensors"))
    ]
    if len(bases) != 1:
        raise ValueError("Expected one cached base")
    base = bases[0]
    os.umask(0o077)
    output.mkdir(parents=True, exist_ok=False, mode=0o700)
    source_hash = a.digest(source)
    (output / "splits.json").write_text(
        json.dumps(
            {
                s: [
                    dict(r, sha256=hashes[r["audio"]], label_source="public-read-aloud-reference")
                    for r in rows
                ]
                for s, rows in groups.items()
            },
            indent=2,
        )
    )
    os.environ.update(HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")
    sys.path[:0] = [
        str(exp / "asr-next/training"),
        str(Path(__file__).resolve().parents[2] / "src"),
    ]
    pilot = a.load("robust_pilot", exp / "asr-next/training/pilot.py")
    scoring = a.load("robust_scoring", exp / "run2-asr/harness/scoring.py")
    g = a.load("robust_g3", exp / "g3v2/g3v2.py")
    import torch
    from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor

    torch.manual_seed(a.SEED)
    torch.set_num_threads(2)
    processor = AutoProcessor.from_pretrained(base, local_files_only=True)
    model = AutoModelForSpeechSeq2Seq.from_pretrained(
        base, local_files_only=True, dtype=torch.float32
    ).to(device)
    started = time.monotonic()

    def losses():
        with attenuate(pilot):
            raw = pilot.loss_on(model, processor, groups["dev"], device)
        with attenuate(pilot, factor=QUIET):
            quiet = pilot.loss_on(model, processor, groups["dev"], device)
        return {"raw": raw, "quiet": quiet, "mean": (raw + quiet) / 2}

    baseline = losses()
    names = pilot.inject_lora(model, rank=8, alpha=16)
    initial = pilot.adapter_state(model)
    best, best_state, selected = baseline["mean"], initial, None
    history = []
    quiet_ids = {r["id"] for r in sorted(groups["train"], key=lambda r: r["id"])[::2]}
    for lr, augmentation in SETTINGS:
        model.load_state_dict(initial, strict=False)
        torch.manual_seed(a.SEED)
        parameters = [p for p in model.parameters() if p.requires_grad]
        optimizer = torch.optim.AdamW(parameters, lr=lr)
        for epoch in range(2):
            rows = list(groups["train"])
            random.Random(a.SEED + epoch).shuffle(rows)
            model.eval()
            train = []
            with attenuate(pilot, ids=quiet_ids if augmentation else set(), factor=QUIET):
                for row in rows:
                    optimizer.zero_grad(set_to_none=True)
                    loss = model(**pilot.batch(processor, row, device), use_cache=False).loss
                    if not torch.isfinite(loss):
                        raise ValueError("Nonfinite loss")
                    loss.backward()
                    torch.nn.utils.clip_grad_norm_(parameters, 1.0, error_if_nonfinite=True)
                    if not any(p.grad is not None and bool(p.grad.abs().any()) for p in parameters):
                        raise ValueError("No adapter gradient")
                    optimizer.step()
                    train.append(float(loss.detach()))
            dev = losses()
            setting = {"lr": lr, "quiet_augmentation": augmentation, "epoch": epoch + 1}
            history.append(dict(setting, train_loss=sum(train) / len(train), dev=dev))
            if dev["mean"] < best:
                best, best_state, selected = dev["mean"], pilot.adapter_state(model), setting
            (output / "progress.json").write_text(json.dumps(history, indent=2))
        del optimizer
    torch.save(best_state, output / "adapter.pt")
    (output / "adapter.json").write_text(
        json.dumps(
            {
                "rank": 8,
                "alpha": 16,
                "modules": names,
                "base": str(base),
                "base_weights": {
                    p.name: a.digest(p)
                    for p in base.iterdir()
                    if p.is_file() and p.suffix in (".safetensors", ".json", ".jinja")
                },
            },
            indent=2,
        )
    )
    with (output / "test-access.json").open("x") as ledger:
        json.dump(
            {
                "consumed": True,
                "selected": selected,
                "splits_sha256": a.digest(output / "splits.json"),
            },
            ledger,
        )

    def generate(state, factor):
        model.load_state_dict(state, strict=False)
        model.eval()
        texts = []
        elapsed = []
        capped = 0
        with torch.inference_mode(), attenuate(pilot, factor=factor):
            for row in groups["test"]:
                inputs = pilot.batch(processor, row, device, labels=False)
                if device == "mps":
                    torch.mps.synchronize()
                t = time.monotonic()
                tokens = model.generate(**inputs, max_new_tokens=256, do_sample=False)
                if device == "mps":
                    torch.mps.synchronize()
                elapsed.append(time.monotonic() - t)
                capped += tokens.shape[-1] - inputs["decoder_input_ids"].shape[-1] >= 256
                texts.append(processor.decode(tokens, skip_special_tokens=True)[0].strip())
        return texts, {"seconds": sum(elapsed), "generation_cap_hits": int(capped)}

    tests = {}
    predictions = {}
    for condition, factor in [("raw", 1.0), ("quiet", QUIET)]:
        b, bt = generate(initial, factor)
        v, vt = generate(
            torch.load(output / "adapter.pt", map_location="cpu", weights_only=True), factor
        )
        tests[condition] = dict(
            a.statistics(groups["test"], b, v, scoring),
            **critical(groups["test"], b, v, scoring, g),
            baseline_timing=bt,
            candidate_timing=vt,
        )
        predictions[condition] = {"baseline": b, "candidate": v}
    if source_hash != a.digest(source) or any(a.digest(p) != h for p, h in hashes.items()):
        raise ValueError("Source changed during run")
    report = {
        "status": "complete",
        "promotion": False,
        "selected": selected,
        "baseline_dev": baseline,
        "selected_mean_dev_loss": best,
        "history": history,
        "test": tests,
        "wall_seconds": time.monotonic() - started,
        "split_counts": {s: len(rows) for s, rows in groups.items()},
        "quiet_factor": QUIET,
        "source_manifest_sha256": source_hash,
        "splits_sha256": a.digest(output / "splits.json"),
        "implementation_sha256": a.digest(Path(__file__)),
        "license": "CC BY 4.0",
        "scope": "public previously exposed technical read-aloud data; one speaker; exploratory",
        "selection": "minimum mean raw+quiet development loss, including unchanged baseline",
    }
    (output / "summary.json").write_text(json.dumps(report, indent=2))
    (output / "predictions.json").write_text(json.dumps(predictions))
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("experiments", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--device", choices=("mps", "cpu"), default="mps")
    args = parser.parse_args()
    print(json.dumps(run(args.experiments, args.output, args.device), indent=2))
