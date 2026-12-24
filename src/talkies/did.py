"""What Talkies did with one dictation, for setup's first success: what it left out, the change of
mind it followed, and how fast the words were said.

Each is worked out from that dictation alone, its words as heard against its words as written, and
said only when both show it. Which cleanup ran doesn't matter here (it can be switched off, or be a
model's): the rules in text.py say what could have been done, and the text says whether it was.
"""

from __future__ import annotations

import re
from typing import Any

from .store import MAX_PLAUSIBLE_WPM, MIN_WPM_SAMPLE_SECONDS
from .text import apply_backtrack, remove_fillers

MIN_WORDS = 5  # fewer say nothing about how fast someone talks
_TICS = (("you", "know"), ("i", "mean"), ("like",), ("yeah",))
_WORD = re.compile(r"[^\W_]+(?:['’][^\W_]+)*")
_ONES = """zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen
    fifteen sixteen seventeen eighteen nineteen"""
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety"
_NUMBERS = {
    **{word: value for value, word in enumerate(_ONES.split())},
    **{word: value * 10 for value, word in enumerate(_TENS.split(), start=2)},
}


def tokens(text: str) -> list[tuple[str, int, int]]:
    """The words of ``text`` and where each stands, a number in one spelling: "one thirty", "1:30"
    and "1.30" are the same two, "twenty five" and "25" the same one."""

    found: list[tuple[str, int, int]] = []
    for match in _WORD.finditer(text):
        word = match.group().casefold().replace("’", "'")
        value = _NUMBERS.get(word)
        if (
            value is not None
            and value < 10
            and found
            and text[found[-1][2] : match.start()] in " -"
        ):
            before, start, _end = found[-1]
            if before.isdecimal() and text[start:].casefold().startswith(tuple(_TENS.split())):
                found[-1] = (str(int(before) + value), start, match.end())
                continue
        found.append((word if value is None else str(value), *match.span()))
    return found


def _count(words: list[str], part: list[str]) -> int:
    return sum(words[i : i + len(part)] == part for i in range(len(words) - len(part) + 1))


def left_out(raw: str, text: str, language: str = "") -> list[str]:
    """The fillers heard and not written, each once, in the order they were said."""

    heard, written = ([word for word, *_ in tokens(value)] for value in (raw, text))
    if not written:
        return []
    kept = [word for word, *_ in tokens(remove_fillers(raw, language))]
    # A sound is never part of a sentence: it was left out if none is written.
    gone = {
        heard.index(word): word
        for word in dict.fromkeys(heard)
        if heard.count(word) > kept.count(word) and word not in written
    }
    # "Like" can be a word of the sentence: it was left out where the words around it stand side by
    # side in the text.
    said = [(i, word) for i, word in enumerate(heard) if word not in gone.values()]
    words = [word for _i, word in said]
    for tic in map(list, _TICS):
        size = len(tic)
        for at in range(len(words) - size + 1):
            if words[at : at + size] != tic:
                continue
            around = words[max(0, at - 2) : at] + words[at + size : at + size + 2]
            with_it = words[max(0, at - 2) : at + size + 2]
            if len(around) >= 2 and _count(written, around) and not _count(written, with_it):
                gone.setdefault(said[at][0], " ".join(tic).replace("i mean", "I mean"))
                break
    return list(dict.fromkeys(gone[i] for i in sorted(gone)))


def change_of_mind(raw: str, text: str, language: str = "") -> dict[str, str] | None:
    """{"from", "to"}: what was said first and what the text has in its place."""

    taken: list[tuple[str, str, str]] = []
    apply_backtrack(remove_fillers(re.sub(r"\s+", " ", raw).strip(), language), taken)
    heard = [word for word, *_ in tokens(raw)]
    found = tokens(text)
    written = [word for word, *_ in found]
    for first, marks, instead in taken:
        old, took_back, new = ([word for word, *_ in tokens(v)] for v in (first, marks, instead))
        if not old or not new or old == new:
            continue
        at = next((i for i in range(len(written)) if written[i : i + len(new)] == new), None)
        if at is None or _count(written, old) >= _count(heard, old):
            continue
        if _count(written, took_back) >= _count(heard, took_back):
            continue
        return {
            "from": first.strip(" .,!?;:"),
            "to": text[found[at][1] : found[at + len(new) - 1][2]],
        }
    return None


def words_a_minute(raw: str, seconds: float | None) -> int | None:
    """How fast ``raw`` was said, over the whole recording; None when too little was said."""

    words = len(raw.split())
    if not seconds or not MIN_WPM_SAMPLE_SECONDS <= seconds < 9e9 or words < MIN_WORDS:
        return None
    speed = words * 60 / seconds
    return round(speed) if speed <= MAX_PLAUSIBLE_WPM else None


def with_dictation(item: dict[str, Any], *, typing_wpm: int, language: str = "") -> dict[str, Any]:
    """What the setup page ticks off under a dictation (a row of the store)."""

    raw, text = str(item.get("raw_text") or ""), str(item.get("text") or "")
    return {
        "left_out": left_out(raw, text, language),
        "change": change_of_mind(raw, text, language),
        "spoken_wpm": words_a_minute(raw or text, item.get("duration_seconds")),
        "typing_wpm": typing_wpm,
    }
