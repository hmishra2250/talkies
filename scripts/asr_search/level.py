"""Fixed level-only sensitivity analysis. No optimization or promotion."""

import os
import wave
from pathlib import Path

import numpy as np
from batch import BASES, DOC, ROOT, batch, fingerprint, r, write
from confirm import public_cases
from search import measure
from supplement import compare

DB = -31.3


def attenuate(src, dst):
    with wave.open(str(src)) as wav:
        r.require(wav.getparams()[:3] == (1, 2, 16000), "Unexpected format")
        x = np.frombuffer(wav.readframes(wav.getnframes()), "<i2").astype(float)
    peak = abs(x).max()
    r.require(peak > 0, "Silent source")
    pcm = np.rint(x * (32768 * 10 ** (DB / 20) / peak)).astype("<i2")
    if dst.exists():
        with wave.open(str(dst)) as wav:
            r.require(
                wav.getparams()[:3] == (1, 2, 16000)
                and wav.readframes(wav.getnframes()) == pcm.tobytes(),
                "Changed stress signal",
            )
    else:
        with wave.open(str(dst), "wb") as wav:
            wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            wav.writeframes(pcm.tobytes())
    return r.digest(dst)


def run(*, validate=False):
    os.umask(0o077)
    source = public_cases()
    indices = [i for i, row in enumerate(source) if row["slice"] in ("technical", "accented")]
    r.require(len(indices) == 140, "Missing stress inputs")
    folder = ROOT / "level"
    if not validate:
        folder.mkdir(exist_ok=True)
    quiet = []
    for i in indices:
        row = source[i]
        dst = folder / f"{i}.wav"
        r.require(not validate or dst.exists(), "Missing copy")
        quiet.append(dict(row, audio=str(dst), sha256=attenuate(row["audio"], dst)))
    choices = r.read_json(ROOT / "selection.json")["finalists"]
    lock = dict(
        code=r.digest(Path(__file__)),
        protocol=r.digest(DOC / "LEVEL.md"),
        choices=r.digest(ROOT / "selection.json"),
        public=r.digest(ROOT / "public.json"),
        inputs=fingerprint(quiet),
    )
    entry = folder / "lock.json"
    if entry.exists() or validate:
        r.require(r.read_json(entry) == lock, "Stress check changed")
    else:
        write(entry, lock)
    out = {"lock": lock, "peak_dbfs": DB, "clips": len(quiet)}
    for base in BASES:
        chosen = choices[base]
        r.require(chosen["engine"] == base, "Unexpected decoder")
        profile = chosen["audio"]
        raw = batch("public", base, ["raw", profile], source)[0]["raw"]
        normal = [raw[i] for i in indices]
        receipt = ROOT / ("level-" + base) / "receipt.json"
        r.require(not validate or receipt.exists(), "Missing trial")
        data = batch("level", base, ["raw", "peak6", profile], quiet)[0]
        control = data["raw"]
        out[base] = {}
        for label, values, rule in [
            ("normal", normal, "off"),
            ("quiet", control, "off"),
            ("gain", data["peak6"], "off"),
            ("filter", data[profile], "off"),
            ("full", data[profile], chosen["rule"]),
        ]:
            metrics = measure(quiet, control, values, rule, public=True)
            for name in ("p50_ms", "p95_ms"):
                metrics.pop(name)
            out[base][label] = dict(metrics, warnings=compare(quiet, control, values, rule))
    path = folder / "summary.json"
    if validate or path.exists():
        r.require(out == r.read_json(path), "Stress results changed")
    else:
        write(path, out)
    return out


if __name__ == "__main__":
    print(
        {
            key: {k: v["errors"] for k, v in val.items()}
            for key, val in run().items()
            if key in BASES
        }
    )
