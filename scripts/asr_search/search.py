"""Constrained successive screening with one unmodified control per family."""

import os
import random
import time
from functools import lru_cache

import numpy as np
from batch import BASES, EXP, HERE, REPO, ROOT, batch, fingerprint, owner, r, screen, write
from decoder import ENGINES
from lexicon import build, provenance
from sound import PROFILES

SC = r.load_module("fixed_scorer", r.FROZEN / "harness/score_run14.py")
ED = r.load_module("edits", EXP / "asr-next/critical/edits.py")
RULES = build(EXP, REPO)


def family(engine):
    return "v3" if engine.startswith("v3") else "nano-c2"


@lru_cache(maxsize=32768)
def facts(reference, text):
    occ = [(t, SC.G.classify(t)[0]) for t in SC.S.critical_tokens(reference)]
    occ = [v for v in occ if v[1] in ("NEG", "CODE", "NUM")]
    return tuple(bool(i["crit"]) for i in SC.G.judge(occ, text))


def measure(rows, base, raw, rule, public=False):
    errors = words = terms = gained = lost = critical = empty = decoys = unsupported = better = (
        worse
    ) = silent = false = 0
    pairs = []
    elapsed = []
    for row, (before, _), (source, ms) in zip(rows, base, raw, strict=True):
        start = time.perf_counter()
        text = RULES[rule](source)
        if 1 <= row["duration"] <= 8:
            elapsed.append(ms + (time.perf_counter() - start) * 1000)
        ref = row["reference"]
        if row["slice"] == "silence":
            silent += bool(text.strip())
            false += bool(text.strip() and not before.strip())
            continue
        b, n = SC.line_errors(ref, before)
        a, _ = SC.line_errors(ref, text)
        errors += a
        words += n
        pairs.append((b, a, n))
        better += a < b
        worse += a > b
        empty += bool(before.strip() and not text.strip())
        if public or row["slice"] == "C":
            critical += sum(
                x and not y for x, y in zip(facts(ref, before), facts(ref, text), strict=True)
            )
        if source != text:
            unsupported += bool(ED.audit(source, text, ref).get("unsupported_destination"))
            decoys += row["slice"] == "D2"
        for t in (
            row.get("target_terms", [])
            if public
            else row.get("terms", [])
            if row["slice"] in ("U", "V")
            else []
        ):
            old, new = (
                SC.S.term_present(t, h, case=True) if public else SC.term_hit(t, h)
                for h in (before, text)
            )
            terms += new
            gained += new and not old
            lost += old and not new
    out = dict(
        errors=errors,
        words=words,
        wer=round(100 * errors / words, 3) if words else None,
        terms=terms,
        gained=gained,
        lost=lost,
        new_critical=critical,
        new_blank=empty,
        d2_edits=decoys,
        unsupported=unsupported,
        better=better,
        worse=worse,
        false_speech=silent,
        new_false_speech=false,
        p95_ms=round(float(np.percentile(elapsed[1:], 95)), 1) if len(elapsed) > 1 else None,
        p50_ms=round(float(np.median(elapsed[1:])), 1) if len(elapsed) > 1 else None,
    )
    if public and pairs:
        out["delta_ci95"] = SC.boot_delta(pairs, random.Random(20261213))
    return out


def reasons(x, base):
    checks = {
        "critical": x["new_critical"],
        "blank": x["new_blank"],
        "terms": x["terms"] < base["terms"],
        "errors": x["errors"] > base["errors"],
        "decoy": x["d2_edits"] > 1,
        "unsupported": x["unsupported"] > 1,
    }
    return [k for k, v in checks.items() if v]


def rank(x):
    return (
        x["errors"],
        -x["terms"],
        x["lost"],
        x["unsupported"],
        x["d2_edits"],
        x["audio"] != "raw",
        x["rule"] != "off",
        x["engine"] != family(x["engine"]),
        x["engine"],
        x["audio"],
        x["rule"],
    )


def evaluate(engine, table, rows, control):
    trials = []
    for profile, data in table.items():
        for rule in RULES:
            trial = dict(engine=engine, audio=profile, rule=rule)
            trial.update(id=fingerprint(trial)[:16], **measure(rows, control, data, rule))
            trials.append(trial)
    return trials


def reference(data):
    return next(t for t in data if t["rule"] == "off" and t["audio"] == "raw")


def shortlist(base, rows):
    table, _ = batch("screen", base, PROFILES, rows)
    trials = evaluate(base, table, rows, table["raw"])
    baseline = reference(trials)
    for t in trials:
        t["reject"] = reasons(t, baseline)
    ordered = sorted(trials, key=lambda t: (len(t["reject"]), rank(t)))
    profiles = list(dict.fromkeys(["raw"] + [t["audio"] for t in ordered]))[:3]
    write(ROOT / ("screen-" + base + ".json"), dict(trials=trials, profiles=profiles))
    return profiles


def run():
    os.umask(0o077)
    rows = owner()
    all_trials = []
    choice = {}
    for base in BASES:
        selection = shortlist(base, screen(rows))
        print("Screen selected", base, selection, flush=True)
        trials = []
        for engine in [e for e in ENGINES if family(e) == base]:
            options = selection if engine == base else selection[:2]
            table, summary = batch("development", engine, options, rows)
            if engine == base:
                control = table["raw"]
                original = r.read_lines(runner_original(base))[:-1]
                expected = {t["id"]: t["text"] for t in original}
                r.require(
                    all(expected[row["id"]] == v[0] for row, v in zip(rows, control, strict=True)),
                    "baseline did not reproduce",
                )
            tests = evaluate(engine, table, rows, control)
            if engine == base:
                baseline = reference(tests)
            for t in tests:
                t["reject"] = reasons(t, baseline)
                t["peak_mb"] = round(summary["end"]["peak_phys_footprint_mb"], 1)
                t["load_s"] = round(summary["load_seconds"], 3)
            trials.extend(tests)
            write(ROOT / (engine + "-trials.json"), tests)
        best = min((t for t in trials if not t["reject"]), key=rank)
        choice[base] = best
        all_trials.extend(trials)
        print("Selected", base, best, flush=True)
    r.require(len({t["id"] for t in all_trials}) == len(all_trials), "duplicate trial")
    record = {
        "finalists": choice,
        "trials": all_trials,
        "provenance": provenance(EXP, REPO),
        "code": {
            n: r.digest(HERE / n)
            for n in ("batch.py", "lexicon.py", "search.py", "decoder.py", "sound.py")
        },
    }
    lock = ROOT / "selection.json"
    if lock.exists():
        old = r.read_json(lock)
        r.require(
            old["code"] == record["code"]
            and all(old["finalists"][e]["id"] == choice[e]["id"] for e in BASES),
            "selection changed",
        )
    else:
        write(lock, record)
    return choice


def runner_original(base):
    from batch import PRIVATE

    return PRIVATE / "run14-r1/attempts/run14-l3zlugme" / (base + ".jsonl")


if __name__ == "__main__":
    run()
