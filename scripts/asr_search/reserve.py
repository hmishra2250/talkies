"""Materialize a local fresh-chapter LibriSpeech confirmation reserve without inference.

Requires the existing Run 10 interpreter (soundfile) and Run 2 PyArrow cache.
Sources are read only. Results contain public speech but stay in a private folder.
Existing speakers and possible model pretraining exposure prevent speaker-blind or
training-unseen claims. Selection uses identifiers and duration, never model output.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import wave
from pathlib import Path


class InvalidReserve(ValueError):
    pass


def check(ok, reason):
    if not ok:
        raise InvalidReserve(reason)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def reference_key(text):
    return " ".join(re.findall(r"\w+", text.casefold()))


def pcm(path):
    with wave.open(str(path), "rb") as stream:
        check(
            (stream.getnchannels(), stream.getsampwidth(), stream.getframerate()) == (1, 2, 16000),
            "Unexpected source WAV format",
        )
        frames = stream.getnframes()
        samples = stream.readframes(frames)
        check(len(samples) == frames * 2, "Truncated WAV")
    return frames / 16000, hashlib.sha256(samples).hexdigest()


def source_manifests(exp):
    found = set()
    for pattern in (
        "run*/data/**/cases.jsonl",
        "run*/data/**/panel.jsonl",
        "run*/scoring-*/cases.jsonl",
    ):
        found.update(exp.glob(pattern))
    return sorted(p for p in found if not {"private", "extra", ".venv"} & set(p.parts))


def exclusions(exp, manifests):
    ids, chapters, refs, audio_hashes = set(), set(), set(), set()
    for manifest in manifests:
        run = next(p for p in manifest.parents if p.parent == exp)
        for line in manifest.read_text().splitlines():
            row = json.loads(line)
            if row.get("label") != "public":
                continue
            cid = row.get("id", "")
            match = re.fullmatch(r"ls-(?:long-)?(clean|other)-(\d+)-(\d+)(?:-\d+)?", cid)
            if match:
                ids.add(cid)
                chapters.add((match[1], int(match[2]), int(match[3])))
            ref = reference_key(row.get("reference", ""))
            if ref:
                refs.add(ref)
            old = run / row.get("audio", "")
            if old.is_file() and old.suffix == ".wav":
                _, h = pcm(old)
                audio_hashes.add(h)
    return ids, chapters, refs, audio_hashes


def materialize(exp, target):
    import numpy as np
    import soundfile as sf

    sys.path.insert(0, str(exp / "run2-asr/extra/pa"))
    import pyarrow.parquet as pq

    check(not target.exists(), "Reserve already exists. Preserve it and use a fresh destination")
    sources = source_manifests(exp)
    check(sources, "No source manifests")
    prior_hashes = {str(p.relative_to(exp)): digest(p) for p in sources}
    old_ids, old_chapters, old_refs, old_audio = exclusions(exp, sources)
    work = Path(tempfile.mkdtemp(prefix=".reserve-", dir=target.parent))
    success = False
    try:
        (work / "audio").mkdir()
        rows, new_refs, new_hashes, new_ids = [], set(), set(), set()
        parquet_hashes, counts = {}, {}
        for subset in ("clean", "other"):
            path = exp / "cache/run2-data/librispeech" / f"{subset}-test-0000.parquet"
            parquet_hashes[str(path.relative_to(exp))] = digest(path)
            pool = pq.read_table(path).to_pylist()
            groups = {}
            for item in pool:
                chapter = (subset, int(item["speaker_id"]), int(item["chapter_id"]))
                if chapter not in old_chapters:
                    groups.setdefault(chapter, []).append(item)
            # Round-robin hashed chapter order spreads the reserve across available chapters.
            order = sorted(groups, key=lambda c: hashlib.sha256(str(c).encode()).digest())
            for items in groups.values():
                items.sort(key=lambda row: hashlib.sha256(row["id"].encode()).digest())
            queue = [
                groups[key][i]
                for i in range(max(map(len, groups.values())))
                for key in order
                if i < len(groups[key])
            ]
            chosen = 0
            for item in queue:
                cid = f"ls-{subset}-{item['id']}"
                ref = reference_key(item["text"])
                if cid in old_ids | new_ids or not ref or ref in old_refs | new_refs:
                    continue
                with sf.SoundFile(io.BytesIO(item["audio"]["bytes"])) as audio:
                    check(
                        audio.samplerate == 16000 and audio.channels == 1,
                        "Unexpected cached LibriSpeech encoding",
                    )
                    if not 2 <= len(audio) / 16000 <= 10:
                        continue
                    samples = audio.read(dtype="int16").astype("<i2", copy=False)
                h = hashlib.sha256(samples.tobytes()).hexdigest()
                if h in old_audio | new_hashes:
                    continue
                check(np.any(samples), "Silent source")
                name = cid + ".wav"
                out = work / "audio" / name
                with wave.open(str(out), "wb") as wav:
                    wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
                    wav.writeframes(samples.tobytes())
                seconds, actual = pcm(out)
                check(actual == h and 2 <= seconds <= 10, "Reserve write mismatch")
                rows.append(
                    dict(
                        id=cid,
                        set=f"librispeech-{subset}",
                        slice=f"unseen-{subset}",
                        label="public",
                        language="en",
                        audio=str(target / "audio" / name),
                        duration=seconds,
                        reference=item["text"],
                        cluster=f"spk-{item['speaker_id']}",
                        chapter=f"{item['speaker_id']}-{item['chapter_id']}",
                        source="openslr/librispeech_asr@71cacbfb",
                        sha256=digest(out),
                        pcm_sha256=h,
                        exposure="Fresh evaluation chapter relative to prior local manifests. "
                        "Speakers already exposed; model pretraining contamination unknown.",
                    )
                )
                new_refs.add(ref)
                new_hashes.add(h)
                new_ids.add(cid)
                chosen += 1
                if chosen == 60:
                    break
            check(chosen == 60, f"Insufficient eligible {subset} clips")
            counts[subset] = dict(
                clips=chosen,
                chapters=len({r["chapter"] for r in rows if r["slice"] == f"unseen-{subset}"}),
            )
        check(
            len(rows) == len(new_ids) == len(new_refs) == len(new_hashes) == 120,
            "Reserve duplicate or count mismatch",
        )
        for path, expected in prior_hashes.items():
            check(digest(exp / path) == expected, "Source manifest changed")
        for path, expected in parquet_hashes.items():
            check(digest(exp / path) == expected, "Source parquet changed")
        (work / "cases.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
        report = dict(
            counts=counts,
            prior_manifests=prior_hashes,
            parquet_sha256=parquet_hashes,
            excluded_chapters=len(old_chapters),
            cases_sha256=digest(work / "cases.jsonl"),
            selector_sha256=digest(Path(__file__)),
            total_seconds=round(sum(r["duration"] for r in rows), 3),
            model_evaluated=False,
            selection="sha256 chapter and utterance order",
        )
        (work / "reserve.json").write_text(json.dumps(report, indent=2) + "\n")
        for path in work.rglob("*"):
            path.chmod(0o700 if path.is_dir() else 0o600)
        work.rename(target)
        success = True
        print(
            json.dumps(
                {
                    k: report[k]
                    for k in (
                        "counts",
                        "excluded_chapters",
                        "total_seconds",
                        "cases_sha256",
                        "model_evaluated",
                    )
                }
            )
        )
    finally:
        if not success:
            shutil.rmtree(work)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("experiment_root", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    exp = args.experiment_root.resolve()
    target = (args.output or exp / "owner-audio/private/asr-search-reserve").resolve()
    check(target.parent.is_dir(), "Output parent must exist")
    os.umask(0o077)
    materialize(exp, target)


if __name__ == "__main__":
    main()
