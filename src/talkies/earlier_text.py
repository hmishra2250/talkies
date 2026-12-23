"""The text a new transcription replaced, kept so that it can be put back.

A dictation or a voice note keeps one earlier text, under ``before`` in its metadata, with all that
belonged to that text and not to the item: the words as heard, the mark of a correction, the model,
its rewrite, its mode. Saved with the new text in one transaction, so a crash leaves either the item
as it was or the new text with the old one beside it.

Which one is kept: the text from before the first of several new transcriptions, so that trying one
mode after another never loses it; but a text the user has corrected always, in place of any other.
A meeting keeps none: its lines, voices and names hang together, and only the user can say which of
them to keep. It asks before a corrected transcript is replaced, and says it can't be put back.
"""

from __future__ import annotations

import json
from collections.abc import Collection, Mapping
from typing import Any, NamedTuple

from . import notefile
from .store import TEXT_COLUMNS

# Kept through a new transcription in the same mode, but another mode has its own.
WITH_THE_MODE = ("dictation_mode",)
CORRECTED = "You corrected this text: Talkies replaces it only when you say so"
NONE_KEPT = "There is no earlier text of this one"
CHANGED = "It has changed since this page showed it. Look at it again, then press the button"


class Text(NamedTuple):
    """An item's text, and the metadata that belongs to it with ``before`` set to the other."""

    text: str
    raw_text: str
    edited_at: str | None
    metadata: dict[str, Any]


def metadata_of(row: Mapping[str, Any]) -> dict[str, Any]:
    """An item's metadata; none where it is damaged, so that History still lists the item."""

    try:
        found = json.loads(str(row.get("metadata_json") or "{}"))
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


def corrected(row: Mapping[str, Any]) -> bool:
    """Whether the text is the user's own work: corrected by hand, or edited by voice."""

    edit = metadata_of(row).get("spoken_edit")
    return bool(row.get("edited_at")) or (isinstance(edit, dict) and not edit.get("undone"))


def _corrected(before: Mapping[str, Any]) -> bool:
    """``corrected``, of an earlier text."""

    return corrected({**before, "metadata_json": json.dumps(before.get("metadata") or {})})


def shown(row: Mapping[str, Any]) -> str:
    """An item as a page shows it, in short. It comes back with a button pressed there, which is
    for the text the user saw and no other."""

    said = [row.get(key) for key in (*TEXT_COLUMNS, "status")]
    return notefile.fingerprint(json.dumps([*said, corrected(row)]))


def check_shown(row: Mapping[str, Any], seen: str) -> None:
    """``seen``: what the page sent, "" from a caller that shows no text (the command line)."""

    if seen and seen != shown(row):
        raise ValueError(CHANGED)


def replaced(row: Mapping[str, Any], kept: Collection[str]) -> dict[str, Any] | None:
    """What to keep as ``before`` when a new transcription replaces ``row``'s text. ``kept``: the
    metadata that stays with the item whatever its text is."""

    if row["mode"] == "meeting" or row["status"] == "failed":
        return None
    older = metadata_of(row).get("before")
    if isinstance(older, dict) and not corrected(row):
        if not older.get("newer"):
            return older
        if _corrected(older):  # put back, and never asked about: the text shown isn't that one
            return {key: value for key, value in older.items() if key != "newer"}
    return _of(row, kept)


def put_back(row: Mapping[str, Any], kept: Collection[str]) -> Text:
    """The earlier text of ``row``, which keeps the one it has now in its place, so that it can be
    put back in turn (``newer`` then)."""

    before = metadata_of(row).get("before")
    if not isinstance(before, dict) or not isinstance(before.get("text"), str):
        raise ValueError(NONE_KEPT)
    now = _of(row, kept)
    if not before.get("newer"):
        now["newer"] = True
    return Text(
        before["text"],
        str(before.get("raw_text") or ""),
        before.get("edited_at"),
        {**(before.get("metadata") or {}), "before": now},
    )


def _of(row: Mapping[str, Any], kept: Collection[str]) -> dict[str, Any]:
    stays = {*kept, "before"} - {*WITH_THE_MODE}
    return {
        "text": row["text"],
        "raw_text": row["raw_text"],
        "edited_at": row["edited_at"],
        "metadata": {key: value for key, value in metadata_of(row).items() if key not in stays},
    }


def for_window(before: Any) -> dict[str, Any] | None:
    """What the window says of an earlier text: not the text, which it shows once put back."""

    if not isinstance(before, dict):
        return None
    mode = (before.get("metadata") or {}).get("dictation_mode")
    return {
        "newer": bool(before.get("newer")),
        "corrected": _corrected(before),
        "mode": mode.get("name") if isinstance(mode, dict) else None,
    }
