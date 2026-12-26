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
        self.pending: list[int] = []
        with closing(sqlite3.connect(self.database, uri=True)) as connection:
            self.after = connection.execute(
                "SELECT coalesce(max(id), 0) FROM transcripts"
            ).fetchone()[0]

    def poll(self) -> list[dict[str, object]]:
        # Only retries and unfinished rows need a second look. Never reread completed text
        # on every tick or hold History open while the consumer reads the pipe.
        query = (
            "SELECT id, mode, status, text, metadata_json FROM transcripts "
            "WHERE mode = 'dictation' AND "
        )
        with closing(sqlite3.connect(self.database, uri=True)) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("BEGIN")
            rows = []
            for index in range(0, len(self.pending), 400):
                retry = self.pending[index : index + 400]
                slots = ",".join("?" for _ in retry)
                rows.extend(connection.execute(query + f"id IN ({slots}) ORDER BY id", retry))
            rows.extend(connection.execute(query + "id > ? ORDER BY id", (self.after,)))
        result = []
        self.pending = []
        for row in rows:
            identity = int(row["id"])
            self.after = max(self.after, identity)
            if row["status"] == "failed" or (
                row["status"] in {"saved", "pasted"} and not str(row["text"] or "").strip()
            ):
                self.pending.append(identity)
            elif (text := final_text(dict(row))) is not None:
                result.append({"id": identity, "text": text})
        return result


def follow(store: TranscriptStore) -> None:
    session = None
    while True:
        try:
            session = session or Following(store)
            found = session.poll()
        except sqlite3.OperationalError as exc:
            # Talkies compacting a long History, or a backup: they are all there the next time.
            if exc.sqlite_errorcode & 0xFF not in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
                raise
            found = []
        for record in found:
            print(json.dumps(record, ensure_ascii=False), flush=True)
        time.sleep(0.5)
