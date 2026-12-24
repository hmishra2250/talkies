"""Joining the pieces a recording was transcribed in, without a full stop in mid-sentence.

A piece that ends where the speaker paused for breath often gets a full stop, as if the sentence
ended there; the next piece then begins with a small letter: "We moved the meeting. because Sam is
away." The speech model writes a new sentence with a capital, so a small letter says that the
sentence went on, and the full stop goes.

It stays before a name that is written with a small letter and may well begin a sentence: one with
a digit or a capital in it ("iPhone", "s3"), or one from the user's dictionary ("npm"). And it
stays where it belongs to the word before it ("etc.", "e.g."). Now and then the model does begin a
new sentence with a small letter ("maybe ...", "check ..."), and its full stop is lost: nothing in
the text tells those from the many that go on.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Sequence
from typing import Any

from .cursor_fit import _lower_first, _mid_sentence
from .wavparts import JOIN_SECONDS

_ABBREVIATIONS = "etc eg ie am pm vs mr mrs ms dr st approx dept inc ltd co jr sr fig"
ABBREVIATIONS = frozenset(_ABBREVIATIONS.split())
# Words no sentence ends with: a full stop after one is only where the recording was paused. Left
# out are those that now and then do end one: "how it is", "for a while", "I don't want to".
_UNFINISHED_WORDS = (
    "a an and because between but every if my of or our than the their unless whereas whether "
    "which whose your"
)
_UNFINISHED = frozenset(_UNFINISHED_WORDS.split())


def after_pauses(segments: Sequence[Any], gaps: Any, names: Iterable[str] = ()) -> list[str]:
    """The texts of ``segments``, those a pause (pauses.py) fell between made to read as one: a
    sentence left in the middle goes on, without the full stop the model put after "and the" and
    without a capital. A sentence that was finished, and the next one, stay as they are."""

    texts = [segment.text.strip() for segment in segments]
    keep = frozenset(part.casefold() for name in names for part in (name, *name.split()))
    for gap in gaps or ():
        at = float(gap.get("at") or 0.0)
        middle = at + JOIN_SECONDS / 2
        after = next((n for n, s in enumerate(segments) if texts[n] and s.start >= middle), None)
        if not at or after is None:
            continue
        before = next((n for n in range(after - 1, -1, -1) if texts[n]), None)
        if before is None or segments[before].end > at + JOIN_SECONDS:
            continue  # transcribed in one go, across the pause: it reads as it should
        said = texts[before]
        last = said.split()[-1]
        if last.endswith(".") and last[:-1].casefold() in _UNFINISHED:
            said = texts[before] = said[:-1]
        if _mid_sentence(said):
            texts[after] = _small(texts[after], keep)
    return texts


def _small(text: str, keep: frozenset[str]) -> str:
    """``text`` going on in the middle of a sentence: with a small letter, unless its first word
    may be a name, or was written with more than its first letter large."""

    lowered = _lower_first(text, keep)
    if lowered != text or not text:
        return lowered
    from . import text as words  # reads the system's word list, where there is one

    first = text.split()[0].rstrip(",.;:!?…")
    if not first.isalpha() or not first.istitle() or first.casefold() in {"i", *keep}:
        return text
    ordinary = words.common_word(first) and first.casefold() not in words._LISTED_NAMES
    return text[0].lower() + text[1:] if ordinary else text


def joined(texts: Sequence[str], seams: Collection[int], names: Iterable[str] = ()) -> str:
    """``texts`` as one text; ``seams`` are the indexes at which another piece begins, ``names``
    the words in the user's dictionary."""

    known = tuple(name.casefold() for name in names if name.strip())
    out: list[str] = []
    for index, text in enumerate(texts):
        text = text.strip()
        if not text:
            continue
        if out and index in seams and _goes_on(out[-1], text, known):
            out[-1] = out[-1][:-1]
        out.append(text)
    return " ".join(out)


def _goes_on(before: str, after: str, names: tuple[str, ...]) -> bool:
    """Whether the full stop ``before`` ends with is in the middle of a sentence."""

    first = after.split()[0]
    if not first[0].islower() or any(c.isdigit() or c.isupper() for c in first):
        return False
    if any(_begins_with(after.casefold(), name) for name in names):
        return False
    if not before.endswith(".") or before.endswith(".."):
        return False
    last = before.split()[-1][:-1]
    # "etc.", "e.g.", "U.S.", "J.": the full stop is the word's own.
    return len(last) > 1 and "." not in last and last.lower() not in ABBREVIATIONS


def _begins_with(text: str, name: str) -> bool:
    return text.startswith(name) and not text[len(name) : len(name) + 1].isalnum()
