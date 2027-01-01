"""The recordings that hold the words of an assistant's search, though not side by side (mcp.py).

Nobody says "billing change Priya" in one breath, so a search for it as it stands finds nothing.
Here each of its distinctive words is looked for by itself, without its ending (terms.py), and the
recordings that hold more than half of them are put in order by how close together they stand: in
one line before in several, a rare word counting for more. The title counts with every line, and
who said a line counts with it. All of the words is too much to ask: the meeting where the launch
moved may never say "date", and only the older one, now wrong, would be found.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from itertools import islice
from typing import Any

from . import synonyms
from .fold import fold, fold_find, plain_lines
from .found import around, invited, names, title
from .passages import Line, meeting_lines, row_metadata
from .store import TranscriptStore
from .terms import IRREGULAR, MAX_TERMS, STOPWORDS, question_words, term_hits
from .terms import words as cut

SHOWN = 5  # recordings given, at most
READ = 50  # and looked at line by line: the newest of those that hold the words
PASSAGES = 3  # shown of each
MAX_NAME = 3  # words in a row that another name is looked up for
LONG = 200  # characters: of a longer line of the notes only the words around the match


@dataclass(frozen=True, slots=True)
class Passage:
    """A place in a recording that holds some of the words. ``where``: as found.py names it."""

    where: str
    text: str
    holds: frozenset[str]
    line: Line | None = None  # with its time and speaker, if it was said and they were kept


@dataclass(slots=True)
class Held:
    """A recording that holds the words, or most of them."""

    row: dict[str, Any]
    passages: list[Passage]
    lacks: list[str]  # the words it doesn't hold, as asked
    worth: float


@dataclass(slots=True)
class Apart:
    # The search's distinctive words, as asked, and those of them that no recording holds.
    words: list[str] = field(default_factory=list)
    nowhere: list[str] = field(default_factory=list)
    found: list[Held] = field(default_factory=list)
    of: int = 0  # how many there are, with those not given


def find(
    store: TranscriptStore, query: str, *, besides: set[int], limit: int, **where: Any
) -> Apart:
    """What an assistant may read that holds the words of ``query``, closest together first, without
    ``besides``. ``where``: what TranscriptStore.search may be limited to."""

    words = _words(query)
    may_read = {**where, "include_private": False, "about": True}
    holding = _holding(store, words, may_read)
    found = Apart(
        [written for written, _ in words.values()],
        [written for key, (written, _) in words.items() if not holding[key]],
    )
    held: dict[int, set[str]] = {}
    for key, ids in holding.items():
        for number in ids - besides:
            held.setdefault(number, set()).add(key)
    weight = _weights(holding)
    ids = [number for number, keys in held.items() if len(keys) * 2 > len(words)]
    ids.sort(key=lambda number: (_worth(held[number], weight), number), reverse=True)
    ranked = []
    for row in store.search(ids=ids[:READ], limit=READ, **may_read) if ids else []:
        places = _places(row, words)
        # SQLite looks for letters ("api" is in "rapid"), and in the words first heard too.
        holds = frozenset().union(*(place.holds for place in places))
        if len(holds) * 2 > len(words):
            worth, chosen = _chosen(places, weight)
            lacks = [written for key, (written, _) in words.items() if key not in holds]
            ranked.append(Held(row, chosen, lacks, worth))
    ranked.sort(key=lambda one: -one.worth)  # stable: as close, newest first
    found.of = len(ranked)
    found.found = ranked[: min(SHOWN, limit)]
    return found


class Subject:
    """What decisions or to-dos are asked about: a few words.

    An item is shorter than a meeting: "Move it to 19 January" is what was decided about the
    launch date where the meeting is called "Launch". So half of what the words are worth is
    enough, a rare word being worth more than a common one, and an item is looked at with its
    meeting's title and the line it was matched to (``fits``)."""

    def __init__(self, query: str) -> None:
        self._ways = _words(query)
        # As it stands when none of its words says much ("the who"): in words, not in letters.
        phrase = fold(" ".join(query.split()))
        self._phrase = re.compile(
            rf"\b{re.escape(phrase)}\b" if phrase.isascii() else re.escape(phrase)
        )
        # Another name for the same thing ("SSO", "single sign-on"), and the words it stands for.
        self._same = _other_names(query, self._ways)
        self._weight: dict[str, float] = {}
        self.ids: set[int] = set()  # the recordings that can hold an item about it
        self.nowhere: list[str] = []  # the words that none has

    @classmethod
    def in_history(cls, store: TranscriptStore, query: str, **where: Any) -> Subject:
        """For an assistant, which may read ``ids``. A word no recording has is said (``nowhere``)
        and asks for nothing."""

        subject = cls(query)
        may_read = {**where, "include_private": False, "about": True}
        if not subject._ways:
            found = store.search(query=query, brief=True, **may_read)
            subject.ids = {int(row["id"]) for row in found}
            return subject
        holding = _holding(store, subject._ways, may_read)
        for phrase, keys in subject._same.items():
            if telling := [part for part in phrase if len(part) > 2 and part not in STOPWORDS]:
                each = _holding(store, {part: (part, {part}) for part in telling}, may_read)
                for key in keys:
                    holding[key] |= set.intersection(*each.values())
        subject.nowhere = [subject._ways[key][0] for key, ids in holding.items() if not ids]
        subject._weight = _weights({key: ids for key, ids in holding.items() if ids})
        subject.ids = {
            number
            for number in set().union(*holding.values())
            if subject._enough({key for key, ids in holding.items() if number in ids})
        }
        return subject

    @classmethod
    def among(cls, query: str, items: list[list[str]]) -> Subject:
        """For these items alone, each its texts. A word that none has counts against them all."""

        subject = cls(query)
        holding: dict[str, set[int]] = {key: set() for key in subject._ways}
        for number, texts in enumerate(items):
            for key in subject._held(texts):
                holding[key].add(number)
        subject._weight = _weights(holding)
        return subject

    def _enough(self, keys: set[str]) -> bool:
        held = _worth(keys & self._weight.keys(), self._weight)
        return held > 0 and held * 2 >= sum(self._weight.values())

    def fits(self, *texts: str) -> bool:
        """Whether these, taken together, are about it."""

        if not self._ways:
            return any(self._phrase.search(fold(text)) for text in texts)
        return self._enough(self._held(texts))

    def _held(self, texts: Iterable[str]) -> set[str]:
        """The words of it that are in these, or that another name for them there stands for."""

        held: set[str] = set()
        for said in map(cut, texts):
            held |= term_hits(said, self._ways).keys()
            parts = [part for word in said for part in word.parts] if self._same else []
            for phrase, keys in self._same.items():
                size = len(phrase)
                if any(tuple(parts[at : at + size]) == phrase for at in range(len(parts))):
                    held |= keys
        return held


def _other_names(query: str, ways: Iterable[str]) -> dict[tuple[str, ...], set[str]]:
    """What else the things named in ``query`` are called (synonyms.SAME, not what is only near in
    meaning: "ship" isn't "live"), each with the words of ``ways`` it stands for."""

    asked = [(word.key, part) for word in cut(query) for part in word.parts]
    found: dict[tuple[str, ...], set[str]] = {}
    for first in range(len(asked)):
        for last in range(first + 1, min(first + MAX_NAME, len(asked)) + 1):
            stretch = asked[first:last]
            keys = {one for pair in stretch for one in pair} & set(ways)
            for other, same in synonyms.others(tuple(part for _, part in stretch)).items():
                if same and keys:
                    found.setdefault(other, set()).update(keys)
    return found


def _holding(
    store: TranscriptStore, words: dict[str, tuple[str, set[str]]], may_read: dict[str, Any]
) -> dict[str, set[int]]:
    """The recordings that hold each of the words, by its letters."""

    return {
        key: {
            int(row["id"])
            for text in ways
            for row in store.search(query=text, brief=True, **may_read)
        }
        for key, (_, ways) in words.items()
    }


def _weights(holding: Mapping[str, set[int]]) -> dict[str, float]:
    """A word few recordings hold tells more than one that many do."""

    every = len(set().union(*holding.values()))
    return {key: math.log(1 + every / (len(ids) or 1)) for key, ids in holding.items()}


def _words(query: str) -> dict[str, tuple[str, set[str]]]:
    """The distinctive words of ``query`` as terms.py compares them, the parts of a name apart:
    each as it was asked, and the ways it can stand in text not cut into words yet."""

    found: dict[str, tuple[str, set[str]]] = {}
    for word in question_words(query):
        telling = [part for part in word.parts if len(part) > 1 and part not in STOPWORDS]
        if len(word.parts) > 1 and telling:
            found.update({part: (part, {part}) for part in telling})
            continue
        written = fold(word.written)
        ways = {word.key, *(other for other, stem in IRREGULAR.items() if stem == word.key)}
        # "Go", which is "golang" to terms.py, and Hindi, whose spelling it makes regular.
        ways |= set() if word.key in written else {written}
        found[word.key] = (word.written, ways)
    # Each is looked for through the whole history: a long path or branch name is many.
    return dict(islice(found.items(), MAX_TERMS))


def _worth(keys: set[str] | frozenset[str], weight: Mapping[str, float]) -> float:
    return sum(weight[key] for key in sorted(keys))


def _places(row: dict[str, Any], words: dict[str, tuple[str, set[str]]]) -> list[Passage]:
    """Everywhere in the recording that holds any of the words."""

    def holds(text: str) -> frozenset[str]:
        folded = fold(text)
        # Cutting a line into words takes far longer than looking for the letters.
        if not any(way in folded for _, ways in words.values() for way in ways):
            return frozenset()
        return frozenset(term_hits(text, words))

    metadata = row_metadata(row)
    meeting = row["mode"] == "meeting"
    lines: list[tuple[str, str]] = []
    if row["mode"] in {"meeting", "note"}:
        lines += [("notes", line) for line in plain_lines(metadata.get("summary"))]
        lines += [("mine", line) for line in plain_lines(metadata.get("notes"))]
    if meeting:
        lines += [("title", title(metadata))]
        lines += [("name", name) for name in names(metadata)]
        lines += [("invited", name) for name in invited(metadata)]
    places = [Passage(where, _short(text, words), holds(text)) for where, text in lines]
    speakers: dict[str, frozenset[str]] = {}
    # A voice note's text is the whole of it: its timed lines can hold words taken back.
    for line in meeting_lines(row, metadata if meeting else {}):
        if held := holds(line.text):
            if line.speaker not in speakers:
                speakers[line.speaker] = holds(line.speaker)
            timed = line if line.kind == "said" else None
            places.append(Passage("words", line.text, held | speakers[line.speaker], timed))
    return [place for place in places if place.holds]


def _chosen(places: list[Passage], weight: Mapping[str, float]) -> tuple[float, list[Passage]]:
    """What the words are worth where they stand closest, and the passages to show for them: those
    that hold the most beside the title, which is shown in any case, and one for each word these
    lack."""

    called = frozenset().union(*(place.holds for place in places if place.where == "title"))
    others = [place for place in places if place.where != "title"]
    if not others:
        return _worth(called, weight), []
    others.sort(key=lambda place: -_worth(place.holds - called, weight))
    best = _worth(others[0].holds - called, weight)
    covered = called
    chosen: list[Passage] = []
    for place in others:
        as_good = _worth(place.holds - called, weight) >= best
        if len(chosen) < PASSAGES and (as_good or place.holds - covered):
            chosen.append(place)
            covered |= place.holds
    # What was said last, in the order it was said.
    chosen.sort(key=lambda place: (place.where == "words", place.line.start if place.line else 0))
    return best + _worth(called, weight), chosen


def _short(text: str, words: dict[str, tuple[str, set[str]]]) -> str:
    if len(text) <= LONG:
        return text
    ways = [way for _, ways in words.values() for way in ways]
    spot = next((spot for way in ways if (spot := fold_find(text, way))), None)
    return "".join(around(text, *spot)) if spot else text[:LONG]
