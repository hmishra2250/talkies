"""Texts replaced from the window, kept for its ⌘Z (web/js/undo.js).

A correction in History, a rewrite and a new transcription each replace an item's text with all that
belongs to it: the words as heard, the mark of a correction, the rewrite's record. The window can't
put that back from what it shows, so the service keeps what was there, and gives it a key to that.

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

MOST = 40  # texts, of all the window's steps back and forth
COLUMNS = ("text", "raw_text", "edited_at")
# What the user sets, or has written, beside the text: taking a text back never touches it. A new
# transcription takes a while, and the note may be made private or given a title meanwhile.
BESIDE = {"private", "title", "notes", "note_times", "chat_thread", "sends", "shapes"}
CHANGED = "Its text has changed since, so it was left as it is"
GONE = "That can’t be taken back any more"


class Swap(NamedTuple):
    """An item's text to put back (``was``), and what has to be there still for that (``now``):
    the columns, and the entries of the metadata that changed with them, None for one not there."""

    transcript_id: int
    was: dict[str, Any]
    now: dict[str, Any]
    was_about: dict[str, Any]
    now_about: dict[str, Any]


def _about(row: Mapping[str, Any]) -> dict[str, Any]:
    try:
        found = json.loads(str(row.get("metadata_json") or "{}"))
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


class Replaced:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._kept: OrderedDict[str, Swap] = OrderedDict()

    def keep(self, before: Mapping[str, Any] | None, after: Mapping[str, Any] | None) -> str:
        """The key to ``before``, an item's row before a change made in the window; "" when its
        text is the same after it."""

        if before is None or after is None or before["text"] == after["text"]:
            return ""
        was, now = _about(before), _about(after)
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

    def _add(self, swap: Swap) -> str:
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
        if not store.swap_text(swap.transcript_id, swap.now, swap.was, swap.was_about):
            raise ValueError(CHANGED if store.get(swap.transcript_id) else GONE)
        with self._lock:
            self._kept.pop(key, None)
        turned = Swap(swap.transcript_id, swap.now, swap.was, swap.now_about, swap.was_about)
        return swap.transcript_id, self._add(turned)

    def forget(self, transcript_id: int) -> None:
        """An item deleted for good: its texts go with it."""

        with self._lock:
            for key in [k for k, swap in self._kept.items() if swap.transcript_id == transcript_id]:
                del self._kept[key]
