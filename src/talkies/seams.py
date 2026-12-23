"""Joining the pieces a recording was transcribed in, without a full stop in mid-sentence.

A piece that ends where the speaker paused for breath often gets a full stop, as if the sentence
ended there; the next piece then begins with a small letter: "We moved the meeting. because Sam is
away." The speech model writes a new sentence with a capital, so a small letter says that the
sentence went on.

Not every small letter: "npm", "iPhone" and other names begin a sentence with one. So the full
stop goes only before the words that carry a sentence on ("because", "and", "the", "to" ...), and
never one that belongs to the word before it ("etc.", "e.g."). English only: other languages are
joined as they are.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence

# Words that join clauses, words that go before a noun, and words a clause begins with.
_JOINING = """and or but nor so because since although though unless until while whereas if when
    whenever where wherever whether that which who whom whose than then as"""
_BEFORE_A_NOUN = """of to in on at by for from with without into onto over under about after before
    between during through across against around behind beside near off out up down per via like
    the a an this these those my your his her its our their some any each every"""
_BEGINNING = """it he she we you they there is are was were be been being am do does did has have
    had will would can could shall should may might must isn't aren't wasn't weren't don't doesn't
    didn't won't wouldn't can't couldn't shouldn't hasn't haven't hadn't it's he's she's we're
    you're they're that's there's we've you've they've we'll you'll they'll not also just only
    even still already instead rather too either neither both"""
CARRIES_ON = frozenset(f"{_JOINING} {_BEFORE_A_NOUN} {_BEGINNING}".split())
_ABBREVIATIONS = "etc eg ie vs mr mrs ms dr st approx dept inc ltd co jr sr fig"
ABBREVIATIONS = frozenset(_ABBREVIATIONS.split())


def joined(texts: Sequence[str], seams: Collection[int]) -> str:
    """``texts`` as one text; ``seams`` are the indexes at which another piece begins."""

    out: list[str] = []
    for index, text in enumerate(texts):
        text = text.strip()
        if not text:
            continue
        if out and index in seams and _goes_on(out[-1], text):
            out[-1] = out[-1][:-1]
        out.append(text)
    return " ".join(out)


def _goes_on(before: str, after: str) -> bool:
    """Whether the full stop ``before`` ends with is in the middle of a sentence."""

    first = after.split()[0].replace("’", "'").rstrip(",;:")
    if first not in CARRIES_ON:  # which are all in small letters
        return False
    if not before.endswith(".") or before.endswith(".."):
        return False
    last = before.split()[-1][:-1]
    # "etc.", "e.g.", "U.S.", "J.": the full stop is the word's own.
    return len(last) > 1 and "." not in last and last.lower() not in ABBREVIATIONS
