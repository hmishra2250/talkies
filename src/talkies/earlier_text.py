"""The text a new transcription replaced, kept so that it can be put back.

A dictation or a voice note keeps up to five earlier texts, under ``before`` in its metadata.
The primary text preserves the original recovery behavior. Each version keeps all that
belonged to that text and not to the item: the words as heard, the mark of a correction, the model,
its rewrite, its mode. Saved with the new text in one transaction, so a crash leaves either the item
as it was or the new text with the old one beside it.

Which one is kept: the text from before the first of several new transcriptions, so that trying one
mode after another never loses it; but a text the user has corrected always, in place of any other.
A meeting keeps its timed lines and speaker names with each version so restoring words also
restores their attribution. Voiceprints and temporary processing state are never archived.
"""

from __future__ import annotations

import json
from collections.abc import Collection, Mapping
from datetime import UTC, datetime
from typing import Any, NamedTuple

from . import notefile
from .store import TEXT_COLUMNS

# Kept through a new transcription in the same mode, but another mode has its own.
WITH_THE_MODE = ("dictation_mode",)
CORRECTED = "You corrected this text: Talkies replaces it only when you say so"
MAX_VERSIONS = 5
NONE_KEPT = "There is no earlier text of this one"
# These belong to the transcript revision, while notes and privacy belong to the item.
MEETING_REVISION = frozenset({"voices", "voices_status", "voices_error", "voice_hints"})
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


def delivery_failed(row: Mapping[str, Any]) -> bool:
    """Saved dictation text whose paste failed. It may still contain partial speech."""

    if (
        row.get("status") != "failed"
        or row.get("mode") != "dictation"
        or not str(row.get("text") or "").strip()
    ):
        return False
    delivery = metadata_of(row).get("delivery")
    return isinstance(delivery, dict) and delivery.get("state") == "failed"


def corrected(row: Mapping[str, Any]) -> bool:
    """Whether the text is the user's own work: corrected by hand, or edited by voice."""

    edit = metadata_of(row).get("spoken_edit")
    return bool(row.get("edited_at")) or (isinstance(edit, dict) and not edit.get("undone"))


def _corrected(before: Mapping[str, Any]) -> bool:
    """``corrected``, of an earlier text."""

    return corrected({**before, "metadata_json": json.dumps(_snapshot_metadata(before))})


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

    if (row["status"] == "failed" and not delivery_failed(row)) or metadata_of(row).get("redacted"):
        return None
    older = metadata_of(row).get("before")
    if isinstance(older, dict) and not corrected(row):
        if not older.get("newer"):
            return _candidates(older, [_of(row, kept), *_versions(older)])
        if _corrected(older):  # put back, and never asked about: the text shown isn't that one
            return _candidates(
                {key: value for key, value in older.items() if key != "newer"},
                [_of(row, kept), *_versions(older)],
            )
    return _candidates(_of(row, kept), [older, *_versions(older)])


def put_back(row: Mapping[str, Any], kept: Collection[str], version: str = "") -> Text:
    """The earlier text of ``row``, which keeps the one it has now in its place, so that it can be
    put back in turn (``newer`` then)."""

    about = metadata_of(row)
    before = about.get("before")
    if about.get("redacted"):
        raise ValueError(NONE_KEPT)
    if not isinstance(before, dict) or not isinstance(before.get("text"), str):
        raise ValueError(NONE_KEPT)
    choices = [before, *_versions(before)]
    if version:
        selected = next((value for value in choices if _key(value) == version), None)
        if selected is None:
            raise ValueError(CHANGED)
    else:
        selected = before
    if row.get("mode") == "meeting" and not _meeting_version(selected):
        raise ValueError(NONE_KEPT)
    now = _candidates(_of(row, kept), [value for value in choices if _key(value) != _key(selected)])
    if not before.get("newer"):
        now["newer"] = True
    return Text(
        selected["text"],
        str(selected.get("raw_text") or ""),
        selected.get("edited_at"),
        {**(_snapshot_metadata(selected)), "before": now},
    )


def _of(row: Mapping[str, Any], kept: Collection[str]) -> dict[str, Any]:
    stays = {*kept, "before"} - {*WITH_THE_MODE}
    meeting = row.get("mode") == "meeting"
    if meeting:
        stays -= MEETING_REVISION
        stays.update({"voices_audio", "voices_progress", "voice_hints"})
    metadata = {key: value for key, value in metadata_of(row).items() if key not in stays}
    if meeting and metadata.get("voices_status") == "working":
        metadata["voices_status"] = "failed"
        metadata["voices_error"] = "Speaker analysis was interrupted. Run it again."
    if meeting and isinstance(metadata.get("voices"), dict):
        metadata["voices"] = {
            key: {field: value for field, value in voice.items() if field != "embedding"}
            for key, voice in metadata["voices"].items()
            if isinstance(voice, dict)
        }
    return {
        **({"mode": "meeting"} if meeting else {}),
        "saved_at": datetime.now(UTC).isoformat(),
        "text": row["text"],
        "raw_text": row["raw_text"],
        "edited_at": row["edited_at"],
        "metadata": metadata,
    }


def _meeting_version(value: Mapping[str, Any]) -> bool:
    """Only complete meeting snapshots produced with a timeline may be restored."""

    if value.get("mode") != "meeting" or (
        value.get("raw_text") is not None and not isinstance(value.get("raw_text"), str)
    ):
        return False
    metadata = value.get("metadata")
    if not isinstance(metadata, dict) or metadata.get("redacted"):
        return False
    segments = metadata.get("segments")
    return segments is None or (
        isinstance(segments, list)
        and all(isinstance(line, dict) and isinstance(line.get("text"), str) for line in segments)
    )


def for_window(before: Any) -> dict[str, Any] | None:
    """What the window says of an earlier text: not the text, which it shows once put back."""

    if not isinstance(before, dict):
        return None
    mode = (_snapshot_metadata(before)).get("dictation_mode")
    out = {
        "newer": bool(before.get("newer")),
        "corrected": _corrected(before),
        "mode": mode.get("name") if isinstance(mode, dict) else None,
    }
    versions = _versions(before)
    if versions:
        out["versions"] = [
            {
                "key": _key(v),
                "saved_at": v.get("saved_at"),
                "model": _snapshot_metadata(v).get("model"),
                "mode": _mode_name(_snapshot_metadata(v).get("dictation_mode")),
                "corrected": _corrected(v),
            }
            for v in [before, *versions]
        ]
    return out


def _versions(before: Any) -> list[dict[str, Any]]:
    if not isinstance(before, dict) or not isinstance(before.get("versions"), list):
        return []
    return [
        v
        for v in before["versions"][: MAX_VERSIONS - 1]
        if isinstance(v, dict) and isinstance(v.get("text"), str)
    ]


def _key(value: Mapping[str, Any]) -> str:
    return notefile.fingerprint(
        json.dumps(
            [
                value.get("text"),
                value.get("raw_text"),
                value.get("edited_at"),
                value.get("metadata"),
            ],
            sort_keys=True,
        )
    )


def _candidates(primary: dict[str, Any], values: list[Any]) -> dict[str, Any]:
    # One metadata tree, no nested transcript histories or copies outside the item's lifetime.
    out = {key: value for key, value in primary.items() if key != "versions"}
    seen = {_key(out)}
    choices = []
    for value in values:
        if not isinstance(value, dict) or not isinstance(value.get("text"), str):
            continue
        key = _key(value)
        if key in seen:
            continue
        seen.add(key)
        choices.append({key: val for key, val in value.items() if key not in {"versions", "newer"}})
        if len(choices) == MAX_VERSIONS - 1:
            break
    if choices:
        out["versions"] = choices
    return out


def _snapshot_metadata(value: Mapping[str, Any]) -> dict[str, Any]:
    metadata = value.get("metadata")
    return metadata if isinstance(metadata, dict) else {}


def _mode_name(value: Any) -> str | None:
    return value.get("name") if isinstance(value, dict) else None
