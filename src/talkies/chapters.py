"""Local chapter suggestions, derived afresh from a meeting's current timed lines.

Titles are excerpts, never generated assertions. Boundaries follow explicit topic cues,
long silences or a change in vocabulary after a minute. They are navigation hints.
Nothing is stored, so editing or deleting the source cannot leave an older index behind.
"""

from __future__ import annotations

import math
import re
from typing import Any

from . import fixed_lines, notefile, outcomes
from .passages import meeting_lines

_CUE = re.compile(
    r"^(?:okay[, ]+|ok[, ]+|so[, ]+)?(?:next topic|moving on|let's move on|"
    r"let us move on|turning to|now (?:about|for|let's discuss)|"
    r"let's (?:talk about|discuss)|on (?:the )?next (?:item|point))\b",
    re.IGNORECASE,
)
_WORD = re.compile(r"[^\W\d_]+", re.UNICODE)
_STOP = frozenset(
    [
        "about",
        "after",
        "again",
        "also",
        "before",
        "being",
        "could",
        "does",
        "from",
        "have",
        "into",
        "just",
        "like",
        "more",
        "other",
        "over",
        "some",
        "than",
        "that",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "those",
        "through",
        "very",
        "want",
        "were",
        "what",
        "when",
        "where",
        "which",
        "while",
        "will",
        "with",
        "would",
        "your",
        "going",
        "think",
        "should",
        "today",
    ]
)


def _terms(text: str) -> set[str]:
    return {word for word in _WORD.findall(text.casefold()) if len(word) > 3 and word not in _STOP}


def for_meeting(row: dict[str, Any], metadata: dict[str, Any] | None = None) -> list[dict]:
    """At most 60 suggested chapters, with only source-matched decisions and tasks."""

    if row.get("mode") != "meeting" or row.get("status") in {"failed", "cancelled"}:
        return []
    metadata = metadata if metadata is not None else outcomes.load_metadata(row)
    if fixed_lines.text_only(row.get("edited_at"), str(row.get("text") or ""), metadata):
        return []
    # Validate the original entries before any passage builder can skip or merge them.
    # Outcomes reads these entries too, including empty ones a passage would omit.
    segments = metadata.get("segments")
    if not isinstance(segments, list) or not segments:
        return []
    previous_start = 0.0
    for segment in segments:
        if not isinstance(segment, dict):
            return []
        try:
            if isinstance(segment["start"], bool) or isinstance(segment["end"], bool):
                return []
            start, end = float(segment["start"]), float(segment["end"])
        except (KeyError, TypeError, ValueError, OverflowError):
            return []
        if (
            not math.isfinite(start)
            or not math.isfinite(end)
            or start < previous_start
            or end < start
        ):
            return []
        previous_start = start
    lines = meeting_lines(row, metadata)
    if not lines or any(
        line.start is None
        or line.end is None
        or not math.isfinite(line.start)
        or not math.isfinite(line.end)
        or line.start < 0
        or line.end < line.start
        for line in lines
    ):
        return []
    # Overlapping speakers are fine; backwards starts cannot define an ordered index.
    if any(right.start < left.start for left, right in zip(lines, lines[1:], strict=False)):
        return []
    groups: list[list] = []
    words: set[str] = set()
    for line in lines:
        terms = _terms(line.text)
        current = groups[-1] if groups else []
        age = line.start - current[0].start if current else 0
        gap = line.start - current[-1].end if current else 0
        change = bool(terms and words and not (terms & words))
        boundary = current and (
            (age >= 12 and _CUE.match(line.text))
            or gap >= 45
            or (age >= 90 and change)
            or age >= 240
        )
        if not current or (boundary and len(groups) < 60):
            groups.append([])
            words = set()
        groups[-1].append(line)
        words.update(terms)
    chapters = []
    for group in groups:
        first = group[0]
        title = first.text.strip()
        title = re.split(r"(?<=[.!?])\s", title, maxsplit=1)[0]
        if len(title) > 100:
            title = title[:97].rsplit(" ", 1)[0] + "…"
        chapters.append(
            {
                "start": first.start,
                "end": max(line.end for line in group),
                "time": outcomes.clock(first.start),
                "title": title,
                "source": "transcript excerpt",
                "decisions": [],
                "actions": [],
            }
        )
    # A stale write-up may have a matching phrase but an obsolete owner or commitment.
    if metadata.get("summary") and notefile.summary_is_stale(row, metadata):
        return chapters
    for kind in (outcomes.DECISIONS, outcomes.ACTIONS):
        found = outcomes.find(row, metadata, metadata.get("voices"), kind)
        for item in found.items:
            if item.line is None or item.line.at is None:
                continue
            if kind == outcomes.ACTIONS and item.done:
                continue
            index = next(
                (
                    n
                    for n in range(len(chapters) - 1, -1, -1)
                    if chapters[n]["start"] <= item.line.at <= chapters[n]["end"]
                ),
                None,
            )
            if index is not None:
                chapters[index][kind].append({**item.as_dict(), "source": found.source})
    return chapters


def matching(chapters: list[dict], query: str) -> list[dict]:
    """Search excerpt labels and linked outcomes, without matching internal field names."""
    words = query.casefold().split()
    found = []
    for chapter in chapters:
        text = [chapter["title"]]
        for entry in chapter["decisions"] + chapter["actions"]:
            text.extend(str(entry.get(key) or "") for key in ("text", "quote", "owner", "due"))
        if all(word in " ".join(text).casefold() for word in words):
            found.append(chapter)
    return found
