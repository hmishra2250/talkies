"""Prepare unused 12–25 second LibriSpeech utterances for an independent comparison.

Uses existing local caches only. Previously exposed chapters are allowed, except
chapters evaluated as concatenated long recordings. Fresh chapters are preferred.
No model inference occurs. Selection is deterministic and ignores predictions.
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

from reserve import check, digest, pcm, reference_key

PATTERN = re.compile(r"ls-(long-)?(clean|other)-(\d+)-(\d+)(?:-\d+)?")
COUNT = 60
MIN_SECONDS = 12
MAX_SECONDS = 25


def manifests(exp):
    found = {
        p
        for p in exp.rglob("cases.jsonl")
        if not {".venv", "private", "venv", "extra", "cache"} & set(p.relative_to(exp).parts)
    }
    found.update(exp.glob("run*/data/**/panel.jsonl"))
    found.update(
        exp / "owner-audio/private" / name / "cases.jsonl"
        for name in ("asr-search-reserve", "asr-search-01")
    )
    return sorted(p for p in found if p.is_file())


def exclusions(exp, sources):
    ids, refs, hashes, chapters, long_chapters = set(), set(), set(), set(), set()
    for source in sources:
        run = next(p for p in source.parents if p.parent == exp)
        for line in source.read_text().splitlines():
            row = json.loads(line)
            if row.get("label") != "public":
                continue
            cid = row.get("id", "").split("/")[-1]
            ids.add(cid)
            m = PATTERN.fullmatch(cid)
            if m:
                chapter = (m[2], int(m[3]), int(m[4]))
                chapters.add(chapter)
                if m[1]:
                    long_chapters.add(chapter)
            ref = reference_key(row.get("reference", ""))
            if ref:
                refs.add(ref)
            audio = run / row.get("audio", "")
            if audio.is_file() and audio.suffix == ".wav":
                _, h = pcm(audio)
                hashes.add(h)
    return ids, refs, hashes, chapters, long_chapters


def order_groups(groups, old_chapters):
    """Exhaust fresh chapters first, then round-robin known chapters."""
    for fresh in (True, False):
        keys = sorted(
            (key for key in groups if (key not in old_chapters) == fresh),
            key=lambda key: hashlib.sha256(repr(key).encode()).digest(),
        )
        for key in keys:
            groups[key].sort(key=lambda row: hashlib.sha256(row["id"].encode()).digest())
        for index in range(max((len(groups[key]) for key in keys), default=0)):
            for key in keys:
                if index < len(groups[key]):
                    yield key, groups[key][index]


def materialize(exp, target):
    import numpy as np
    import soundfile as sf

    sys.path.insert(0, str(exp / "run2-asr/extra/pa"))
    import pyarrow.parquet as pq

    check(not target.exists(), "Panel already exists. Preserve it and use a fresh destination")
    check(target.parent.is_dir(), "Output parent must exist")
    sources = manifests(exp)
    check(bool(sources), "No prior public manifests")
    source_hashes = {str(p.relative_to(exp)): digest(p) for p in sources}
    old_ids, old_refs, old_hashes, old_chapters, long_chapters = exclusions(exp, sources)
    work = Path(tempfile.mkdtemp(prefix=".long-panel-", dir=target.parent))
    success = False
    try:
        (work / "audio").mkdir()
        seen_ids, seen_refs, seen_hashes = set(old_ids), set(old_refs), set(old_hashes)
        rows, parquet_hashes, counts = [], {}, {}
        for subset in ("clean", "other"):
            path = exp / "cache/run2-data/librispeech" / f"{subset}-test-0000.parquet"
            parquet_hashes[str(path.relative_to(exp))] = digest(path)
            groups = {}
            for item in pq.read_table(path).to_pylist():
                chapter = (subset, int(item["speaker_id"]), int(item["chapter_id"]))
                cid = f"ls-{subset}-{item['id']}"
                ref = reference_key(item["text"])
                if chapter in long_chapters or cid in seen_ids or not ref or ref in seen_refs:
                    continue
                groups.setdefault(chapter, []).append(item)
            selected = []
            for chapter, item in order_groups(groups, old_chapters):
                cid = f"ls-{subset}-{item['id']}"
                ref = reference_key(item["text"])
                if cid in seen_ids or ref in seen_refs:
                    continue
                with sf.SoundFile(io.BytesIO(item["audio"]["bytes"])) as audio:
                    check((audio.samplerate, audio.channels) == (16000, 1), "Unexpected encoding")
                    if not MIN_SECONDS <= len(audio) / 16000 <= MAX_SECONDS:
                        continue
                    samples = audio.read(dtype="int16").astype("<i2", copy=False)
                h = hashlib.sha256(samples.tobytes()).hexdigest()
                if h in seen_hashes:
                    continue
                check(bool(np.any(samples)), "Silent source")
                out = work / "audio" / (cid + ".wav")
                with wave.open(str(out), "wb") as wav:
                    wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
                    wav.writeframes(samples.tobytes())
                seconds, actual = pcm(out)
                check(actual == h, "Written PCM mismatch")
                row = dict(
                    id=cid,
                    audio=str(target / "audio" / out.name),
                    sha256=digest(out),
                    pcm_sha256=h,
                    duration=seconds,
                    reference=item["text"],
                    slice=f"long-{subset}",
                    set=f"librispeech-{subset}",
                    label="public",
                    language="en",
                    target_terms=[],
                    cluster=f"spk-{item['speaker_id']}",
                    chapter=f"{item['speaker_id']}-{item['chapter_id']}",
                    previous_chapter=chapter in old_chapters,
                    source="openslr/librispeech_asr@71cacbfb",
                    exposure="Unused utterance relative to local manifests. Previously evaluated "
                    "chapters and speakers allowed. Model training exposure unknown.",
                )
                selected.append(row)
                seen_ids.add(cid)
                seen_refs.add(ref)
                seen_hashes.add(h)
                if len(selected) == COUNT:
                    break
            check(len(selected) == COUNT, f"Insufficient unused {subset} utterances")
            rows.extend(selected)
            counts[subset] = dict(
                clips=len(selected),
                chapters=len({r["chapter"] for r in selected}),
                previously_seen_chapter=sum(r["previous_chapter"] for r in selected),
                total_seconds=round(sum(r["duration"] for r in selected), 3),
                min_seconds=min(r["duration"] for r in selected),
                max_seconds=max(r["duration"] for r in selected),
            )
        check(len(rows) == 2 * COUNT, "Incomplete panel")
        for path, expected in {**source_hashes, **parquet_hashes}.items():
            check(digest(exp / path) == expected, "Source changed during preparation")
        (work / "cases.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
        report = dict(
            counts=counts,
            license="CC BY 4.0",
            source="openslr/librispeech_asr@71cacbfb",
            prior_manifests=source_hashes,
            parquet_sha256=parquet_hashes,
            excluded_ids=len(old_ids),
            excluded_references=len(old_refs),
            excluded_pcm_hashes=len(old_hashes),
            excluded_long_chapters=len(long_chapters),
            cases_sha256=digest(work / "cases.jsonl"),
            selector_sha256=digest(Path(__file__)),
            model_evaluated=False,
            selection="12–25 seconds; prefer unused chapters; round-robin chapter order by SHA256",
            previous_chapter="true when any utterance from the chapter appears in prior manifests",
        )
        (work / "reserve.json").write_text(json.dumps(report, indent=2) + "\n")
        for path in work.rglob("*"):
            path.chmod(0o700 if path.is_dir() else 0o600)
        work.rename(target)
        success = True
        return report
    finally:
        if not success:
            shutil.rmtree(work)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("experiment_root", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    exp = args.experiment_root.resolve()
    output = (args.output or exp / "owner-audio/private/asr-offset-panel").resolve()
    os.umask(0o077)
    report = materialize(exp, output)
    print(json.dumps({k: report[k] for k in ("counts", "cases_sha256", "model_evaluated")}))


if __name__ == "__main__":
    main()
