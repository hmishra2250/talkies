"""Say the right word: what is said with the correction key changes the dictation before it.

Hold Shift and the talk key and say only what it should have been. "Priya" finds the "Kriya" that
sounds most like it; "at four on Wednesday" replaces what stands between the words that match;
"spell that K R I Y A" and the spoken edits of edits.py ("delete that", "change X to Y") work too.

``match`` says what would change, and changes nothing. It refuses rather than guess: a word changed
that was right is far worse than one still wrong, since the user is looking at the wrong one and
nobody would notice the other. Two places that fit equally well are both offered.

Pure: nothing is stored, logged or sent, and no model is asked. English, and Hindi written in Latin
letters, are heard by their sound; words in other scripts only by the words around them.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, replace
from functools import lru_cache

from . import edits
from .project_terms import one_of
from .text import common_word, known_word

SAID_WORDS = 12  # more than this is no correction but a dictation, unless its ends match
CHOICES = 2  # as many places as the pill can offer
CONTEXT_WORDS = 1  # beside the word, where two places are told apart

ALIKE = 0.74  # how much a word must sound like the one it replaces
ALIKE_SPLIT = 0.80  # ... one word for several, or several for one
SMALL_WORD_ADDS = 0.10  # a small word belongs to it ("read is" for Redis) if it adds so much
ALIKE_BESIDE = 0.60  # ... next to a word that matches ("with Priya")
ALIKE_NAMED = 0.60  # ... named to be changed ("change Korea to Priya")
ALIKE_SPELLED = 0.50  # ... spelled out, letter by letter: the word itself is certain
CLOSE = 0.12  # nearer together than this, two places fit equally well

CHANGE, CHOOSE, COMMAND, SAME, NONE = "change", "choose", "command", "same", "none"


@dataclass(frozen=True, slots=True)
class Change:
    """One place where what was said fits."""

    start: int
    end: int
    old: str
    new: str
    text: str  # the whole dictation with the change made
    where: str = ""  # the words around it, to tell it from the other place
    score: float = 0.0


@dataclass(frozen=True, slots=True)
class Found:
    """What a correction comes to. ``kind``: "change" (one place), "choose" (two), "command" (a
    spoken edit, in ``result``), "same" (it already says so) or "none", with ``why``."""

    kind: str
    said: str
    changes: tuple[Change, ...] = ()
    result: edits.Result | None = None
    command: edits.SpokenEdit | None = None
    why: str = ""


def match(
    said: str,
    text: str,
    *,
    spellings: Sequence[str] = (),
    previous: str | None = None,
    raw: str = "",
) -> Found:
    """What ``said`` corrects in ``text``, the dictation as it stands. ``spellings``: names and
    terms as the user's dictionary and project write them. ``previous``: the text before the last
    correction, for "undo that". ``raw``: the words as recognised, for the commands, which the
    cleanup would have taken out."""

    shown = " ".join(said.split()).strip(_ENDS)
    text_words = _tokens(text)
    if not shown and not raw.strip():
        return Found(NONE, "", why="Nothing was said")
    if command := _command(raw.strip() or shown, shown, text, text_words, previous, spellings):
        return command
    words = [token.word for token in _tokens(shown)]
    if not words or not text_words:
        return Found(NONE, shown)
    if spelled := _spelled(words):
        return _place_spelled(spelled, shown, text, text_words, spellings)
    places: list[_Place] = []
    verbatim = _is_in(words, text_words)
    named = _as_written(shown, spellings) != shown  # one name of the dictionary's, in two words
    if len(words) > 1 and not verbatim and not named:
        places = _by_overlap(words, text_words)
    if not places and len(words) <= 5:
        places = _by_sound(words, text_words, spellings, verbatim=verbatim)
        if _kind(words[0]) == "number" or (not places and not verbatim):
            places += _by_kind(words, text_words)
    found = _answer(places, shown, text, text_words, spellings)
    if found.kind == NONE and verbatim:
        return Found(SAME, shown)
    return found


# ---- words ---------------------------------------------------------------------------------------

_ENDS = " \t\n\"'“”‘’«»()[]{}<>.,!?…;:"
_EDGES = _ENDS + "*—–"


@dataclass(frozen=True, slots=True)
class _Token:
    word: str  # without the punctuation at its edges
    start: int
    end: int
    key: str  # what two words are compared by
    small: bool  # one of _SMALL, and not a name written like one ("lunch with Any")


@dataclass(frozen=True, slots=True)
class _Place:
    """Words ``first`` up to ``last`` of the text, and the words said for them."""

    first: int
    last: int
    new: str
    score: float
    exact: bool = False  # ``new`` is spelled as it is to be written


def _tokens(text: str) -> list[_Token]:
    found = []
    for piece in re.finditer(r"[^\s—–]+", text):
        word, start = piece.group(), piece.start()
        left = len(word) - len(word.lstrip(_EDGES))
        word = word[left:].rstrip(_EDGES)
        if word and any(char.isalnum() for char in word):
            start += left
            key = _key(word)
            named = word[:1].isupper() and len(word) > 1 and not _opens(text, start)
            small = key in _SMALL and not named
            found.append(_Token(word, start, start + len(word), key, small))
    return found


def _opens(text: str, start: int) -> bool:
    """Whether a sentence begins here, or a line of a list."""

    before = text[:start].rstrip(" \t\"'“‘(*-")
    return not before or before[-1] in ".!?\n:"


_NUMBER_WORDS = (
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen"
    " fifteen sixteen seventeen eighteen nineteen twenty"
)
_NUMBERS = {word: str(number) for number, word in enumerate(_NUMBER_WORDS.split())}
_NUMBERS |= {"thirty": "30", "forty": "40", "fifty": "50", "sixty": "60", "seventy": "70"}
_NUMBERS |= {"eighty": "80", "ninety": "90", "hundred": "100", "thousand": "1000"}
_IN_WORDS = {digits: word for word, digits in _NUMBERS.items() if len(digits) < 3}


@lru_cache(maxsize=20_000)
def _key(word: str) -> str:
    plain = unicodedata.normalize("NFKC", word).casefold().replace("’", "'")
    return _NUMBERS.get(plain, plain)


# Words that say nothing about which place is meant, and are never swapped by sound alone: too many
# others sound like them.
_SMALL = one_of(
    "a an the this that these those to of in on at is are was were be been am and or for from with"
    " by as it its if so not no but we you i he she they my your our their his her me him us them"
    " have has had do does did can will would should could all any some up out off over than then"
    " there here what when who how why where which just also very too well about into"
    " ka ke ki ko se mein me hai hain ho tha thi aur ya bhi toh to na nahi ek yeh ye woh wo kya"
)


def _small(key: str) -> bool:
    return key in _SMALL


def _strength(keys: Sequence[str]) -> int:
    """How surely words that match say where: "Wednesday" more than "on"."""

    return sum(1 if _small(key) or len(key) < 3 else 2 for key in keys)


def _is_in(words: list[str], tokens: list[_Token]) -> bool:
    keys = [_key(word) for word in words]
    size = len(keys)
    return any(
        [token.key for token in tokens[at : at + size]] == keys
        for at in range(len(tokens) - size + 1)
    )


# Things of one kind stand for each other where they don't sound alike: "four" for "three".
_DAYS = one_of(
    "monday tuesday wednesday thursday friday saturday sunday today tomorrow yesterday tonight"
)
_MONTHS = one_of(
    "january february march april may june july august september october november december"
)
_ORDINALS = one_of(
    "first second third fourth fifth sixth seventh eighth ninth tenth last next previous"
)
_PARTS = one_of("morning afternoon evening noon midnight night")
_NUMBER = re.compile(r"[$€£₹#v]?\d[\d.,:]*(?:%|[a-z]{1,2})?\Z")


def _kind(word: str) -> str:
    key = _key(word)
    if _NUMBER.match(key):
        return "number"
    if key in {"march", "may"} and word.islower():
        return ""
    kinds = (("day", _DAYS), ("month", _MONTHS), ("ordinal", _ORDINALS), ("part", _PARTS))
    return next((kind for kind, words in kinds if key in words), "")


def _same_kind(new: Sequence[str], old: Sequence[str]) -> bool:
    if len(new) != 1 or len(old) != 1:
        return False
    kind = _kind(new[0])
    return bool(kind) and kind == _kind(old[0]) and _key(new[0]) != _key(old[0])


# ---- sound ---------------------------------------------------------------------------------------

# Letters to sounds, roughly: enough to compare two spellings, not to say either. In order.
_LETTERS = tuple(
    (re.compile(pattern), sound)
    for pattern, sound in (
        (r"^(?:kn|gn|pn)", "n"),
        (r"^wr", "r"),
        (r"^ps(?=[eiy])", "s"),
        (r"^x", "z"),
        (r"^wh(?=o)", "h"),
        (r"wh", "w"),
        (r"^hour|^our$", "aur"),
        (r"[ts]ion", "Sn"),
        (r"cious|tious|xious", "Ss"),
        (r"ture", "Cr"),
        (r"eigh", "e"),
        (r"igh", "i"),
        (r"augh|ough", "o"),
        (r"mb$", "m"),
        (r"sch|sh|sz", "S"),
        (r"tch", "C"),
        (r"ch(?=[rl])", "k"),
        (r"che$", "S"),
        (r"ch", "C"),
        (r"ph", "f"),
        (r"th", "T"),
        (r"([bdgkpj])h", r"\1"),
        (r"gh", ""),
        (r"d?ge(?=$|[^aou])", "J"),
        (r"dg", "J"),
        (r"g(?=[iy])", "J"),
        (r"j", "J"),
        (r"ck|cq", "k"),
        (r"cc(?=[eiy])", "ks"),
        (r"c(?=[eiy])", "s"),
        (r"qu", "kw"),
        (r"[cq]", "k"),
        (r"x", "ks"),
        (r"(?<=[^aeiou])e$", ""),
        (r"(?<=[^aeiou])es$", "s"),
        (r"ee|ea|ie|ei|ey$", "i"),
        (r"oo|ou|ue|ew|eu", "u"),
        (r"ai|ay", "e"),
        (r"oa|ow|au|aw", "o"),
        (r"^y(?=[aeiou])|(?<=[aeiou])y(?=[aeiou])", "Y"),
        (r"y", "i"),
        (r"(.)\1+", r"\1"),
    )
)
_VOWELS = frozenset("aeiou")
_WEIGHTS = {**dict.fromkeys(_VOWELS, 0.6), "h": 0.4, "w": 0.7, "Y": 0.5}
_NEAR: dict[frozenset[str], float] = {
    frozenset(pair): cost
    for cost, pairs in (
        (0.15, "sz"),
        (0.2, "pb td kg fv CJ Tt Td SC"),
        (0.3, "SJ vw fT zJ iY"),
        (0.35, "mn sS zS uw gJ"),
        (0.45, "sT vb sC lr nl kC"),
        (0.5, "pt pk tk bd bg dg kT pf"),
        (0.6, "bk dk pg gt pd bt nm hf hk"),
    )
    for pair in pairs.split()
}


@lru_cache(maxsize=50_000)
def _sounds(phrase: str) -> str:
    """A word or phrase as it sounds, one letter a sound."""

    return "".join(_word_sounds(word) for word in phrase.split())


_LETTER_SOUNDS = "e bi si di i ef Ji eC ai Je ke el em en o pi kiu ar es ti iu vi dablu eks wai zi"
_LETTER_NAMES = dict(
    zip(
        "abcdefghijklmnopqrstuvwxyz",
        _LETTER_SOUNDS.split(),
        strict=True,
    )
)


def _word_sounds(word: str) -> str:
    plain = unicodedata.normalize("NFKD", word.replace("’", "").replace("'", ""))
    # "UploadClient" and "upload client" sound the same; "SQL" and "PR" are said by letter.
    parts = re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+", plain)
    said = []
    for part in parts:
        if part.isdigit():
            part = _IN_WORDS.get(part, " ".join(_IN_WORDS.get(digit, "") for digit in part))
            said.extend(_letters_to_sounds(piece) for piece in part.split())
        elif part.isupper() and _said_by_letter(part):
            said.append("".join(_LETTER_NAMES.get(char, "") for char in part.casefold()))
        else:
            said.append(_letters_to_sounds(part.casefold()))
    return re.sub(r"(.)\1+", r"\1", "".join(said))


def _said_by_letter(part: str) -> bool:
    """SQL and PR are; NASA, YAML and a shouted word are not."""

    vowel = any(char in "AEIOU" for char in part[1:])
    return 1 < len(part) <= 4 and not vowel and not known_word(part)


def _letters_to_sounds(letters: str) -> str:
    for pattern, sound in _LETTERS:
        letters = pattern.sub(sound, letters)
    return letters


def _weight(sound: str) -> float:
    return _WEIGHTS.get(sound, 1.0)


@lru_cache(maxsize=4_000)
def _swap_cost(one: str, other: str) -> float:
    if one == other:
        return 0.0
    if one in _VOWELS and other in _VOWELS:
        return 0.2
    return _NEAR.get(frozenset((one, other)), max(_weight(one), _weight(other)))


def alike(one: str, other: str, least: float = 0.0) -> float:
    """How alike two words or phrases sound: 1 for the same, 0 for nothing in common, or for
    less than ``least``, which is found out sooner."""

    return _alike(_sounds(one), _sounds(other), least)


@lru_cache(maxsize=100_000)
def _alike(first: str, second: str, least: float) -> float:
    if not first or not second:
        return 0.0
    if first == second:
        return 1.0
    long, short = sum(map(_weight, first)), sum(map(_weight, second))
    longest = max(long, short)
    allowed = (1.0 - least) * longest + 1e-9
    if abs(long - short) * 0.8 > allowed:
        return 0.0
    row = [0.0]
    for sound in second:
        row.append(row[-1] + _weight(sound) * 0.8)
    for sound in first:
        gone = _weight(sound) * 0.8
        # An r after a vowel is said by some and not by others; so is a vowel between consonants.
        before, row = row, [row[0] + gone]
        for at, other_sound in enumerate(second):
            row.append(
                min(
                    before[at + 1] + gone,
                    row[at] + _weight(other_sound) * 0.8,
                    before[at] + _swap_cost(sound, other_sound),
                )
            )
        if min(row) > allowed:
            return 0.0
    return max(0.0, 1.0 - row[-1] / longest)


_SAID_THE_SAME = (
    "their/there/they’re to/too/two its/it’s your/you’re hear/here right/write by/buy/bye"
    " know/no knew/new which/witch weather/whether where/wear week/weak wait/weight"
    " piece/peace plain/plane role/roll hole/whole meet/meat for/four one/won eight/ate"
    " cache/cash queue/cue byte/bite site/sight/cite route/root sync/sink kernel/colonel"
    " bass/base suite/sweet principal/principle brake/break main/mane mail/male pane/pain"
    " tail/tale threw/through past/passed cereal/serial complement/compliment led/lead"
    " allowed/aloud board/bored capital/capitol council/counsel dual/duel fair/fare"
    " hour/our idle/idol patience/patients presence/presents scene/seen sell/cell"
    " sent/cent/scent some/sum son/sun steal/steel story/storey vary/very waste/waist"
    " wood/would affect/effect accept/except lose/loose then/than JSON/Jason SQL/sequel"
    " doc/dock pseudo/sudo canvas/canvass discreet/discrete stationary/stationery"
)
# Written differently and said the same, so the recogniser writes the wrong one again when it is
# said again. With two of them, the other is meant; with three, both others are offered.
_HOMOPHONES = tuple(tuple(group.split("/")) for group in _SAID_THE_SAME.split())
_SAID_ALIKE: dict[str, tuple[str, ...]] = {
    _key(word): tuple(other for other in group if other != word)
    for group in _HOMOPHONES
    for word in group
}


# ---- finding the place ---------------------------------------------------------------------------


def _by_overlap(words: list[str], tokens: list[_Token]) -> list[_Place]:
    """A phrase said again whose first or last words are in the text: the part that isn't takes
    the place of what stands there."""

    keys = [_key(word) for word in words]
    there = [token.key for token in tokens]
    size, count = len(keys), len(there)
    starts = [(at, _run(keys, there[at:])) for at in range(count) if there[at] == keys[0]]
    ends = [
        (at, _run(keys[::-1], there[:at][::-1]))
        for at in range(1, count + 1)
        if there[at - 1] == keys[-1]
    ]
    places: list[_Place] = []

    def add(first: int, last: int, new: list[str], score: float) -> None:
        places.append(_Place(first, last, " ".join(new), score))

    for at, before in starts:
        for upto, after in ends:
            after = min(after, size - before)
            first, last = at + before, upto - after
            new = words[before : size - after]
            if last < first or not new or last - first > len(new) + 2:
                continue
            anchors = _strength(keys[:before]) + _strength(keys[size - after :])
            old = there[first:last]
            fits = _fits(new, tokens[first:last])
            if not old:
                # Words left out, put in: only between words that say for sure where.
                if anchors < 4 or len(new) > 3:
                    continue
            elif anchors < 3 and fits < 0.5:
                continue
            add(first, last, new, 1.0 + anchors + 2 * fits - 0.5 * abs(len(new) - len(old)))
    if places:
        return places
    if size > SAID_WORDS:
        return []
    for at, before in starts:
        first, new = at + before, words[before:]
        for last in range(first + 1, min(first + len(new) + 2, count) + 1):
            if (fits := _fits(new, tokens[first:last])) >= ALIKE_BESIDE:
                add(first, last, new, 2 * fits + 0.3 * _strength(keys[:before]))
    for upto, after in ends:
        last, new = upto - after, words[: size - after]
        for first in range(max(0, last - len(new) - 1), last):
            if (fits := _fits(new, tokens[first:last])) >= ALIKE_BESIDE:
                add(first, last, new, 2 * fits + 0.3 * _strength(keys[size - after :]))
    return places


def _run(keys: Sequence[str], there: Sequence[str]) -> int:
    """How many of the first words are the same, short of all those said."""

    count = 0
    for one, other in zip(keys, there, strict=False):
        if one != other:
            break
        count += 1
    return min(count, len(keys) - 1)


def _fits(new: list[str], old: list[_Token]) -> float:
    """How well words said would stand for these: by sound, or as things of one kind."""

    written = [token.word for token in old]
    if _same_kind(new, written):
        return 1.0
    kinds = {_kind(new[0])} if len(new) == 1 else set()
    if kinds - {""} and not {_kind(word) for word in written} & kinds:
        return 0.0  # "four" is no other word for "for the"
    if len(new) > 1 and _brings_a_number(new, written):
        return 0.0
    return alike(" ".join(new), " ".join(written))


def _brings_a_number(new: Sequence[str], old: Sequence[str]) -> bool:
    """ "Three times", where no number was: it is no other word for "failed twice"."""

    return "number" in map(_kind, new) and "number" not in map(_kind, old)


def _by_sound(
    words: list[str],
    tokens: list[_Token],
    spellings: Sequence[str],
    *,
    verbatim: bool,
    least: float = ALIKE,
) -> list[_Place]:
    """The words of the text that sound most like those said."""

    said = " ".join(words)
    keys = [_key(word) for word in words]
    places: list[_Place] = []
    if len(words) == 1:
        places += _homophones(words[0], tokens)
        if places:
            return places
    if verbatim:
        # Heard the same way again: the dictionary may know what it should be.
        known = [name for name in spellings if 1 > alike(name, said) >= 0.8 or _twin(name, said)]
        known = [name for name in dict.fromkeys(known) if _key(name) != _key(said)]
        if said[1:] != said[1:].lower():
            known = [said]  # the same letters, written RAG or UploadClient this time
        size = len(words)
        places = [
            _Place(at, at + size, name, 1.0, exact=True)
            for name in known
            for at in range(len(tokens) - size + 1)
            if [token.key for token in tokens[at : at + size]] == keys
        ]
        if places or size > 1:
            return places
        least = ALIKE_SPLIT  # said right once, and wrong somewhere else
    # Too much sounds like a small word: only what is no word at all can have been meant for one.
    only_odd = all(map(_small, keys))
    sure = False
    for size in range(1, len(words) + 3):
        for first in range(len(tokens) - size + 1):
            window = tokens[first : first + size]
            if not _side_by_side(window) or all(token.small for token in window):
                continue
            if size > 1 and window[0].small and window[-1].small:
                continue
            enough = max(least, ALIKE_SPLIT) if size != len(words) else least
            # One just short of enough is no answer, but it can put another in doubt.
            written = " ".join(token.word for token in window)
            score = alike(said, written, enough - CLOSE)
            if _OWNS.search(written) and not _OWNS.search(said):
                # "Kriya's" is as much a Kriya as "Kriya" is, and keeps its ending.
                score = max(score, alike(said, _OWNS.sub("", written), enough - CLOSE))
            if score < enough - CLOSE:
                continue
            certain = score >= enough
            if _another_kind(words, window) or [token.key for token in window] == keys:
                continue
            if size > 1 and _without_the_small(said, window) > score - SMALL_WORD_ADDS:
                continue  # "Olive for" is no better an Oliver than "Olive"
            # Of two that sound alike, the one that is no word is the likelier mistake.
            odd = any(not known_word(token.key) for token in window if token.key.isalpha())
            if only_odd and (not odd or size > 1):
                continue
            spelled = any(token.word in spellings for token in window)
            score += (0.04 if odd else 0.0) - (0.08 if spelled else 0.0) - 0.02 * (size - 1)
            places.append(_Place(first, first + size, said, score))
            sure = sure or certain
    return places if sure else []


_OWNS = re.compile(r"['’]s\Z")


def _without_the_small(said: str, window: list[_Token]) -> float:
    """How well the words fit without a small one at either end; 0 with none there."""

    if not (window[0].small or window[-1].small):
        return 0.0
    kept = window[1:] if window[0].small else window[:-1]
    fits = alike(said, " ".join(token.word for token in kept))
    # It is likelier part of the word when the word begins as it does: "and tropic", Anthropic.
    begins = window[0].small and _sounds(said)[:1] == _sounds(window[0].word)[:1]
    return fits - SMALL_WORD_ADDS / 2 if begins else fits


def _twin(name: str, said: str) -> bool:
    return alike(name, said) == 1 and _key(name) != _key(said)


def _another_kind(words: list[str], window: list[_Token]) -> bool:
    """A number is no other word for a name, however alike they sound, nor a day for one."""

    if len(words) != 1 or len(window) != 1:
        return _brings_a_number(words, [token.word for token in window])
    one, other = _kind(words[0]), _kind(window[0].word)
    return "number" in (one, other) and one != other


def _homophones(word: str, tokens: list[_Token]) -> list[_Place]:
    others = _SAID_ALIKE.get(_key(word), ())
    keys = {_key(other) for other in others}
    counts = _kind(word) == "number"
    places = [
        _Place(at, at + 1, word, 1.0 if counts else 1.1)
        for at, token in enumerate(tokens)
        if token.key in keys
        and token.key != _key(word)
        # "For a while" was never "four a while".
        and not (counts and (at + 1 == len(tokens) or tokens[at + 1].small))
    ]
    # Written as said already: it is one of the others that is meant.
    return places + [
        _Place(at, at + 1, other, 1.1, exact=True)
        for at, token in enumerate(tokens)
        if token.key == _key(word)
        for other in others
    ]


def _side_by_side(window: list[_Token]) -> bool:
    return all(one.end + 1 == other.start for one, other in zip(window, window[1:], strict=False))


def _by_kind(words: list[str], tokens: list[_Token]) -> list[_Place]:
    """ "Thursday", where only one day is named."""

    return [
        _Place(at, at + 1, words[0], 1.0)
        for at, token in enumerate(tokens)
        if _same_kind(words, [token.word])
    ]


# ---- spelled out ---------------------------------------------------------------------------------

_SPELL = re.compile(
    r"(?i)^(?:no[, ]+)?(?:(?:it(?:['’]s| is)|that(?:['’]s| is))\s+)?(?:spell(?:ed|t)?|write)"
    r"(?:\s+(?:that|it|as|this|like))*\s+"
)
_CAPITAL = one_of("capital cap uppercase")


def _spelled(words: list[str]) -> str:
    """The word that was said letter by letter ("K R I Y A", "spell that K-R-I-Y-A", "Priya, P R
    I Y A"), in small letters but for those said as capitals; "" when none was."""

    phrase = _SPELL.sub("", " ".join(words))
    asked = phrase != " ".join(words)
    letters: list[str] = []
    capital = False
    double = 1
    pieces = [piece for piece in re.split(r"[\s\-.,]+", phrase) if piece]
    for at, piece in enumerate(pieces):
        if piece.casefold() in _CAPITAL and at + 1 < len(pieces):
            capital = True
        elif piece.casefold() == "double" and at + 1 < len(pieces):
            double = 2
        elif len(piece) == 1 and piece.isalnum():
            letters.append((piece.upper() if capital else piece.lower()) * double)
            capital, double = False, 1
        elif asked and len(pieces) == 1 and piece.isupper() and piece.isalpha():
            return piece.lower()  # the recogniser ran the letters together
        elif at == 0 and not letters and len(pieces) > 3:
            continue  # the word itself, before its letters
        else:
            return ""
    return "".join(letters) if len("".join(letters)) > 1 and len(letters) > 1 else ""


def _place_spelled(
    spelled: str, said: str, text: str, tokens: list[_Token], spellings: Sequence[str]
) -> Found:
    if any(token.key == _key(spelled) and token.word == spelled for token in tokens):
        return Found(SAME, spelled)
    known = next((name for name in spellings if _key(name) == _key(spelled)), "")
    new = known or spelled
    places = []
    for size in (1, 2, 3):
        for first in range(len(tokens) - size + 1):
            window = tokens[first : first + size]
            if not _side_by_side(window) or all(token.small for token in window):
                continue
            if any(len(token.word) == 1 for token in window):
                continue  # letters in the text itself: which of them is meant isn't said
            written = " ".join(token.word for token in window)
            score = max(alike(new, written), _letters_alike(new, written) - 0.05)
            if score >= (ALIKE_SPELLED if size == 1 else ALIKE_SPLIT):
                places.append(_Place(first, first + size, new, score, exact=bool(known)))
    if not places and len(tokens) == 1:
        places = [_Place(0, 1, new, 1.0, exact=bool(known))]
    found = _answer(places, new, text, tokens, spellings, spelled=True)
    return found if found.kind != NONE else replace(found, said=new)


def _letters_alike(one: str, other: str) -> float:
    from difflib import SequenceMatcher

    one, other = _key(one), _key(other).replace(" ", "")
    return SequenceMatcher(None, one, other, autojunk=False).ratio()


# ---- commands ------------------------------------------------------------------------------------


def _command(
    raw: str,
    said: str,
    text: str,
    tokens: list[_Token],
    previous: str | None,
    spellings: Sequence[str],
) -> Found | None:
    """What spoken edits know. "Change X to Y" also takes Y in letters, and an X that was itself
    heard a little differently; without an X in the text it is refused, not tried as a phrase."""

    command = edits.parse(raw)
    if command is None:
        return None
    if command.kind != "change":
        result = edits.apply(command, text, previous)
        return Found(COMMAND, command.said, result=result, command=command)
    cleaned = edits.parse(said)  # the same with the names as the dictionary writes them
    ways = [*command.changes]
    if cleaned is not None and cleaned.kind == "change" and cleaned.changes != command.changes:
        ways = [*cleaned.changes, *command.changes]
    written = []
    for old, new in ways:
        letters = _spelled([token.word for token in _tokens(new)])
        if letters:
            new = next((name for name in spellings if _key(name) == _key(letters)), letters)
        written.append((old, new))
    result = edits.apply(replace(command, changes=tuple(written)), text)
    if result is not None:
        return Found(COMMAND, command.said, result=result, command=command)
    if len({_key(old) for old, _new in written}) > 1:
        return Found(NONE, written[0][0])  # "change A to B to C": which A isn't sure
    old, new = written[0]
    places = [
        replace(place, new=new)
        for place in _by_sound(
            [token.word for token in _tokens(old)],
            tokens,
            (),
            verbatim=False,
            least=ALIKE_NAMED,
        )
    ]
    found = _answer(places, old, text, tokens, spellings)
    return found


# ---- the answer ----------------------------------------------------------------------------------


def _answer(
    places: list[_Place],
    said: str,
    text: str,
    tokens: list[_Token],
    spellings: Sequence[str],
    *,
    spelled: bool = False,
) -> Found:
    """The best place, both where two fit equally well, or none."""

    best: list[_Place] = []
    for place in sorted(places, key=lambda place: (-place.score, place.last - place.first)):
        overlaps = [
            kept for kept in best if place.first < kept.last and kept.first < place.last
        ] or [kept for kept in best if (place.first, place.last) == (kept.first, kept.last)]
        if not overlaps or (place.exact and overlaps[0].score == place.score):
            best.append(place)
    if best:
        close = CLOSE * (2 if spelled else 1)
        best = [place for place in best if best[0].score - place.score < close]
    changes: list[Change] = []
    for place in best:
        change = _change(place, text, tokens, spellings)
        if change is not None and change.text not in {other.text for other in changes}:
            changes.append(change)
    if not changes:
        return Found(NONE, said)
    if len(changes) > CHOICES:
        return Found(NONE, said, why=f"It fits in {len(changes)} places")
    if len(changes) == 1:
        return Found(CHANGE, said, (changes[0],))
    changes.sort(key=lambda change: change.start)
    return Found(CHOOSE, said, tuple(changes))


def _change(
    place: _Place, text: str, tokens: list[_Token], spellings: Sequence[str]
) -> Change | None:
    first, last = place.first, place.last
    if first == last:  # words put in between two
        start = end = tokens[first].start if first < len(tokens) else len(text)
        old, new = "", place.new + " "
    else:
        start, end = tokens[first].start, tokens[last - 1].end
        old = text[start:end]
        new = place.new if place.exact else _as_written(place.new, spellings)
        new = _like_the_old(new, old, text, start, exact=place.exact or new in spellings)
        owns, bare = _OWNS.search(old), _OWNS.sub("", old)
        if owns and not _OWNS.search(new) and alike(new, bare) > alike(new, old):
            new += owns.group()  # "Kriya's laptop" is Priya's
    if new == old:
        return None
    left = max(0, first - CONTEXT_WORDS)
    right = min(len(tokens), last + CONTEXT_WORDS)
    where = text[tokens[left].start : tokens[right - 1].end] if tokens else ""
    return Change(
        start,
        end,
        old,
        new.strip() if not old else new,
        text[:start] + new + text[end:],
        " ".join(where.split()),
        round(place.score, 3),
    )


def _as_written(new: str, spellings: Sequence[str]) -> str:
    """What was said, with the names in it as the dictionary or the project writes them."""

    squashed = re.sub(r"[\W_]+", "", new).casefold()
    for name in spellings:
        if re.sub(r"[\W_]+", "", name).casefold() == squashed:
            return name
    if not re.search(r"\s", new) and not known_word(new):
        near = [name for name in spellings if " " not in name and alike(name, new) >= 0.9]
        if len(near) == 1:
            return near[0]
    return new


def _like_the_old(new: str, old: str, text: str, start: int, *, exact: bool) -> str:
    """``new`` as the text would have it there: small in the middle of a sentence, with a capital
    at its start, in digits where digits stood."""

    if _kind(new) == "number" and _kind(old) == "number":
        return _number_like(new, old)
    opens = _opens(text, start)
    lead, rest = new[:1], new[1:]
    first_word = new.split()[0]
    if exact or not first_word[1:].islower():
        # A name as the dictionary spells it, or capitals inside; only an everyday word opens a
        # sentence with a capital of its own.
        if opens and old[:1].isupper() and new.islower() and common_word(first_word):
            return lead.upper() + rest
        return new
    everyday = common_word(first_word) or first_word.casefold() in _SMALL
    if opens:
        return lead.upper() + rest if old[:1].isupper() else new
    if old[:1].isupper() and not _kind(new):
        return lead.upper() + rest  # a name, where one stood
    if everyday and _kind(new) not in {"day", "month"} and lead.isupper():
        return lead.lower() + rest  # the recogniser began a sentence with it
    return new


def _number_like(new: str, old: str) -> str:
    digits = re.search(r"\d", old) is not None
    if not digits:
        written = _IN_WORDS.get(_key(new), new)
        return written[:1].upper() + written[1:] if old[:1].isupper() else written.lower()
    value = _key(new)
    before = re.match(r"\D*", old)
    after = re.search(r"\D*\Z", old)
    if before and not re.match(r"\D", value):
        value = before.group() + value
    if after and not re.search(r"\D\Z", value):
        value += after.group()
    return value
