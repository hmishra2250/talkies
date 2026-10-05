"""Benchmark sets: frozen, hashed copies of real recordings with tracked references.

A set copies its audio out of the recordings directory so the dictation retention window
cannot delete it, and records where every clip and every reference text came from. The set
id is derived from the audio hashes, so two reports that name the same set id measured the
same audio.
"""

from __future__ import annotations

import hashlib
import json
import random
import re
import shutil
import wave
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import data_dir
from .store import TranscriptStore

SCHEMA_VERSION = 1
DEFAULT_SEED = 20261006
JARGON_PATTERN = re.compile(r"\b[A-Za-z]{2,}-\s?\d+\b|\b\d{2,}\b")
REFERENCE_MODEL = "model"
REFERENCE_HUMAN = "human"
REFERENCE_NONE = "none"


@dataclass(frozen=True, slots=True)
class Bucket:
    name: str
    minimum_seconds: float
    maximum_seconds: float
    size: int


DEFAULT_BUCKETS = (
    Bucket("under_10s", 0.0, 10.0, 8),
    Bucket("10_to_30s", 10.0, 30.0, 12),
    Bucket("30_to_120s", 30.0, 120.0, 12),
    Bucket("2_to_10m", 120.0, 600.0, 6),
)
# Share of each bucket drawn from clips that mention ticket ids or numbers.
JARGON_SHARE = 0.35


def sets_dir() -> Path:
    return data_dir() / "benchmark" / "sets"


def has_jargon(text: str) -> bool:
    return bool(JARGON_PATTERN.search(text))


def build_set(
    store: TranscriptStore,
    *,
    seed: int = DEFAULT_SEED,
    buckets: tuple[Bucket, ...] = DEFAULT_BUCKETS,
    root: Path | None = None,
) -> Path:
    """Select clips deterministically, copy their audio and write the manifest.

    Returns the set directory. Rebuilding with the same history and seed yields the same id.
    """

    root = root or sets_dir()
    candidates = _eligible_rows(store)
    rng = random.Random(seed)
    chosen: list[tuple[Bucket, dict[str, Any]]] = []
    for bucket in buckets:
        rows = [
            row
            for row in candidates
            if bucket.minimum_seconds <= float(row["duration_seconds"]) < bucket.maximum_seconds
        ]
        jargon = [row for row in rows if has_jargon(str(row["text"]))]
        plain = [row for row in rows if not has_jargon(str(row["text"]))]
        jargon_quota = min(len(jargon), round(bucket.size * JARGON_SHARE))
        picked = rng.sample(jargon, jargon_quota)
        picked += rng.sample(plain, min(len(plain), bucket.size - len(picked)))
        if len(picked) < bucket.size:
            spare = [row for row in jargon if row not in picked]
            picked += rng.sample(spare, min(len(spare), bucket.size - len(picked)))
        chosen.extend((bucket, row) for row in sorted(picked, key=lambda item: int(item["id"])))
    if not chosen:
        raise ValueError("No transcripts with retained audio are eligible for a benchmark set")

    clips = []
    for bucket, row in chosen:
        source = Path(str(row["audio_path"]))
        digest = sha256_file(source)
        clips.append((bucket, row, source, digest))
    set_id = _set_id(digest for *_rest, digest in clips)
    directory = root / set_id
    audio_dir = directory / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)

    entries = []
    for index, (bucket, row, source, digest) in enumerate(clips, start=1):
        target = audio_dir / f"{digest[:16]}.wav"
        if not target.exists():
            shutil.copy2(source, target)
        sample_rate, channels, seconds = wav_info(target)
        text = str(row["text"])
        entries.append(
            {
                "clip_id": f"c{index:02d}",
                "file": str(target.relative_to(directory)),
                "sha256": digest,
                "duration_seconds": seconds,
                "sample_rate": sample_rate,
                "channels": channels,
                "bucket": bucket.name,
                "jargon": has_jargon(text),
                "source": {
                    "transcript_id": int(row["id"]),
                    "created_at": row["created_at"],
                    "mode": row["mode"],
                    "app_name": row.get("app_name"),
                    "original_path": str(source),
                },
                # The text the live model produced at the time; kept for comparison only.
                "original_transcript": {"text": text, "metadata": _metadata(row)},
                "reference": {
                    "text": None,
                    "source": REFERENCE_NONE,
                    "revision": None,
                    "updated_at": None,
                },
            }
        )
    manifest_path = directory / "manifest.json"
    existing = load_manifest(directory) if manifest_path.exists() else None
    if existing is not None:
        _carry_references(existing, entries)
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "set_id": set_id,
        "created_at": (existing or {}).get("created_at") or _now(),
        "seed": seed,
        "selection": {
            "buckets": [
                {
                    "name": bucket.name,
                    "minimum_seconds": bucket.minimum_seconds,
                    "maximum_seconds": bucket.maximum_seconds,
                    "size": bucket.size,
                }
                for bucket in buckets
            ],
            "jargon_share": JARGON_SHARE,
            "jargon_pattern": JARGON_PATTERN.pattern,
            "history_database": str(store.database),
        },
        "clips": entries,
    }
    write_manifest(directory, manifest)
    return directory


def set_reference(
    clip: dict[str, Any], *, text: str, source: str, revision: str | None
) -> None:
    clip["reference"] = {
        "text": text,
        "source": source,
        "revision": revision,
        "updated_at": _now(),
    }


def refresh_from_history(directory: Path, store: TranscriptStore) -> int:
    """Promote history corrections to human references. Returns how many changed."""

    manifest = load_manifest(directory)
    changed = 0
    for clip in manifest["clips"]:
        row = store.get(int(clip["source"]["transcript_id"]))
        if not row or not row.get("edited_at"):
            continue
        reference = clip["reference"]
        revision = f"history:{row['id']}@{row['edited_at']}"
        if reference.get("source") == REFERENCE_HUMAN and reference.get("revision") == revision:
            continue
        set_reference(clip, text=str(row["text"]), source=REFERENCE_HUMAN, revision=revision)
        changed += 1
    if changed:
        write_manifest(directory, manifest)
    return changed


def load_manifest(directory: Path) -> dict[str, Any]:
    return json.loads((directory / "manifest.json").read_text(encoding="utf-8"))


def write_manifest(directory: Path, manifest: dict[str, Any]) -> None:
    path = directory / "manifest.json"
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(path)


def manifest_digest(directory: Path) -> str:
    return sha256_file(directory / "manifest.json")


def verify_set(directory: Path) -> list[str]:
    """Return a list of problems; empty when every clip matches its recorded hash."""

    manifest = load_manifest(directory)
    problems = []
    for clip in manifest["clips"]:
        path = directory / clip["file"]
        if not path.is_file():
            problems.append(f"{clip['clip_id']}: missing {clip['file']}")
        elif sha256_file(path) != clip["sha256"]:
            problems.append(f"{clip['clip_id']}: audio hash changed")
    expected = _set_id(clip["sha256"] for clip in manifest["clips"])
    if manifest["set_id"] != expected:
        problems.append(f"set id {manifest['set_id']} does not match its audio ({expected})")
    return problems


def list_sets(root: Path | None = None) -> list[dict[str, Any]]:
    root = root or sets_dir()
    if not root.is_dir():
        return []
    summaries = []
    for directory in sorted(root.iterdir()):
        if not (directory / "manifest.json").is_file():
            continue
        manifest = load_manifest(directory)
        sources: dict[str, int] = {}
        for clip in manifest["clips"]:
            key = clip["reference"]["source"]
            sources[key] = sources.get(key, 0) + 1
        summaries.append(
            {
                "set_id": manifest["set_id"],
                "path": str(directory),
                "created_at": manifest["created_at"],
                "clips": len(manifest["clips"]),
                "audio_seconds": round(
                    sum(float(clip["duration_seconds"] or 0) for clip in manifest["clips"]), 1
                ),
                "references": sources,
            }
        )
    return summaries


def latest_set(root: Path | None = None) -> Path | None:
    sets = list_sets(root)
    if not sets:
        return None
    return Path(max(sets, key=lambda item: item["created_at"])["path"])


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def wav_info(path: Path) -> tuple[int | None, int | None, float | None]:
    try:
        with wave.open(str(path)) as audio:
            rate = audio.getframerate()
            return rate, audio.getnchannels(), round(audio.getnframes() / rate, 3)
    except (wave.Error, EOFError, OSError, ZeroDivisionError):
        return None, None, None


def _eligible_rows(store: TranscriptStore) -> list[dict[str, Any]]:
    rows = []
    before_id = None
    # store.search caps a page at 500 rows, so walk back until history runs out.
    while page := store.search(limit=500, before_id=before_id):
        for row in page:
            audio = row.get("audio_path")
            if not audio or row.get("status") == "failed":
                continue
            if not str(row.get("text") or "").strip() or row.get("duration_seconds") is None:
                continue
            if Path(str(audio)).is_file():
                rows.append(row)
        before_id = int(page[-1]["id"])
    return sorted(rows, key=lambda item: int(item["id"]))


def _carry_references(existing: dict[str, Any], entries: list[dict[str, Any]]) -> None:
    previous = {clip["sha256"]: clip.get("reference") for clip in existing.get("clips", [])}
    for entry in entries:
        reference = previous.get(entry["sha256"])
        if reference and reference.get("text") is not None:
            entry["reference"] = reference


def _metadata(row: dict[str, Any]) -> dict[str, Any]:
    try:
        value = json.loads(str(row.get("metadata_json") or "{}"))
    except json.JSONDecodeError:
        return {}
    return value if isinstance(value, dict) else {}


def _set_id(digests: Any) -> str:
    combined = hashlib.sha256("\n".join(sorted(digests)).encode("ascii"))
    return combined.hexdigest()[:12]


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")
