"""A confirmed correction of one saved, timed meeting passage.

The caller holds the service's voice and writing locks and has checked the displayed revision.
The database checks that revision again when writing; no substring search guesses which repeat
of a sentence the user selected.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from . import diarize, fixed_lines
from .live import speaker_label
from .live_speakers import NAME_COVERAGE, NAME_MARGIN, NAME_OVERLAP_SECONDS
from .notefile import fingerprint, summary_before_change
from .taking_back import CHANGED

MOST = 10_000
VOICE_FIXED = "voice_corrected"
YOU = "you"  # the choice of the user themselves, who is none of a meeting's voices
SAME_VOICE = 0.8  # how alike two analyses' prints of one person are, as diarize.carry_names
_SLOT = "_review_slot"


def _source(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    if value in {"you", "mic"} or value.startswith(("you-", "mic-", "room-")):
        return "mic"
    if value == "them" or value.startswith("them-"):
        return "them"
    return None


def _track(segment: Mapping[str, Any]) -> str | None:
    return (
        _source(segment.get("heard"))
        or _source(segment.get("speaker"))
        or _source(segment.get("voice"))
    )


def voice_of(metadata: Mapping[str, Any], segment: Mapping[str, Any]) -> str:
    """Who the passage is given to now, as one of its choices; "" when nobody is."""

    if segment.get("voice"):
        return str(segment["voice"])
    own = segment.get("speaker") == "you" and not segment.get("attribution")
    return YOU if own and not metadata.get("file") else ""


def voice_choices(metadata: Mapping[str, Any], segment: Mapping[str, Any]) -> list[dict[str, str]]:
    """Who may have said the passage: the known voices on its physical audio source, and the
    user for the microphone's. Also used to validate a choice."""

    voices = metadata.get("voices")
    if not isinstance(voices, dict):
        voices = {}
    source = _track(segment)
    # Imported mono meetings have no speaker side; only a single known physical source is safe.
    if source is None and not segment.get("speaker"):
        sources = {_source(key) for key in voices}
        if len(sources) == 1:
            source = sources.pop()
    if source is None:
        return []
    heard_on: dict[str, set[str | None]] = {key: {_source(key)} for key in voices}
    lines = metadata.get("segments")
    if isinstance(lines, list):
        for line in lines:
            if (
                isinstance(line, dict)
                and isinstance(line.get("voice"), str)
                and line["voice"] in heard_on
            ):
                heard_on[line["voice"]].add(_track(line))
    choices = []
    if source == "mic" and not metadata.get("file"):  # a file added is nobody's side
        choices.append({"value": YOU, "label": speaker_label({"speaker": "you"})})
    for key, details in voices.items():
        if source not in heard_on[key] or not isinstance(details, dict):
            continue
        label = speaker_label({**segment, "voice": key}, voices) or key
        choices.append({"value": key, "label": label})
    if [choice["value"] for choice in choices] == [YOU] == [voice_of(metadata, segment)]:
        return []  # the user's own line, with nobody else to give it to
    return choices


def _span(lines: list[dict[str, Any]], index: int, text: str) -> tuple[int, int]:
    """Align the entire ordered text, allowing only presentation differences.

    Matching every token fixes the occurrence even when a sentence repeats. Added/deleted words
    in an older full-text correction make this unsafe, so those recordings stay untouched.
    """

    shown = list(re.finditer(r"\S+", text))
    counts = [len(str(line.get("text") or "").split()) for line in lines]
    said = [word for line in lines for word in str(line.get("text") or "").split()]

    def plain(word: str) -> str:
        return (word.strip(fixed_lines.MARKS) or word).casefold()

    if (
        not all(counts)
        or len(shown) != len(said)
        or any(plain(match.group()) != plain(word) for match, word in zip(shown, said, strict=True))
    ):
        raise ValueError(
            "The timed passages no longer match the transcript. Refresh it before editing."
        )
    start = sum(counts[:index])
    return shown[start].start(), shown[start + counts[index] - 1].end()


def apply(
    service: Any,
    row: Mapping[str, Any],
    index: int,
    text: str,
    voice: str | None = None,
) -> dict[str, Any]:
    """Replace precisely one timed passage and return its ordinary text Undo key."""

    try:
        metadata = json.loads(str(row.get("metadata_json") or "{}"))
    except (TypeError, ValueError) as error:
        raise ValueError("This meeting has no editable timed passages.") from error
    if (
        row.get("mode") != "meeting"
        or row.get("status") != "saved"
        or not isinstance(metadata, dict)
        or metadata.get("redacted")
    ):
        raise ValueError("This meeting cannot be edited as timed passages.")
    lines = metadata.get("segments")
    if (
        not isinstance(lines, list)
        or not all(isinstance(line, dict) and isinstance(line.get("text"), str) for line in lines)
        or not isinstance(index, int)
        or isinstance(index, bool)
        or not 0 <= index < len(lines)
    ):
        raise ValueError("Choose an existing timed passage.")
    segment = lines[index]
    try:
        start, end = float(segment["start"]), float(segment["end"])
        valid_time = math.isfinite(start) and math.isfinite(end) and 0 <= start < end
    except (KeyError, TypeError, ValueError, OverflowError):
        valid_time = False
    if not valid_time:
        raise ValueError("This passage has no valid recording time.")
    if not isinstance(text, str) or not text.strip() or len(text) > MOST or "\x00" in text:
        raise ValueError(f"Enter between 1 and {MOST:,} characters for this passage.")
    text = text.strip()
    changed = dict(segment)
    if voice is not None:
        if not isinstance(voice, str) or voice not in {
            choice["value"] for choice in voice_choices(metadata, segment)
        }:
            raise ValueError("Choose a known voice from the same recording source.")
        said_by = None if voice == YOU else voice
        if (
            segment.get("heard") == "mic"
            or segment.get("speaker") == "mic"
            or (_track(segment) == "mic" and voice.startswith("them-"))
        ):
            changed = diarize.from_microphone(changed, said_by)
        elif said_by is None:
            changed.pop("voice", None)
        else:
            changed["voice"] = voice
        changed.pop("attribution", None)
        if changed != segment:
            changed[VOICE_FIXED] = True
    changed["text"] = text
    if text != segment.get("text"):
        changed.pop("words", None)
    before_text = str(row.get("text") or "")
    left, right = _span(lines, index, before_text)
    after_text = (
        before_text[:left] + text + before_text[right:]
        if text != segment.get("text")
        else before_text
    )
    if after_text == before_text and changed == segment:
        return {"ok": True, "undo": ""}
    after_lines = list(lines)
    after_lines[index] = changed
    changes = {
        "segments": after_lines,
        fixed_lines.KEPT: fingerprint(after_text),
        **summary_before_change(dict(row), metadata),
    }
    columns = {
        "text": after_text,
        "raw_text": row.get("raw_text"),
        "edited_at": datetime.now().astimezone().isoformat(timespec="microseconds"),
    }

    def about(current: dict[str, Any]) -> dict[str, Any]:
        if current != metadata:
            raise ValueError(CHANGED)
        return changes

    if not service.store.swap_text(int(row["id"]), row, columns, about, expected=row):
        raise ValueError(CHANGED)
    # Construct the exact committed snapshot while the caller retains its locks. A later writer
    # is checked again by Undo, including on a speaker-only correction with identical text.
    after = {
        **row,
        **columns,
        "metadata_json": json.dumps({**metadata, **changes}, sort_keys=True),
    }
    return {"ok": True, "undo": service.replaced.keep_passage(row, after, index)}


def for_analysis(lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep the source occurrence through word-level speaker splitting."""

    if not any(line.get(VOICE_FIXED) for line in lines):
        return lines
    return [{**line, _SLOT: index} for index, line in enumerate(lines)]


def _same_as_before(
    before: list[dict[str, Any]],
    grouped: dict[int, list[dict[str, Any]]],
    voices: dict[str, Any],
    previous: dict[str, Any],
    reserved: set[str],
) -> dict[str, str]:
    """Which of the new ``voices`` are the people the ``reserved`` ones were: by name, by
    voiceprint, or, where there is none, by the lines both have, the corrected ones aside (the
    same rule as live_speakers.carry_live_names). One each at most, the surest first. Never
    somebody named otherwise, or whose print is more like another's of before: a short voice's
    can match somebody else as well as the same person."""

    shared: dict[tuple[str, str], float] = {}
    spoke: dict[str, float] = {}
    for index, pieces in grouped.items():
        if before[index].get(VOICE_FIXED):
            continue
        for piece in pieces:
            old, new = str(before[index].get("voice") or ""), str(piece.get("voice") or "")
            seconds = float(piece["end"]) - float(piece["start"])
            shared[old, new] = shared.get((old, new), 0.0) + seconds
            spoke[f"old {old}"] = spoke.get(f"old {old}", 0.0) + seconds
            spoke[f"new {new}"] = spoke.get(f"new {new}", 0.0) + seconds

    def by_lines(old: str, new: str) -> bool:
        seconds = shared.get((old, new), 0.0)
        rivals = [value for (a, b), value in shared.items() if (a == old) != (b == new)]
        return (
            seconds >= NAME_OVERLAP_SECONDS
            and seconds >= NAME_COVERAGE * max(spoke[f"old {old}"], spoke[f"new {new}"])
            and seconds >= NAME_MARGIN * max(rivals, default=0.0)
        )

    pairs: list[tuple[float, str, str]] = []
    for old in reserved:
        for new, details in voices.items():
            if old.rsplit("-", 1)[0] != new.rsplit("-", 1)[0]:
                continue
            names = {str(one.get("name") or "").casefold() for one in (previous[old], details)}
            prints = previous[old].get("embedding"), details.get("embedding")
            if "" not in names:
                if len(names) == 1:
                    pairs.append((2.0, new, old))
            elif all(prints):
                alike = diarize.similarity(*prints)
                if all(
                    diarize.similarity(one.get("embedding"), prints[1]) <= alike
                    for one in previous.values()
                ):
                    pairs.append((alike, new, old))
            elif by_lines(old, new):
                pairs.append((SAME_VOICE, new, old))
    found: dict[str, str] = {}
    for score, new, old in sorted(pairs, reverse=True):
        if score >= SAME_VOICE and new not in found and old not in found.values():
            found[new] = old
    return found


def keep_voices(
    before: list[dict[str, Any]],
    lines: list[dict[str, Any]],
    voices: dict[str, Any],
    previous: dict[str, Any],
    *,
    named: set[str] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any], set[str]]:
    """Restore confirmed speaker choices without confusing newly numbered voices.

    Source positions survive diarization splits. A manually assigned line is retained exactly,
    while the other lines may gain new labels. Reserved IDs keep the prior person's details, and
    a person found again keeps their ID on the other lines too.
    An analysis that loses this occurrence information cannot replace the saved transcript.
    """

    fixed = {index: line for index, line in enumerate(before) if line.get(VOICE_FIXED)}
    if not fixed:
        return lines, voices, named or set()
    message = (
        "The corrected speaker could not be preserved. Review the passage before trying again."
    )
    reserved: set[str] = set()
    for line in fixed.values():
        key = line.get("voice")
        if key is None and line.get("speaker") == "you":
            continue  # the user's own, whoever the others are
        if not isinstance(key, str) or not isinstance(previous.get(key), dict):
            raise ValueError(message)
        reserved.add(key)
    grouped: dict[int, list[dict[str, Any]]] = {index: [] for index in range(len(before))}
    for line in lines:
        index = line.get(_SLOT)
        if type(index) is not int or index not in grouped:
            raise ValueError(message)
        grouped[index].append({key: value for key, value in line.items() if key != _SLOT})
    if any(not pieces for pieces in grouped.values()):
        raise ValueError(message)
    taken = set(voices) | reserved
    renamed = _same_as_before(before, grouped, voices, previous, reserved)
    again = {old: voices[new] for new, old in renamed.items()}
    for key in sorted((voices.keys() & reserved) - renamed.keys()):
        prefix = key.rsplit("-", 1)[0]
        number = 1
        while (candidate := f"{prefix}-{number}") in taken:
            number += 1
        renamed[key] = candidate
        taken.add(candidate)
    kept = {renamed.get(key, key): details for key, details in voices.items()}
    for key in reserved:
        kept[key] = previous[key]
        if key in again:  # heard afresh, and named as before
            named_as = {
                field: previous[key][field]
                for field in ("name", "named_by", "match")
                if previous[key].get("name") and field in previous[key]
            }
            kept[key] = {**again[key], **named_as}
    out = []
    for index, original in enumerate(before):
        if index in fixed:
            out.append(dict(original))
            continue
        for line in grouped[index]:
            voice = line.get("voice")
            if voice in renamed:
                line["voice"] = renamed[voice]
            out.append(line)
    if [word for line in out for word in line["text"].split()] != [
        word for line in before for word in line["text"].split()
    ]:
        raise ValueError(message)
    used = {line.get("voice") for line in out}
    return (
        out,
        {key: details for key, details in kept.items() if key in used},
        {renamed.get(key, key) for key in named or () if renamed.get(key, key) in used},
    )
