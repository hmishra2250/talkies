"""When each word of a recording was said, for the window to light it while it plays.

A transcript's lines are kept with the moment each of their words starts (live.Segment.words). The
window gets the lines without them: an hour's meeting has nine thousand, and History shows forty
items at a time. They are sent apart, for the one recording being listened to.
"""

from __future__ import annotations

from typing import Any


def for_window(metadata: dict[str, Any]) -> list[str | None]:
    """One entry for each of ``segments``: hundredths of a second from the line's start to its
    first word, then from each word to the next, as "0 31 22". None where the times and the words
    don't match, one to one (the dictionary made one word of two): that line is lit as a whole."""

    segments = metadata.get("segments")
    return [_line(segment) for segment in segments] if isinstance(segments, list) else []


def _line(segment: Any) -> str | None:
    if not isinstance(segment, dict):
        return None
    words = segment.get("words")
    if not isinstance(words, list) or len(words) != len(str(segment.get("text") or "").split()):
        return None
    try:
        at = round(float(segment.get("start") or 0) * 100)
        steps = []
        for word in words:
            step = max(0, round(float(word) * 100) - at)
            steps.append(str(step))
            at += step
    except (TypeError, ValueError):
        return None
    return " ".join(steps) or None
