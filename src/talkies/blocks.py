"""A long dictation as blocks, in the words it was said in: for looking it over (look_over.py).

No model. A new block begins at a sentence where enough speaks for a new subject: how long the
speaker paused before it, words people change the subject with ("Next thing", "And the tests"), and
whether what follows shares its words with what came before. What speaks against it: a sentence that
leans on the last one ("It should", "Because"). ``WEIGHTS`` were set on 40 invented rambles
(tests/fixtures/rambles, tuned_*.txt) and tried once on 21 others:
two of three changes of subject found (0.67), five of six blocks begun at one (0.83). The pauses in
all of them are drawn, not recorded.

Every word of the text is in one block, in order: a block is a span of the text and nothing else.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Any

from .terms import STOPWORDS, _set

LONG_PAUSE = 1.2  # seconds: what a pause has to last to count as one between two things
MOST = 24  # blocks: more than this is a list of sentences again
LEAST_WORDS = 5  # a block shorter than this goes with the one after it ("Okay. So.")
TITLE_WORDS = 8
KEYS = 3  # words in bold in one block, at most, and one for every KEY_EVERY words
KEY_EVERY = 10
EVERYWHERE = 0.4  # a word in more of the blocks than this tells none from another
NEAR = 45  # words on each side of a sentence's start that are compared


@dataclass(frozen=True, slots=True)
class Block:
    """One thing that was said. ``text`` is ``title`` and ``rest``, as they stand in the text."""

    text: str
    title: str
    rest: str
    keys: tuple[str, ...] = ()  # the words of ``rest`` to set in bold, as they are written there
    start: float | None = None  # seconds into the recording, where that is known
    end: float | None = None


@dataclass(frozen=True, slots=True)
class Change:
    """The speaker changed their mind: ``old`` was said first, then ``new``."""

    old: str
    new: str
    block: int = 0  # the block (its number) the new one is in


@dataclass(slots=True)
class _Word:
    text: str
    at: int  # where it stands in the text
    plain: str  # without marks, in small letters
    pause: float = 0.0  # before it, in seconds
    start: float | None = None
    end: float | None = None
    first: bool = False  # of a sentence
    why: float = field(default=-math.inf)  # what speaks for a block to begin here


# ---- when each word was said --------------------------------------------------------------------


def _plain(word: str) -> str:
    return re.sub(r"^\W+|\W+$", "", word).casefold().replace("’", "'")


def _takes(word: str) -> float:
    """About how long saying ``word`` takes. The models say when a word starts, not when it ends."""

    return 0.14 + 0.055 * len(_plain(word))


def heard(segments: Sequence[dict[str, Any]] | None) -> list[tuple[str, float, float]]:
    """The words of a transcript's timed lines with when each was said: (word, start, end). A line
    without the times of its words has them spread over it."""

    found: list[tuple[str, float, float]] = []
    for segment in segments or ():
        try:
            words = str(segment.get("text") or "").split()
            start, end = float(segment["start"]), float(segment["end"])
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
        if not words:
            continue
        times = segment.get("words")
        if isinstance(times, list) and len(times) > 1:
            # As many times as words, or the dictionary made one word of two: then by the share.
            share = (len(times) - 1) / max(1, len(words) - 1)
            starts = [
                float(times[min(len(times) - 1, round(i * share))]) for i in range(len(words))
            ]
            following = [*starts[1:], max(end, starts[-1] + _takes(words[-1]))]
            ends = [
                min(after, begin + _takes(word))
                for word, begin, after in zip(words, starts, following, strict=True)
            ]
        else:
            letters = sum(len(word) + 1 for word in words)
            starts, ends, at = [], [], start
            for word in words:
                starts.append(at)
                at += (end - start) * (len(word) + 1) / letters
                ends.append(at)
        found.extend(zip(words, starts, ends, strict=True))
    return found


def _time(words: list[_Word], said: list[tuple[str, float, float]]) -> None:
    """Give the words of the text the times of the same words as they were heard."""

    if not said:
        return
    ours, theirs = [word.plain for word in words], [_plain(one[0]) for one in said]
    before: tuple[int, int] | None = None  # the last two that are the same word
    for match in SequenceMatcher(None, ours, theirs, autojunk=False).get_matching_blocks():
        for step in range(match.size):
            mine, heard_at = match.a + step, match.b + step
            word = words[mine]
            word.start, word.end = said[heard_at][1], said[heard_at][2]
            if before is not None and mine == before[0] + 1:
                # What the cleanup took out between them ("um") was no part of either sentence.
                word.pause = max(0.0, word.start - said[before[1]][2])
            elif before is not None:
                gaps = [
                    (said[i][1] - said[i - 1][2], i) for i in range(before[1] + 1, heard_at + 1)
                ]
                longest = max(gaps, default=(0.0, 0))[0]
                word.pause = max(0.0, longest) if mine - before[0] <= 3 else 0.0
            before = (mine, heard_at)


# ---- where a block begins ------------------------------------------------------------------------

_LEAD = (
    r"(?:(?:okay|ok|alright|all right|right|so|well|now|and|then|oh|hmm|anyway|yeah|yes|but|um|uh"
    r"|what else|let me think)\b[\s,.…:?]*)*"
)
# Said to go on to something else.
_NEXT = re.compile(
    _LEAD + r"(?:"
    r"(?:the )?(?:next|other|last|final|only other|second|third|fourth|fifth) "
    r"(?:thing|problem|point|one|part|question|bit|topic|issue|idea|item)\b"
    r"|(?:and |oh )*(?:another|one more|one last|one other|two more) (?:things?|point|question)"
    r"|(?:moving|going) on\b|on to\b|next[,:]|next up\b|what else\b|lastly\b|finally[, ]"
    r"|(?:secondly|thirdly)\b|number (?:two|three|four|five|six)\b|separately\b|also[, ]"
    r"|(?:by the way|unrelated|different topic|on another note|one request|as for)\b"
    r"|(?:back to|about|regarding|going back to|thinking about|looking at|let me think about)\b"
    r"|(?:while you.re (?:in there|at it))\b"
    r")",
    re.IGNORECASE,
)
# A sentence that hangs on the one before.
_LEANS = re.compile(
    r"(?:and |but |so |or |then )?(?:it|it's|its|that|that's|that'll|this|these|those|they|they're"
    r"|them|he|he's|she|she's|because|which|or|not|no|yes|if so|otherwise|same|maybe|either|even"
    r"|instead|like|still|too|both|nobody|everybody|everything)\b",
    re.IGNORECASE,
)
# One that goes on about what the speaker thinks or wants, of this or of another thing.
_GOES_ON = re.compile(
    r"(?:and |but |so )?(?:i|i'd|i'm|i've|i'll|we|we're|we'd|we've|you|if|when|people|at|let's|let"
    r"|is|don't|just|as|what|who|how|sometimes|somebody|one|two|three)\b",
    re.IGNORECASE,
)
# What is wanted next, or something there is to say.
_WANTS = re.compile(
    r"(?:and |also |then |so |oh )*(?:(?:what )?i(?:'d| would)? (?:also )?(?:want|like|need"
    r"|have to)|we (?:also )?need|there(?:'s| is| are| was)|please|could you|can you|ask|tell"
    r"|send)\b",
    re.IGNORECASE,
)
# "And the search box": more of the same list, but another thing.
_AND = re.compile(r"(?:and|then) (?!i\b|we\b|you\b|so\b|if\b|when\b|then\b)\w", re.IGNORECASE)
# Back to something said before.
_BACK = re.compile(
    _LEAD + r"(?:actually|hang on|wait|on second thought|although|thinking about)\b",
    re.IGNORECASE,
)

# What each sign (``signs``) says for a new thing, or against it.
WEIGHTS = {
    "start": -1.45,
    "pause": 2.1,  # for each doubling of the pause over the speaker's usual one
    "long": 0.3,  # it is a long one
    "next": 3.1,
    "heading": 1.3,  # "The tests.", "Hiring."
    "leans": -2.0,
    "goes_on": -0.4,
    "wants": 1.6,
    "and": 1.7,
    "topic": 0.1,  # "The tone, it's ..."
    "back": 0.9,
    "apart": 0.2,  # nothing said before comes back in it
}
# A thing is seldom said in a few words: what a block shorter than BRIEF words costs.
BRIEF = 14
COST = 3.0


def _content(words: Sequence[_Word]) -> Counter[str]:
    return Counter(
        _stem(word.plain) for word in words if len(word.plain) > 2 and word.plain not in COMMON
    )


def _stem(word: str) -> str:
    """The word without its ending: "files" and "file" are one, "caching" and "cache"."""

    for ending in ("'s", "ing", "ed", "s"):
        if word.endswith(ending) and len(word) - len(ending) >= 3:
            word = word[: -len(ending)]
            break
    return word.removesuffix("e") if len(word) > 3 else word


def _alike(one: Counter[str], other: Counter[str]) -> float:
    both = sum(min(count, other[word]) for word, count in one.items())
    return both / math.sqrt(max(1, one.total()) * max(1, other.total()))


def _sentence(words: list[_Word], first: int) -> list[_Word]:
    end = first + 1
    while end < len(words) and not words[end].first:
        end += 1
    return words[first:end]


def signs(words: list[_Word], first: int, usual: float) -> dict[str, float]:
    """What speaks for a new block at the sentence beginning at ``first``, and against it."""

    word, sentence = words[first], _sentence(words, first)
    line = " ".join(one.text for one in sentence)
    before, after = words[max(0, first - NEAR) : first], words[first : first + NEAR]
    pause = min(word.pause, 4.0)
    return {
        "start": 1.0,
        "pause": max(-1.5, math.log2(max(pause, 0.1) / usual)) if usual else 0.0,
        "long": float(pause >= LONG_PAUSE),
        "next": float(_NEXT.match(line) is not None),
        "heading": float(_heading(sentence)),
        "leans": float(_LEANS.match(line) is not None and _NEXT.match(line) is None),
        "goes_on": float(_GOES_ON.match(line) is not None),
        "wants": float(_WANTS.match(line) is not None),
        "and": float(_AND.match(line) is not None and _LEANS.match(line) is None),
        "topic": float(_topic(sentence)),
        "back": float(_BACK.match(line) is not None),
        "apart": 1.0 - min(1.0, 3 * _alike(_content(before), _content(after))),
    }


def _heading(sentence: Sequence[_Word]) -> bool:
    """ "Hiring." or "The tests.": what the next lines are about, said by itself."""

    names = [word for word in sentence if word.plain not in _LEADS]
    if not names or names[0].plain in _LEANING or not sentence[-1].text.endswith((".", ":", "…")):
        return False
    return len(names) <= 3 and any(_telling(word) for word in names)


def _topic(sentence: Sequence[_Word]) -> bool:
    """ "The tone, it's ..." or "On the price, ...": the same with a comma."""

    names = [word for word in sentence if word.plain not in _LEADS][:5]
    if not names or names[0].plain in _LEANING:
        return False
    for count, word in enumerate(names, 1):
        if word.text.endswith((",", ":", "…")):
            return any(_telling(one) for one in names[:count])
    return False


_LEADS = _set(
    """
    okay ok right so well now and then oh hmm anyway alright yeah but
    """
)
_LEANING = _set(
    """
    it that this they not no yes because he she i we you if when
    """
)


def _usual(words: Sequence[_Word]) -> float:
    """The pause this speaker makes between two sentences of one thing; 0 when no word has its
    time, and the words alone have to tell."""

    if not any(word.pause for word in words):
        return 0.0
    between = sorted(word.pause for word in words[1:] if word.first and word.pause)
    if len(between) < 4:
        return 0.7
    return min(1.2, max(0.35, between[len(between) // 2]))


def _starts(words: list[_Word], text: str) -> None:
    """Mark the words a sentence begins with; in a text without full stops, those after a long
    pause as well."""

    words[0].first = True
    since = 0
    for index in range(1, len(words)):
        word, last = words[index], words[index - 1]
        ends = re.search(r"[.!?…][\"'”’)\]]*$", last.text) is not None
        if ends and last.text.endswith("…") and word.text[:1].islower():
            ends = False  # a search for the word, in the middle of a sentence
        if ends and re.fullmatch(r"(?:\w\.|Mr\.|Mrs\.|Dr\.|e\.g\.|i\.e\.|vs\.)", last.text):
            ends = False
        between = text[last.at + len(last.text) : word.at]
        since += 1
        unmarked = since > 40 and word.pause >= LONG_PAUSE and last.plain not in _OPEN
        cued = word.pause >= LONG_PAUSE / 2 and _NEXT.match(text[word.at : word.at + 60])
        cued = cued and last.text.endswith(",") and word.plain != "also"
        if ends or "\n" in between or unmarked or cued:
            word.first = True
            since = 0


# After one of these a sentence goes on, however long the pause.
_OPEN = _set(
    """
    the a an of to in on at for with and or but that this is are was were my your our its as so
    because if when which who than from by about into like
    """
)


def _words(text: str, segments: Sequence[dict[str, Any]] | None) -> list[_Word]:
    words = [_Word(m.group(), m.start(), _plain(m.group())) for m in re.finditer(r"\S+", text)]
    if words:
        _time(words, heard(segments))
        _starts(words, text)
    return words


def split(text: str, segments: Sequence[dict[str, Any]] | None = None) -> list[Block]:
    """``text`` in blocks. ``segments``: the timed lines of its recording (live.Segment), as they
    were heard; without them only the words can tell."""

    words = _words(text, segments)
    if not words:
        return []
    begins = _begins(words)
    # How many sentences have it: "byte for byte" is said once.
    counts, sentence = Counter(), 0
    seen: dict[str, int] = {}
    for word in words:
        sentence += word.first
        stem = _stem(word.plain)
        if _telling(word) and seen.get(stem) != sentence:
            seen[stem] = sentence
            counts[stem] += 1
    names = _names(words)
    spans = list(zip(begins, [*begins[1:], len(words)], strict=True))
    if len(spans) > 3:
        within = Counter(
            stem
            for first, end in spans
            for stem in {_stem(word.plain) for word in words[first:end] if _telling(word)}
        )
        for stem, count in within.items():
            if count > EVERYWHERE * len(spans):
                del counts[stem]
    return [_block(text, words, first, end, counts, names) for first, end in spans]


def _begins(words: list[_Word]) -> list[int]:
    """The words the blocks begin at: of all ways to cut, the one with the most speaking for it."""

    usual = _usual(words)
    places = [0]
    for index in range(1, len(words)):
        if words[index].first:
            found = signs(words, index, usual)
            words[index].why = sum(WEIGHTS[name] * value for name, value in found.items())
            if words[index].why > 0:
                places.append(index)
    if len(places) > 60:  # of an hour: the likeliest are enough
        places = sorted([0, *sorted(places[1:], key=lambda one: -words[one].why)[:59]])
    # best[many][last]: the most there is for many + 1 blocks, the last beginning at places[last],
    # and which place the one before it begins at.
    best: list[dict[int, tuple[float, int]]] = [{0: (0.0, -1)}]
    for _ in range(1, min(MOST, len(places))):
        row: dict[int, tuple[float, int]] = {}
        for last in range(1, len(places)):
            ways = [
                (worth - _brief(places[last] - places[before]) + words[places[last]].why, before)
                for before, (worth, _before) in best[-1].items()
                if before < last
            ]
            if ways:
                row[last] = max(ways)
        best.append(row)
    _worth, many, last = max(
        (worth - _brief(len(words) - places[last]), many, last)
        for many, row in enumerate(best)
        for last, (worth, _before) in row.items()
    )
    begins = []
    for number in range(many, -1, -1):
        begins.append(places[last])
        last = best[number][last][1]
    return begins[::-1]


def _brief(count: int) -> float:
    if count < LEAST_WORDS:
        return 20.0
    return COST * max(0, BRIEF - count) / BRIEF


# ---- its title and its key words -----------------------------------------------------------------

COMMON = STOPWORDS | _set(
    """
    actually again already always another answer anyway ask away back bad believe better big bit
    bunch call came can't cannot care change changed check come comes course day days different
    doesn't don't done easy eight end enough even every everybody everyone everywhere fact far
    feel feels fifty figure find fine first five forty four give gives good great half hand
    happen happens hard he's here's hour hours how's hundred i'd i'll i'm i've idea important
    instead isn't it'll it's job keep kind know last least less let's line lines little long
    look looked looking looks lot lots make makes making matter maybe mean means million minute
    minutes month months more morning moving need needs never new next nice night nine nobody
    nothing old one ones order own part past place point probably problem put quite rather read
    ready really reason right row run said same say second see seen self send seven shouldn't
    show side simple since six sixty small somebody somehow sometimes soon sort start started
    still stop stuff sure take takes tell ten that's there's they'll they're thing things think
    third thirty thousand three today together tomorrow tonight true try trying turn twenty
    twice two use used using want wanted wants way ways we'd we'll we're we've week weeks well
    went what's whatever where's whole won't word words work working works worse worst write
    wrong wrote year years yesterday yet you'd you'll you're you've zero
    """
)


def _telling(word: _Word) -> bool:
    return len(word.plain) > 2 and word.plain not in COMMON and not word.plain.isdigit()


def _names(words: Sequence[_Word]) -> set[str]:
    """Words written as a name is: a capital inside a sentence, or as code is."""

    found = set()
    for word in words:
        core = re.sub(r"^\W+|\W+$", "", word.text)
        capital = core[:1].isupper() and not word.first and core not in {"I"}
        coded = re.search(r"[a-z][A-Z]|_|\w\.\w|\d[A-Za-z]|[A-Za-z]\d", core)
        if (capital or coded) and len(core) > 1 and word.plain not in COMMON:
            found.add(word.plain)
    return found


def _block(
    text: str,
    words: list[_Word],
    first: int,
    end: int,
    counts: Counter[str],
    names: set[str],
) -> Block:
    inside = words[first:end]
    stop = words[end].at if end < len(words) else len(text)
    whole = text[inside[0].at : stop].rstrip()
    cut = _title_end(inside)
    split_at = inside[cut].at - inside[0].at if cut < len(inside) else len(whole)
    return Block(
        text=whole,
        title=whole[:split_at].rstrip(),
        rest=whole[split_at:],
        keys=_keys(inside[cut:], counts, names),
        start=next((word.start for word in inside if word.start is not None), None),
        end=next((word.end for word in reversed(inside) if word.end is not None), None),
    )


def _title_end(words: Sequence[_Word]) -> int:
    """How many of a block's words are its title: its first sentence, or as much of it as goes on
    one line, up to a comma where there is one."""

    ends = next((i for i in range(1, len(words)) if words[i].first), len(words))
    # "Okay." or "Then the tests." alone says little: the sentence after it is part of the title.
    if ends < 3:
        ends = next((i for i in range(ends + 1, len(words)) if words[i].first), len(words))
    if ends <= TITLE_WORDS + 2:
        return ends
    for count in range(TITLE_WORDS + 1, 3, -1):
        if words[count - 1].text.endswith((",", ";", ":", ".", "…", "?")):
            return count
    count = TITLE_WORDS
    while count > 4 and words[count - 1].plain in _OPEN:
        count -= 1
    return count


def _keys(words: Sequence[_Word], counts: Counter[str], names: set[str]) -> tuple[str, ...]:
    """The words of a block to set in bold: names, and what is said again and again, by counting."""

    here = Counter(_stem(word.plain) for word in words if _telling(word))
    worth: dict[str, tuple[float, int, str]] = {}
    for index, word in enumerate(words):
        stem = _stem(word.plain)
        if not _telling(word) or stem in worth:
            continue
        name = word.plain in names
        if counts[stem] < 2 and not (name and counts[stem]):
            continue
        score = here[stem] + 0.5 * min(counts[stem], 4) + 2.0 * name + min(len(stem), 8) / 8
        core = re.sub(r"^\W+|\W+$", "", word.text)
        worth[stem] = (score, index, core)
    most = min(KEYS, 1 + len(words) // KEY_EVERY) if len(words) >= 4 else 0
    best = sorted(sorted(worth.values(), key=lambda one: -one[0])[:most], key=lambda one: one[1])
    return tuple(core for _score, _index, core in best)
