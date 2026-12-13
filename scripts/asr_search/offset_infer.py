"""One sealed Mac v3 arm. The parent holds bench.lock. Predictions stay private."""

import argparse
import hashlib
import json
import os
import sys
import time
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from talkies import parakeet
from talkies.config import TranscriptionConfig

ARMS = ("stock", "offset", "gain")


def prepare(x, level):
    if level is None:
        return x
    if not np.any(x):
        raise ValueError("Cannot scale silence")
    scale = 10 ** (level / 20) / float(np.max(np.abs(x)))
    return (np.rint(x.astype(float) * scale * 32768) / 32768).astype(np.float32)


def apply_gain(x):
    if len(x) < 320:
        return x, False
    peak = float(np.max(np.abs(x)))
    if not 0.001 <= peak < 0.1:
        return x, False
    frames = x[: len(x) // 320 * 320].reshape(-1, 320).astype(float)
    lo, hi = np.percentile(np.sqrt(np.mean(frames**2, axis=1)), [10, 90])
    if hi <= 0 or hi < 2 * lo:
        return x, False
    return (x.astype(float) * min(10 ** (32 / 20), 10 ** (-6 / 20) / peak)).astype(np.float32), True


def read(row):
    path = Path(row["audio"])
    if hashlib.sha256(path.read_bytes()).hexdigest() != row["sha256"]:
        raise ValueError("Audio changed")
    with wave.open(str(path)) as w:
        if w.getparams()[:3] != (1, 2, 16000):
            raise ValueError("Unexpected format")
        x = np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(np.float32) / 32768
        if not len(x) or len(x) != w.getnframes():
            raise ValueError("Empty or truncated WAV")
    return prepare(x, row["level"])


def run(arm, manifest, target):
    if not parakeet.use_mlx():
        raise ValueError("Mac MLX only")
    os.environ.update(HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")
    config = TranscriptionConfig(
        model=parakeet.DEFAULT, offline=True, experimental_v3_log_offset=arm != "stock"
    )
    engine = parakeet.ParakeetTranscriber(config)
    start = time.perf_counter()
    engine.load()
    load = time.perf_counter() - start
    ident = engine.runtime_identity()
    if (ident.get("experimental_log_offset") is not None) != (arm != "stock") or ident[
        "revision"
    ] != parakeet.REVISIONS[parakeet.repo(config.model)]:
        raise ValueError("Unexpected v3 runtime")
    with target.open("x") as f:
        for line in manifest.read_text().splitlines():
            row = json.loads(line)
            x = read(row)
            start = time.perf_counter()
            samples, boosted = apply_gain(x) if arm == "gain" else (x, False)
            text = " ".join(seg[2] for seg in engine.transcribe_samples(samples))
            elapsed = 1000 * (time.perf_counter() - start)
            record = dict(id=row["id"], arm=arm, boosted=boosted, text=text, ms=elapsed)
            print(json.dumps(record, allow_nan=False), file=f, flush=True)
        print(json.dumps(dict(runtime=ident, load_s=load)), file=f)
    engine.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("arm", choices=ARMS)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("target", type=Path)
    args = parser.parse_args()
    run(args.arm, args.manifest, args.target)
