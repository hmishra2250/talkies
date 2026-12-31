"""Conservative punctuation proposals for a saved meeting's selected chunk boundary.

The caller decodes only a candidate's audio window and presents any proposal for review.
These helpers read metadata and text. They never transcribe audio or modify a transcript.
"""

from __future__ import annotations

import math
import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .seams import ABBREVIATIONS
from .wavparts import JOIN_SECONDS

CONTEXT_SECONDS = 4.0
MAX_GAP_SECONDS = 1.5
_WORD = re.compile(r"[^\W_]+(?:['’][^\W_]+)*", re.UNICODE)


@dataclass(frozen=True, slots=True)
class Join:
    """An internal boundary and the audio interval to hear together, in recording seconds."""

    index: int  # the right segment; changing its predecessor is the only proposed edit
    start: float
    end: float
    before: str
    after: str


def _seconds(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) and number >= 0 else None


def _words(text: str) -> list[re.Match[str]]:
    return list(_WORD.finditer(text))


def _period(text: str) -> bool:
    """A plain full stop after a word, excluding initials, abbreviations and dotted values."""

    text = text.rstrip()
    if not text.endswith(".") or text.endswith(".."):
        return False
    last = text.split()[-1][:-1]
    return (
        len(last) > 1
        and "." not in last
        and last.replace("'", "").replace("’", "").isalpha()
        and not last.isupper()
        and last.casefold() not in ABBREVIATIONS
    )


def candidates(
    segments: Sequence[Mapping[str, Any]],
    seams: Collection[int],
    *,
    pauses: Sequence[Mapping[str, Any] | float] = (),
    names: Iterable[str] = (),
    duration: float | None = None,
) -> list[Join]:
    """Selected chunk joins with enough safe context for an explicit punctuation review.

    ``seams`` holds right-segment indices, including an individual selected index. A pause
    is either its recording-time ``at`` mapping (as saved in meeting metadata) or seconds.
    Uncertain identities, overlapping speech and recording pauses exclude a join.
    """

    if not segments:
        return []
    limit = _seconds(duration) if duration is not None else _seconds(segments[-1].get("end"))
    if limit is None or not limit:
        return []
    stops = []
    for pause in pauses:
        at = _seconds(pause.get("at") if isinstance(pause, Mapping) else pause)
        if at is None:
            return []  # a malformed recording boundary cannot be checked safely
        stops.append(at)
    known = tuple(name.casefold().strip() for name in names if str(name).strip())
    out = []
    for index in sorted({i for i in seams if type(i) is int and 0 < i < len(segments)}):
        left, right = segments[index - 1 : index + 1]
        speaker = left.get("speaker")
        if speaker != right.get("speaker") or not (speaker or left.get("voice")):
            continue
        if left.get("voice") != right.get("voice"):
            continue
        if any(
            item.get(key)
            for item in (left, right)
            for key in ("overlap", "uncertain", "voice_uncertain")
        ):
            continue
        if any(item.get("attribution") in ("overlap", "uncertain") for item in (left, right)):
            continue
        if any(left.get(key) != right.get(key) for key in ("track", "channel", "heard")):
            continue
        times = [_seconds(item.get(key)) for item in (left, right) for key in ("start", "end")]
        if any(t is None for t in times):
            continue
        a, b, c, d = times
        assert a is not None and b is not None and c is not None and d is not None
        if not (a < b <= c < d <= limit) or c - b > MAX_GAP_SECONDS:
            continue
        before, after = left.get("text"), right.get("text")
        if not isinstance(before, str) or not isinstance(after, str) or not _period(before):
            continue
        lw, rw = _words(before), _words(after)
        if len(lw) < 2 or len(rw) < 2 or not after.lstrip().startswith(rw[0].group()):
            continue
        # A digit, initial, mixed-case name or user's known term can begin its own sentence.
        first = rw[0].group()
        if any(ch.isdigit() for ch in first) or any(ch.isupper() for ch in first[1:]):
            continue
        if any(
            after.lstrip().casefold().startswith(name)
            and not after.lstrip()[len(name) : len(name) + 1].isalnum()
            for name in known
        ):
            continue
        middle = (b + c) / 2
        start, end = max(a, middle - CONTEXT_SECONDS), min(d, limit, middle + CONTEXT_SECONDS)
        if any(start <= at + JOIN_SECONDS and at <= end for at in stops):
            continue
        # Another overlapping line can identify a different voice that these two hide.
        if any(
            j not in (index - 1, index)
            and (begin := _seconds(item.get("start"))) is not None
            and (stop := _seconds(item.get("end"))) is not None
            and begin < end
            and stop > start
            for j, item in enumerate(segments)
        ):
            continue
        out.append(Join(index, start, end, before, after))
    return out


def propose(join: Join, context: str) -> dict[str, Any] | None:
    """A single full-stop removal or comma, backed by one exact four-word context match.

    The proposal includes both original lines so a caller can reject stale results. It
    contains no word or capitalization edits. The model's surrounding wording is evidence
    only and never replaces the saved transcript.
    """

    if not isinstance(context, str) or not _period(join.before) or join.index < 1:
        return None
    left, right = _words(join.before), _words(join.after)
    if len(left) < 2 or len(right) < 2:
        return None
    wanted = [w.group().casefold() for w in [*left[-2:], *right[:2]]]
    words = _words(context)
    tokens = [word.group().casefold() for word in words]
    hits = [i for i in range(len(tokens) - 3) if tokens[i : i + 4] == wanted]
    if len(hits) != 1:
        return None
    at = hits[0]
    first = words[at + 2].group()
    if not first[0].islower() or any(c.isupper() or c.isdigit() for c in first):
        return None
    # All four anchor words must form one phrase. A model sentence break elsewhere in
    # the anchor or punctuation beyond a plain comma is insufficient evidence.
    gaps = [
        context[a.end() : b.start()]
        for a, b in zip(words[at : at + 3], words[at + 1 : at + 4], strict=True)
    ]
    if any(re.search(r"[.!?;:…\n\r]", gap) for gap in gaps):
        return None
    separator = gaps[1].strip()
    if separator not in ("", ","):
        return None
    mark = "," if separator == "," else ""
    text = join.before.rstrip()
    replacement = text[:-1] + mark + join.before[len(text) :]
    return {
        "index": join.index - 1,
        "before": join.before,
        "after": replacement,
        "next_index": join.index,
        "next_text": join.after,
        "mark": mark,
    }
