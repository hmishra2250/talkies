"""Two prompt sessions through Talkies. No inference until both have been confirmed."""

import argparse
import json
import os
import sys
from pathlib import Path

from batch import HERE, r, write
from capture import capture_session, levels, load_config, load_script
from offset_run import ROOT, execute, inputs
from offset_score import collect

PROMPTS = HERE / "prompts"
SESSIONS = ("session-1", "session-2")


def validate_capture(folder, script):
    session = r.read_json(folder / "session.json")
    script_hash = r.digest(script)
    r.require(
        session["complete"] and session["script_sha256"] == script_hash,
        "Incomplete session or script changed",
    )
    rows = r.read_lines(folder / "cases.jsonl")
    expected = load_script(script)
    r.require(len(rows) == session["accepted"] == len(expected), "Missing accepted take")
    for prompt, row in zip(expected, rows, strict=True):
        take = (folder / row["take_id"]).resolve()
        wav = take / "audio.wav"
        meta = take / "capture.json"
        r.require(
            take.parent == folder.resolve() and Path(row["audio"]) == wav and not wav.is_symlink(),
            "Invalid take path",
        )
        r.require(row["capture_manifest_sha256"] == r.digest(meta), "Capture record changed")
        m = r.read_json(meta)
        r.require(
            m["prompt_confirmed"] is True
            and m["status"] == "accepted"
            and m["script_sha256"] == script_hash
            and m["session"] == row["session"] == session["id"],
            "Unconfirmed take",
        )
        r.require(
            m["id"] == row["take_id"]
            and row["id"] == m["prompted_id"] == prompt["id"]
            and row["reference"] == prompt["text"]
            and row["target_terms"] == prompt["terms"]
            and row["slice"] == prompt.get("slice", "owner-fresh"),
            "Prompt changed",
        )
        r.require(
            r.digest(wav) == row["sha256"] == m["sha256"] and levels(wav) == m["levels"],
            "WAV changed",
        )
        r.require(
            row["duration"] == m["levels"]["duration"]
            and row["sample_rate"] == m["levels"]["sample_rate"] == 16000
            and row["channels"] == m["levels"]["channels"] == 1,
            "WAV metadata mismatch",
        )
        r.require(m["microphone"]["resolved"] and m["recorder"], "Missing input provenance")
        if row["slice"] != "silence":
            r.require(not m["levels"]["silence"], "Silent speech take")
    return rows


def panel():
    rows = []
    for name in SESSIONS:
        rows.extend(validate_capture(ROOT / name, PROMPTS / (name + ".jsonl")))
    speech = [i for i in rows if i["slice"] != "silence"]
    r.require(
        len({i["session"] for i in rows}) == 2
        and len(speech) >= 40
        and len(rows) - len(speech) >= 8,
        "Incomplete study",
    )
    r.require(
        len({t for i in speech for t in i["target_terms"]}) >= 40
        and len({i["sha256"] for i in speech}) == len(speech),
        "Duplicate speech or insufficient terms",
    )
    return inputs([("personal", None, rows)])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=(*SESSIONS, "score"))
    args = parser.parse_args()
    os.umask(0o077)
    if args.action == "score":
        cases = panel()
        execute("personal", cases)
        report = collect(cases)
        write(ROOT / "personal/report.json", report)
        print(json.dumps(report["failed_checks"], indent=2))
        return
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        parser.error("Recording requires an interactive terminal")
    config = load_config().audio
    if (config.sample_rate, config.channels) != (16000, 1):
        parser.error("This panel requires the normal 16 kHz mono Talkies microphone setting")
    script = PROMPTS / (args.action + ".jsonl")
    folder = ROOT / args.action
    capture_session(folder, config, load_script(script), r.digest(script), resume=folder.exists())


if __name__ == "__main__":
    main()
