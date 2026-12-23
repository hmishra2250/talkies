"""Joining the pieces a recording was transcribed in, without a full stop in mid-sentence.

A piece that ends where the speaker paused for breath often gets a full stop, as if the sentence
ended there; the next piece then begins with a small letter: "We moved the meeting. because Sam is
away." The speech model writes a new sentence with a capital, so a small letter says that the
sentence went on, and the full stop goes.

It stays before a name that is written with a small letter and may well begin a sentence: one with
a digit or a capital in it ("iPhone", "s3"), or one from the user's dictionary ("npm"). And it
stays where it belongs to the word before it ("etc.", "e.g.").

In the developer's own history 109 segments that end with a full stop were followed by a small
letter; the sentence went on in about 100 of them, and none began with a name in small letters.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Sequence

_ABBREVIATIONS = "etc eg ie am pm vs mr mrs ms dr st approx dept inc ltd co jr sr fig"
ABBREVIATIONS = frozenset(_ABBREVIATIONS.split())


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
