"""Freeze cases and execute isolated, offline arms exactly once per cohort."""

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
from batch import DOC, EXP, HERE, PRIVATE, REPO, fingerprint, owner, r, write
from confirm import public_cases
from offset_infer import ARMS

ROOT = PRIVATE / "asr-offset-01"
PANEL = PRIVATE / "asr-offset-panel"


def public():
    source = PANEL / "cases.jsonl"
    info = r.read_json(PANEL / "reserve.json")
    rows = r.read_lines(source)
    r.require(r.digest(source) == info["cases_sha256"], "Long panel changed")
    r.require(len(rows) == len({i["sha256"] for i in rows}) == 120, "Long panel incomplete")
    for group in ("long-clean", "long-other"):
        r.require(sum(i["slice"] == group for i in rows) == 60, "Unbalanced panel")
    r.require(all(8 <= i["duration"] <= 25 for i in rows), "Duration")
    return [
        (name, level, rows)
        for name, level in (("natural", None), ("median", -20.2), ("low", -26.7))
    ]


def replay():
    rows = [i for i in public_cases() if i["slice"] in ("technical", "accented", "silence")]
    r.require(len(rows) == 156, "Regression panel incomplete")
    return [("regression", None, rows), ("browser", None, owner())]


def inputs(groups):
    data = []
    for name, level, rows in groups:
        for i in sorted(rows, key=lambda item: fingerprint(["offset", item["id"]])):
            data.append(
                dict(i, source_id=i["id"], id=name + "-" + i["id"], cohort=name, level=level)
            )
    r.require(len(data) == len({i["id"] for i in data}) > 0, "Missing or duplicate cases")
    return data


def check_predictions(path, arm, cases):
    *results, summary = r.read_lines(path)
    r.require([i["id"] for i in cases] == [i["id"] for i in results], "Incomplete predictions")
    r.require(
        all(
            i["arm"] == arm and isinstance(i["text"], str) and np.isfinite(i["ms"]) and i["ms"] > 0
            for i in results
        ),
        "Invalid prediction",
    )
    r.require(
        summary["runtime"].get("experimental_log_offset") == (None if arm == "stock" else 2**-24),
        "Unexpected frontend",
    )
    return results, summary


def execute(name, cases, *, validate=False):
    folder = ROOT / name
    manifest = folder / "cases.jsonl"
    entry = folder / "entry.json"
    code = [
        DOC / "OFFSET.md",
        HERE / "offset_infer.py",
        HERE / "offset_run.py",
        REPO / "src/talkies/parakeet.py",
        REPO / "src/talkies/config.py",
    ]
    identity = dict(inputs=fingerprint(cases), code={p.name: r.digest(p) for p in code})
    if not entry.exists() and not validate:
        folder.mkdir(parents=True, mode=0o700, exist_ok=False)
        manifest.write_text("".join(json.dumps(i) + "\n" for i in cases))
        write(entry, identity)
    r.require(
        r.read_json(entry) == identity and r.read_lines(manifest) == cases, "Evidence changed"
    )
    for row in cases:
        r.require(r.digest(Path(row["audio"])) == row["sha256"], "WAV changed")
    output = {}
    for arm in ARMS:
        receipt = folder / (arm + ".json")
        if not receipt.exists() and not validate:
            attempt = Path(tempfile.mkdtemp(prefix=arm + "-", dir=folder))
            path = attempt / "predictions.jsonl"
            print(name, arm, len(cases), flush=True)
            with (attempt / "log").open("w") as log:
                subprocess.run(
                    [
                        sys.executable,
                        "-IB",
                        str(EXP / "run2-asr/harness/benchlock.py"),
                        sys.executable,
                        "-B",
                        str(HERE / "offset_infer.py"),
                        arm,
                        str(manifest),
                        str(path),
                    ],
                    check=True,
                    timeout=3600,
                    stdout=log,
                    stderr=log,
                )
            check_predictions(path, arm, cases)
            write(receipt, dict(attempt=attempt.name, sha256=r.digest(path)))
        info = r.read_json(receipt)
        path = folder / info["attempt"] / "predictions.jsonl"
        r.require(r.digest(path) == info["sha256"], "Predictions changed")
        output[arm] = check_predictions(path, arm, cases)
    return output


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cohort", choices=("replay", "public"))
    selected = parser.parse_args().cohort
    execute(selected, inputs(replay() if selected == "replay" else public()))
