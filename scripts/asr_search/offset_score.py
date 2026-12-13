"""Audit paired trials. Only aggregate dictionaries leave the private run directory."""

import argparse
import json
import random

import numpy as np
from batch import DOC, HERE, r, write
from offset_run import ARMS, PANEL, ROOT, execute, inputs, public, replay
from search import SC, measure, runner_original
from supplement import compare

PAIRS = (("stock", "offset"), ("offset", "gain"), ("stock", "gain"))


def comparison(rows, control, trial):
    b = [(p["text"], p["ms"]) for p in control]
    t = [(p["text"], p["ms"]) for p in trial]
    scripted = rows[0]["cohort"] == "browser"
    result = measure(rows, b, t, "off", public=not scripted)
    for key in ("d2_edits", "unsupported"):
        result.pop(key)
    if scripted or rows[0]["cohort"] in ("natural", "median", "low"):
        triples = []
        speakers = {}
        for row, old, new in zip(rows, control, trial, strict=True):
            n, w = SC.line_errors(row["reference"], old["text"])
            values = (n, SC.line_errors(row["reference"], new["text"])[0], w)
            triples.append(values)
            if not scripted:
                bucket = speakers.setdefault(row["cluster"], [0, 0, 0])
                for index, count in enumerate(values):
                    bucket[index] += count
        if scripted:
            result["delta_ci95"] = SC.boot_delta(triples, random.Random(20261213))
        else:
            # Post hoc sensitivity check only. The fixed decision uses paired clips.
            result["speakers"] = len(speakers)
            result["speaker_sensitivity_ci95"] = SC.boot_delta(
                list(speakers.values()), random.Random(20261213)
            )
    result.update(
        clips=len(rows),
        boosted=sum(p["boosted"] for p in trial),
        warnings=compare(rows, b, t, "off"),
    )
    # Model warm-up has already run. Time full lengths, including conditional gain.
    result["p50_ms"], result["p95_ms"] = [
        round(float(n), 1) for n in np.percentile([p["ms"] for p in trial], [50, 95])
    ]
    return result


def summarize(cases, predictions):
    groups = {}
    for idx, row in enumerate(cases):
        name = row["cohort"]
        groups.setdefault(name, []).append(idx)
        if name == "regression" or name == "natural":
            groups.setdefault(row["slice"], []).append(idx)
        if name == "natural" and not row["previous_chapter"]:
            groups.setdefault("unused-chapter", []).append(idx)
    out = {}
    for name, idx in groups.items():
        rows = [cases[i] for i in idx]
        by_arm = {arm: [predictions[arm][0][i] for i in idx] for arm in ARMS}
        stats = {arm: comparison(rows, by_arm["stock"], by_arm[arm]) for arm in ARMS}
        stats["gain_vs_offset"] = comparison(rows, by_arm["offset"], by_arm["gain"])
        out[name] = stats
    return out


def failures(panels, base, arm):
    key = "gain_vs_offset" if base == "offset" else arm
    reasons = []
    primary = panels["natural"]
    c, b = primary[key], primary[base]
    if c["errors"] >= b["errors"] or c["delta_ci95"][1] >= 0:
        reasons.append("natural WER improvement unconfirmed")
    if c["p95_ms"] > b["p95_ms"] + 50:
        reasons.append("natural speed")
    for group in ("natural", "median", "low", "regression", "browser", "personal"):
        if group not in panels:
            continue
        c, b = panels[group][key], panels[group][base]
        if group in ("median", "low") and c["errors"] > b["errors"]:
            reasons.append(group + " WER")
        if c["terms"] < b["terms"]:
            reasons.append(group + " term count")
        for field in ("new_critical", "new_blank", "new_false_speech"):
            if c[field]:
                reasons.append(group + " " + field)
        if group == "personal" and (c["errors"] >= b["errors"] or c["lost"]):
            reasons.append("personal errors or term losses")
    return reasons


def collect(personal=None):
    reserve = r.read_json(PANEL / "reserve.json")
    r.require(
        reserve["selector_sha256"] == r.digest(HERE / "long_panel.py"), "Panel selector changed"
    )
    result = {"release": False, "cohorts": {}, "loads": {}, "locks": {}, "panel": reserve["counts"]}
    datasets = {"replay": inputs(replay()), "public": inputs(public())}
    if personal is not None:
        datasets["personal"] = personal
    for name, cases in datasets.items():
        predictions = execute(name, cases, validate=True)
        if name == "replay":
            old = {i["id"]: i["text"] for i in r.read_lines(runner_original("v3"))[:-1]}
            matches = sum(
                v["text"] == old[q["source_id"]]
                for q, v in zip(cases, predictions["stock"][0], strict=True)
                if q["cohort"] == "browser"
            )
            r.require(matches == 110, "Run 14 baseline mismatch")
            result["stock_reproduced"] = matches
        result["cohorts"].update(summarize(cases, predictions))
        result["loads"][name] = {arm: v[1] for arm, v in predictions.items()}
        result["locks"][name] = r.read_json(ROOT / name / "entry.json")
    result["failed_checks"] = {
        arm + "_vs_" + base: failures(result["cohorts"], base, arm) for base, arm in PAIRS
    }
    result["personal"] = (
        "awaiting new Talkies recordings" if personal is None else "requires human review"
    )
    result["scorer"] = r.digest(HERE / "offset_score.py")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    report = collect()
    artifact = DOC / "offset-evidence.json"
    if args.check or artifact.exists():
        r.require(r.read_json(artifact) == report, "Report changed")
    else:
        write(artifact, report)
    print(json.dumps(report["failed_checks"], indent=2))
