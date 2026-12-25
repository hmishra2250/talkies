"""A saved meeting as Ask reads it: lines, each with who said it and when, in passages.

A line is what an answer cites and what a click plays: a sentence or two of one speaker, from the
timed segments the meeting was saved with. Segments of a few words ("Yeah.", "So, um") are joined
to what the same person says next, as alone they would make a poor quote.

A transcript the user wrote anew (fixed_lines.py), an imported one and one from before Talkies kept
segments have no times: their lines are their sentences, with the text exact and the time unknown
(``start`` is None), and nothing pretends otherwise. The meeting's written-up notes are lines
too, of kind "notes": what a model wrote about the meeting, not what was said in it.

A passage is a run of lines long enough to hold a decision and why. Neighbouring passages share
some lines, so an answer is not cut from its question at the edge of one.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from .fixed_lines import text_only
from .live import speaker_label

# A passage is about this long: a minute of talk. The next begins about half way through it.
PASSAGE_CHARS = 900
# A line is closed once it is this long and ends a sentence, and never grows past the second.
LINE_CHARS = 60
MAX_LINE_CHARS = 320
# A longer pause starts a new line, even for the same speaker.
LINE_GAP_SECONDS = 4.0
# A meeting's written notes are read up to this much of them.
NOTES_CHARS = 2_000

_ENDS = re.compile(r"[.?!…।॥。？！][\"'”’)]*$")
_SENTENCE = re.compile(r".+?(?:[.?!…।॥][\"'”’)]*(?=\s)|[。？！]|$)", re.DOTALL)


@dataclass(frozen=True, slots=True)
class Line:
    text: str
    kind: str = "said"  # "said" (timed), "text" (no times kept) or "notes" (written afterwards)
    start: float | None = None
    end: float | None = None
    speaker: str = ""


@dataclass(slots=True, eq=False)
class Passage:
    meeting_id: int
    first: int  # its first line's place in the meeting (in the notes, for a passage of those)
    lines: tuple[Line, ...]
    title: str = ""
    score: float = 0.0
    # How much of the question its words answer to, from 0 to 1, as far as words can tell.
    share: float = 0.0
    # How much each of its lines bears on the question, once ranked (retrieval.py).
    weights: list[float] = field(default_factory=list)

    @property
    def notes(self) -> bool:
        return self.lines[0].kind == "notes"

    @property
    def text(self) -> str:
        return "\n".join(line.text for line in self.lines)

    def best_line(self) -> int:
        """The place in it of the line that bears most on the question."""

        return max(range(len(self.weights)), key=self.weights.__getitem__) if self.weights else 0


def meeting_lines(row: dict[str, Any], metadata: dict[str, Any] | None = None) -> list[Line]:
    """A saved meeting's lines: its segments as the window shows them, or, without those, its
    text."""

    metadata = row_metadata(row) if metadata is None else metadata
    corrected = text_only(row.get("edited_at"), row.get("text"), metadata)
    segments = None if corrected else metadata.get("segments")
    if isinstance(segments, list) and segments:
        lines = _from_segments(segments, metadata.get("voices"))
        if lines:
            return lines
    return [Line(text, "text") for text in split_text(str(row.get("text") or ""))]


def note_lines(metadata: dict[str, Any]) -> list[Line]:
    summary = str(metadata.get("summary") or "").strip()[:NOTES_CHARS]
    return [Line(text, "notes") for text in split_text(summary)]


def row_metadata(row: dict[str, Any]) -> dict[str, Any]:
    try:
        metadata = json.loads(str(row.get("metadata_json") or "{}"))
    except ValueError:
        return {}
    return metadata if isinstance(metadata, dict) else {}


def _from_segments(segments: list[Any], voices: Any) -> list[Line]:
    voices = voices if isinstance(voices, dict) else None
    lines: list[Line] = []
    open_line = False  # whether the last line may still take what the same person says next
    for segment in segments:
        if not isinstance(segment, dict):
            continue
        text = " ".join(str(segment.get("text") or "").split())
        if not text:
            continue
        try:
            start, end = float(segment["start"]), float(segment["end"])
        except (KeyError, TypeError, ValueError):
            return []  # not timed after all: read as text
        who = speaker_label(segment, voices)
        last = lines[-1] if lines else None
        if (
            last is not None
            and open_line
            and last.speaker == who
            and start - (last.end or 0.0) <= LINE_GAP_SECONDS
            and len(last.text) + len(text) < MAX_LINE_CHARS
        ):
            lines[-1] = Line(f"{last.text} {text}", "said", last.start, end, who)
        else:
            lines.append(Line(text, "said", start, end, who))
        now = lines[-1].text
        open_line = len(now) < LINE_CHARS or not _ENDS.search(now)
    return lines


def split_text(text: str) -> list[str]:
    """``text`` in lines short enough to quote: its own lines, a long one cut between
    sentences, and a sentence too long for that between words."""

    lines: list[str] = []
    for raw in text.splitlines():
        line = " ".join(raw.split())
        if not line:
            continue
        if len(line) <= MAX_LINE_CHARS:
            lines.append(line)
            continue
        current = ""
        for match in _SENTENCE.finditer(line):
            sentence = match.group().strip()
            while len(sentence) > MAX_LINE_CHARS:
                cut = sentence.rfind(" ", 0, MAX_LINE_CHARS)
                cut = cut if cut > 0 else MAX_LINE_CHARS
                if current:
                    lines.append(current)
                    current = ""
                lines.append(sentence[:cut].strip())
                sentence = sentence[cut:].strip()
            if current and len(current) + len(sentence) + 1 > LINE_CHARS * 3:
                lines.append(current)
                current = ""
            current = f"{current} {sentence}".strip()
        if current:
            lines.append(current)
    return lines


def passages(
    meeting_id: int, lines: Sequence[Line], *, title: str = "", size: int = PASSAGE_CHARS
) -> list[Passage]:
    """``lines`` in passages of about ``size`` characters, each beginning half way through the
    one before."""

    found: list[Passage] = []
    first = 0
    while first < len(lines):
        length = 0
        last = first
        half = first + 1
        while last < len(lines) and (last == first or length + len(lines[last].text) <= size):
            length += len(lines[last].text) + 1
            last += 1
            if length <= size // 2:
                half = last
        found.append(Passage(meeting_id, first, tuple(lines[first:last]), title))
        if last >= len(lines):
            break
        first = max(first + 1, half)
    return found
