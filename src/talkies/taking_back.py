"""Texts replaced from the window, kept for its ⌘Z (web/js/undo.js).

A correction in History, a rewrite and a new transcription each replace an item's text with all that
belongs to it: the words as heard, the mark of a correction, the rewrite's record. The window can't
put that back from what it shows, so the service keeps what was there, and gives it a key to that.
So it does with a write-up that was corrected or written again, and with the user's own notes.

In memory alone, never on the disk: the last few, gone when Talkies stops, and gone at once with an
item that is deleted for good (daemon.delete_permanently). Nothing here delays a deletion.
"""

from __future__ import annotations

import json
import secrets
import threading
from collections import OrderedDict
from collections.abc import Mapping
from typing import Any, NamedTuple

from . import fixed_lines

MOST = 40  # texts, of all the window's steps back and forth
COLUMNS = ("text", "raw_text", "edited_at")
# What the user sets, or has written, beside the text: taking a text back never touches it. A new
# transcription takes a while, and the note may be made private or given a title meanwhile.
BESIDE = {"private", "title", "notes", "note_times", "chat_thread", "sends", "shapes"}
CHANGED = "Its text has changed since, so it was left as it is"
GONE = "That can’t be taken back any more"
NOTES_CHANGED = "The notes have changed since, so they were left as they are"
# What a write-up is, and the user's own notes; and what is kept by the words of its to-dos, where
# another of them may have been ticked since (corrections.py).
WRITE_UP = (
    "summary",
    "summary_template",
    "summary_model",
    "summary_partial",
    "summary_parts",
    "summary_basis",
    "reworded",
    "corrected",
)
NOTES = (*WRITE_UP, "notes", "note_times")
BY_WORDS = ("ticked", "ticked_by", "due")


class Swap(NamedTuple):
    """An item's text to put back (``was``), and what has to be there still for that (``now``):
    the columns, and the entries of the metadata that changed with them, None for one not there."""

    transcript_id: int
    was: dict[str, Any]
    now: dict[str, Any]
    was_about: dict[str, Any]
    now_about: dict[str, Any]
    passage: int | None = None
    voiceprints: dict[str, Any] | None = None

    def about(self, metadata: Mapping[str, Any]) -> dict[str, Any]:
        """The entries to put back in ``metadata``. A meeting's lines may have been given to other
        voices since a word was fixed in them: then only the words go back."""

        if self.passage is not None:
            lines, expected = metadata.get("segments"), self.now_about.get("segments")
            if (
                not isinstance(lines, list)
                or not isinstance(expected, list)
                or len(lines) != len(expected)
                or not 0 <= self.passage < len(lines)
                or lines[self.passage] != expected[self.passage]
                or metadata.get("redacted") != self.now_about.get("redacted")
            ):
                raise ValueError(CHANGED)
            voices = metadata.get("voices") or {}
            for voice, embedding in (self.voiceprints or {}).items():
                if (
                    not isinstance(voices, dict)
                    or not isinstance(voices.get(voice), dict)
                    or voices[voice].get("embedding") != embedding
                ):
                    raise ValueError(CHANGED)
            original = self.was_about["segments"][self.passage]
            if (
                original.get("voice")
                and original.get("voice") != lines[self.passage].get("voice")
                and (not isinstance(voices, dict) or original["voice"] not in voices)
            ):
                raise ValueError(CHANGED)
            restored = list(lines)
            restored[self.passage] = original
            return {**self.was_about, "segments": restored}
        lines, fix = metadata.get("segments"), self.was["raw_text"] == self.now["raw_text"]
        if not fix or not lines or lines == self.now_about.get("segments", lines):
            return self.was_about
        words = fixed_lines.mended(lines, self.now["text"], self.was["text"])
        return {**self.was_about, "segments": words or self.was_about["segments"]}


class Notes(NamedTuple):
    """A recording's write-up or the user's own notes to put back, as ``Swap`` does its text. The
    keys are those that changed; None is one that isn't there. ``ticked`` and ``due``: their
    entries that changed."""

    transcript_id: int
    was: dict[str, Any]
    now: dict[str, Any]
    was_by_words: dict[str, dict[str, Any]]
    now_by_words: dict[str, dict[str, Any]]


def _about(row: Mapping[str, Any]) -> dict[str, Any]:
    try:
        found = json.loads(str(row.get("metadata_json") or "{}"))
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


def _entries(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


class Replaced:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._kept: OrderedDict[str, Swap | Notes] = OrderedDict()

    def keep(self, before: Mapping[str, Any] | None, after: Mapping[str, Any] | None) -> str:
        """The key to ``before``, an item's row before a change made in the window; "" when its
        text is the same after it."""

        if before is None or after is None or before["text"] == after["text"]:
            return ""
        was, now = _about(before), _about(after)
        # A delayed correction response must not create a new Undo entry for
        # content removed while that response was being assembled.
        if was.get("redacted") != now.get("redacted"):
            return ""
        changed = [
            key
            for key in {*was, *now} - BESIDE
            if was.get(key) != now.get(key) and not key.startswith("summary")
        ]
        return self._add(
            Swap(
                int(before["id"]),
                {key: before[key] for key in COLUMNS},
                {key: after[key] for key in COLUMNS},
                {key: was.get(key) for key in changed},
                {key: now.get(key) for key in changed},
            )
        )

    def keep_passage(self, before: Mapping[str, Any], after: Mapping[str, Any], index: int) -> str:
        """A passage correction, including a speaker-only change, with a guarded Undo."""

        was, now = _about(before), _about(after)
        if was.get("redacted") != now.get("redacted"):
            return ""
        changed = {"segments", fixed_lines.KEPT, "redacted"}
        identity = ("mode", "status", "audio_path", "created_at", "note_path")
        touched = {about["segments"][index].get("voice") for about in (was, now)}
        voices = was.get("voices") or {}
        voiceprints = {
            voice: details.get("embedding")
            for voice in touched
            if isinstance(details := voices.get(voice), dict)
        }
        return self._add(
            Swap(
                int(before["id"]),
                {key: before[key] for key in (*COLUMNS, *identity)},
                {key: after[key] for key in (*COLUMNS, *identity)},
                {key: was.get(key) for key in changed},
                {key: now.get(key) for key in changed},
                index,
                voiceprints,
            )
        )

    def keep_notes(
        self,
        transcript_id: int,
        before: Mapping[str, Any],
        after: Mapping[str, Any],
        *,
        since: str = "",
    ) -> str:
        """The key to a recording's notes ``before`` a change to them alone, both its whole
        metadata; "" when nothing changed. ``since``: the key of a change this one goes on with, as
        the next words typed in the same field do: one step back is then both."""

        changed = [key for key in NOTES if before.get(key) != after.get(key)]
        if "summary" not in changed and "summary_basis" in changed:
            # What the write-up was made from, noted as something else changed: still so after it.
            changed.remove("summary_basis")
        was = {key: before.get(key) for key in changed}
        now = {key: after.get(key) for key in changed}
        with self._lock:
            earlier = self._kept.pop(since, None) if since else None
        if isinstance(earlier, Notes) and earlier.transcript_id == transcript_id:
            was, now = {**was, **earlier.was}, {**earlier.now, **now}
        if not was:
            return ""
        by_words: tuple[dict[str, Any], dict[str, Any]] = ({}, {})
        for key in BY_WORDS:
            old, new = (_entries(about.get(key)) for about in (before, after))
            words = [one for one in {**old, **new} if old.get(one) != new.get(one)]
            if words:
                by_words[0][key] = {one: old.get(one) for one in words}
                by_words[1][key] = {one: new.get(one) for one in words}
        return self._add(Notes(transcript_id, was, now, *by_words))

    def own_notes(self, key: str) -> str | None:
        """The user's own notes that putting ``key`` back replaces, None if it isn't about them."""

        with self._lock:
            kept = self._kept.get(key)
        return (
            str(kept.now["notes"] or "")
            if isinstance(kept, Notes) and "notes" in kept.now
            else None
        )

    def _put_notes_back(self, store: Any, key: str, notes: Notes) -> tuple[int, str]:
        def change(metadata: dict[str, Any]) -> dict[str, Any]:
            if any(metadata.get(name) != value for name, value in notes.now.items()):
                raise ValueError(NOTES_CHANGED)
            changes = dict(notes.was)
            for name, entries in notes.was_by_words.items():
                changed = {**_entries(metadata.get(name)), **entries}
                changes[name] = {k: v for k, v in changed.items() if v is not None}
            return changes

        if store.rework_metadata(notes.transcript_id, change) is None:
            raise ValueError(GONE)
        with self._lock:
            self._kept.pop(key, None)
        turned = Notes(
            notes.transcript_id, notes.now, notes.was, notes.now_by_words, notes.was_by_words
        )
        return notes.transcript_id, self._add(turned)

    def _add(self, swap: Swap | Notes) -> str:
        key = secrets.token_urlsafe(12)
        with self._lock:
            self._kept[key] = swap
            while len(self._kept) > MOST:
                self._kept.popitem(last=False)
        return key

    def put_back(self, store: Any, key: str) -> tuple[int, str]:
        """Puts the text back: the item, and the key to what this replaced in turn (⇧⌘Z).
        ValueError, and nothing changed, if the item was deleted or its text changed since."""

        with self._lock:
            swap = self._kept.get(key)
        if swap is None:
            raise ValueError(GONE)
        if isinstance(swap, Notes):
            return self._put_notes_back(store, key, swap)
        options = {"expected": swap.now} if swap.passage is not None else {}
        if not store.swap_text(swap.transcript_id, swap.now, swap.was, swap.about, **options):
            raise ValueError(CHANGED if store.get(swap.transcript_id) else GONE)
        with self._lock:
            self._kept.pop(key, None)
        turned = Swap(
            swap.transcript_id,
            swap.now,
            swap.was,
            swap.now_about,
            swap.was_about,
            swap.passage,
            swap.voiceprints,
        )
        return swap.transcript_id, self._add(turned)

    def forget(self, transcript_id: int) -> None:
        """An item deleted for good: its texts go with it."""

        with self._lock:
            for key in [k for k, swap in self._kept.items() if swap.transcript_id == transcript_id]:
                del self._kept[key]
