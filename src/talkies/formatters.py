"""Explicit, local stdout handoff for personal text formatters."""

from __future__ import annotations

import json
import sqlite3
import time
from contextlib import closing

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


class Following:
    """A read-only session: existing rows never replay, and each new final row emits once."""

    def __init__(self, store: TranscriptStore):
        self.database = store.database.as_uri() + "?mode=ro"
        self.emitted: set[int] = set()
        with closing(sqlite3.connect(self.database, uri=True)) as connection:
            self.after = connection.execute(
                "SELECT coalesce(max(id), 0) FROM transcripts"
            ).fetchone()[0]

    def poll(self) -> list[dict[str, object]]:
        # Revisit newly created rows: a retry or an initially empty row can finish later.
        with closing(sqlite3.connect(self.database, uri=True)) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                "SELECT * FROM transcripts WHERE id > ? AND mode = 'dictation' "
                "AND status IN ('saved', 'pasted') ORDER BY id",
                (self.after,),
            ).fetchall()
        result = []
        for row in rows:
            identity = int(row["id"])
            if identity not in self.emitted and (text := final_text(dict(row))) is not None:
                result.append({"id": identity, "text": text})
                self.emitted.add(identity)
        return result


def follow(store: TranscriptStore) -> None:
    session = Following(store)
    while True:
        for record in session.poll():
            print(json.dumps(record, ensure_ascii=False), flush=True)
        time.sleep(0.5)
