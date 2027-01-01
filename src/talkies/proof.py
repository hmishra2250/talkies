"""Where each line of a write-up was said: the passage of the transcript it rests on, to be heard.

A model wrote the write-up, and small ones cite badly, so nothing here is asked of a model: a line
is matched to what was said by its words, in our own code. A match that is wrong is worse than none
(a time beside a line looks like a check that was made), so a line has to earn its passage:

- Its distinctive words, a rare one counting for more than a common one, have to stand together in
  a few sentences. Other words for the same thing (synonyms.py) count for less.
- Every number, date and name in it has to be said in that passage or just beside it, however it
  was said ("4 GB", "four gigabytes"; "January 20", "the twentieth"). "10 of 12" isn't proven by
  "nine of the twelve", nor "Leo: send it" by Priya's "I'll send it": who spoke counts as a name.
- A line that puts two moments together may rest on two passages, never on more.

Missing qualifications, opposite predicates and later explicit revisions withhold ``sure``.
These deterministic checks establish passage relevance, not semantic verification. The window
labels uncertain matches "Related passage" and inherited references "Source for original wording".
Anything less than a useful lexical match has no passage at all.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections import OrderedDict
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from functools import lru_cache
from itertools import pairwise
from threading import Lock
from typing import Any

from . import brief
from .fixed_lines import text_only
from .fold import fold
from .live import speaker_label
from .passages import meeting_lines, row_metadata
from .synonyms import others
from .terms import SHORT, STOPWORDS, words

# A passage is a few sentences: long enough for a question and its answer, short enough to hear.
MAX_PIECES = 6
MAX_CHARS = 460
MAX_SECONDS = 45.0
LED_TO_SECONDS = 12.0  # of its speaker's own words, heard before the sentence that says it
# "Just beside it": this many sentences before or after, if no further away than this in time.
NEAR_PIECES = 3
NEAR_SECONDS = 25.0
# The share of a line's words, by what they are worth, that its passage has to hold.
SURE, PROBABLE = 0.6, 0.46
# And where the passage doesn't take on what an action item says, or says no where the line says
# yes, nearly all of them.
ALL = 0.8
# A run of sentences with less than this of a line isn't looked at.
LOOKED_AT = 0.25
# What it has to hold where the write-up itself gives its time.
STAMPED = 0.3
# What two words alone have to hold of a line.
SPARSE = 0.78
# Two words do for "I'll write one page", said by whoever is to do it, at this share.
PROMISED = 0.52
# What a word is worth that is said just beside a passage, not in it.
ASIDE = 0.35
# Two passages hold this much between them, and the second brings this much of it.
TWO, GAIN = 0.7, 0.25
# How many of its words and facts at least: "probably", "sure", and with two passages, each.
FEWEST, ENOUGH = 2, 3
# A sentence more has to bring this much more of the line, or the shorter passage is taken.
LONGER = 0.035

# A name that is only the speaker's is there, and says little of what about them.
BY_THEM = 0.5

JOIN_SECONDS = 4.0
PIECE_CHARS = 240
KEPT = 64  # write-ups whose passages are remembered
REWORDED = "reworded"  # in a meeting's metadata: first_words

_ENDS = re.compile(r"[.?!…।॥。？！][\"'”’)]*$")
_SENTENCE_END = re.compile(r"(?<=[.!?।])(?<!\b[A-Z]\.)(?<!\be\.g\.)(?<!\bi\.e\.)\s+(?=[^\sa-z])")
_BULLET = re.compile(r"^(\s*(?:[-*+•]|\d+[.)])\s+(?:\[[ xX]?\]\s*)?)(.*)$")
_HEADING = re.compile(r"#{1,6} |(\*\*|__)[^*_]+\1:?$")
_LEAD = re.compile(r"^\s*(?:\*\*|__)([^*_]{1,40}?):?(?:\*\*|__):?\s*")
# "Thirty-four paid, and six haven't yet": the no is about the second part alone.
_CLAUSES = re.compile(
    rf"{_SENTENCE_END.pattern}|;\s|,\s(?=(?:and|but|so)\s)"
    r"|\s(?=(?:and|but) (?:I|we|you|he|she|it|they|nobody)\b)"
)
_PARTS = re.compile(r"[,;:–—]\s|\b(?:and|but|although|while|then|so|if)\b", re.IGNORECASE)
_STAMP = re.compile(r"\s*[\[(](\d{1,2}(?::\d{2}){1,2})[\])]")
_QUOTATION = re.compile(r'“([^”]+)”|"([^"]+)"')
_OWNER = re.compile(r"^([^\W\d_][\w.'’-]*(?: [^\W\d_][\w.'’-]*){0,2}):\s+(?=\S)")
# As live.speaker_label writes those nobody has named, or nobody could tell apart.
UNNAMED = re.compile(
    r"(?:them|in the room|(?:speaker|room) \d+|mic"
    r"|(?:overlapping voices|speaker unclear)(?: \((?:call|mic)\))?|)",
    re.IGNORECASE,
)
MAYBE_YOU = ("Mic", "Overlapping voices (mic)", "Speaker unclear (mic)")  # the user, perhaps
_YOU = {"you", "me", "i", "myself"}


def _these(listed: str) -> list[str]:
    return listed.split()


# What write-ups say of any meeting, and what is said in every other sentence of one.
_GENERIC = frozenset(
    _these(
        "agre decid decision discus confirm team plan need ensur follow propos suggest request"
        " want work new current also topic item action step keep use stat includ will mak take get"
        " member participant speaker expres rais explain clarif outlin highlight emphasiz"
        " good great nice fine big small littl lot kind way really right sur easy hard long short"
        " peopl person day part whol few first second next everyon everybod stay remain move start"
        " try question answer number ask"
    )
)
_AGAINST = re.compile(
    r"\b(?:no(?! (?:fewer|more) than)|not|never|none|nothing|nobody|without|stop\w*|cannot"
    r"|cancel\w*|drop\w*|neither"
    r"|remov\w+)\b|n't\b",
    re.IGNORECASE,
)
NO_WORDS: frozenset[str] = frozenset()
_DECIDED = re.compile(
    r"\b(?:decided|agreed|settled|let's|we'll|we will|then|final|it is|go with)\b", re.IGNORECASE
)
_PUT_FORWARD = re.compile(
    r"\b(?:suggest(?:ed|s|ing)?|propos(?:ed|es|ing|al)|maybe|perhaps|might|what if|how about"
    r"|thinking (?:of|about)|not sure|should we|could we|shall we)\b",
    re.IGNORECASE,
)
_SETTLED = re.compile(
    r"\b(?:decided|agreed?|settled|let's|we'll|we will|then[.,]|final|go with|okay|ok|yes|sure|fine"
    r"|do it|it is|good idea|exactly|deal|perfect|done)\b",
    re.IGNORECASE,
)
_WONDERS = re.compile(
    r"\b(?:ask(?:s|ed|ing)?|wonder(?:s|ed|ing)?|wants? to know|not sure|don't know)\b.*"
    r"\b(?:whether|if|who|what|when|how)\b",
    re.IGNORECASE,
)
_YES = re.compile(
    r"\W*(?:(?:well|oh|and|so|then|hm+|i think|i'd say),? )*"
    r"(?:yes|yeah|yep|okay|ok|sure|fine|agreed|right|good|great|perfect|exactly|please|of course"
    r"|absolutely|definitely|makes sense|let's|do|then|we do|we should|we will|we'll|deal|true|i'd"
    r"|works for me|go|take|\w+ it is)\b",
    re.IGNORECASE,
)
_NOT_YET = re.compile(
    r"\b(?:don't know|not yet|not sure|let me (?:look|check|think|see|ask)|leave (?:it|them|that)"
    r"|later|depends|rather not|no|before we|until|unless|(?:I'll|we'll|let me) ask)\b",
    re.IGNORECASE,
)
_WITHOUT = re.compile(r"\b(?:without|no)\s+(?:the |an? |any )?([^\W\d_]+)", re.IGNORECASE)
_OUT = re.compile(r"\b(?:goes|out|cut|skip\w*|leave|gone|rid|instead)\b", re.IGNORECASE)
_HALVES = re.compile(r"[.,;:!?]\s")
_TAKEN = re.compile(r"\b(?:I'll|I will|I can|I'm going to|I am going to|let me)\b", re.IGNORECASE)


_PROMISED = re.compile(
    r"\b(?:I'll|I will|I can|I'm going to|let me|I should|I need to|I still need|I have to"
    r"|we'll|we will|we need|we should|we have to|let's|will|please|needs? to|(?:can|could|would)"
    r" you|you (?:do|take|can|should|need|have)|will do|on it|yes|sure|okay)\b",
    re.IGNORECASE,
)
# What somebody says who takes something on, or was asked to and agrees.
_COMMITS = re.compile(
    r"\b(?:I'll|I will|I can|I could|I'm going to|I am going to|let me|I should|I need to|I have to"
    r"|I must|I want to|I'd|I still|I promise|we'll|we will|we need|we should|we have to|let's"
    r"|I (?:re)?(?:do|take|get|make|send|order|write|bring|call)|leave it to me|on it|will do"
    r"|yes|yeah|sure|okay|ok|of course|gladly|consider it)\b",
    re.IGNORECASE,
)
_ASKED = re.compile(r"\b(?:can|could|will|would) you\b|, you \w+|\bplease\b", re.IGNORECASE)


# Missing a qualifier can change a statement even when its distinctive nouns match.
_QUALIFICATIONS = {
    name: re.compile(pattern, re.I)
    for name, pattern in {
        "condition": (
            r"\b(?:if|unless|pending|provided|until|subject to|depends? on|only after|as long as)\b"
        ),
        # "may" in lower case only: "May" is the month.
        "tentative": (
            r"\b(?:might|(?-i:may)|could|possibly|perhaps|maybe|estimat\w*|assum\w*|not sure)\b"
        ),
        "approximate": r"\b(?:about|roughly|approximately|around|circa)\b",
        "lower": r"\b(?:at least|no fewer than|minimum(?: of)?)\b",
        "upper": r"\b(?:at most|no more than|maximum(?: of)?)\b",
        "below": r"\b(?:fewer than|less than|under)\b",
        "above": r"\b(?:more than|greater than|over)\b",
    }.items()
}
_OPPOSITES = (
    ("resolved", "unresolved"),
    ("healthy", "unhealthy"),
    ("available", "unavailable"),
    ("complete", "incomplete"),
    ("approved", "unapproved"),
    ("valid", "invalid"),
)
_REVISION = re.compile(r"\b(?:final|instead|revis\w*|chang\w*|now|replace\w*|supersed\w*)\b", re.I)
_HISTORICAL = re.compile(
    r"\b(?:original(?:ly)?|initial(?:ly)?|earlier|previous(?:ly)?|was agreed)\b", re.I
)
_CAUSE = re.compile(r"\b(?:caus\w*|because|due to|result(?:ed|s)? (?:in|from))\b", re.I)
_OBLIGATION = re.compile(r"\b(?:must|have to|has to|required to|mandatory)\b", re.I)


def _qualifications(text: str) -> frozenset[str]:
    return frozenset(name for name, pattern in _QUALIFICATIONS.items() if pattern.search(text))


# What was said -----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Piece:
    """A sentence or so of one speaker. No times once the transcript was corrected."""

    text: str
    start: float | None = None
    end: float | None = None
    speaker: str = ""


@dataclass(frozen=True, slots=True)
class Place:
    """A passage a line rests on: its sentences, by who said them, one after the other."""

    turns: tuple[Piece, ...]
    speaker: str = ""  # whose words carry it
    main: int = 0  # the sentence that holds the most of the line, by its place among the pieces
    at: float | None = None  # when that one was said

    @property
    def start(self) -> float | None:
        return self.turns[0].start

    @property
    def end(self) -> float | None:
        return self.turns[-1].end

    @property
    def text(self) -> str:
        return " ".join(turn.text for turn in self.turns)


@dataclass(frozen=True, slots=True)
class Proof:
    places: tuple[Place, ...] = ()
    sure: bool = False
    original: bool = False  # retained for the wording before a substantive user edit


NONE = Proof()


@dataclass(frozen=True, slots=True)
class Written:
    """A line of a write-up, or a sentence of one: ``raw`` is it as written, so the ``raw``s of
    one ``line`` one after the other are all of that line behind its bullet."""

    line: int
    raw: str
    item: str = ""  # as brief.py names it, if it is a decision or an action item
    proof: Proof = NONE
    yours: bool = False  # the user wrote it, not the model (corrections.py)


def pieces(row: dict[str, Any], metadata: dict[str, Any]) -> list[Piece]:
    """What was said, in sentences. Each with its own time where the time of every word was kept,
    else the time of the line it is in."""

    segments = metadata.get("segments")
    voices = metadata.get("voices") if isinstance(metadata.get("voices"), dict) else None
    corrected = text_only(row.get("edited_at"), row.get("text"), metadata)
    if row.get("mode") == "meeting" and not corrected and isinstance(segments, list):
        found = _timed(segments, voices)
        if found:
            return found
    return [Piece(line.text) for line in meeting_lines(row, {})]


def _timed(segments: list[Any], voices: dict[str, Any] | None) -> list[Piece]:
    found: list[Piece] = []
    for segment in segments:
        if not isinstance(segment, dict):
            continue
        spoken = str(segment.get("text") or "").split()
        if not spoken:
            continue
        try:
            start, end = float(segment["start"]), float(segment["end"])
            at = [float(moment) for moment in segment.get("words") or []]
        except (KeyError, TypeError, ValueError):
            return []
        who = speaker_label(segment, voices)
        cuts = [0]
        if len(at) == len(spoken):
            cuts += [i + 1 for i, word in enumerate(spoken[:-1]) if _ENDS.search(word)]
        for first, last in zip(cuts, [*cuts[1:], len(spoken)], strict=True):
            piece = Piece(
                " ".join(spoken[first:last]),
                at[first] if first else start,
                at[last] if last < len(spoken) else end,
                who,
            )
            before = found[-1] if found else None
            if (
                before is not None
                and before.speaker == who
                and not _ENDS.search(before.text)
                and (piece.start or 0) - (before.end or 0) <= JOIN_SECONDS
                and len(before.text) + len(piece.text) < PIECE_CHARS
            ):
                found[-1] = Piece(f"{before.text} {piece.text}", before.start, piece.end, who)
            else:
                found.append(piece)
    return found


# Numbers, dates and names ------------------------------------------------------------------------

_TOKEN = re.compile(r"\d+(?:[.,:]\d+)*|[^\W\d_]+(?:['’][^\W\d_]+)?")
_ONES = {
    word: value
    for value, word in enumerate(
        _these(
            "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen"
            " fifteen sixteen seventeen eighteen nineteen"
        )
    )
}
_ORDINALS = {
    word: value
    for value, word in enumerate(
        _these(
            "third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth"
            " fourteenth fifteenth sixteenth seventeenth eighteenth nineteenth twentieth"
        ),
        start=3,
    )
} | {"thirtieth": 30}
_AFTER_TENS = {"first": 1, "second": 2, **{word: n for word, n in _ORDINALS.items() if n < 10}}
_TENS = {
    word: 10 * value
    for value, word in enumerate(
        _these("twenty thirty forty fifty sixty seventy eighty ninety"), start=2
    )
}
_SCALES = {
    **{"thousand": 1e3, "k": 1e3, "lakh": 1e5, "lakhs": 1e5, "crore": 1e7, "crores": 1e7},
    **{"million": 1e6, "m": 1e6, "mn": 1e6, "billion": 1e9, "bn": 1e9},
}
_OFTEN = {"once", "twice", "times", "hundred", "euros", "dollars", "days", "hours"}
_PERIODS = {"day", "week", "month", "quarter", "year"}
_EACH = {"a", "an", "each", "every", "per"}
_EACH_TOO = {
    "daily": "each day",
    "weekly": "each week",
    "monthly": "each month",
    "quarterly": "each quarter",
    "yearly": "each year",
}
_JOINS = {"and", "or", "to", "until", "till", "through"}
_MONTHS = "january february march april may june july august september october november december"
_DAYS = "monday tuesday wednesday thursday friday saturday sunday"
_DATES = {
    **{name: name for name in (*_MONTHS.split(), *_DAYS.split(), "tomorrow", "yesterday")},
    **{name[:3]: name for name in (*_MONTHS.split(), *_DAYS.split())},
    **{f"{name}s": name for name in _DAYS.split()},
    **{"sept": "september", "tues": "tuesday", "thurs": "thursday", "tonight": "tonight"},
    **{name: name for name in ("christmas", "spring", "summer", "autumn", "winter")},
}
# In small letters these are other words: "it may", "march on", "sat down", "the sun".
_ALSO_WORDS = {"may", "march", "mar", "sat", "sun", "mon", "wed", "dec", "jan", "sep"}
_DAY_NAMES = frozenset(_DATES.values())
_FILLERS = {"th", "st", "nd", "rd", "of", "the", "more", "extra", "additional", "on"}
_SMALL = {"on", "in", "the", "at", "by", "for"}
_ENDINGS = (["th"], ["st"], ["nd"], ["rd"])
_UNITS = {
    written: unit
    for unit, ways in {
        "gb": "gb gig gigs gigabyte gigabytes",
        "mb": "mb meg megs megabyte megabytes",
        "ms": "ms millisecond milliseconds",
        "second": "sec secs second seconds",
        "minute": "min mins minute minutes",
        "hour": "h hr hrs hour hours",
        "month": "month months mo",
        "km": "km kilometre kilometres kilometer kilometers",
        "kg": "kg kilo kilos kilogram kilograms",
        "euro": "euro euros eur",
        "dollar": "dollar dollars usd bucks",
        "clock": "am pm o'clock clock",
    }.items()
    for written in ways.split()
}
_QUARTERS = {"first": "q1", "second": "q2", "third": "q3", "fourth": "q4", "last": "q4"}


@dataclass(slots=True)
class _Facts:
    """The numbers and dates of a text, each number with the words it counts."""

    numbers: set[float] = field(default_factory=set)
    # Written as a word, "one" is as often no number: "one of them", "that one".
    one: bool = False
    dates: set[str] = field(default_factory=set)
    # Those said as a day or a place in a row: "the fourteenth" is not fourteen of anything.
    ordinals: set[float] = field(default_factory=set)
    cardinals: set[float] = field(default_factory=set)
    of: set[tuple[float, str]] = field(default_factory=set)  # (4, "week"), (20, "january")

    def holds(self, number: float, claim: _Facts, terms: Iterable[str]) -> bool:
        """Whether a number of ``claim`` is this one's too: as many of the same thing, of
        something else the line speaks of, or of nothing named."""

        if number == 1 and self.one:
            return True
        if number not in self.numbers:
            return False
        counts = {what for one, what in claim.of if one == number}
        dated = number in claim.ordinals or any(what in _DAY_NAMES for what in counts)
        if number not in self.cardinals and not dated and counts:
            return False
        here = {what for one, what in self.of if one == number}
        named = {*counts, *terms, *(way[0] for what in counts for way in others((what,)))}
        return not counts or not here or bool(named & here) or dated


_COUNTS = frozenset(
    [
        *_ONES,
        *_ORDINALS,
        *_TENS,
        *_DATES,
        *_SCALES,
        "quarter",
        "dozen",
        "hundred",
        "each",
        "every",
        "once",
        "twice",
        "daily",
        "weekly",
        "monthly",
        "quarterly",
        "yearly",
    ]
)
_LETTERS = re.compile(r"\d|[^\W\d_]+")


_MONTH_NAMES = frozenset(_MONTHS.split())


@lru_cache(maxsize=30_000)
def _facts(text: str) -> _Facts:
    if not any(  # as in most of what is said
        word in _COUNTS or word.isdigit() for word in _LETTERS.findall(text.casefold())
    ):
        return _Facts()
    tokens = _TOKEN.findall(text.replace("%", " percent"))
    low = [token.casefold().replace("’", "'") for token in tokens]
    found = _Facts()
    spots: list[tuple[int, int, float]] = []  # (its first token, the one after its last, value)
    at = 0
    while at < len(low):
        word = low[at]
        if _ruled_out(low, at):
            at += 1 if word in _DATES else _number(low, at)[1] - at
            continue
        if word == "q" and at + 1 < len(low) and low[at + 1] in {"1", "2", "3", "4"}:
            found.dates.add(f"q{low[at + 1]}")
            at += 2
            continue
        if word in _QUARTERS and low[at + 1 : at + 2] == ["quarter"]:
            found.dates.add(_QUARTERS[word])
            at += 2
            continue
        if word in _DATES and (word not in _ALSO_WORDS or tokens[at][0].isupper()):
            found.dates.add(_DATES[word])
        value, after = _number(low, at)
        if value is None:
            at += 1
            continue
        if word == "one" and after == at + 1:
            found.one = True
        else:
            found.numbers.update(value)
            spots += [(at, after, one) for one in value]
        at = after
    for first, after, value in spots:
        ordinal = (
            low[after - 1] in _ORDINALS
            or low[after - 1] in _AFTER_TENS
            or low[after : after + 1] in _ENDINGS
        )
        (found.ordinals if ordinal else found.cardinals).add(value)
        following = [word for word in low[after : after + 3] if word not in _FILLERS]
        before = [word for word in low[max(0, first - 3) : first] if word not in _FILLERS]
        if before and _DATES.get(before[-1]):
            found.of.add((value, _DATES[before[-1]]))
        if following and _DATES.get(following[0]):
            found.of.add((value, _DATES[following[0]]))
        elif following and (following[0] in _UNITS or _tells(_key(following[0]), following[0])):
            found.of.add((value, _UNITS.get(following[0]) or _key(following[0])))
    for at, word in enumerate(low):
        if word in _EACH:
            unit = next((one for one in low[at + 1 : at + 3] if one != "single"), "")
            before = low[at - 1] if at else ""
            often = before in _OFTEN or before[:1].isdigit() or _number(low, at - 1)[0] is not None
            if unit in _PERIODS and (word not in {"a", "an"} or (at and often)):
                found.dates.add(f"each {unit}")
        elif word in _EACH_TOO:
            found.dates.add(_EACH_TOO[word])
    for (_first, after, one), (first, _after, other) in pairwise(spots):
        # "The sixth and seventh of June": both are of June.
        between = [word for word in low[after:first] if word != "the"]
        if between == ["of"]:
            found.of.add((one, f"of {other:g}"))
        if first > after and len(between) == 1 and between[0] in _JOINS:
            for a, b in ((one, other), (other, one)):
                found.of |= {
                    (b, what) for value, what in found.of if value == a and what in _MONTH_NAMES
                }
    return found


def _ruled_out(low: list[str], at: int) -> bool:
    """Whether a day or a number is named only to say that it isn't that one: "Wednesdays, not
    Thursdays", "I can't on the ninth"."""

    if low[at] not in _DATES and _number(low, at)[0] is None:
        return False
    before = next((word for word in reversed(low[:at]) if word not in _SMALL), "")
    return before in {"not", "nor", "neither"} or before.endswith("n't")


def _number(low: list[str], at: int) -> tuple[list[float] | None, int]:
    """The number that begins at a token, however it is written, and where it ends. A time is two
    of them, and a year said in two halves is each of them and the whole."""

    word = low[at]
    after = at + 1
    if word[0].isdigit():
        if ":" in word:
            hour, *rest = (float(part) for part in re.split(r"[:.,]", word))
            return [hour, *(minute for minute in rest if minute)], after
        plain = re.sub(r",(?=\d{3}(?:\D|$))", "", word).replace(",", ".")
        parts = plain.split(".")
        value = float(".".join(parts[:2]))
        if after < len(low) and low[after] in _SCALES:
            value, after = value * _SCALES[low[after]], after + 1
        return [value], after
    if word in _ORDINALS:
        return [float(_ORDINALS[word])], after
    if word in {"a", "an"} and low[after : after + 1] in (["hundred"], ["thousand"], ["million"]):
        value, after = _spoken(["one", *low[after : after + 8]])
        return [value], at + after
    if word == "dozen":
        return [12.0], after
    if word not in _ONES and word not in _TENS:
        return None, after
    value, taken = _spoken(low[at : at + 10])
    after = at + taken
    if low[after : after + 1] == ["point"] and low[after + 1 : after + 2]:
        digit = low[after + 1]
        if digit in _ONES or digit.isdigit():
            return [float(f"{value:g}.{_ONES.get(digit, digit)}")], after + 2
    if value in _TENS.values() and low[after : after + 1] and low[after] in _AFTER_TENS:
        return [value + _AFTER_TENS[low[after]]], after + 1  # twenty first
    if 10 < value < 100 and low[after : after + 1] and low[after] in {**_ONES, **_TENS}:
        half, more = _spoken(low[after : after + 3])
        if 10 <= half < 100:
            return [value, half, value * 100 + half], after + more
    return [value], after


def _spoken(low: list[str]) -> tuple[float, int]:
    total = group = 0.0
    last = ""
    at = 0
    while at < len(low):
        word = low[at]
        if word in _ONES:
            tens = group % 100
            if last and not (
                last in {"hundred", "and", *_SCALES} or (tens >= 20 and tens % 10 == 0)
            ):
                break
            if last in _TENS and not 0 < _ONES[word] < 10:
                break
            group += _ONES[word]
        elif word in _TENS:
            if last and last not in {"hundred", "and", *_SCALES}:
                break
            group += _TENS[word]
        elif word == "hundred" and last and group:
            group *= 100
        elif word in _SCALES and last and group and len(word) > 2:
            total, group = total + group * _SCALES[word], 0.0
        elif word == "and" and last in {"hundred", "thousand"} and low[at + 1 : at + 2]:
            if low[at + 1] not in _ONES and low[at + 1] not in _TENS:
                break
        else:
            break
        last = word
        at += 1
    return total + group, max(1, at)


@lru_cache(maxsize=20_000)
def _key(word: str) -> str:
    found = words(word)
    return found[0].key if found else fold(word)


def _bounds(text: str) -> dict[float, frozenset[str]]:
    """Qualifiers belong to their number, not every quantity in the sentence."""

    tokens = [part.casefold() for part in _TOKEN.findall(text)]
    found = {}
    at = 0
    while at < len(tokens):
        numbers, after = _number(tokens, at)
        if numbers:
            qualifiers = _qualifications(" ".join(tokens[max(0, at - 3) : at])) - {
                "condition",
                "tentative",
            }
            # "No more than" and "no fewer than" have inclusive boundaries.
            if "upper" in qualifiers:
                qualifiers -= {"above"}
            if "lower" in qualifiers:
                qualifiers -= {"below"}
            for number in numbers:
                found[number] = qualifiers
        at = after
    return found


def _conditions(text: str) -> frozenset[tuple[str, tuple[str, ...]]]:
    clauses = re.findall(
        r"\b(if and only if|only if|if|unless|pending|provided(?: that)?|until|subject to"
        r"|depends? on|only after|as long as)\s+([^,;.!?]+)",
        text,
        re.I,
    )
    return frozenset(
        (" ".join(operator.casefold().split()), tuple(word.key for word in words(clause)))
        for operator, clause in clauses
    )


def _named(text: str, people: frozenset[str]) -> dict[str, str]:
    """The names in a line, as compared: people of the meeting, and what is written with a capital
    where a sentence doesn't begin. Each with the word as written."""

    found: dict[str, str] = {}
    listed = [(match.group(), match.start()) for match in re.finditer(r"[^\W_][\w'’]*", text)]
    long = [word for word, _at in listed if len(word) > 3 and word[0].isalpha()]
    # "Launch Date Confirmed For The Beta": capitals that say nothing.
    titled = len(long) >= 3 and sum(word[0].isupper() for word in long) > 0.7 * len(long)
    for word, at in listed:
        plain = fold(re.sub(r"['’]s?$", "", word))
        if not word[0].isupper() or plain in STOPWORDS or plain in {"i", "q", *_DATES, *_UNITS}:
            continue
        if "'" in word[:-2] or "’" in word[:-2] or plain[1:].isdigit() or len(plain) < 2:
            continue  # I'll, Q3
        begins = not text[:at].strip() or bool(re.search(r"[.?!:;–—]\s*[\"“(]*$", text[:at]))
        shouted = len(word) > 1 and word.isupper()
        if plain in people or shouted or not (begins or titled):
            found[_key(plain)] = plain
    return found


# Matching ----------------------------------------------------------------------------------------


@dataclass(slots=True)
class _Claim:
    """A line of the write-up, as it is looked for."""

    terms: dict[str, float]  # what each word is worth
    facts: _Facts
    names: dict[str, str]
    owner: str  # as compared: "priya", "you" or ""
    against: bool
    pairs: set[tuple[str, str]]
    times: list[float]
    denied: frozenset[str]  # what it says there is none of: "without fish"
    common: frozenset[str]  # those of its words that say little by themselves
    text: str
    kind: str
    parts: bool  # says two things: "the date stays, and Ines shows the screens"

    @property
    def size(self) -> int:
        return len(self.terms) + self.hard

    @property
    def hard(self) -> int:
        return len(self.facts.numbers) + len(self.facts.dates) + len(self.names)


@dataclass(slots=True)
class _Window:
    first: int
    last: int

    @property
    def fit(self) -> float:
        """What it holds of the line, less for words that stand far apart."""

        return self.share - LONGER * (self.last - self.first)

    score: float = 0.0
    share: float = 0.0
    held: frozenset[Any] = frozenset()  # what of the line is in it, as good as said
    missing: frozenset[Any] = frozenset()
    beside: bool = False  # a fact stands just beside it
    answer: int = 0  # the last sentence, or the one after it that answers it
    wrong: bool = False  # it gives another number, or another "once a ..." than the line
    stamped: bool = False  # the write-up itself gives this moment
    promised: bool = True  # somebody takes it on there, or is asked to: for an action item
    unsure: bool = False  # a name nobody can check: the voice there has none


class Transcript:
    """What was said, ready to look lines up in."""

    def __init__(self, said: Sequence[Piece], *, people: Iterable[str] = (), you: str = "") -> None:
        self.said = said
        # The first names and surnames of everybody the meeting names.
        self.people = frozenset(
            part for name in people for part in fold(name).split() if len(part) > 1
        )
        self.you = frozenset(fold(you).split())
        self.keys: list[frozenset[str]] = []
        self.pairs: list[frozenset[tuple[str, str]]] = []
        self.facts: list[_Facts] = []
        self.where: dict[str, list[int]] = {}
        for at, piece in enumerate(said):
            keys, pairs = _keys(piece.text)
            self.keys.append(keys)
            self.pairs.append(pairs)
            self.facts.append(_facts(piece.text))
            for key in keys:
                self.where.setdefault(key, []).append(at)
        self.counting = [
            at for at, one in enumerate(self.facts) if one.numbers or one.dates or one.one
        ]
        # What a number, a date or a name of a line is worth.
        self.hard = max(math.log(1 + len(said)) * 0.8, 0.5)
        self.speakers = [frozenset(fold(piece.speaker).split()) for piece in said]
        # Whether everybody but the user is one voice nobody has named.
        voices = {piece.speaker for piece in said} - {"You"}
        self.nameless = len(voices) == 1 and all(map(UNNAMED.fullmatch, voices))
        self._ways: dict[str, dict[int, float]] = {}
        self._naming_of: dict[str, set[int]] = {}
        self._starts: dict[str, list[str]] = {}
        for key in self.where:
            self._starts.setdefault(key[:4], []).append(key)

    def prove(self, text: str, *, kind: str = "") -> Proof:
        """Where a line of a write-up was said. ``kind``: "decisions" or "actions" where it is one
        of those: of two places as good, the one where it was settled or promised."""

        if kind == "review":
            return self._review_quote(text)
        claim = self._claim(text, kind)
        if claim is None:
            return NONE
        windows = self._windows(claim, kind)
        whole = [one for one in windows if not one.missing and self._enough(one, claim)]
        if whole:
            best = max(whole, key=lambda one: (round(one.score, 3), one.first))
            if best.share >= SURE or not (two := self._two(claim, windows)):
                return Proof((self._place(best, claim),), self._sure([best], claim))
            return self._both(two, claim)
        two = self._two(claim, windows)
        return self._both(two, claim) if two else NONE

    def _review_quote(self, text: str) -> Proof:
        """Locate an uncertain quotation, excluding the writer's instruction to check it.

        A timestamp is no evidence. Only a distinctive, exact token sequence earns a passage,
        which remains uncertain because finding the words cannot confirm their transcription.
        """

        # A provider may put its explanation before or after the quotation. Never
        # choose arbitrarily between different quotations in the same bullet.
        matches = _QUOTATION.findall(text)
        if len(matches) != 1:
            return NONE
        curly, straight = matches[0]
        quote = curly or straight
        tokens = _claims(quote)
        claim = self._claim(quote, "")
        if (
            len(tokens) < 6
            or re.search(r"\.{3}|…", quote)
            or claim is None
            or len(claim.terms.keys() - _GENERIC) < ENOUGH
        ):
            return NONE
        # Keep each token's sentence so a quote spanning adjacent sentences stays playable.
        spoken: list[str] = []
        where: list[int] = []
        for at, piece in enumerate(self.said):
            parts = _claims(piece.text)
            spoken.extend(parts)
            where.extend([at] * len(parts))
        found: dict[tuple[int, int], Place] = {}
        for at in _matches(spoken, tokens):
            first, last = where[at], where[at + len(tokens) - 1]
            turns = tuple(self.said[first : last + 1])
            if (
                len(turns) > MAX_PIECES
                or sum(len(turn.text) for turn in turns) > MAX_CHARS
                or len({turn.speaker for turn in turns}) > 1
                or (
                    turns[0].start is not None
                    and turns[-1].end is not None
                    and turns[-1].end - turns[0].start > MAX_SECONDS
                )
            ):
                continue
            found[first, last] = Place(turns, turns[0].speaker, at=turns[0].start)
        # Repeated wording has no unambiguous source even if the writer supplied a time.
        return Proof(tuple(found.values())) if len(found) == 1 else NONE

    def _both(self, two: list[_Window], claim: _Claim) -> Proof:
        two.sort(key=lambda one: one.first)
        return Proof(tuple(self._place(one, claim) for one in two), self._sure(two, claim))

    def _claim(self, text: str, kind: str) -> _Claim | None:
        times = [_seconds(stamp) for stamp in _STAMP.findall(text)]
        text = _LEAD.sub(_lead, _STAMP.sub("", text))
        text = re.sub(r"\*\*|__|`", "", text).strip()
        owner = ""
        if named := _OWNER.match(text):
            label = fold(named.group(1))
            if label in _YOU or set(label.split()) & (self.people | self.you):
                owner = "you" if label in _YOU or set(label.split()) <= self.you else label
                text = text[named.end() :]
            elif kind == "actions" and brief.is_name(named.group(1)):
                owner, text = label, text[named.end() :]
        facts = _facts(text)
        names = _named(text, self.people)
        for name in [key for key, plain in names.items() if plain in self.you]:
            del names[name]
        terms: dict[str, float] = {}
        for word in words(text):
            parts = [part for part in word.parts if len(part) > 1 and part not in STOPWORDS]
            for key in parts if len(word.parts) > 1 else [word.key]:
                if key in names or not _tells(key, word.plain if len(word.parts) == 1 else key):
                    continue
                terms[key] = self._worth(key)
        if len(terms) + len(names) + len(facts.numbers) + len(facts.dates) < FEWEST:
            return None
        _all, pairs = _keys(text)
        telling = terms.keys() - _GENERIC
        # "We decided to stream it" has nothing better to go by.
        common = _GENERIC if len(telling) + len(names) + len(facts.numbers) >= FEWEST else NO_WORDS
        return _Claim(
            terms,
            facts,
            names,
            owner,
            bool(_AGAINST.search(_plain(text))),
            set(pairs),
            times,
            frozenset(
                key
                for ruled in _WITHOUT.findall(_plain(text))
                for key in _keys(ruled)[0]
                if key in terms and key not in common
            ),
            common,
            text,
            kind,
            bool(_PARTS.search(text)),
        )

    def _worth(self, key: str) -> float:
        """A word few sentences hold tells more than one that many do. One that nobody said is the
        write-up's own, and counts against a passage, though less than a missing name does."""

        held = len(self.where.get(key, ()))
        most = math.log(1 + len(self.said))
        worth = math.log(1 + len(self.said) / held) if held else 0.75 * most
        worth = max(worth, 0.25 * most)
        return worth * (0.3 if key in _GENERIC else 1.0)

    def _holding(self, key: str) -> dict[int, float]:
        """The sentences that hold a word, or another for the same: 1 is the word itself."""

        if key in self._ways:
            return self._ways[key]
        found: dict[int, float] = {}

        def add(places: Iterable[int], credit: float) -> None:
            for at in places:
                found[at] = max(found.get(at, 0.0), credit)

        add(self.where.get(key, ()), 1.0)
        if len(key) >= 4:
            for other in self._starts.get(key[:4], ()):
                # "auth" and "authentication", "onboard" and "onboarding"; not "contract" and
                # "contrast".
                if other != key and (other.startswith(key) or key.startswith(other)):
                    add(self.where[other], 0.9)
        for way, same in others((key,)).items():
            if len(way) == 1:
                add(self.where.get(way[0], ()), 0.9 if same else 0.45)
            elif same:
                add(self._saying(way), 0.9)
        self._ways[key] = found
        return found

    def _saying(self, way: tuple[str, ...]) -> list[int]:
        return [
            at
            for at in self.where.get(way[0], ())
            if all(part in self.keys[at] for part in way[1:])
        ]

    def _named_in(self, key: str, plain: str) -> dict[int, float]:
        """The sentences that say a name, or are said by who has it."""

        found = {at: BY_THEM for at, who in enumerate(self.speakers) if plain in who}
        for at, credit in self._holding(key).items():
            if credit >= 0.9:
                found[at] = 1.0
        if not found and len(plain) >= 4:  # as the recogniser heard it: "Pria", "Kubernetis"
            for other, places in self.where.items():
                if _heard_as(plain, other):
                    found.update(dict.fromkeys(places, 0.9))
        if not found and 2 < len(plain) < 6:  # SSO, said "single sign-on"
            for at, piece in enumerate(self.said):
                spoken = re.findall(r"[^\W\d_]+", fold(piece.text))
                if plain in "".join(word[0] for word in spoken):
                    found[at] = 0.9
        return found

    def _windows(self, claim: _Claim, kind: str) -> list[_Window]:
        """Every run of sentences that begins and ends with something of the line, and holds
        enough of it to be looked at closely."""

        credit, weight = self._credit(claim)
        facts = [key for key in credit if key not in claim.terms]
        total = sum(weight.values())
        places = sorted({at for held in credit.values() for at in held})
        here = {
            at: [(key, credit[key][at]) for key in credit if at in credit[key]] for at in places
        }
        found = []
        for place, first in enumerate(places):
            best: dict[Any, float] = {}
            got = 0.0
            for last in places[place : place + MAX_PIECES]:
                if last - first >= MAX_PIECES or (last > first and self._long(first, last)):
                    break
                for key, held in here[last]:
                    if held > best.get(key, 0.0):
                        got += weight[key] * (held - best.get(key, 0.0))
                        best[key] = held
                rest = [key for key in facts if key not in best]
                if (got + 0.5 * sum(weight[key] for key in rest)) / total < LOOKED_AT:
                    continue
                solid = frozenset(key for key, held in best.items() if held >= 0.9) - claim.common
                stamped = self._stamped(claim, first, last)
                if len(solid) < (1 if stamped else FEWEST):
                    continue
                window = _Window(first, last, held=solid, stamped=stamped)
                near = [key for key in rest if self._beside(credit[key], first, last)]
                window.beside = bool(near)
                # "I'll write one page on how it will work": what "it" is was said just before.
                about = [
                    key
                    for key in claim.terms
                    if key not in best and self._beside(credit[key], first, last)
                ]
                aside = 0.5 * sum(weight[key] for key in near) + ASIDE * sum(
                    weight[key] for key in about
                )
                window.share = (got + aside) / total
                self._check(window, claim, kind, [key for key in rest if key not in near])
                window.score = window.fit + self._settled(claim, kind, first, last)
                found.append(window)
        return found

    def _credit(self, claim: _Claim) -> tuple[dict[Any, dict[int, float]], dict[Any, float]]:
        """For each word, number, date and name of the line, the sentences that hold it, and what
        it is worth."""

        credit: dict[Any, dict[int, float]] = {key: self._holding(key) for key in claim.terms}
        weight: dict[Any, float] = dict(claim.terms)
        telling = [key for key in claim.terms if key not in claim.common]
        for number in claim.facts.numbers:
            credit[number] = {
                at: 1.0
                for at in self.counting
                if self.facts[at].holds(number, claim.facts, claim.terms)
            }
        for date in claim.facts.dates:
            credit[date, "date"] = {at: 1.0 for at in self.counting if date in self.facts[at].dates}
        for key, plain in claim.names.items():
            credit[key, "name"] = {
                at: how
                for at, how in self._named_in(key, plain).items()
                # Said by them, but about something else, it isn't about them.
                if how > BY_THEM
                or any(at in credit[term] for term in telling)
                or any(self._spoken_to(near, credit, telling) for near in (at - 1, at + 1))
            }
        for key in credit:
            weight.setdefault(key, self.hard)
        return credit, weight

    def _spoken_to(self, at: int, credit: dict[Any, dict[int, float]], telling: list[str]) -> bool:
        """Whether a sentence of the line is said to somebody: "I'll send you the numbers"."""

        if not 0 <= at < len(self.said) or not any(at in credit[term] for term in telling):
            return False
        return re.search(r"\byou\b", self.said[at].text, re.IGNORECASE) is not None

    def _beside(self, places: Iterable[int], first: int, last: int) -> bool:
        reach = range(first - NEAR_PIECES, last + NEAR_PIECES + 1)
        return any(at in reach and self._near(at, first, last) for at in places)

    def _check(self, window: _Window, claim: _Claim, kind: str, missing: list[Any]) -> None:
        """What speaks against a passage: a fact it lacks or gives to something else, somebody
        else who takes it on, a decision only put forward."""

        first, last = window.first, window.last
        names = {key for key in missing if isinstance(key, tuple) and key[1] == "name"}
        if names and self.nameless and self._to_them(first, last):
            # "I'll send you the guide", to the one other voice, which has no name yet.
            window.unsure = True
        elif self._unnamed(first, last):
            names = {key for key in names if claim.names[key[0]] in self.people}
            window.unsure = bool(names)
        else:
            names = set()
        against = [key for key in missing if key not in names]
        contradicted = self._contradicted(claim, first, last)
        against += contradicted
        window.wrong = bool(contradicted)
        against += [("denied", key) for key in claim.denied if not self._denied(key, first, last)]
        against += self._astray(claim, window)
        # What was asked isn't settled before it is answered: the answer is heard too.
        window.answer = self._answered(last)
        if claim.owner:
            window.answer = self._taken_up(claim, first, window.answer)
        if claim.owner and not self._by(claim, first, window.answer):
            if (
                self._maybe_you(claim, first, window.answer)
                if claim.owner == "you"
                else self._unnamed(first, last)
            ):
                window.unsure = True
            else:
                against.append(("owner", claim.owner))
        if kind == "actions":
            window.promised = any(
                _PROMISED.search(_plain(self.said[at].text))
                for at in range(first, window.answer + 1)
            )
        if self._open(claim, first, window.answer):
            if kind == "decisions":
                against.append("settled")
            window.unsure = window.unsure or kind == ""
        window.missing = frozenset(against)

    def _qualified(self, claim: _Claim, first: int, last: int, kind: str) -> bool:
        """Keep related passages without validating omitted qualifiers or superseded decisions.

        Only sentences sharing the claim's subject count. A later mention alone does not
        revise an earlier decision, and an explicitly historical claim keeps its old source.
        """

        telling = claim.terms.keys() - claim.common
        qualification = _qualifications(claim.text)
        conditions, bounds = _conditions(claim.text), _bounds(claim.text)
        claim_order = _claims(claim.text)
        claimed = _keys(claim.text)[0]
        for at in range(first, len(self.said)):
            later = at > last
            if later and (kind not in {"decisions", "actions"} or _HISTORICAL.search(claim.text)):
                break
            for sentence in _SENTENCE_END.split(_plain(self.said[at].text)):
                keys = _keys(sentence)[0]
                overlap = telling & keys
                if len(overlap) < 2 or (later and len(overlap) < 0.7 * len(telling)):
                    continue
                facts = _facts(sentence)
                if (
                    at > first
                    and _REVISION.search(sentence)
                    and (
                        (
                            claim.facts.numbers
                            and facts.numbers
                            and not claim.facts.numbers <= facts.numbers
                        )
                        or (
                            claim.facts.dates
                            and facts.dates
                            and not claim.facts.dates <= facts.dates
                        )
                    )
                ):
                    return True
                if later:
                    if _AGAINST.search(sentence) and not claim.against:
                        return True
                    continue
                if (_qualifications(sentence) - qualification) & {"condition", "tentative"}:
                    return True
                source_order = _claims(sentence)
                if source_order != claim_order and sorted(source_order) == sorted(claim_order):
                    return True
                if _OBLIGATION.search(claim.text) and not _OBLIGATION.search(sentence):
                    return True
                if not _conditions(sentence) <= conditions:
                    return True
                if any(
                    qualifiers != bounds.get(number, frozenset())
                    for number, qualifiers in _bounds(sentence).items()
                    if number in bounds
                ):
                    return True
                for positive, negative in _OPPOSITES:
                    if (_key(positive) in keys and _key(negative) in claimed) or (
                        _key(negative) in keys and _key(positive) in claimed
                    ):
                        return True
                if (
                    _CAUSE.search(claim.text)
                    and _CAUSE.search(sentence)
                    and (
                        _AGAINST.search(sentence)
                        or re.search(r"\b(?:unclear|unproven)\b", sentence, re.I)
                    )
                ):
                    return True
        return False

    def _denied(self, key: str, first: int, last: int) -> bool:
        """Whether something the line does without is turned down there: "no fish", "the fish
        goes", and not "keep the lamb"."""

        return any(
            key in _keys(clause)[0] and (_AGAINST.search(clause) or _OUT.search(clause))
            for at in range(first, last + 1)
            for clause in _HALVES.split(_plain(self.said[at].text))
        )

    def _astray(self, claim: _Claim, window: _Window) -> list[Any]:
        """Numbers and dates of the passage said well before or after its words, as of something
        else: "I'll do it on Monday" and, four sentences on, "when she starts"."""

        inside = range(window.first, window.last + 1)
        words = [
            at
            for at in inside
            if any(at in self._holding(key) for key in claim.terms if key not in claim.common)
        ]
        if not words:
            return []
        found = []
        for key in window.held:
            if key in claim.terms or (isinstance(key, tuple) and key[1] == "name"):
                continue
            if isinstance(key, tuple):
                spots = [at for at in inside if key[0] in self.facts[at].dates]
            else:
                spots = [at for at in inside if key in self.facts[at].numbers]
            if spots and min(abs(at - word) for at in spots for word in words) > NEAR_PIECES:
                found.append(key)
        return found

    def _settled(self, claim: _Claim, kind: str, first: int, last: int) -> float:
        """What speaks for one of two places as good: words of the line side by side, the promise
        of whose it is, a decision's wording, the time the write-up gives."""

        extra = 0.0
        together = frozenset().union(*self.pairs[first : last + 1])
        extra += 0.06 * min(2, len(claim.pairs & together))
        text = " ".join(piece.text for piece in self.said[first : last + 1]).replace("’", "'")
        if kind == "decisions" and _DECIDED.search(text):
            extra += 0.04
        if kind == "actions" and claim.owner:
            theirs = [
                piece
                for piece in self.said[first : last + 1]
                if claim.owner.split()[0] in fold(piece.speaker).split()
            ]
            extra += 0.05 * bool(theirs)
            extra += 0.05 * any(_TAKEN.search(one.text.replace("’", "'")) for one in theirs)
        return extra + 0.15 * self._stamped(claim, first, last)

    def _stamped(self, claim: _Claim, first: int, last: int) -> bool:
        """Whether a time the model wrote in the line is this passage's. It can write one that
        isn't there, so the words have to be about it all the same."""

        start, end = self.said[first].start, self.said[last].end
        if not claim.times or start is None or end is None:
            return False
        return any(int(start) <= time <= end for time in claim.times)

    def _answered(self, last: int) -> int:
        """The last sentence to hear: what was asked goes on to the answer to it."""

        who, after = self.said[last].speaker, last + 1
        while after < len(self.said) and after - last < 3 and self.said[after].speaker == who:
            after += 1
        if after >= len(self.said) or self.said[after].speaker == who:
            return last
        turn = [
            self.said[at].text
            for at in range(max(0, last - 2), after)
            if self.said[at].speaker == who
        ]
        return (
            after if any("?" in text for text in turn) and self._near(after, last, last) else last
        )

    def _open(self, claim: _Claim, first: int, last: int) -> bool:
        """Whether something was only put forward or asked there, and nobody said yes to it."""

        said = [_plain(self.said[at].text) for at in range(first, last + 1)]
        text = " ".join(said)
        telling = {key for key in claim.terms if key not in claim.common}
        proposed = " ".join(
            sentence
            for piece in said
            for sentence in _SENTENCE_END.split(piece)
            if _keys(sentence)[0] & telling
            or bool(_facts(sentence).numbers & claim.facts.numbers)
            or bool(_facts(sentence).dates & claim.facts.dates)
        )
        if (
            _PUT_FORWARD.search(proposed)
            and not _SETTLED.search(text)
            and "tentative" not in _qualifications(claim.text)
        ):
            return True
        asked: set[str] = set()
        stated: set[str] = set()
        answered = False
        for sentence in (one for text in said for one in _SENTENCE_END.split(text)):
            keys = _keys(sentence)[0] & telling
            if sentence.rstrip().endswith("?") or _WONDERS.search(sentence):
                asked |= keys
                answered = answered and not keys
            else:
                if not _NOT_YET.search(sentence):
                    stated |= keys
                yes = _YES.match(sentence) or claim.facts.dates & _facts(sentence).dates
                answered = answered or bool(asked and yes and not _NOT_YET.search(sentence))
        # Asked in most of its words, and answered with neither a yes nor any of them.
        return len(asked - stated) * 2 >= len(asked | stated) > 0 and not answered

    def _long(self, first: int, last: int) -> bool:
        if sum(len(piece.text) for piece in self.said[first : last + 1]) > MAX_CHARS:
            return True
        start, end = self.said[first].start, self.said[last].end
        return start is not None and end is not None and end - start > MAX_SECONDS

    def _near(self, at: int, first: int, last: int) -> bool:
        if first <= at <= last:
            return True
        if not first - NEAR_PIECES <= at <= last + NEAR_PIECES:
            return False
        one, other = (
            (self.said[at], self.said[first]) if at < first else (self.said[last], self.said[at])
        )
        return one.end is None or other.start is None or other.start - one.end <= NEAR_SECONDS

    def _around(self, first: int, last: int) -> list[int]:
        reach = range(max(0, first - NEAR_PIECES), min(len(self.said), last + NEAR_PIECES + 1))
        return [at for at in reach if self._near(at, first, last)]

    def _by(self, claim: _Claim, first: int, last: int) -> bool:
        """Whether whoever is to do it says so there, or is asked to. Not where somebody else
        takes it on."""

        parts = {part for part in claim.owner.split() if len(part) > 1}
        named = self._naming(claim.owner)
        theirs = False
        after = last + 1  # all that is said next, by one speaker
        while after < min(len(self.said), last + 4) and (
            self.said[after].speaker == self.said[min(last + 1, len(self.said) - 1)].speaker
        ):
            after += 1
        for at in range(max(0, first - 1), min(len(self.said), max(after, last + 2))):
            piece, inside = self.said[at], first <= at <= last
            if piece.speaker == "You" if claim.owner == "you" else parts & self.speakers[at]:
                theirs = theirs or (inside and bool(_COMMITS.search(_plain(piece.text))))
            elif at >= first and self._takes(piece, claim, parts):
                return False
            theirs = theirs or (at in named and self._meant(piece, claim, parts))
        return theirs or (claim.owner == "you" and self._asked_you(first, last))

    def _taken_up(self, claim: _Claim, first: int, last: int) -> int:
        """As far as the owner's "I'll ask them", where it comes right after."""

        parts = {part for part in claim.owner.split() if len(part) > 1}
        theirs = [
            at
            for at in range(first, min(len(self.said), last + 3))
            if (
                self.said[at].speaker == "You"
                if claim.owner == "you"
                else parts & self.speakers[at]
            )
            and _TAKEN.search(_plain(self.said[at].text))
            and self._near(at, first, last)
        ]
        return max(last, theirs[0]) if theirs else last

    def _maybe_you(self, claim: _Claim, first: int, last: int) -> bool:
        """Whether "Mic" says there that they'll do it, and nobody else does: whoever the user's
        microphone heard while the call was silent, or over or beside somebody else, so it may be
        the user."""

        said = self.said[first : last + 1]
        return any(
            piece.speaker in MAYBE_YOU and _COMMITS.search(_plain(piece.text)) for piece in said
        ) and not any(
            piece.speaker not in ("You", *MAYBE_YOU) and self._takes(piece, claim, {"you"})
            for piece in said
        )

    def _asked_you(self, first: int, last: int) -> bool:
        return any(
            self.said[at].speaker != "You" and re.search(r"\byou\b", self.said[at].text, re.I)
            for at in range(first, last + 1)
        )

    def _meant(self, piece: Piece, claim: _Claim, owner: set[str]) -> bool:
        """Whether a sentence with their name is about the line, or said to them: not "I want to go
        through them with Petra first"."""

        keys = _keys(piece.text)[0]
        return _calls(piece.text, owner) or any(
            key in keys for key in claim.terms if key not in claim.common
        )

    def _naming(self, owner: str) -> set[int]:
        """The sentences that say the name of whoever is to do it."""

        if owner not in self._naming_of:
            parts = [part for part in owner.split() if len(part) > 1] if owner != "you" else []
            self._naming_of[owner] = {
                at
                for part in parts
                for key, places in self.where.items()
                if key == _key(part) or (len(part) > 3 and _heard_as(part, key))
                for at in places
            }
        return self._naming_of[owner]

    def _takes(self, piece: Piece, claim: _Claim, owner: set[str]) -> bool:
        """Whether a speaker takes on what the line is about, or asks it of somebody else by name,
        in one sentence."""

        # A voice without a name may be the owner's, unless the owner is the user.
        nameless = UNNAMED.fullmatch(piece.speaker) and claim.owner != "you"
        for sentence in _SENTENCE_END.split(_plain(piece.text)):
            taken, asked = _TAKEN.search(sentence), _ASKED.search(sentence)
            if not taken and not asked:
                continue
            keys, _pairs = _keys(sentence)
            about = any(key in keys for key in claim.terms if key not in claim.common)
            # "I'll call them on Monday" has only the day of "call the band on Monday".
            if not about and not (taken and claim.facts.dates & _facts(sentence).dates):
                continue
            named = {part for part in self.people if _key(part) in keys}
            if named & owner:
                continue
            if (taken and not nameless) or (asked and named and _calls(sentence, named)):
                return True
        return False

    def _to_them(self, first: int, last: int) -> bool:
        return any(
            self.said[at].speaker == "You" and re.search(r"\byou\b", self.said[at].text, re.I)
            for at in range(first, last + 1)
        )

    def _unnamed(self, first: int, last: int) -> bool:
        """Whether a voice there has no name, so that it may be anybody's."""

        return any(UNNAMED.fullmatch(self.said[at].speaker) for at in range(first, last + 1))

    def _contradicted(self, claim: _Claim, first: int, last: int) -> list[Any]:
        """The numbers of the line that the passage gives to something else: "5 more weeks" where
        five people said four weeks."""

        spoken = set().union(*(self.facts[at].of for at in self._around(first, last)))
        counted: dict[str, set[float]] = {}
        for number, what in spoken:
            counted.setdefault(what, set()).add(number)
        often = {one for one in claim.facts.dates if one.startswith("each ")}
        heard = {
            one
            for at in range(first, last + 1)
            for one in self.facts[at].dates
            if one.startswith("each ")
        }
        if often and heard and not often & heard:  # "once a month", said "once a quarter"
            return [(one, "date") for one in often]
        return [
            (number, what)
            for number, what in claim.facts.of
            if what in counted and number not in counted[what]
        ]

    def _enough(self, one: _Window, claim: _Claim) -> bool:
        if one.stamped and one.fit >= STAMPED and any(key in claim.terms for key in one.held):
            return True
        if len(one.held) < FEWEST or one.fit < PROBABLE:
            return False
        if self._turned(one, claim) and (
            one.share < ALL or self._turned(one, claim, outright=True)
        ):
            return False
        if one.share < ALL and not one.promised:
            return False
        # "The reviewers rejected the paper" is not in "the reviewers want ...": two words of a
        # line are what it is about, not what it says, unless somebody's promise or a number.
        # Side by side in both they are a thing's name: "the sign-up page".
        if len(one.held) == FEWEST and one.share < SPARSE and not claim.owner:
            together = frozenset().union(*self.pairs[one.first : one.last + 1])
            if one.beside or not claim.pairs & together:
                return False
        # Names and dates alone say who and when, not what: it takes three to stand for a line.
        # Nor does one word beside a name: "Ravi" and "launch" are in half of what was said.
        what = [key for key in one.held if not (isinstance(key, tuple) and key[1] == "name")]
        if any(key in claim.terms for key in one.held):
            few = PROMISED if claim.owner and one.promised else SURE
            return len(one.held) >= ENOUGH or one.share >= few
        return len(what) >= ENOUGH

    def _turned(self, one: _Window, claim: _Claim, *, outright: bool = False) -> bool:
        """Whether the passage says no to what the line says yes to, or the other way round.
        ``outright``: there is nothing of the line in it but the no."""

        spoken = [_plain(self.said[at].text) for at in range(one.first, one.last + 1)]
        if claim.against:
            return not any(
                _AGAINST.search(text) or (claim.denied and _OUT.search(text)) for text in spoken
            )
        no: set[str] = set()
        yes: set[str] = set()
        for text in spoken:
            for sentence in _CLAUSES.split(text):
                said = _keys(sentence)[0] & claim.terms.keys()
                (no if _AGAINST.search(sentence) else yes).update(said)
        # "Nine use it every day. One uses it less, and two have stopped": "use" is a yes too.
        return bool(no - yes) and not (outright and yes)

    def _two(self, claim: _Claim, windows: list[_Window]) -> list[_Window]:
        """Two passages that hold the line between them: a line of two parts, each with words of
        its own that the other lacks, and nearly all of the line in the two."""

        if not claim.parts or claim.size < 2 * FEWEST + 1:
            return []
        facts = {
            *claim.facts.numbers,
            *((date, "date") for date in claim.facts.dates),
            *((name, "name") for name in claim.names),
        }
        usable = [
            one
            for one in windows
            if one.missing <= facts and len(one.held) >= FEWEST and not one.wrong
        ]
        ranked = sorted(usable, key=lambda one: -one.score)[:40]
        best: list[_Window] = []
        best_score = 0.0
        for place, one in enumerate(ranked):
            for other in ranked[place + 1 :]:
                if (
                    other.first <= one.last and one.first <= other.last
                ) or one.missing & other.missing:
                    continue
                parts = (one.held - other.held, other.held - one.held)
                if any(len(held) < FEWEST or not held & claim.terms.keys() for held in parts):
                    continue
                share = self._share(one.held | other.held, claim)
                score = share + 0.1 * (one.score + other.score)
                if share >= TWO and share - one.share >= GAIN and score > best_score:
                    best, best_score = [one, other], score
        return best

    def _share(self, held: frozenset[Any], claim: _Claim) -> float:
        got = sum(claim.terms.get(key, self.hard) for key in held)
        return got / (sum(claim.terms.values()) + self.hard * claim.hard)

    def _sure(self, chosen: list[_Window], claim: _Claim) -> bool:
        # A long verbatim quote can swamp a short invented decision in the match score.
        # Keep the passage for review unless the added wording also appears there.
        if claim.kind in ("decisions", "actions") and (quote := _QUOTATION.match(claim.text)):
            added = _claims(claim.text[quote.end() :])
            if added and not any(
                next(_matches(_claims(piece.text), added), None) is not None
                for one in chosen
                for piece in self.said[one.first : one.last + 1]
            ):
                return False
        held = frozenset().union(*(one.held for one in chosen))
        share = chosen[0].share if len(chosen) == 1 else self._share(held, claim)
        if share < SURE or any(
            one.fit < SURE - 0.1
            and len(chosen) == 1
            or one.unsure
            or self._qualified(claim, one.first, one.answer, claim.kind)
            or one.beside
            or not one.promised
            for one in chosen
        ):
            return False
        if len(held) < ENOUGH and not (len(held) == claim.size and share > 0.85):
            return False
        if not any(key in claim.terms for key in held):
            return False
        return not all(self._turned(one, claim) for one in chosen)

    def _place(self, one: _Window, claim: _Claim) -> Place:
        turns: list[Piece] = []
        carried: dict[int, float] = {}
        for at in range(one.first, one.answer + 1):
            piece = self.said[at]
            carried[at] = sum(self._holding(key).get(at, 0.0) for key in claim.terms)
            before = turns[-1] if turns else None
            if before is not None and before.speaker == piece.speaker:
                text = f"{before.text} {piece.text}"
                turns[-1] = Piece(text, before.start, piece.end, piece.speaker)
            else:
                turns.append(piece)
        # Whoever is to do it, where they speak there: not the one who asked them.
        owner = {part for part in claim.owner.split() if len(part) > 1}
        theirs = [
            at
            for at in carried
            if (
                self.said[at].speaker == "You"
                if claim.owner == "you"
                else owner & self.speakers[at]
            )
        ]
        # What was asked about names the thing, and the answer has the day: that is where it was
        # settled. "My people keep asking for a date for single sign-on": "February is realistic."
        exact = {
            at: len(claim.facts.dates & self.facts[at].dates)
            + sum(
                self.facts[at].holds(number, claim.facts, claim.terms)
                for number in claim.facts.numbers
            )
            for at in carried
        }
        settled = [at for at in carried if exact[at] and exact[at] == max(exact.values())]
        main = max(theirs or settled or carried, key=lambda at: carried[at])
        return Place(tuple(turns), self.said[main].speaker, main, _begins(turns, self.said[main]))


def _begins(turns: list[Piece], main: Piece) -> float | None:
    """Where to listen from: what its speaker said there, from the start unless that is long."""

    if main.start is None:
        return None
    before = [turn.start for turn in turns if turn.start is not None and turn.start <= main.start]
    return before[-1] if before and main.start - before[-1] <= LED_TO_SECONDS else main.start


def _tells(key: str, plain: str) -> bool:
    if plain in STOPWORDS or plain in _DATES or plain in _ONES or plain in _TENS:
        return False
    if plain in _ORDINALS or plain in _SCALES or plain[0].isdigit() or plain == "hundred":
        return False
    if plain in _UNITS and len(plain) < 4:  # GB, which a number has already
        return False
    return len(plain) > 2 or plain in SHORT or not plain.isascii()


@lru_cache(maxsize=30_000)
def _keys(text: str) -> tuple[frozenset[str], frozenset[tuple[str, str]]]:
    """The words of a text as compared, the parts of a name too, and which stand side by side."""

    keys: set[str] = set()
    told: list[str] = []
    for word in words(text):
        keys.add(word.key)
        keys.update(word.parts)
        parts = word.parts if len(word.parts) > 1 else (word.key,)
        told += [part for part in parts if _tells(part, part if len(parts) > 1 else word.plain)]
    return frozenset(keys), frozenset(zip(told, told[1:], strict=False))


def _calls(sentence: str, named: set[str]) -> bool:
    """Whether somebody is spoken to by name: "Marcus, will you write to him?"."""

    found = re.findall(r"(?:^|, )([^\W\d_]+)(?=[,?.!]|$)", fold(sentence))
    return bool(named.intersection(found))


def _plain(text: str) -> str:
    return text.replace("’", "'")


def _heard_as(name: str, word: str) -> bool:
    """Whether a word may be how a name was heard: one letter apart, and begun the same."""

    if name == word or min(len(name), len(word)) < 4 or name[0] != word[0]:
        return name == word
    if abs(len(name) - len(word)) > 1:
        return False
    short, long = sorted((name, word), key=len)
    at = next((i for i, letter in enumerate(short) if letter != long[i]), len(short))
    return short[at + (len(short) == len(long)) :] == long[at + 1 :] and len(long) > 4


def _seconds(stamp: str) -> float:
    total = 0
    for part in stamp.split(":"):
        total = total * 60 + int(part)
    return float(total)


def _lead(found: re.Match[str]) -> str:
    """ "**In short:** The pilot is going well": the label says nothing of what was said, but
    "**Priya:** send it" says whose it is."""

    label = found.group(1).strip()
    return f"{label}: " if brief.is_name(label) and len(label.split()) < 3 else ""


# A write-up's lines ------------------------------------------------------------------------------


def lines(summary: str) -> list[Written]:
    """The lines of a write-up that say something: bullets, table rows, and the sentences of its
    paragraphs, each by itself. Headings and labels aren't."""

    items = _items(summary)
    found: list[Written] = []
    for number, line in enumerate(summary.split("\n")):
        line = line.rstrip()
        if not line.strip() or _HEADING.match(line.strip()):
            continue
        item = items.get(number, "")
        if bullet := _BULLET.match(line):
            if not _is_label(bullet.group(2)):
                found.append(Written(number, bullet.group(2), item))
            continue
        if line.lstrip().startswith("|"):
            if item:
                found.append(Written(number, line, item))
            continue
        if _is_label(line):
            continue
        parts = [line] if item else _sentences(line)
        found += [Written(number, part, item) for part in parts]
    return found


def _items(summary: str) -> dict[int, str]:
    """The decisions and action items of a write-up, by the number of their line."""

    decided = {
        number: text for number, kind, text, _done in brief._items(summary) if kind == "decisions"
    }
    return decided | {number: text for number, text, _done in brief.actions(summary)}


def _is_label(text: str) -> bool:
    plain = text.strip().rstrip("*_").strip()
    return not re.search(r"\w", plain) or plain.endswith(":") or len(plain.split()) < 2


def _sentences(line: str) -> list[str]:
    """A paragraph's sentences, with the spaces after them; whole when bold goes across them."""

    cuts = [0, *(match.end() for match in _SENTENCE_END.finditer(line)), len(line)]
    parts = [line[a:b] for a, b in zip(cuts, cuts[1:], strict=False)]
    kept: list[str] = []
    for part in parts:
        if kept and (kept[-1].count("**") % 2 or _is_label(kept[-1])):
            kept[-1] += part
        else:
            kept.append(part)
    return kept


# A meeting's -------------------------------------------------------------------------------------

_kept: OrderedDict[str, list[Written]] = OrderedDict()
_lock = Lock()


def transcript(row: dict[str, Any], metadata: dict[str, Any]) -> Transcript:
    calendar = metadata.get("calendar")
    you = str(calendar.get("you") or "") if isinstance(calendar, dict) else ""
    _emails, people = brief.people_of(metadata)
    return Transcript(pieces(row, metadata), people=people, you="" if "@" in you else you)


def first_words(metadata: dict[str, Any]) -> dict[str, str]:
    """What the lines the user has corrected said when they were written, by what they say now
    (corrections.py); "" for one they wrote."""

    kept = metadata.get(REWORDED)
    return {str(k): str(v) for k, v in kept.items()} if isinstance(kept, dict) else {}


def rests_on(said: Transcript, text: str, first: str | None, *, kind: str = "") -> Proof:
    """Recheck substantively edited words before retaining a confident source. An old passage
    kept for inspection is explicitly marked as the source for the original wording."""

    if not first:
        return said.prove(text, kind=kind)
    kept = said.prove(first, kind=kind)
    if kept.places and _claims(first) == _claims(text):
        return kept
    found = said.prove(text, kind=kind)
    if found.sure or not kept.places:
        return found
    return replace(kept, sure=False, original=True)


def _matches(spoken: Sequence[str], quote: tuple[str, ...]) -> Iterator[int]:
    """Start indices of consecutive quoted tokens, including matches at the first word."""
    if not quote:
        return
    for at in range(len(spoken) - len(quote) + 1):
        if spoken[at] == quote[0] and tuple(spoken[at : at + len(quote)]) == quote:
            yield at


def _claims(text: str) -> tuple[str, ...]:
    """Only unchanged token order can reuse a source without another match.

    Function words carry conditions and obligations. Sets of content words would treat a
    swapped subject and object, or "if" and "unless", as the same assertion.
    """

    return tuple(_TOKEN.findall(_plain(text).casefold()))


def of_meeting(row: dict[str, Any]) -> list[Written]:
    """The lines of a saved recording's write-up, each with what it rests on. Remembered until its
    words, its voices' names or its write-up change."""

    basis = "\0".join(
        str(row.get(key) or "") for key in ("mode", "edited_at", "text", "metadata_json")
    )
    key = hashlib.sha256(basis.encode("utf-8", "replace")).hexdigest()
    with _lock:
        if key in _kept:
            _kept.move_to_end(key)
            return _kept[key]
    metadata = row_metadata(row)
    summary = str(metadata.get("summary") or "")
    found: list[Written] = []
    if summary.strip():
        said = transcript(row, metadata)
        kinds = brief.sections(summary)
        kind = {text: name for name in ("decisions", "actions") for text, _done in kinds[name]}
        before = first_words(metadata)
        review = {
            number for number, name, _text, _done in brief._items(summary) if name == "review"
        }
        for one in lines(summary):
            text = one.item or one.raw
            first = before.get(text.strip())
            proof = rests_on(
                said, text, first, kind="review" if one.line in review else kind.get(one.item, "")
            )
            found.append(Written(one.line, one.raw, one.item, proof, yours=first == ""))
    with _lock:
        _kept[key] = found
        while len(_kept) > KEPT:
            _kept.popitem(last=False)
    return found


def for_window(row: dict[str, Any]) -> dict[str, Any]:
    """A meeting's lines as the page draws them (proof.js)."""

    segments = row_metadata(row).get("segments")
    timed = [
        (one["start"], one["end"])
        for one in (segments if isinstance(segments, list) else [])
        if isinstance(one, dict)
        and all(isinstance(one.get(key), int | float) for key in ("start", "end"))
    ]
    return {
        "id": int(row.get("id") or 0),
        "lines": [
            {
                "line": one.line,
                "raw": one.raw,
                **({"item": one.item} if one.item else {}),
                **({"yours": True} if one.yours else {}),
                "sure": one.proof.sure,
                **({"original": True} if one.proof.original else {}),
                "places": [_shown(place, timed) for place in one.proof.places],
            }
            for one in of_meeting(row)
        ],
    }


def _shown(place: Place, segments: list[tuple[float, float]]) -> dict[str, Any]:
    start, end = place.start, place.end
    # The whole of the segments it is in: the transcript can only be marked by those.
    in_them = [
        one
        for one in segments
        if start is not None and end is not None and one[0] < end and start < one[1]
    ]
    return {
        "start": start,
        "end": end,
        **({"at": place.at} if place.at is not None else {}),
        "from": min((one[0] for one in in_them), default=start),
        "to": max((one[1] for one in in_them), default=end),
        "speaker": place.speaker,
        "turns": [
            {"speaker": turn.speaker, "start": turn.start, "end": turn.end, "text": turn.text}
            for turn in place.turns
        ],
    }
