"""Decisions and action items across saved meetings, each with when it was said and the words.

For an assistant (mcp.py), with no model: a meeting's come from one of two places, and which one
is always said.

- Its write-up (**Decisions**, **Action items**; brief.sections). Each is matched to the line of
  the transcript that shares the most of its distinctive words, which gives the time, the speaker
  and the quote. The match is by words alone, so it is a place to look, not proof; an item no
  line shares enough words with is given without one.
- Without a write-up, the transcript: the sentences whose wording sounds like a decision ("we'll
  go with", "we decided") or like someone taking something on or being asked to ("I'll send",
  "can you check"). Questions, conditions and proposals ("should we", "maybe we could") are left
  out rather than passed off as decisions. The wording is English only, and says so.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from . import notefile
from .brief import sections
from .live import MERGE_GAP_SECONDS, MERGE_LINE_CHARS, speaker_label
from .terms import STOPWORDS, question_words, term_hits, words

DECISIONS, ACTIONS = "decisions", "actions"
WRITE_UP, TRANSCRIPT = "write-up", "transcript"

QUOTE_CHARS = 200
# A line stands for a written item when it has at least this share of the item's distinctive
# words, a rare word counting for more than a common one, and at least two of them.
MATCH_SHARE = 0.5
MATCH_WORDS = 2
# From a transcript alone, at most this many lines a meeting: they are guesses.
MAX_GUESSES = 8

_SENTENCE_END = re.compile(r"(?<=[.!?।])\s+")
_TIME = re.compile(r"\s*[\[(](\d{1,2}(?::\d{2}){1,2})[\])]")
_OWNER = re.compile(r"^([^\W\d_][\w.'’-]*(?: [^\W\d_][\w.'’-]*){0,2}):\s+(?=\S)")

_DECIDED = re.compile(
    r"\b(?:we(?:'ve| have)? (?:all )?(?:decided|agreed|settled)"
    r"|(?:it's|that's|it is|that is) (?:decided|agreed|settled|final)"
    r"|(?:the|our|final) decision(?:'s| is| was)"
    r"|(?:we(?:'ll| will|'re going to|'re gonna| are going to)|let's)"
    r" (?:go|stick|stay|proceed) (?:with|ahead)"
    r"|we(?:'re| are) (?:going|sticking|staying|proceeding) (?:with|ahead)"
    r"|(?:let's not|we(?:'re| are) not (?:going to|gonna|doing)|we won't) \w+"
    r"|(?:we(?:'ve| have)? |let's )?(?:ruled|ruling|rule) (?:it |that |this )?out)\b",
    re.IGNORECASE,
)
_DO = (
    r"(?:send|share|write|draft|check|look into|look at|follow up|update|create|make|fix|review"
    r"|set up|schedule|book|investigate|test|deploy|merge|ping|email|call|talk to|speak to"
    r"|prepare|raise|file|open|add|move|get|find|figure out|put together|document|confirm"
    r"|circle back|take|handle|own|finish|ship|push|run|work on)\b"
)
_SOON = r"(?:(?:also|then|just|probably|quickly|definitely|go|ahead|and) ){0,3}"
_TAKEN = re.compile(
    rf"\b(?:I(?:'ll| will|'m going to| am going to) {_SOON}{_DO}"
    r"|I can (?:take|do|handle|own) (?:that|this|it)"
    r"|I(?:'ll| will) have (?:it|that|this))\b",
    re.IGNORECASE,
)
_ASKED = re.compile(
    rf"\b(?:(?:can|could|would|will) you (?:please )?{_SOON}{_DO}|please {_DO}"
    rf"|you(?:'ll need to| need to| should) {_SOON}{_DO})",
    re.IGNORECASE,
)
# "Priya will draft it": of someone, by name.
_OF_SOMEONE = re.compile(
    r"\b(?!(?:I|It|This|That|These|Those|They|We|You|He|She|There|Then|What|Who|Which|Everyone"
    rf"|Nobody|Someone)\b)[A-Z]\w+(?:'ll| will| needs to| is going to) {_SOON}{_DO}"
)
_ACTION_ITEM = re.compile(r"\baction items? (?:is|for|here|on)\b", re.IGNORECASE)
# Said about the call itself, not work to do after it.
_FILLER = re.compile(
    r"\b(?:share (?:my|the) screen|move on|run (?:you |us )?through|get (?:started|going|into)"
    r"|add to that|call it|take (?:a|my|the) (?:minute|second|look|call|step|notes?))\b",
    re.IGNORECASE,
)
# Not said yet, or not meant: a question about it, a condition, a proposal, a denial.
_OPEN = re.compile(
    r"\b(?:if|whether|unless|until|before|when|once) (?:we|you|I)\b"
    r"|\b(?:maybe|perhaps|might|should we|could we|shall we|do we|did we|have we|what if"
    r"|how about|not sure|haven't|hasn't|didn't|I(?:'d| would) (?:suggest|propose)|I propose"
    r"|I think we (?:should|could)|we (?:should|could|can) )",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class Line:
    """A line of the transcript, as get_transcript shows it."""

    text: str
    at: float | None = None  # seconds in; None for text the user has edited
    speaker: str = ""


@dataclass(slots=True)
class Item:
    text: str  # as written up; "" when it is the transcript's own words
    done: bool = False
    owner: str = ""  # only as the write-up names one
    heard: str = ""  # from a transcript: "decided"; "taken on", "asked for" or "mentioned"
    line: Line | None = None
    quote: str = ""

    def as_dict(self) -> dict[str, Any]:
        """Without what it doesn't have."""

        shown: dict[str, Any] = {}
        if self.text:
            shown["text"] = self.text
        if self.owner:
            shown["owner"] = self.owner
        if self.done:
            shown["done"] = True
        if self.heard:
            shown["heard"] = self.heard
        if self.line is not None:
            if self.line.at is not None:
                shown["at"] = clock(self.line.at)
            if self.line.speaker:
                shown["speaker"] = self.line.speaker
            shown["quote"] = self.quote
        return shown


@dataclass(slots=True)
class Outcomes:
    """One meeting's decisions, or its action items."""

    source: str  # WRITE_UP or TRANSCRIPT
    items: list[Item] = field(default_factory=list)
    stale: bool = False  # the transcript was corrected after the write-up was made
    left_out: int = 0  # more lines sounded like one than MAX_GUESSES


def clock(seconds: float) -> str:
    minutes, rest = divmod(max(0, int(seconds)), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02d}:{rest:02d}" if hours else f"{minutes:02d}:{rest:02d}"


def transcript_lines(row: dict[str, Any], metadata: dict[str, Any], voices: Any) -> list[Line]:
    """The transcript's lines with their times and speakers, grouped as format_segments groups
    them, so a time given here is one the transcript shows. Without either once the user has
    edited the text, and for a voice note: its text is the whole of it (as get_transcript)."""

    segments = metadata.get("segments") or []
    if row.get("edited_at") or row.get("mode") != "meeting" or not segments:
        lines = str(row.get("text") or "").splitlines()
        return [Line(" ".join(line.split())) for line in lines if line.strip()]
    lines = []
    last_end = 0.0
    shown = 0  # the length of the line as format_segments writes it
    for segment in segments:
        text = " ".join(str(segment.get("text") or "").split())
        start, end = float(segment["start"]), float(segment["end"])
        label = speaker_label(segment, voices)
        last = lines[-1] if lines else None
        if (
            last is not None
            and label == last.speaker
            and start - last_end <= MERGE_GAP_SECONDS
            and shown < MERGE_LINE_CHARS
        ):
            lines[-1] = Line(f"{last.text} {text}".strip(), last.at, label)
            shown += len(text) + 1
        else:
            lines.append(Line(text, start, label))
            shown = len(f"[{clock(start)}] {label}: " if label else f"[{clock(start)}] ")
            shown += len(text)
        last_end = end
    return [line for line in lines if line.text]


def find(row: dict[str, Any], metadata: dict[str, Any], voices: Any, kind: str) -> Outcomes:
    """The meeting's decisions or action items (``kind``)."""

    lines = transcript_lines(row, metadata, voices)
    summary = str(metadata.get("summary") or "").strip()
    if not summary:
        items = _heard(lines, kind)
        return Outcomes(TRANSCRIPT, items[:MAX_GUESSES], left_out=max(0, len(items) - MAX_GUESSES))
    found = Outcomes(WRITE_UP, stale=notefile.summary_is_stale(row))
    index = _Index(lines)
    for text, done in sections(summary)[kind]:
        text, times = _times(text)
        owner = _OWNER.match(text) if kind == ACTIONS else None
        item = Item(text[owner.end() :] if owner else text, done, owner.group(1) if owner else "")
        item.line = index.near(times, item.text) or index.best(item.text)
        if item.line is not None:
            item.quote = _quote(item.line.text, item.text)
        found.items.append(item)
    return found


# A written-up item's line ------------------------------------------------------------------------


def _times(text: str) -> tuple[str, list[float]]:
    """The item without the times a write-up of a long meeting has in brackets, and those."""

    times = []
    for stamp in _TIME.findall(text):
        seconds = 0
        for part in stamp.split(":"):
            seconds = seconds * 60 + int(part)
        times.append(float(seconds))
    return (_TIME.sub("", text).strip(), times) if times else (text, [])


def _terms(text: str) -> list[str]:
    """An item's distinctive words, with the parts of a name apart: a write-up has "auth-service"
    or "sign-up" where the words heard were "auth service" and "sign up"."""

    terms: dict[str, None] = {}
    for word in question_words(text):
        telling = [part for part in word.parts if len(part) > 1 and part not in STOPWORDS]
        terms.update(dict.fromkeys(telling if len(word.parts) > 1 and telling else [word.key]))
    return list(terms)


class _Index:
    """The lines, and how rare each word is among them."""

    def __init__(self, lines: list[Line]) -> None:
        self.lines = lines
        self.words = [words(line.text) for line in lines]

    def near(self, times: list[float], text: str) -> Line | None:
        """The line a time in the write-up points at, if it has any of the item's words: a
        model can write a time that isn't there."""

        terms = _terms(text)
        for time in times:
            before = [line for line in self.lines if line.at is not None and int(line.at) <= time]
            if before and term_hits(before[-1].text, terms):
                return before[-1]
        return None

    def best(self, text: str) -> Line | None:
        terms = _terms(text)
        if len(terms) < MATCH_WORDS:
            return None
        hits = [set(term_hits(line, terms)) for line in self.words]
        holding = Counter(term for held in hits for term in held)
        weight = {term: math.log(1 + len(self.lines) / (holding[term] or 1)) for term in terms}
        total = sum(weight.values())
        best, best_score = None, 0.0
        for line, held in zip(self.lines, hits, strict=True):
            if len(held) < MATCH_WORDS:
                continue
            score = sum(weight[term] for term in held) / total
            if score < MATCH_SHARE:
                continue
            # Where it was settled rather than raised: worded so, or the last it came up.
            score += 0.1 * bool(_DECIDED.search(line.text))
            if score >= best_score:
                best, best_score = line, score
        return best


def places(items: list[str], lines: Iterable[Any]) -> list[int | None]:
    """For each item of a write-up, the place among ``lines`` (passages.Line) of the one it was
    matched to, as ``find`` matches it; None where none has enough of its words."""

    read = [Line(line.text, line.start, line.speaker) for line in lines]
    index = _Index(read)
    at = {id(line): place for place, line in enumerate(read)}
    found = []
    for item in items:
        text, times = _times(item)
        text = _OWNER.sub("", text)
        found.append(at.get(id(index.near(times, text) or index.best(text))))
    return found


def _quote(line: str, text: str) -> str:
    """The part of the line with the item's words, in its own words, at most QUOTE_CHARS."""

    if len(line) <= QUOTE_CHARS:
        return line
    terms = _terms(text)
    sentences = _SENTENCE_END.split(line)
    held = [len(term_hits(sentence, terms)) for sentence in sentences]
    first = held.index(max(held))
    quote, last = sentences[first], first
    while last + 1 < len(sentences) and len(quote) + len(sentences[last + 1]) < QUOTE_CHARS:
        last += 1
        quote += " " + sentences[last]
    quote = _cut(quote)
    more = last + 1 < len(sentences) and not quote.endswith("…")
    return ("…" if first else "") + quote + ("…" if more else "")


def _cut(text: str) -> str:
    if len(text) <= QUOTE_CHARS:
        return text
    return text[:QUOTE_CHARS].rsplit(" ", 1)[0] + "…"


# A transcript with no write-up -------------------------------------------------------------------


def _heard(lines: Iterable[Line], kind: str) -> list[Item]:
    items = []
    for line in lines:
        for sentence in _SENTENCE_END.split(line.text):
            heard = _sounds_like(sentence.replace("’", "'"), kind)
            if heard:
                items.append(Item("", heard=heard, line=line, quote=_cut(sentence)))
    return items


def _sounds_like(sentence: str, kind: str) -> str:
    asking = sentence.rstrip().endswith("?")
    if _OPEN.search(sentence):
        return ""
    if kind == DECISIONS:
        return "decided" if _DECIDED.search(sentence) and not asking else ""
    if _FILLER.search(sentence):
        return ""
    if _TAKEN.search(sentence) and not asking:
        return "taken on"
    if _ASKED.search(sentence):  # "Can you send it?" is a question, and still asked for
        return "asked for"
    if (_OF_SOMEONE.search(sentence) or _ACTION_ITEM.search(sentence)) and not asking:
        return "mentioned"
    return ""


def load_metadata(row: dict[str, Any]) -> dict[str, Any]:
    try:
        value = json.loads(str(row.get("metadata_json") or "{}"))
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}
