"""Audit existing local evidence without invoking a model or changing any trial."""

import csv
from pathlib import Path
from tempfile import TemporaryDirectory

import confirm
import export
import level
import search
from batch import BASES, DOC, EXP, HERE, REPO, ROOT, batch, fingerprint, owner, r, screen, write
from decoder import ENGINES
from lexicon import provenance
from try_profile import resolve, verify_fallbacks

check = r.require


def cached(stage, engine, options, rows):
    receipt = ROOT / (stage + "-" + engine) / "receipt.json"
    check(receipt.is_file(), "Missing completed trial")
    table, summary = batch(stage, engine, options, rows)
    check(summary["search_harness"]["sha256"] == r.digest(HERE / "decoder.py"), "Decoder mismatch")
    check(
        summary["search_harness"]["run13_sha256"]
        == r.digest(EXP / "run13-nano-c2/harness/run13_arm.py"),
        "Run 13 changed",
    )
    records = receipt.parent / r.read_json(receipt)["folder"] / "predictions.jsonl"
    verify_fallbacks(r.read_lines(records)[:-1])
    return table


def compare(actual, recorded):
    for key, value in actual.items():
        if key not in ("p50_ms", "p95_ms"):
            check(recorded[key] == value, "Score mismatch for " + key)


def validate_models():
    for name, script, count, key in [
        ("adapter", "adapt.py", 2, "split_manifest_sha256"),
        ("robust", "robust.py", 8, "splits_sha256"),
    ]:
        folder = ROOT / name
        summary = r.read_json(folder / "summary.json")
        ledger = r.read_json(folder / "test-access.json")
        check(summary["status"] == "complete" and not summary["promotion"], "Incomplete adapter")
        check(
            len(summary["history"]) == count
            and summary["implementation_sha256"] == r.digest(HERE / script),
            "Adapter mismatch",
        )
        check(
            summary.get("provenance", summary)["source_manifest_sha256"]
            == r.digest(EXP / "run11-nano/data/dev/cases.jsonl"),
            "Changed adapter corpus",
        )
        check(summary[key] == r.digest(folder / "splits.json"), "Adapter splits changed")
        groups = r.read_json(folder / "splits.json")
        check({k: len(v) for k, v in groups.items()} == summary["split_counts"], "Adapter counts")
        for rows in groups.values():
            for row in rows:
                check(r.digest(Path(row["audio"])) == row["sha256"], "Adapter audio changed")
        if name == "adapter":
            check(
                ledger["status"] == "consumed" and ledger["selected_lr"] == summary["selected_lr"],
                "Pilot selection",
            )
        else:
            check(
                ledger["consumed"] and ledger["selected"] == summary["selected"], "Robust selection"
            )


def validate():
    choices = r.read_json(ROOT / "selection.json")
    public = r.read_json(ROOT / "public.json")
    report = DOC / "RESULTS.md"
    check(report.stat().st_size > 600, "Missing report")
    check(choices["provenance"] == provenance(EXP, REPO), "Vocabulary changed")
    for filename, sha in choices["code"].items():
        check(r.digest(HERE / filename) == sha, "Search implementation changed")
    check(
        r.read_json(confirm.RESERVE / "reserve.json")["selector_sha256"]
        == r.digest(HERE / "reserve.py"),
        "Reserve code changed",
    )
    rows, test = owner(), confirm.public_cases()
    check(len(rows) == 110 and len(test) == 276, "Incomplete cohorts")
    check(
        public["lock"]
        == r.read_json(ROOT / "public-entry.json")
        == dict(
            choices=r.digest(ROOT / "selection.json"),
            cohort=fingerprint(test),
            validator=r.digest(HERE / "confirm.py"),
        ),
        "Lock mismatch",
    )
    trials = choices["trials"]
    check(len(trials) == len({t["id"] for t in trials}) == 112, "Trial ledger incomplete")
    controls = {}
    for base in BASES:
        sub = screen(rows)
        data = cached("screen", base, search.PROFILES, sub)
        first = r.read_json(ROOT / f"screen-{base}.json")
        for v, t in zip(
            search.evaluate(base, data, sub, data["raw"]), first["trials"], strict=True
        ):
            compare(v, t)
        table = [t for t in trials if search.family(t["engine"]) == base]
        for engine in (e for e in ENGINES if search.family(e) == base):
            data = cached(
                "development", engine, first["profiles"][: 3 if engine == base else 2], rows
            )
            if engine == base:
                control = data["raw"]
                expected = {
                    t["id"]: t["text"] for t in r.read_lines(search.runner_original(base))[:-1]
                }
                check(
                    all(expected[row["id"]] == p[0] for row, p in zip(rows, control, strict=True)),
                    "Historical baseline mismatch",
                )
            for v, t in zip(
                search.evaluate(engine, data, rows, control),
                [t for t in table if t["engine"] == engine],
                strict=True,
            ):
                compare(v, t)
                check(
                    t["reject"] == search.reasons(t, search.reference(table)),
                    "Wrong engineering filter",
                )
        winner = choices["finalists"][base]
        check(min((t for t in table if not t["reject"]), key=search.rank) == winner, "Wrong winner")
        resolve(base, r.read_json(DOC / "profiles.json"))
        engine, profile, rule = (winner[k] for k in ("engine", "audio", "rule"))
        data = cached("public", base, ["raw", profile] if engine == base else ["raw"], test)
        raw = controls[base] = data["raw"]
        candidate = (
            data[profile] if engine == base else cached("public", engine, [profile], test)[profile]
        )
        result = public["results"][base]
        for label, outputs, treatment in [("control", raw, "off"), ("trial", candidate, rule)]:
            compare(search.measure(test, raw, outputs, treatment, True), result[label])
            for name, values in confirm.slices(test, raw, outputs, treatment).items():
                compare(values, result[label + "_slices"][name])
        check(
            result["blocked"] == confirm.blockers(result["trial"], result["control"]),
            "Wrong public decision",
        )
        check(result["quiet_only"] == confirm.route(test, raw, candidate, rule), "Router mismatch")
    for rule, pair in public["matched"].items():
        ref = [(search.RULES[rule](v), ms) for v, ms in controls["v3"]]
        for base in BASES:
            compare(search.measure(test, ref, controls[base], rule, True), pair[base])
    level.run(validate=True)
    for base in BASES:
        folder = ROOT / ("level-" + base)
        receipt = r.read_json(folder / "receipt.json")
        verify_fallbacks(r.read_lines(folder / receipt["folder"] / "predictions.jsonl")[:-1])
    validate_models()
    with TemporaryDirectory() as temp:
        export.export(Path(temp))
        for file in Path(temp).iterdir():
            check(file.read_bytes() == (DOC / file.name).read_bytes(), "Export mismatch")
    with (DOC / "trials.csv").open() as f:
        check(len(list(csv.DictReader(f))) == 386, "Missing export rows")
    return {
        "status": "passed",
        "passed": True,
        "summary": "Search evidence validated. No release authorization.",
        "report_sha256": r.digest(report),
        "blocked": {b: public["results"][b]["blocked"] for b in BASES},
    }


if __name__ == "__main__":
    artifact = REPO / ".omx/specs/autoresearch-asr/result.json"
    artifact.parent.mkdir(parents=True, exist_ok=True)
    write(artifact, {"passed": False, "status": "checking"})
    result = validate()
    write(artifact, result)
    print(result)
