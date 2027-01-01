"""Decisions and action items across saved meetings, each with when it was said and the words.

For an assistant (mcp.py), with no model: a meeting's come from one of two places, and which one
is always said.

- Its write-up (**Decisions**, **Action items**; brief.sections). Each is matched to the line of
  the transcript it rests on, as the window does it (proof.py), which gives the time, the speaker
  and the quote. The match is by words alone, so it is a place to look, not proof; an item whose
  words, numbers and names nobody said is given without one.
- Without a write-up, the transcript: the sentences whose wording sounds like a decision ("we'll
  go with", "we decided") or like someone taking something on or being asked to ("I'll send",
  "can you check"). Questions, conditions and proposals ("should we", "maybe we could") are left
  out rather than passed off as decisions. The wording is English only, and says so.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from . import due, notefile, own_todos, proof
from .brief import sections
from .fixed_lines import text_only
from .live import MERGE_GAP_SECONDS, MERGE_LINE_CHARS, speaker_label
from .terms import question_words, term_hits

DECISIONS, ACTIONS = "decisions", "actions"
WRITE_UP, TRANSCRIPT = "write-up", "transcript"

QUOTE_CHARS = 200
# From a transcript alone, at most this many lines a meeting: they are guesses.
MAX_GUESSES = 8

_SENTENCE_END = re.compile(r"(?<=[.!?।])\s+")
_TIME = re.compile(r"\s*[\[(]\d{1,2}(?::\d{2}){1,2}[\])]")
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
    r"|circle back|take|handle|own|finish|ship|push|run|work on|rename|remove|delete|refactor"
    r"|migrate|change|reply)\b"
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
# "Priya will draft it": of someone, by name. "Prices will change" is of nobody.
_OF_SOMEONE = re.compile(
    r"\b(?!(?:I|It|This|That|These|Those|They|We|You|He|She|There|Then|What|Who|Which|Everyone"
    r"|Everybody|Nobody|Someone|Somebody|Everything|Nothing|Something|Anything|Things)\b)"
    rf"[A-Z]\w+(?:'ll| will| needs to| is going to) {_SOON}(?!change\b){_DO}"
)
_ACTION_ITEM = re.compile(r"\baction items? (?:is|for|here|on)\b", re.IGNORECASE)
# A voice note is the user talking to themselves: what they need to do is theirs to do, where in a
# meeting "I need to" is as often about how things are.
_NOTE_TO_DO = re.compile(
    rf"(?<!do )\bI(?:'ve got| have got| need| have|'ve) to {_SOON}{_DO}"
    rf"|\b(?:remember|don't forget) to {_SOON}{_DO}"
    rf"|^\W*(?:(?:ok|okay|so)\b,? )?to[ -]?do(?:: ?\w|,? {_DO})",
    re.IGNORECASE,
)
_NOTE_DECIDED = re.compile(r"^\W*(?:(?:ok|okay|so)\b,? )?decision: ?\w", re.IGNORECASE)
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
    due: str = ""  # "2026-12-24", where the words of an open to-do name a day, or the user set one
    added: bool = False  # by hand (own_todos.py): neither written up nor a guess
    by: str = ""  # the assistant that added it, when it wasn't the user
    id: str = ""  # of an action item, to tick it by (agent_todos.py)

    def as_dict(self) -> dict[str, Any]:
        """Without what it doesn't have."""

        shown: dict[str, Any] = {"todo": self.id} if self.id else {}
        if self.text:
            shown["text"] = self.text
        if self.owner:
            shown["owner"] = self.owner
        if self.done:
            shown["done"] = True
        if self.due:
            shown["due"] = self.due
        if self.added:
            shown |= {"added_by_assistant": self.by} if self.by else {"added_by_user": True}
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


OWN = "own-"  # begins the id of a to-do added by hand


def todo_id(meeting: Any, text: str) -> str:
    """An action item's id: its meeting and its words, "41-3fa9c2d1". The same for as long as a
    write-up says it in these words; written up anew in others, it is another item."""

    plain = " ".join(text.split()).casefold()
    return f"{meeting}-{hashlib.sha256(plain.encode('utf-8', 'replace')).hexdigest()[:8]}"


def clock(seconds: float) -> str:
    minutes, rest = divmod(max(0, int(seconds)), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02d}:{rest:02d}" if hours else f"{minutes:02d}:{rest:02d}"


def transcript_lines(row: dict[str, Any], metadata: dict[str, Any], voices: Any) -> list[Line]:
    """The transcript's lines with their times and speakers, grouped as format_segments groups
    them, so a time given here is one the transcript shows. Without either where the user
    wrote the text anew (fixed_lines.py), and for a voice note: its text is the whole of it (as
    get_transcript)."""

    segments = metadata.get("segments") or []
    corrected = text_only(row.get("edited_at"), row.get("text"), metadata)
    if corrected or row.get("mode") != "meeting" or not segments:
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
        items = _heard(lines, kind, note=row.get("mode") == "note")
        for item in items if kind == ACTIONS else ():
            item.id = todo_id(row.get("id"), item.quote)
        return Outcomes(TRANSCRIPT, items[:MAX_GUESSES], left_out=max(0, len(items) - MAX_GUESSES))
    found = Outcomes(WRITE_UP, stale=notefile.summary_is_stale(row))
    said = proof.transcript(row, {**metadata, "voices": voices})
    before = proof.first_words(metadata)
    for written, done in sections(summary)[kind]:
        text = _TIME.sub("", written).strip()  # as a write-up of a long meeting has them
        owner = _OWNER.match(text) if kind == ACTIONS else None
        item = Item(text[owner.end() :] if owner else text, done, owner.group(1) if owner else "")
        item.id = todo_id(row.get("id"), written) if kind == ACTIONS else ""
        when = due.of(written, row, metadata)[0] if kind == ACTIONS and not done else None
        if when and not when.week:
            item.due = when.day.isoformat()
        places = proof.rests_on(said, written, before.get(written.strip()), kind=kind).places
        if places:
            main = said.said[places[0].main]
            item.line = _line_of(lines, main)
        if item.line is not None:
            item.quote = _quote(item.line.text, main.text)
        found.items.append(item)
    return found


def added(owned: Iterable[dict[str, Any]], row: dict[str, Any] | None = None) -> list[Item]:
    """The open to-dos the user added by hand (own_todos.rows), of ``row``'s meeting or of none,
    each with the line it was made of."""

    owned = [one for one in owned if not one["done_at"]]
    said = {one["item"]: one["places"][0] for one in own_todos.places(row, owned)} if row else {}
    items = []
    for one in owned:
        owner = _OWNER.match(one["text"])
        item = Item(one["text"][owner.end() :] if owner else one["text"], added=True)
        item.id, item.by = f"{OWN}{one['own']}", one["added_by"] or ""
        item.owner = owner.group(1) if owner else ""
        when = own_todos.due_of(one)
        item.due = when.day.isoformat() if when and not when.week else ""
        if place := said.get(one["text"]):
            first = place["turns"][0]
            item.line = Line(first["text"], place["start"], first["speaker"])
            item.quote = _cut(first["text"])
        items.append(item)
    return items


# A written-up item's line ------------------------------------------------------------------------


def _line_of(lines: list[Line], piece: proof.Piece) -> Line | None:
    """The line of the transcript, as get_transcript shows it, that a sentence is in."""

    if piece.start is not None:
        before = [line for line in lines if line.at is not None and line.at <= piece.start]
        return next((line for line in reversed(before) if line.speaker == piece.speaker), None)
    return next((line for line in lines if piece.text in line.text), None)


def places(items: list[str], lines: Sequence[Any]) -> list[int | None]:
    """For each to-do of a write-up, the place among ``lines`` (passages.Line) of the one it was
    matched to, as ``find`` matches it; None where nothing said is enough like it."""

    said = proof.Transcript(
        [proof.Piece(line.text, line.start, line.end, line.speaker) for line in lines],
        people={line.speaker for line in lines if not proof.UNNAMED.fullmatch(line.speaker)}
        - {"You"},
    )
    found = (said.prove(item, kind=ACTIONS).places for item in items)
    return [places[0].main if places else None for places in found]


def _quote(line: str, sentence: str) -> str:
    """The part of the line around ``sentence``, in its own words, at most QUOTE_CHARS."""

    if len(line) <= QUOTE_CHARS:
        return line
    terms = [word.key for word in question_words(sentence)]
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


def _heard(lines: Iterable[Line], kind: str, *, note: bool = False) -> list[Item]:
    items = []
    for line in lines:
        for sentence in _SENTENCE_END.split(line.text):
            heard = _sounds_like(sentence.replace("’", "'"), kind, note=note)
            if heard:
                items.append(Item("", heard=heard, line=line, quote=_cut(sentence)))
    return items


def _sounds_like(sentence: str, kind: str, *, note: bool = False) -> str:
    """``note``: in a voice note, which has more ways to say it."""

    asking = sentence.rstrip().endswith("?")
    if _OPEN.search(sentence):
        return ""
    if kind == DECISIONS:
        settled = _DECIDED.search(sentence) or (note and _NOTE_DECIDED.search(sentence))
        return "decided" if settled and not asking else ""
    if _FILLER.search(sentence):
        return ""
    if (_TAKEN.search(sentence) or (note and _NOTE_TO_DO.search(sentence))) and not asking:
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
