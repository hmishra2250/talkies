"""Local-only search batches. Each unique acoustic/decoder pair runs once per stage."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

import numpy as np
import sound

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
EXP = REPO.parent / "talkies-experiments"
DOC = REPO / "docs/research/on-device-asr/search"
PRIVATE = EXP / "owner-audio/private"
ROOT = PRIVATE / "asr-search-01"
sys.path.insert(0, str(EXP / "asr-next/runner"))
import run14 as r  # noqa: E402

BASES = ("v3", "nano-c2")
PROTOCOL = DOC / "GATES.md"


def write(path, data):
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as f:
        json.dump(data, f, indent=2, sort_keys=True, allow_nan=False)
    os.replace(f.name, path)


def fingerprint(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def owner():
    rows = r.check_inputs()
    folder = PRIVATE / "run14-r1/attempts/run14-l3zlugme"
    report = r.read_json(folder / "reviewed.json")
    for name, h in report["original_sha256"].items():
        r.require(r.digest(folder / name) == h, "Run 14 changed")
    r.require(r.digest(folder / "listening.json") == report["review_sha256"], "votes changed")
    hashes = r.read_json(folder / "input_manifest.json")["audio_sha256"]
    for row in rows:
        path = folder / "audio" / (row["id"] + ".wav")
        r.require(r.digest(path) == hashes[row["id"]], "accepted audio changed")
        row.update(
            audio=str(path),
            reference=row["text"],
            duration=r.wav_check(path),
            slice=row["set"],
            label="owner-scripted",
            sha256=hashes[row["id"]],
        )
    return rows


def screen(rows):
    out = []
    for group, n in (("V", 9), ("U", 5), ("D", 2), ("D2", 4), ("C", 6)):
        eligible = [row for row in rows if row["slice"] == group]
        out += sorted(eligible, key=lambda x: fingerprint(["screen", x["id"]]))[:n]
    return out


def convert(src, dst, profile):
    if profile == "raw":
        return src, 0.0
    start = time.perf_counter()
    with wave.open(str(src), "rb") as w:
        r.require(
            (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (16000, 1, 2), "WAV format"
        )
        x = np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(float) / 32768
    y = sound.process(x, profile)
    r.require(len(x) == len(y) and np.isfinite(y).all() and abs(y).max() <= 1, "bad signal")
    pcm = np.clip(np.rint(y * 32768), -32768, 32767).astype("<i2")
    with wave.open(str(dst), "wb") as w:
        w.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        w.writeframes(pcm.tobytes())
    return dst, (time.perf_counter() - start) * 1000


def checked(path, engine, ids):
    *rows, footer = r.read_lines(path)
    summary = footer["summary"]
    r.require(
        summary["status"] == "ok"
        and not summary["failures"]
        and not summary["resumed_rows"]
        and summary["cases"] == len(ids)
        and summary["arm"] == engine,
        "invalid summary",
    )
    r.require([row["id"] for row in rows] == ids and len(ids) == len(set(ids)), "invalid IDs")
    for row in rows:
        r.require(
            row["arm"] == engine
            and row["status"] == "ok"
            and isinstance(row["text"], str)
            and np.isfinite(row["elapsed_s"])
            and row["elapsed_s"] >= 0,
            "invalid prediction",
        )
    return rows, summary


def batch(stage, engine, profiles, rows):
    profiles = list(dict.fromkeys(profiles))
    r.require(bool(rows) and bool(profiles), "empty batch")
    code = {
        p.name: r.digest(p)
        for p in (PROTOCOL, HERE / "sound.py", HERE / "decoder.py", HERE / "batch.py")
    }
    identity = dict(
        code=code, stage=stage, engine=engine, profiles=profiles, rows=fingerprint(rows)
    )
    dest = ROOT / (stage + "-" + engine)
    dest.mkdir(mode=0o700, parents=True, exist_ok=True)
    ids = [f"{p}-{i:04d}" for i in range(len(rows)) for p in profiles]
    receipt = dest / "receipt.json"
    if not receipt.exists():
        r.require(shutil.disk_usage(ROOT).free > 4 * 1024**3, "disk floor")
        attempt = Path(tempfile.mkdtemp(dir=dest, prefix="trial-"))
        manifest = attempt / "cases.jsonl"
        pred = attempt / "predictions.jsonl"
        print(stage, engine, len(ids), "recognitions", flush=True)
        cases = []
        for i, row in enumerate(rows):
            src = Path(row["audio"])
            r.require(r.digest(src) == row["sha256"], "input changed")
            for p in profiles:
                key = f"{p}-{i:04d}"
                audio, ms = convert(src, attempt / (key + ".wav"), p)
                cases.append(dict(id=key, audio=str(audio), duration=row["duration"], prep_ms=ms))
        manifest.write_text("".join(json.dumps(c) + "\n" for c in cases))
        cmd = [
            sys.executable,
            "-IB",
            str(EXP / "run2-asr/harness/benchlock.py"),
            str(EXP / "run11-nano/.venv/bin/python"),
            "-IB",
            str(HERE / "decoder.py"),
            str(EXP),
            engine,
            str(manifest),
            str(pred),
        ]
        with (attempt / "private.log").open("w") as log:
            subprocess.run(cmd, stdout=log, stderr=log, check=True, timeout=3600)
        _, summary = checked(pred, engine, ids)
        r.require(summary["search_harness"]["sha256"] == code["decoder.py"], "decoder changed")
        write(
            receipt,
            dict(
                identity=identity,
                folder=attempt.name,
                predictions=r.digest(pred),
                cases=r.digest(manifest),
            ),
        )
    info = r.read_json(receipt)
    r.require(info["identity"] == identity, "stale trial")
    attempt = dest / info["folder"]
    pred = attempt / "predictions.jsonl"
    manifest = attempt / "cases.jsonl"
    r.require(
        r.digest(pred) == info["predictions"] and r.digest(manifest) == info["cases"],
        "trial changed",
    )
    predictions, summary = checked(pred, engine, ids)
    cases = r.read_lines(manifest)
    result = {p: [] for p in profiles}
    for index, item in enumerate(predictions):
        result[profiles[index % len(profiles)]].append(
            (item["text"], item["elapsed_s"] * 1000 + cases[index]["prep_ms"])
        )
    return result, summary


def start():
    os.umask(0o077)
    rows = owner()
    for engine in BASES:
        batch("screen", engine, sound.PROFILES, screen(rows))


if __name__ == "__main__":
    start()
