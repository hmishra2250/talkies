"""Text as search compares it: "Élodie", "elodie" and "ELODIE" are one name, "Straße" is
"strasse" and "ﬁle" is "file".

A query and the text searched are folded alike: compatibility forms made plain (NFKC), case
folded (casefold, which writes ß as ss), and accents taken off Latin, Greek and Cyrillic letters.
Only the marks in the blocks of combining accents go: the vowel signs of Devanagari, Bengali and
the like are letters, and stay. SQLite's LIKE folds only ASCII letters, so the history keeps each
row's text folded beside it (store.py) and searches that.
"""

from __future__ import annotations

import re
import unicodedata

# The blocks of combining accents: Combining Diacritical Marks (and its Extended and
# Supplement), for Symbols, and Half Marks.
_ACCENTS = re.compile("[̀-ͯ᪰-᫿᷀-᷿⃐-⃿︠-︯]")


def fold(text: str) -> str:
    """``text`` as search compares it."""

    if text.isascii():
        return text.lower()
    folded = unicodedata.normalize("NFKC", text).casefold()
    return unicodedata.normalize("NFC", _ACCENTS.sub("", unicodedata.normalize("NFD", folded)))


def fold_find(text: str, query: str) -> tuple[int, int] | None:
    """Where ``query`` is in ``text``, compared folded: (start, end) in ``text`` as written,
    or None."""

    needle = fold(query)
    if not needle:
        return None
    if text.isascii() and needle.isascii():
        start = text.lower().find(needle)
        return (start, start + len(needle)) if start >= 0 else None
    # Each character folded on its own, remembering which character each folded one came from.
    # A combining accent folds to nothing, so it belongs to the letter before it.
    folded: list[str] = []
    origin: list[int] = []
    for index, character in enumerate(text):
        piece = fold(character)
        folded.append(piece)
        origin.extend([index] * len(piece))
    start = "".join(folded).find(needle)
    if start < 0:
        return None
    last = origin[start + len(needle) - 1]
    end = last + 1
    while end < len(text) and not fold(text[end]):
        end += 1  # the accents on the last letter
    return origin[start], end
