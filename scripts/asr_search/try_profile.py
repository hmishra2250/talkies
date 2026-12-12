"""Run a committed development profile on one new local WAV without changing Talkies."""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

from batch import BASES, DOC, EXP, HERE, REPO, checked, convert, fingerprint
from lexicon import build


def verify_fallbacks(rows):
    if any(row.get("engine_meta", {}).get("fallback_failures", 0) != 0 for row in rows):
        raise ValueError("A fallback failed inside an otherwise successful prediction")


def resolve(base, profiles):
    choice = profiles["profiles"][base]
    settings = {k: choice[k] for k in ("engine", "audio", "rule")}
    if choice["id"] != fingerprint(settings)[:16]:
        raise ValueError("Profile fingerprint mismatch")
    return settings


def transcribe(path, base, mode="selected"):
    profiles = json.loads((DOC / "profiles.json").read_text())
    choice = resolve(base, profiles)
    with wave.open(str(path), "rb") as wav:
        duration = wav.getnframes() / wav.getframerate()
        if not (wav.getparams()[:3] == (1, 2, 16000) and 0.2 <= duration <= 25):
            raise ValueError("Expected 0.2–25 seconds, mono PCM16 WAV at 16000 Hz")
        if mode in ("quiet-only", "quiet-gain"):
            import numpy as np
            from confirm import quiet

            signal = np.frombuffer(wav.readframes(wav.getnframes()), "<i2").astype(float) / 32768
            if not quiet(signal):
                mode = "control"
    if mode == "quiet-gain":
        choice = dict(engine=base, audio="peak6", rule="off")
    if mode == "control":
        choice = dict(engine=base, audio="raw", rule="off")
    with tempfile.TemporaryDirectory() as name:
        root = Path(name)
        wav_path, _ = convert(path, root / "input.wav", choice["audio"])
        cases = root / "cases.jsonl"
        results = root / "result.jsonl"
        cases.write_text(json.dumps(dict(id="new", audio=str(wav_path), duration=duration)) + "\n")
        subprocess.run(
            [
                sys.executable,
                "-IB",
                str(EXP / "run2-asr/harness/benchlock.py"),
                str(EXP / "run11-nano/.venv/bin/python"),
                "-IB",
                str(HERE / "decoder.py"),
                str(EXP),
                choice["engine"],
                str(cases),
                str(results),
            ],
            check=True,
            timeout=3600,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        rows, _ = checked(results, choice["engine"], ["new"])
        verify_fallbacks(rows)
        return build(EXP, REPO)[choice["rule"]](rows[0]["text"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--family", choices=BASES, required=True)
    parser.add_argument(
        "--mode", choices=("selected", "control", "quiet-only", "quiet-gain"), default="selected"
    )
    parser.add_argument("wav", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    print("Experimental output only. Check names, numbers and negations.", file=sys.stderr)
    print(transcribe(args.wav.resolve(), args.family, args.mode))


if __name__ == "__main__":
    main()
