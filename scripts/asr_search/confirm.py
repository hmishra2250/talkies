"""One sealed public comparison per selected configuration, without reselection."""

import os
import wave
from collections import Counter
from pathlib import Path

import numpy as np
from batch import BASES, EXP, HERE, PRIVATE, ROOT, batch, fingerprint, r, write
from search import RULES, measure

RESERVE = PRIVATE / "asr-search-reserve"


def public_cases():
    fp = RESERVE / "cases.jsonl"
    receipt = r.read_json(RESERVE / "reserve.json")
    r.require(r.digest(fp) == receipt["cases_sha256"], "reserve changed")
    rows = r.read_lines(fp)
    r.require(
        Counter(t["slice"] for t in rows) == {"unseen-clean": 60, "unseen-other": 60},
        "incomplete reserve",
    )
    for row in rows:
        r.require(r.digest(Path(row["audio"])) == row["sha256"], "reserve audio changed")
    for source, count in (
        ("techsent/cases", 100),
        ("cv_indian/cases", 40),
        ("silence/silence-only", 16),
    ):
        pool = r.read_lines(EXP / "run2-asr/data" / (source + ".jsonl"))
        pool = sorted(pool, key=lambda x: fingerprint(["public-regression", x["id"]]))[:count]
        r.require(len(pool) == count, "insufficient cases")
        for row in pool:
            path = EXP / "run2-asr" / row["audio"]
            row.update(audio=str(path), sha256=r.digest(path))
            rows.append(row)
    r.require(len(set(i["id"] for i in rows)) == 276, "duplicate ID")
    return sorted(rows, key=lambda x: fingerprint(["test", x["id"]]))


def blockers(c, b):
    return [
        k
        for k, v in {
            "word errors": c["errors"] > b["errors"],
            "silent clips": c["new_false_speech"] > 0,
            "critical": c["new_critical"] > 0,
            "empty": c["new_blank"] > 0,
            "terms": c["terms"] < b["terms"],
            "speed": c["p95_ms"] > b["p95_ms"] + 200,
        }.items()
        if v
    ]


def slices(rows, base, data, rule):
    out = {}
    for name in sorted({i["slice"] for i in rows}):
        idx = [j for j, x in enumerate(rows) if x["slice"] == name]
        group, b, c = ([values[j] for j in idx] for values in (rows, base, data))
        out[name] = dict(clips=len(idx), **measure(group, b, c, rule, public=True))
    return out


def quiet(samples):
    if len(samples) < 320:
        return False
    peak = abs(samples).max()
    if not 0.001 <= peak < 0.1:
        return False
    frames = samples[: len(samples) // 320 * 320].reshape(-1, 320)
    low, high = np.percentile(np.sqrt(np.mean(frames * frames, axis=1)), [10, 90])
    return bool(high > 0 and high >= 2 * low)


def route(rows, original, candidate, rule):
    routed = []
    used = 0
    for row, b, c in zip(rows, original, candidate, strict=True):
        with wave.open(row["audio"], "rb") as audio:
            samples = (
                np.frombuffer(audio.readframes(audio.getnframes()), "<i2").astype(float) / 32768
            )
        if quiet(samples):
            routed.append((RULES[rule](c[0]), c[1]))
            used += 1
        else:
            routed.append(b)
    result = measure(rows, original, routed, "off", public=True)
    # These are recombined accuracy measurements, not a timed implementation.
    for k in ("p50_ms", "p95_ms", "unsupported", "d2_edits"):
        result.pop(k)
    return dict(routed=used, **result)


def check():
    os.umask(0o077)
    selection = ROOT / "selection.json"
    locked = r.read_json(selection)
    for filename, expected in locked["code"].items():
        r.require(r.digest(HERE / filename) == expected, "search implementation changed")
    rows = public_cases()
    stamp = dict(
        choices=r.digest(selection), cohort=fingerprint(rows), validator=r.digest(Path(__file__))
    )
    ledger = ROOT / "public-entry.json"
    if ledger.exists():
        r.require(stamp == r.read_json(ledger), "public set already used")
    else:
        write(ledger, stamp)
    finalists = locked["finalists"]
    report = {"lock": stamp, "results": {}, "matched": {}}
    controls = {}
    for base in BASES:
        chosen = finalists[base]
        decoder, profile, rule = (chosen[k] for k in ("engine", "audio", "rule"))
        # Freeze options before touching any recognition output. Avoid repeated raw runs.
        options = ["raw"]
        if decoder == base and profile != "raw":
            options.append(profile)
        table, info = batch("public", base, options, rows)
        original = controls[base] = table["raw"]
        if decoder != base:
            table, model = batch("public", decoder, [profile], rows)
        else:
            model = info
        candidate = table[profile]
        b = measure(rows, original, original, "off", public=True)
        c = measure(rows, original, candidate, rule, public=True)
        summary = dict(
            control=b,
            trial=c,
            blocked=blockers(c, b),
            quiet_only=route(rows, original, candidate, rule),
            control_slices=slices(rows, original, original, "off"),
            trial_slices=slices(rows, original, candidate, rule),
            control_load_s=info["load_seconds"],
            trial_load_s=model["load_seconds"],
            control_peak_mb=info["end"]["peak_phys_footprint_mb"],
            trial_peak_mb=model["end"]["peak_phys_footprint_mb"],
        )
        report["results"][base] = summary
        print("Public regression check", base, summary["blocked"], flush=True)
    for rule in dict.fromkeys(["off", "guard", *(t["rule"] for t in finalists.values())]):
        reference = [(RULES[rule](v), ms) for v, ms in controls["v3"]]
        report["matched"][rule] = {
            base: measure(rows, reference, controls[base], rule, public=True) for base in BASES
        }
    r.require(
        fingerprint(public_cases()) == stamp["cohort"] and r.digest(selection) == stamp["choices"],
        "selection or public inputs changed",
    )
    write(ROOT / "public.json", report)
    return report


if __name__ == "__main__":
    check()
