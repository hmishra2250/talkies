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
# Supplement), for Symbols, and Half Marks. Also half an emoji, left where a text was cut in
# two: SQLite takes no text that holds one, nor a search for it.
_ACCENTS = re.compile("[̀-ͯ᪰-᫿᷀-᷿⃐-⃿︠-︯\ud800-\udfff]")


def fold(text: str) -> str:
    """``text`` as search compares it."""

    if text.isascii():
        return text.lower()
    folded = unicodedata.normalize("NFKC", text).casefold()
    return unicodedata.normalize("NFC", _ACCENTS.sub("", unicodedata.normalize("NFD", folded)))


# What the window shows of a line of Markdown is the line without these (markdown() in writeups.js).
_MARKS = re.compile(r"^\s*(?:[-*]\s+(?:\[[ xX]\]\s*)?|#+\s+)|\*\*")


def plain_lines(notes: object) -> list[str]:
    """Written notes as they read in the window, line by line, for a search to look through."""

    lines = (" ".join(_MARKS.sub("", raw).split()) for raw in str(notes or "").splitlines())
    return [line for line in lines if line]


def fold_find(text: str, query: str) -> tuple[int, int] | None:
    """Where ``query`` is in ``text``, compared folded: (start, end) in ``text`` as written,
    or None. Found whenever search finds it in ``text``."""

    needle = fold(query)
    if not needle:
        return None
    if text.isascii() and needle.isascii():
        start = text.lower().find(needle)
        return (start, start + len(needle)) if start >= 0 else None
    # Folded a run of text at a time (between spaces), as search folds it whole: a letter and
    # the marks after it (カ and a combining dakuten, Hangul written as jamo) fold together.
    # Within a run each folded character is traced to the one it came from where folding
    # character by character gives the same; otherwise to its place in proportion.
    folded: list[str] = []
    origin: list[int] = []
    for run in re.finditer(r"\s+|\S+", text):
        piece = fold(run.group())
        folded.append(piece)
        singles = [fold(character) for character in run.group()]
        if "".join(singles) == piece:
            for offset, single in enumerate(singles):
                origin.extend([run.start() + offset] * len(single))
        else:
            length = len(run.group())
            origin.extend(
                run.start() + min(length - 1, index * length // len(piece))
                for index in range(len(piece))
            )
    start = "".join(folded).find(needle)
    if start < 0:
        return None
    end = origin[start + len(needle) - 1] + 1
    while end < len(text) and not fold(text[end]):
        end += 1  # the accents on the last letter
    return origin[start], end
