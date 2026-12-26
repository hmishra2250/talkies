"""Explicit, local stdout handoff for personal text formatters."""

from __future__ import annotations

import json

from .store import TranscriptStore


def final_text(row: dict[str, object] | None) -> str | None:
    """Only completed, non-private native dictations may leave through this command."""
    if not row or row.get("mode") != "dictation" or row.get("status") not in {"saved", "pasted"}:
        return None
    try:
        metadata = json.loads(str(row.get("metadata_json") or "{}"))
    except (ValueError, TypeError):
        return None
    if (
        not isinstance(metadata, dict)
        or metadata.get("private")
        or metadata.get("source") is not None
    ):
        return None
    text = row.get("text")
    return text if isinstance(text, str) and text.strip() else None


def select(store: TranscriptStore, transcript_id: int | None) -> str | None:
    """Return the requested final text, or the newest eligible text, without changing history."""
    if transcript_id is not None:
        return final_text(store.get(transcript_id))
    before = None
    while rows := store.search(
        limit=100, mode="dictation", before_id=before, include_private=False
    ):
        for row in rows:
            if (text := final_text(row)) is not None:
                return text
        before = int(rows[-1]["id"])
    return None
