"""Freeze and replay personal audio locally. Never print filenames or predictions."""

import argparse
import fcntl
import hashlib
import io
import json
import os
import re
import secrets
import subprocess
import sys
import wave
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
EXP = REPO.parent / "talkies-experiments"
PRIVATE = EXP / "owner-audio/private"
ARMS = ("stock", "offset", "nano-c2")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_wav(data):
    with wave.open(io.BytesIO(data)) as w:
        n = w.getnframes()
        if w.getparams()[:3] != (1, 2, 16000) or not 8000 <= n <= 960000:
            return None
        frames = w.readframes(n)
        if len(frames) != 2 * n or not any(frames):
            return None
        return n / 16000


def save(path, rows):
    temp = path.with_suffix(".tmp")
    with temp.open("x") as out:
        for row in rows:
            print(json.dumps(row, allow_nan=False), file=out)
    temp.replace(path)


def freeze(root, source):
    root.mkdir(mode=0o700)
    (root / "audio").mkdir(mode=0o700)
    rows, seen = [], set()
    skipped = 0
    for path in sorted(source.glob("*-dictation.wav")):
        if path.is_symlink() or not path.is_file():
            continue
        try:
            data = path.read_bytes()
            duration = read_wav(data)
        except (wave.Error, EOFError, OSError):
            duration = None
        if duration is None or digest(data) in seen:
            skipped += 1
            continue
        key = secrets.token_hex(12)
        target = root / "audio" / f"{key}.wav"
        target.write_bytes(data)
        sha = digest(data)
        seen.add(sha)
        rows.append(dict(id=key, audio=str(target), duration=duration, sha256=sha, level=None))
    if not rows:
        (root / "audio").rmdir()
        root.rmdir()
        raise ValueError("No eligible audio")
    secrets.SystemRandom().shuffle(rows)
    manifest = root / "cases.jsonl"
    save(manifest, rows)
    (root / "cases.sha256").write_text(digest(manifest.read_bytes()) + "\n")
    print(f"Frozen {len(rows)} unique recordings, skipped {skipped}", flush=True)


def load(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def decode(root, manifest, cases, arm):
    from batch import checked
    from offset_run import check_predictions
    from try_profile import verify_fallbacks

    target = root / f"{arm}.jsonl"
    pending = root / f"{arm}.partial"
    nano = arm == "nano-c2"
    if not target.exists():
        pending.unlink(missing_ok=True)
        command = (
            [EXP / "run11-nano/.venv/bin/python", "-IB", HERE / "decoder.py", EXP, arm]
            if nano
            else [sys.executable, "-IB", HERE / "offset_infer.py", arm]
        )
        with (root / f"{arm}.log").open("wb") as log:
            result = subprocess.run(
                [*command, manifest, pending], stdout=log, stderr=log, timeout=3600
            )
        if result.returncode:
            raise RuntimeError(f"{arm} failed, see private log")
    source = target if target.exists() else pending
    if nano:
        rows, _ = checked(source, arm, [item["id"] for item in cases])
        verify_fallbacks(rows)
    else:
        check_predictions(source, arm, cases)
        rows = load(source)[:-1]
        if any(row["boosted"] or not isinstance(row["text"], str) for row in rows):
            raise ValueError("Unexpected gain or output")
    if source != target:
        pending.replace(target)
    print(f"Validated {arm} for {len(rows)} recordings", flush=True)
    return [row["text"] for row in rows]


def replay(root):
    manifest = root / "cases.jsonl"
    if digest(manifest.read_bytes()) != (root / "cases.sha256").read_text().strip():
        raise ValueError("Frozen manifest changed")
    cases = load(manifest)
    if not cases or len({c["sha256"] for c in cases}) != len(cases):
        raise ValueError("Empty or duplicate panel")
    for item in cases:
        audio = root / "audio" / (item["id"] + ".wav")
        if (
            not re.fullmatch("[a-f0-9]{24}", item["id"])
            or item["level"] is not None
            or str(audio) != item["audio"]
            or audio.is_symlink()
            or digest(audio.read_bytes()) != item["sha256"]
        ):
            raise ValueError("Changed audio")
    os.environ.update(HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1", TRANSFORMERS_OFFLINE="1")
    with (EXP / "bench.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        outputs = [decode(root, manifest, cases, arm) for arm in ARMS]
    panel = [
        dict(id=c["id"], sha256=c["sha256"], stock=a, corrected=b, nano=n)
        for c, a, b, n in zip(cases, *outputs, strict=True)
    ]
    save(root / "panel.jsonl", panel)

    def words(s):
        return re.findall(r"[\w']+", s.casefold())

    print("v3 word differences", sum(words(p["stock"]) != words(p["corrected"]) for p in panel))
    print("All identical", sum(p["stock"] == p["corrected"] == p["nano"] for p in panel))


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("freeze", "replay"))
    args = parser.parse_args()
    study = PRIVATE / "listen-01"
    if args.action == "freeze":
        freeze(study, Path.home() / ".local/share/talkies/recordings")
    elif not (study / "panel.jsonl").exists():
        replay(study)
    else:
        parser.error("Completed panel already exists")
