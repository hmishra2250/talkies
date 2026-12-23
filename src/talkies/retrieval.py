"""Which passages of past meetings bear on a question, best first.

Ranking is by words (``Lexical``), on this computer, with nothing to download:

- the question's terms (terms.py) are looked for as asked, and also as they are written in the
  other script (translit.py) and as other words for the same thing (synonyms.py), each of those
  counting for less than the word itself;
- a term counts by its rarity (one in every passage says little about which is meant), and a
  passage that holds more of the question's terms beats one that repeats a single term;
- a question that asks when, who or how much prefers a passage with a date, a name or a number
  in it, among those the words already found.

A ranking by meaning can be added beside it (anything with ``rank``: the ``Ranking`` protocol):
the two orders are then merged by reciprocal rank, which needs no common scale between them.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Protocol

from . import synonyms
from .fold import fold
from .passages import Passage
from .terms import CAPITALS, IRREGULAR, Word, question_words, regular, stem, words
from .translit import across

# What a word found another way counts for, beside the word itself.
SAME = 0.9
SPELLED = 0.8  # in the other script, by its sound
LONGER = 0.7  # a longer word it begins: "auth" in "authentication"
RELATED = 0.45
TITLE = 0.5  # in the meeting's title, not in the passage
# Words that say what is asked about a thing rather than which thing: "what did we decide about
# the launch". Looked for as they are, and counted for little beside the rest.
FAINT_WORDS = (
    "decide decision agree conclude ask want need update status latest current work happen"
)
FAINT = 0.3
# In a conversation the answer is what is said next: a line gives this share of its weight to the
# one after it, and a question keeps only part of its own (it is asked, not answered, there).
NEXT = 0.4
ASKED_NEXT = 1.0
ASKED = 0.6
# How soon a repeated word stops counting, and how much a long passage is held against it (BM25).
REPEATS = 1.2
LENGTH = 0.3
# A passage holding a date for "when", a number for "how much".
ANSWERS = 1.25
# Reciprocal rank fusion's constant: how far down a list a place still counts.
FUSION = 60


@dataclass(slots=True)
class Term:
    """One distinctive word of the question, and the ways it may have been said."""

    word: Word
    # Words in a row, as terms.py compares them: what finding them is worth.
    ways: dict[tuple[str, ...], float]
    sound: re.Pattern[str] | None = None  # the word in the other script (translit.py)
    cuts: tuple[str, ...] = ()  # the word as two: "git hub"
    weight: float = 1.0

    def sounds_in(self, folded: str) -> bool:
        # Nothing in Devanagari is in plain ASCII, and that is known without looking.
        if self.sound is None or (self.word.key.isascii() and folded.isascii()):
            return False
        return bool(self.sound.search(folded))


@dataclass(slots=True)
class Query:
    text: str
    terms: list[Term]
    wants: re.Pattern[str] | None = None
    # What a line must have one of (or a word that sounds like a term) to be worth reading.
    signs: tuple[str, ...] = ()

    def may_be_in(self, folded: str) -> bool:
        folded = regular(folded)
        return any(sign in folded for sign in self.signs) or any(
            term.sounds_in(folded) for term in self.terms
        )

    @property
    def contextual(self) -> bool:
        """Whether a word of it means what it does only among its neighbours ("Go")."""

        return any(word in _CONTEXTUAL for term in self.terms for way in term.ways for word in way)

    @property
    def written(self) -> list[str]:
        """The distinctive words, as the question has them."""

        return [term.word.written for term in self.terms]


_MONTHS = (
    "january february march april may june july august september october november december "
    "जनवरी फरवरी मार्च अप्रैल मई जून जुलाई अगस्त सितंबर अक्टूबर नवंबर दिसंबर"
)
_DAYS = (
    "monday tuesday wednesday thursday friday saturday sunday tomorrow tonight today "
    "सोमवार मंगलवार बुधवार गुरुवार शुक्रवार शनिवार रविवार कल परसों आज "
    "somwar mangalwar budhwar guruwar shukrawar shaniwar raviwar kal parso aaj"
)
_NUMBERS = (
    "two three four five six seven eight nine ten eleven twelve fifteen twenty thirty forty fifty "
    "sixty seventy eighty ninety hundred thousand million billion lakh lakhs crore percent half "
    "do teen char paanch das bees sau hazaar hazar pachas "
    "दो तीन चार पांच पाँच छह सात आठ नौ दस बीस तीस चालीस पचास सौ हजार हज़ार लाख करोड़ प्रतिशत डेढ़ ढाई"
)


_FAINT = frozenset(stem(word) for word in FAINT_WORDS.split())


def _any_of(*lists: str) -> str:
    return "|".join(re.escape(word) for words_ in lists for word in words_.split())


_EDGE = r"[\w\u0900-\u097f]"
_WHEN = re.compile(
    rf"(?<!{_EDGE})(?:{_any_of(_MONTHS, _DAYS)}|next (?:week|month|quarter|year)|"
    rf"end of (?:the )?\w+|\d{{1,2}}(?:st|nd|rd|th)|\w+(?:teenth|tieth|fifth|first|second|third)|"
    rf"q[1-4]|20\d\d|(?:in|two|three|four|six|few) (?:days|weeks|months|years))(?!{_EDGE})",
    re.IGNORECASE,
)
_MUCH = re.compile(rf"\d|[$€£₹]|(?<!{_EDGE})(?:{_any_of(_NUMBERS)})(?!{_EDGE})", re.IGNORECASE)
_ASKS_WHEN = re.compile(
    rf"(?<!{_EDGE})(?:when|what (?:day|date|time)|which (?:day|date|month|week)|by when|how soon|"
    rf"deadline|kab|kis din|date|तारीख|कब|किस दिन)(?!{_EDGE})",
    re.IGNORECASE,
)
_ASKS_MUCH = re.compile(
    rf"(?<!{_EDGE})(?:how (?:much|many|long|big|often)|what (?:price|salary|discount|percentage)|"
    rf"cost|price|kitna|kitne|kitni|कितना|कितने|कितनी)(?!{_EDGE})",
    re.IGNORECASE,
)


def parse(question: str, *, expand: bool = True) -> Query:
    """The question's terms, with the other ways each may have been said (none but itself, when
    ``expand`` is off)."""

    found = question_words(question)
    terms = []
    for word in found:
        ways: dict[tuple[str, ...], float] = {(word.key,): 1.0}
        if expand and word.key in _FAINT and len(found) > 1:
            terms.append(Term(word, ways, weight=FAINT))
            continue
        if len(word.parts) > 1:
            ways[word.parts] = 1.0  # "auth-service" said as two words
        if expand:
            for phrase in list(ways):
                for other, same in synonyms.others(phrase).items():
                    ways.setdefault(other, SAME if same else RELATED)
        key = word.key
        cuts: tuple[str, ...] = ()
        if len(word.parts) == 1 and len(key) >= 5 and key.isascii() and key.isalpha():
            cuts = tuple(f"{key[:cut]} {key[cut:]}" for cut in range(2, len(key) - 1))
        terms.append(Term(word, ways, across(word.plain) if expand else None, cuts))
    # Two of its words written as one ("node js" as NodeJS), and two in a row that are one idea.
    for first, second in zip(terms, terms[1:], strict=False):
        joined = stem(first.word.plain + second.word.plain)
        for term in (first, second):
            term.ways.setdefault((joined,), 1.0)
        if expand:
            pair = (*first.word.parts, *second.word.parts)
            for other, same in synonyms.others(pair).items():
                for term in (first, second):
                    term.ways.setdefault(other, SAME if same else RELATED)
    wants = None
    if expand:
        if _ASKS_WHEN.search(question):
            wants = _WHEN
        elif _ASKS_MUCH.search(question):
            wants = _MUCH
    signs: dict[str, None] = {}
    for term in terms:
        signs.update(dict.fromkeys(term.cuts))
        for way in term.ways:
            # The longest of several words in a row is sign enough of them all.
            signs.update(dict.fromkeys(_SURFACES.get(word := max(way, key=len), [word.lower()])))
    return Query(question, terms, wants, tuple(signs))


# Which meetings: whole transcripts, before any is cut up ----------------------------------------

_SURFACES: dict[str, list[str]] = {
    "c++": ["c++", "c plus plus", "cpp"],
    "c#": ["c#", "c sharp", "csharp"],
    "f#": ["f#", "f sharp"],
    ".net": [".net", "dot net", "dotnet"],
    "golang": ["go"],
}
for _written, _key in IRREGULAR.items():
    _SURFACES.setdefault(_key, [_key]).append(_written)
_DEVANAGARI = re.compile("[\u0900-\u097f]")
_CONTEXTUAL = {"golang": ("go", "Go"), "R": ("R",), "C": ("C",), **{w: (w,) for w in CAPITALS}}
_NEIGHBOURS = 30  # characters either side of a word whose meaning hangs on its neighbours


class Haystack:
    """A meeting's text (and its title and names), to ask which terms it holds without cutting
    it into words: that is done only for the lines worth reading."""

    def __init__(self, folded: str, original: str = "") -> None:
        self.folded = regular(folded)
        self.original = original

    def holds(self, query: Query) -> dict[int, float]:
        """The best way each of the query's terms (by its place) is said here, by its worth. May
        name a term no passage then holds, never misses one that a passage does."""

        found = {}
        for place, term in enumerate(query.terms):
            for way, worth in sorted(term.ways.items(), key=lambda item: -item[1]):
                if all(self._has(word) for word in way):
                    found[place] = worth
                    break
            else:
                if any(cut in self.folded for cut in term.cuts):
                    found[place] = 1.0
                elif term.sounds_in(self.folded):
                    found[place] = SPELLED
        return found

    def _has(self, word: str) -> bool:
        if word in _CONTEXTUAL:
            return self._has_contextual(word)
        return any(self._starts(surface) for surface in _SURFACES.get(word, (word,)))

    def _starts(self, prefix: str) -> bool:
        """Whether a word here starts with ``prefix`` (is it, for one of two letters: "ai" is
        not in "aim"; "PRs" is a PR)."""

        text, size = self.folded, len(prefix)
        at = text.find(prefix)
        while at >= 0:
            before = text[at - 1 : at]
            if not (before.isalnum() or _DEVANAGARI.match(before)) or not prefix[0].isalnum():
                after = text[at + size : at + size + 2]
                plural = after[:1] == "s" and not after[1:2].isalnum()
                if size > 2 or not after[:1].isalnum() or plural:
                    return True
            at = text.find(prefix, at + 1)
        return False

    def _has_contextual(self, word: str) -> bool:
        if word == "golang" and ("golang" in self.folded or "go lang" in self.folded):
            return True
        for written in _CONTEXTUAL[word]:
            for match in re.finditer(rf"(?<!\w){written}(?!\w)", self.original):
                start = max(0, match.start() - _NEIGHBOURS)
                around = self.original[start : match.end() + _NEIGHBOURS]
                if any(found.key == word for found in words(around)):
                    return True
        return False


def best_meetings(query: Query, held: dict[int, dict[int, float]], limit: int) -> list[int]:
    """The ``limit`` meetings most likely to answer, of those that hold any of the query's terms
    (``held``: meeting id to what Haystack.holds found), newest first in ``held``."""

    counts = Counter(place for places in held.values() for place in places)
    total = len(held)

    def score(meeting_id: int) -> float:
        return sum(
            worth * query.terms[place].weight * math.log(1 + total / counts[place])
            for place, worth in held[meeting_id].items()
        )

    return sorted(held, key=score, reverse=True)[:limit]  # a stable sort: ties stay newest first


# Which passages -------------------------------------------------------------------------------


class Ranking(Protocol):
    """An order of passages by how well they answer a question. ``name`` is for reports."""

    name: str

    def rank(self, query: Query, passages: Sequence[Passage]) -> list[Passage]:
        """Those that bear on the question, best first; each with its ``weights`` by line set,
        where they were not already."""


class Finder(Ranking, Protocol):
    """A ranking of one question that also knows of meetings its words don't find (by meaning:
    meaning.py)."""

    def meetings(self) -> list[int]:
        """Meetings that may answer it, best first."""


class Lexical:
    """By the words the question and a passage share (see the module's docstring)."""

    name = "lexical"

    def rank(self, query: Query, passages: Sequence[Passage]) -> list[Passage]:
        if not query.terms or not passages:
            return []
        plains: dict[str, set[str]] = {}
        read = self._read(query, passages, plains)
        average = sum(len(p.text) for p in passages) / len(passages)
        ways = [self._ways(term, plains) for term in query.terms]
        titles = {title: self._title(title) for title in {p.title for p in passages}}
        # How many passages hold each way of saying each term: the rarer, the more it tells.
        holding: Counter[tuple[str, ...]] = Counter()
        hits = []
        for passage in passages:
            lines = [read.get(id(line), []) for line in passage.lines]
            mine = [self._hits(lines, way) if any(lines) else {} for way in ways]
            hits.append(mine)
            holding.update({way for found in mine for way in found})
        total = len(passages)
        asked = sum(term.weight for term in query.terms)
        ranked = []
        for passage, mine in zip(passages, hits, strict=True):
            if not any(mine):
                continue
            weights = [0.0] * len(passage.lines)
            score = answered = 0.0
            longer = 1 - LENGTH + LENGTH * len(passage.text) / average
            for term, term_ways, found in zip(query.terms, ways, mine, strict=True):
                best = 0.0
                shares = [0.0] * len(passage.lines)
                for way, by_line in found.items():
                    rarity = math.log(1 + total / holding[way]) * term_ways[way]
                    count = sum(by_line)
                    best = max(best, rarity * count * (REPEATS + 1) / (count + REPEATS * longer))
                    for at, times in enumerate(by_line):
                        if times:
                            shares[at] = max(shares[at], rarity)
                if not found:
                    for way, worth in term_ways.items():
                        if len(way) == 1 and way[0] in titles[passage.title]:
                            best = max(best, TITLE * worth * math.log(1 + total))
                score += best * term.weight
                answered += max((term_ways[way] for way in found), default=0.0) * term.weight
                weights = [
                    have + more * term.weight for have, more in zip(weights, shares, strict=True)
                ]
            if query.wants and query.wants.search(passage.text):
                score *= ANSWERS
            passage.score, passage.weights = score, self._answering(query, passage, weights)
            passage.share = answered / asked
            ranked.append(passage)
        # Ties go to the newer meeting, then to the earlier passage in it.
        ranked.sort(key=lambda p: (-p.score, -p.meeting_id, p.first))
        return ranked

    @staticmethod
    def _read(
        query: Query, passages: Sequence[Passage], plains: dict[str, set[str]]
    ) -> dict[int, list[str]]:
        """The words, in order and a name's parts apart, of each line that may hold a term (by
        the line's id: neighbouring passages share lines). ``plains`` gets each word as it was
        before its ending was taken off."""

        read: dict[int, list[str]] = {}
        for passage in passages:
            previous = ""
            for line in passage.lines:
                if id(line) in read:
                    previous = line.speaker
                    continue
                # Who said it is part of a line, where the speaker changes.
                spoken = f"{line.speaker}: {line.text}" if line.speaker != previous else line.text
                previous = line.speaker
                mine: list[str] = []
                if query.may_be_in(fold(spoken)):
                    for word in words(spoken):
                        plains.setdefault(word.key, set()).add(word.plain)
                        if len(word.parts) > 1:
                            mine.append(word.key)
                            for part in word.parts:
                                plains.setdefault(part, set()).add(part)
                        mine.extend(word.parts)
                read[id(line)] = mine
        return read

    @staticmethod
    def _answering(query: Query, passage: Passage, held: list[float]) -> list[float]:
        """How likely each line is the answer, from how much of the question it holds: the reply
        to a line that holds it is likelier than that line, most of all when that one asks."""

        weights = list(held)
        for at, line in enumerate(passage.lines):
            asks = line.text.rstrip().endswith("?")
            if at + 1 < len(held):
                weights[at + 1] += held[at] * (ASKED_NEXT if asks else NEXT)
            if asks:
                weights[at] -= held[at] * (1 - ASKED)
        if query.wants:
            weights = [
                weight * (ANSWERS if query.wants.search(line.text) else 1)
                for weight, line in zip(weights, passage.lines, strict=True)
            ]
        return weights

    @staticmethod
    def _title(title: str) -> frozenset[str]:
        return frozenset(part for word in words(title) for part in (word.key, *word.parts))

    @staticmethod
    def _ways(term: Term, plains: dict[str, set[str]]) -> dict[tuple[str, ...], float]:
        """The term's ways, with those only the passages' own words suggest: the term in the
        other script, a longer word it begins, and the term written as two words."""

        ways = dict(term.ways)
        key = term.word.key
        for word, written in plains.items():
            if (word,) in ways:
                continue
            if term.sound and any(term.sound.fullmatch(regular(plain)) for plain in written):
                ways[(word,)] = SPELLED
            elif len(key) >= 4 and len(word) > len(key) and word.startswith(key):
                ways[(word,)] = LONGER
        for cut in term.cuts:
            first, second = cut.split(" ")
            if first in plains and second in plains:
                ways.setdefault((first, second), 1.0)
        return ways

    @staticmethod
    def _hits(
        lines: list[list[str]], ways: dict[tuple[str, ...], float]
    ) -> dict[tuple[str, ...], list[int]]:
        """The ways of saying a term found in a passage: how often in each of its lines."""

        found = {}
        held = set().union(*lines)
        for way in ways:
            if not held.issuperset(way):
                continue
            size = len(way)
            if size == 1:
                by_line = [line.count(way[0]) for line in lines]
            else:
                by_line = [
                    sum(tuple(line[at : at + size]) == way for at in range(len(line) - size + 1))
                    for line in lines
                ]
            if any(by_line):
                found[way] = by_line
        return found


def fuse(orders: Iterable[Sequence[Passage]]) -> list[Passage]:
    """One order from several, by reciprocal rank: a passage high in either is high, and one in
    both is higher."""

    points: dict[int, float] = {}
    seen: dict[int, Passage] = {}
    for order in orders:
        for place, passage in enumerate(order):
            seen[id(passage)] = passage
            points[id(passage)] = points.get(id(passage), 0.0) + 1 / (FUSION + place + 1)
    return [seen[key] for key in sorted(points, key=lambda key: -points[key])]


def distinct(ranked: Iterable[Passage]) -> list[Passage]:
    """Without the passages whose best line a better one already has (neighbours overlap)."""

    seen: set[tuple[int, bool, int]] = set()
    kept = []
    for passage in ranked:
        line = (passage.meeting_id, passage.notes, passage.first + passage.best_line())
        if line not in seen:
            seen.add(line)
            kept.append(passage)
    return kept
