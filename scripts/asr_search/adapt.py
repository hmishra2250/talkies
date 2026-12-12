"""Small public Nano decoder adaptation study. Uses cached public read-aloud labels."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import random
import sys
import time
from collections import Counter
from pathlib import Path

RATES = (1e-5, 5e-5)
SEED = 20261213


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def partitions(rows):
    """Largest distinct recording days, with unique prompts and references globally."""
    eligible = [
        r
        for r in rows
        if r.get("label") == "public"
        and r.get("language") == "en"
        and 0.2 <= r.get("duration", 0) <= 12
        and r.get("reference", "").strip()
        and r.get("prompt_id")
        and r.get("cluster")
        and "Tech-Sentences@2031b9db" in r.get("source", "")
        and "train-" in r.get("source", "")
    ]
    days = sorted(
        Counter(r["cluster"] for r in eligible),
        key=lambda d: (-sum(r["cluster"] == d for r in eligible), d),
    )
    groups = {}
    prompts, references, audio = set(), set(), set()
    for split, target in [("train", 40), ("dev", 10), ("test", 20)]:
        for day in days:
            pool = sorted(
                [r for r in eligible if r["cluster"] == day],
                key=lambda r: hashlib.sha256(r["id"].encode()).hexdigest(),
            )
            selection = []
            local_p, local_r, local_a = set(), set(), set()
            for row in pool:
                ref = " ".join(row["reference"].casefold().split())
                prompt, path = row["prompt_id"], row["audio"]
                if (
                    prompt in prompts | local_p
                    or ref in references | local_r
                    or path in audio | local_a
                ):
                    continue
                selection.append(row)
                local_p.add(prompt)
                local_r.add(ref)
                local_a.add(path)
                if len(selection) == target:
                    break
            if len(selection) == target:
                groups[split] = selection
                prompts |= local_p
                references |= local_r
                audio |= local_a
                days.remove(day)
                break
        if split not in groups:
            raise ValueError("Insufficient disjoint public days and unique prompts")
    return groups


def statistics(rows, before, after, scoring):
    """Paired normalized errors and exact technical terms; no transcript export."""
    pairs = []
    gained = lost = correct = 0
    for row, b, a in zip(rows, before, after, strict=True):
        nref = scoring.norm_words(row["reference"])
        eb, words = scoring.counts(nref, scoring.norm_words(b))
        ea, _ = scoring.counts(nref, scoring.norm_words(a))
        pairs.append((eb, ea, words))
        for term in row.get("target_terms", []):
            old, new = (scoring.term_present(term, value, case=True) for value in (b, a))
            gained += new and not old
            lost += old and not new
            correct += new
    total = sum(p[2] for p in pairs)
    if not total:
        raise ValueError("No reference words")
    rng = random.Random(SEED)
    deltas = []
    for _ in range(2000):
        sample = [rng.choice(pairs) for _ in pairs]
        deltas.append(100 * sum(a - b for b, a, _ in sample) / max(1, sum(n for _, _, n in sample)))
    deltas.sort()
    eb, ea = sum(p[0] for p in pairs), sum(p[1] for p in pairs)
    return {
        "clips": len(rows),
        "words": total,
        "baseline_errors": eb,
        "candidate_errors": ea,
        "baseline_wer": 100 * eb / total,
        "candidate_wer": 100 * ea / total,
        "delta_pp": 100 * (ea - eb) / total,
        "paired_ci95": [deltas[50], deltas[1949]],
        "exact_terms_correct": correct,
        "terms_gained": gained,
        "terms_lost": lost,
        "better_clips": sum(a < b for b, a, _ in pairs),
        "worse_clips": sum(a > b for b, a, _ in pairs),
    }


def run(exp, output, device="mps"):
    if not exp.is_absolute() or not output.is_absolute():
        raise ValueError("Absolute experiment and output paths required")
    source = exp / "run11-nano/data/dev/cases.jsonl"
    card = exp / "cache/run2-data/techsent/README.md"
    if "license: cc-by-4.0" not in card.read_text():
        raise ValueError("Expected cached CC BY 4.0 dataset card")
    groups = partitions([json.loads(line) for line in source.read_text().splitlines()])
    # Public reference labels have their original provenance. Do not relabel them human-verbatim.
    seen_hashes = set()
    checksums = {}
    for rows in groups.values():
        for row in rows:
            sha = digest(row["audio"])
            if sha in seen_hashes:
                raise ValueError("Duplicate waveform across splits")
            seen_hashes.add(sha)
            checksums[row["audio"]] = sha
    bases = list(
        (exp / "cache/hub/models--CohereLabs--cohere-transcribe-2.0-nano/snapshots").glob("*")
    )
    bases = [p for p in bases if (p / "config.json").is_file() and list(p.glob("*.safetensors"))]
    if len(bases) != 1:
        raise ValueError("Expected one complete cached Nano snapshot")
    base = bases[0]
    output.mkdir(parents=True, exist_ok=False, mode=0o700)
    os.umask(0o077)
    source_hash = digest(source)
    (output / "splits.json").write_text(
        json.dumps(
            {
                split: [
                    dict(
                        row,
                        split=split,
                        sha256=checksums[row["audio"]],
                        label_source="public-read-aloud-reference",
                    )
                    for row in rows
                ]
                for split, rows in groups.items()
            },
            indent=2,
        )
    )
    os.environ.update(HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")
    sys.path.insert(0, str(exp / "asr-next/training"))
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
    pilot = load("public_pilot", exp / "asr-next/training/pilot.py")
    scoring = load("public_scoring", exp / "run2-asr/harness/scoring.py")
    import torch
    from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor

    torch.manual_seed(SEED)
    torch.set_num_threads(2)
    processor = AutoProcessor.from_pretrained(base, local_files_only=True)
    model = AutoModelForSpeechSeq2Seq.from_pretrained(
        base, local_files_only=True, dtype=torch.float32
    ).to(device)
    if model.config.model_type != "cohere_asr_v2":
        raise ValueError("Expected Nano Cohere ASR v2")
    start = time.monotonic()
    baseline_loss = pilot.loss_on(model, processor, groups["dev"], device)
    names = pilot.inject_lora(model, rank=4, alpha=8)
    initial = pilot.adapter_state(model)
    best, best_state, selected = baseline_loss, initial, None
    history = []
    for lr in RATES:
        model.load_state_dict(initial, strict=False)
        torch.manual_seed(SEED)
        optimizer = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=lr)
        rows = list(groups["train"])
        random.Random(SEED).shuffle(rows)
        model.eval()
        started = time.monotonic()
        losses = []
        for row in rows:
            optimizer.zero_grad(set_to_none=True)
            loss = model(**pilot.batch(processor, row, device), use_cache=False).loss
            if not torch.isfinite(loss):
                raise ValueError("Nonfinite training loss")
            loss.backward()
            parameters = [p for p in model.parameters() if p.requires_grad]
            torch.nn.utils.clip_grad_norm_(parameters, 1.0, error_if_nonfinite=True)
            if not any(p.grad is not None and bool(p.grad.abs().any()) for p in parameters):
                raise ValueError("No adapter gradient")
            optimizer.step()
            losses.append(float(loss.detach()))
        dev_loss = pilot.loss_on(model, processor, groups["dev"], device)
        history.append(
            {
                "lr": lr,
                "updates": len(rows),
                "train_loss": sum(losses) / len(losses),
                "dev_loss": dev_loss,
                "seconds": time.monotonic() - started,
            }
        )
        if dev_loss < best:
            best, best_state, selected = dev_loss, pilot.adapter_state(model), lr
        del optimizer
        (output / "progress.json").write_text(json.dumps(history, indent=2))
    torch.save(best_state, output / "adapter.pt")
    (output / "adapter.json").write_text(
        json.dumps(
            {
                "rank": 4,
                "alpha": 8,
                "modules": names,
                "base": str(base),
                "base_weights": {
                    p.name: digest(p)
                    for p in base.iterdir()
                    if p.is_file() and p.suffix in (".json", ".safetensors", ".jinja")
                },
            },
            indent=2,
        )
    )
    # This access is exclusive. Failed evaluation consumes this split as well.
    with (output / "test-access.json").open("x") as ledger:
        json.dump(
            {
                "status": "consumed",
                "selected_lr": selected,
                "source_manifest_sha256": digest(source),
            },
            ledger,
        )

    def generate(state):
        model.load_state_dict(state, strict=False)
        model.eval()
        predictions = []
        capped = 0
        elapsed = []
        with torch.inference_mode():
            for row in groups["test"]:
                inputs = pilot.batch(processor, row, device, labels=False)
                if device == "mps":
                    torch.mps.synchronize()
                began = time.monotonic()
                tokens = model.generate(**inputs, max_new_tokens=256, do_sample=False)
                if device == "mps":
                    torch.mps.synchronize()
                elapsed.append(time.monotonic() - began)
                capped += tokens.shape[-1] - inputs["decoder_input_ids"].shape[-1] >= 256
                predictions.append(processor.decode(tokens, skip_special_tokens=True)[0].strip())
        return predictions, {"seconds": sum(elapsed), "generation_cap_hits": int(capped)}

    baseline, bt = generate(initial)
    candidate, ct = generate(
        torch.load(output / "adapter.pt", map_location="cpu", weights_only=True)
    )
    report = {
        "status": "complete",
        "promotion": False,
        "scope": "public development rehearsal only",
        "provenance": {
            "dataset": "danielrosehill/Tech-Sentences",
            "revision": "2031b9db",
            "license": "CC BY 4.0",
            "labels": "public read-aloud references",
            "card_sha256": digest(card),
            "source_manifest_sha256": digest(source),
        },
        "split_counts": {k: len(v) for k, v in groups.items()},
        "learning_rates": list(RATES),
        "baseline_dev_loss": baseline_loss,
        "selected_dev_loss": best,
        "selected_lr": selected,
        "history": history,
        "test": statistics(groups["test"], baseline, candidate, scoring),
        "baseline_timing": bt,
        "candidate_timing": ct,
        "wall_seconds": time.monotonic() - start,
        "limitations": [
            "One public speaker; existing development data already exposed.",
            "Split disjoint by recording day, prompt, reference and waveform.",
            "Twenty clips give a limited, exploratory error estimate.",
            "No personal adaptation or product quality conclusion.",
        ],
    }
    if source_hash != digest(source) or any(digest(path) != sha for path, sha in checksums.items()):
        raise ValueError("Public source changed during adaptation")
    report["split_manifest_sha256"] = digest(output / "splits.json")
    report["implementation_sha256"] = digest(Path(__file__))
    (output / "summary.json").write_text(json.dumps(report, indent=2))
    (output / "predictions.json").write_text(
        json.dumps({"baseline": baseline, "candidate": candidate})
    )
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("experiments", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--device", choices=("mps", "cpu"), default="mps")
    args = parser.parse_args()
    report = run(args.experiments, args.output, args.device)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
