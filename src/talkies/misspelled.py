"""Names and terms that Talkies keeps writing several ways, found in History.

A recogniser that doesn't know a name writes what it hears, a little differently each time: Tomasz
comes out as "Tomash", "Tomaz" and "to mash". Having the right spelling in the dictionary is not
enough to repair those: the forms themselves have to be there too. This looks for them, so that the
user can be shown one short list and say yes or no. It changes nothing by itself.

It starts from names, in the order in which their spelling can be trusted: the user's dictionary,
the fixes they made by hand, well-known developer tools, and then words that are no English word and
come back in several spellings, where the right one can only be guessed. For each it collects what
sounds the same. A form made of ordinary words ("read is" for Redis) is told apart, as writing the
name for it would change those words everywhere.

Pure: what is given is read, and nothing is stored, logged or sent.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from functools import lru_cache

from .project_terms import everyday_word, one_of
from .text import (
    _letters,
    _squash,
    apply_vocabulary,
    common_word,
    known_word,
    learn_corrections,
)
from .tool_names import AFTER_THE, ALSO_SAID, TOOL_NAMES, UNTOLD
from .trade_words import CODECS, NEAR_A_TOOL, TRADE_WORDS

LISTED = 10  # the most offered at once: a list to answer, not to work through
FORMS = 50  # of one name: more than anybody's, and the window folds those after the eighth
DICTATIONS = 3  # a name comes up in at least so many, on two days
WRONG = 2  # and is written wrong at least so often

# Where the spelling offered comes from.
DICTIONARY, FIXED, TOOL, GUESS = "dictionary", "fixed", "tool", "guess"


@dataclass(frozen=True, slots=True)
class Dictated:
    """One dictation or voice note: as it was heard, as it reads now, and the day."""

    heard: str
    text: str
    day: str
    fixed: bool = False  # the user corrected it in History


@dataclass(frozen=True, slots=True)
class Form:
    written: str  # as Talkies wrote it, most often
    count: int
    ordinary: bool = False  # made of ordinary words: a name written for it changes those too


@dataclass(frozen=True, slots=True)
class Offer:
    name: str  # the spelling, or the best guess at it
    source: str
    forms: tuple[Form, ...]
    right: int  # how often it was written right

    @property
    def repairs(self) -> int:
        return sum(form.count for form in self.forms if not form.ordinary)

    @property
    def weight(self) -> int:
        """What it is ranked by: its repairs. "Click up", ticked or not, may all be ClickUp, and
        unticked it would come last."""

        also_said = self.source == TOOL and self.name in ALSO_SAID
        return sum(form.count for form in self.forms) if also_said else self.repairs


def find(
    dictated: Iterable[Dictated],
    replacements: Mapping[str, str] | None = None,
    vocabulary: Sequence[str] = (),
    refused: Collection[str] = (),
    *,
    pause: Callable[[], object] = lambda: None,
    limit: int = LISTED,
) -> list[Offer]:
    """The names to offer, those that would repair most first. ``refused``: words the user turned
    down (squashed()), which are never offered again. ``pause`` is called now and then, to let
    other work go first."""

    replacements = dict(replacements or {})
    refused = {squashed(word) for word in refused}
    items = list(dictated)
    words = _Words(items, pause)
    names = _known_names(items, replacements, vocabulary, refused)
    already = _already_right(replacements, vocabulary)
    forms: dict[str, dict[str, _Use]] = {name: {} for name, _ in names}
    taken = {squashed(name) for name, _ in names} | refused
    _single_words(words, names, forms, taken, pause)
    pause()
    _phrases(items, words, names, forms, refused, pause)
    offers = []
    for name, source in names:
        uses = [use for use in forms[name].values() if not already(use.written, name)]
        if offer := _offer(name, source, uses, words):
            offers.append(offer)
    offers += _guesses(words, taken | _keys(forms), pause)
    offers.sort(key=lambda offer: (-offer.weight, -sum(form.count for form in offer.forms)))
    return offers[:limit]


def squashed(word: str) -> str:
    """A word by its letters alone, as answers are kept."""

    return _squash(word)


# ---- what was dictated ---------------------------------------------------------------------------

# A word of letters, not part of a path, an address (also said aloud: "kraman at example dot com"),
# an identifier or a number.
_WORD = re.compile(
    r"(?<![\w./@\\#$])[^\W\d_]+(?:['’][^\W\d_]+)*(?![\w/@\\]|\.\w|['’]\w"
    r"|\s+at\s+[\w-]+(?:\.|\s+dot\s+)(?:com|org|net|edu|gov|io|ai|dev|app|co|[a-z]{2})\b)"
)
_LATIN = re.compile(r"[a-zß-öø-ÿāăąćčďđēęěğīıłńňōőœřśşšťūůűźżž]+")


@dataclass(slots=True)
class _Use:
    """How a word or phrase was used: its spellings, and the dictations and days it is in."""

    spellings: Counter[str] = field(default_factory=Counter)
    dictations: set[int] = field(default_factory=set)
    days: set[str] = field(default_factory=set)
    inside: int = 0  # uses inside a sentence, where a capital means something
    named: int = 0  # those of them with one
    # The words before it, where they tell a tool from ordinary words.
    before: Counter[str] = field(default_factory=Counter)

    def add(self, spelling: str, index: int, day: str, *, first: bool = False) -> None:
        self.spellings[spelling] += 1
        self.inside += not first
        self.named += not first and not spelling.islower()
        self.dictations.add(index)
        self.days.add(day)

    @property
    def count(self) -> int:
        return self.spellings.total()

    @property
    def titled(self) -> bool:
        """Whether each word of a phrase has a capital, most of the time: "Click Up"."""

        titled = sum(
            count
            for spelling, count in self.spellings.items()
            if all(word[:1].isupper() for word in re.split(r"[ -]", spelling))
        )
        return titled * 2 > self.count

    @property
    def written(self) -> str:
        return self.spellings.most_common(1)[0][0]


class _Words:
    """Every word dictated, by its letters without case."""

    def __init__(self, items: list[Dictated], pause: Callable[[], object]) -> None:
        self.uses: dict[str, _Use] = defaultdict(_Use)
        self.said: list[list[tuple[str, int, int]]] = []  # each dictation's words, and where
        english = known_word("the")
        for index, item in enumerate(items):
            if not index % 50:
                pause()
            words = [(match.group(), *match.span()) for match in _WORD.finditer(item.heard)]
            words = [(re.sub(r"['’]s$", "", word), start, end) for word, start, end in words]
            # In another language every word would look like a name.
            longer = [word.casefold() for word, *_ in words if len(word) > 3]
            if english and sum(map(_everyday, longer)) < 0.5 * len(longer):
                words = []
            self.said.append(words)
            for place, (word, start, _) in enumerate(words):
                # A capital that starts a sentence is no spelling of its own.
                first = not start or item.heard[:start].rstrip(" \t\"“'(")[-1:] in "\n.!?:"
                if first and word[1:].islower() and not _odd(word.lower()):
                    word = word.lower()
                key = word.casefold()
                self.uses[key].add(word, index, item.day, first=first)
                if key in CODECS and place and item.heard[words[place - 1][2] : start] == " ":
                    self.uses[key].before[words[place - 1][0].casefold()] += 1

    def odd(self) -> list[str]:
        """The words that are no English word: likely names, or what was made of them."""

        return [key for key in self.uses if _odd(key)]


@lru_cache(maxsize=50_000)
def _everyday(word: str) -> bool:
    return everyday_word(word)


@lru_cache(maxsize=50_000)
def _odd(key: str) -> bool:
    if len(key) < 4 or not _LATIN.fullmatch(key) or key in TRADE_WORDS or not known_word("the"):
        return False
    if everyday_word(key) or key.endswith(("ly", "ness", "able", "ment", "ments")):
        return False
    # "Expresses", "widest".
    if key.endswith(("es", "est")) and any(
        len(root) > 3 and everyday_word(root) for root in (key[:-2], key.removesuffix("est"))
    ):
        return False
    # "Unmerged", "reindex", "nonblocking": a word with something put before it.
    for start in ("un", "re", "pre", "non", "sub", "multi", "auto", "anti", "over", "mis", "de"):
        rest = key.removeprefix(start)
        if rest != key and len(rest) > 3 and (everyday_word(rest) or rest in TRADE_WORDS):
            return False
    return True


def _compound(key: str) -> bool:
    """ "Workspace", "timestamp": two words written as one."""

    return any(common_word(key[:cut]) and common_word(key[cut:]) for cut in range(4, len(key) - 3))


# ---- names whose spelling is known ---------------------------------------------------------------


def _known_names(
    items: list[Dictated],
    replacements: dict[str, str],
    vocabulary: Sequence[str],
    refused: Collection[str],
) -> list[tuple[str, str]]:
    names: dict[str, tuple[str, str]] = {}

    def add(name: str, source: str) -> None:
        key = squashed(name)
        if len(key) < 4 or len(name.split()) > 3 or not re.search(r"[^\W\d_]{3}", name):
            return
        if source == DICTIONARY or key not in refused:
            names.setdefault(key, (name, source))

    for name in (*replacements.values(), *vocabulary):
        add(name.strip(), DICTIONARY)
    fixes: Counter[str] = Counter()
    for item in items:
        if item.fixed:
            pairs = learn_corrections(
                item.heard, item.text, replacements, list(vocabulary), limit=10
            )
            fixes.update({pair["written"] for pair in pairs})
    for name, _ in fixes.most_common():
        add(name, FIXED)
    for name in TOOL_NAMES:
        add(name, TOOL)
    return list(names.values())


def _already_right(
    replacements: dict[str, str], vocabulary: Sequence[str]
) -> Callable[[str, str], bool]:
    """Whether the dictionary already writes ``name`` for what was heard."""

    known = {phrase.casefold() for phrase in replacements}
    spelled = list(vocabulary)

    def right(heard: str, name: str) -> bool:
        if heard.casefold() in known:
            return True
        # Its spacing or capitals. A name that is only near ("Tomash") is put right in the middle
        # of a sentence and not at its start, so its forms are worth having all the same.
        same = squashed(heard) == squashed(name)
        return same and bool(spelled) and apply_vocabulary(f"so {heard}", spelled)[3:] == name

    return right


# ---- sounding the same ---------------------------------------------------------------------------

_SOUNDS = (
    (r"tsch|sch|tch|sh|zh|sz|cz|ch(?=[aeiouy]|$)", "s"),
    (r"ph", "f"),
    (r"gh(?=[^aeiou]|$)", ""),
    (r"ck|cq|q", "k"),
    (r"x", "ks"),
    (r"th", "t"),
    (r"^kn", "n"),
    (r"^wr", "r"),
    (r"dg", "s"),
    (r"c(?=[eiy])", "s"),
    (r"j|z", "s"),
    (r"c|g", "k"),
    (r"b", "p"),
    (r"d", "t"),
    (r"v|w", "f"),
)
_RULES = tuple((re.compile(pattern), sound) for pattern, sound in _SOUNDS)


@lru_cache(maxsize=200_000)
def _sound(letters: str) -> str:
    """The consonants as they sound, near ones made one: "tomasz", "tomash" and "thomas" are all
    "tms". Vowels are what a recogniser gets wrong most, so only a first one counts."""

    plain = unicodedata.normalize("NFKD", letters.casefold())
    plain = "".join(char for char in plain if char.isascii() and char.isalnum())
    for pattern, sound in _RULES:
        plain = pattern.sub(sound, plain)
    first = "a" if plain[:1] in tuple("aeiouy") and plain else ""
    rest = re.sub(r"[aeiouyh]", "", plain)
    return first + re.sub(r"(.)\1+", r"\1", rest)


def _alike(one: str, other: str) -> float:
    return SequenceMatcher(None, one, other, autojunk=False).ratio()


def _same_name(heard: str, name: str) -> bool:
    """Whether a word that means nothing is likely ``name`` misheard (both squashed)."""

    if abs(len(heard) - len(name)) > max(2, len(name) // 3):
        return False
    alike = _alike(heard, name)
    if _sound(heard) == _sound(name):
        return alike >= 0.55
    return alike >= (0.8 if min(len(heard), len(name)) >= 5 else 0.86) and (
        _alike(_sound(heard), _sound(name)) >= 0.6
    )


_ENDINGS = one_of("s es ed d ing er ers r rs y ish ism ist ify ized ize izes izing js")


def _inflected(one: str, other: str) -> bool:
    """ "Refactors" and "refactoring" are "refactor", not other spellings of it."""

    short, long = sorted((one, other), key=len)
    return any(
        long.startswith(stem) and long[len(stem) :] in _ENDINGS
        for stem in {short, short.removesuffix("e"), short + short[-1:]}
        if len(stem) > 2
    )


# ---- forms ---------------------------------------------------------------------------------------


def _single_words(
    words: _Words,
    names: list[tuple[str, str]],
    forms: dict[str, dict[str, _Use]],
    taken: set[str],
    pause: Callable[[], object],
) -> None:
    """The single words that are likely one of the names: the nearest name, if one is."""

    source = dict(names)
    by_sound: dict[str, list[tuple[str, str]]] = defaultdict(list)
    by_length: dict[int, list[tuple[str, str, int]]] = defaultdict(list)
    for name, _ in names:
        key = squashed(name)
        by_sound[_sound(key)].append((key, name))
        by_length[len(key)].append((key, name, _letters(key)))
    for index, (heard, use) in enumerate(words.uses.items()):
        if not index % 50:
            pause()
        letters = squashed(heard)
        if letters in taken or len(letters) < 4 or not _LATIN.fullmatch(heard):
            continue
        same = by_sound.get(_sound(letters), ())
        if _odd(heard):
            near = [(key, name) for key, name in same if _same_name(letters, key)]
            near += _nearly(letters, by_length)
        elif use.count >= WRONG:
            # An ordinary word has to sound the same and look it: "reddish" for Redis, not "open"
            # for OpenAI.
            near = [
                (key, name)
                for key, name in same
                if not key.startswith(letters) and _alike(letters, key) >= 0.8
            ]
        else:
            continue
        # "Kubernete" is Kubernetes, which itself ends so; "Vercels" is no misspelling of Vercel,
        # nor "Astro" of Astro.js.
        near = [
            (key, name)
            for key, name in near
            if (key.startswith(letters) and key != f"{letters}js") or not _inflected(letters, key)
        ]
        if near:
            best = max(near, key=lambda pair: _alike(letters, pair[0]))
            # "Webook" is a webhook sooner than Webpack. "Codecs" is no opcodes misspelled.
            sure = source[best[1]] != TOOL or heard in NEAR_A_TOOL
            if sure or _alike(letters, best[0]) > _like_a_trade_word(letters):
                forms[best[1]][heard] = use


@lru_cache(maxsize=20_000)
def _like_a_trade_word(letters: str) -> float:
    """How near a word comes to the word of the trade that it is most like."""

    near = (word for word in TRADE_WORDS if abs(len(word) - len(letters)) < 3 and len(word) > 3)
    return max((_alike(letters, word) for word in near), default=0.0)


def _nearly(
    letters: str, by_length: Mapping[int, list[tuple[str, str, int]]]
) -> list[tuple[str, str]]:
    """The names all but the same, whatever they sound like: "Kriya" for Priya."""

    mine = _letters(letters)
    found = []
    for length in range(len(letters) - 2, len(letters) + 3):
        for key, name, theirs in by_length.get(length, ()):
            # 0.8 alike is 0.4 of the letters of both; comparing them costs far more than this.
            most = min(
                len(letters) - (mine & ~theirs).bit_count(), length - (theirs & ~mine).bit_count()
            )
            if most >= 0.4 * (len(letters) + length) - 1e-9 and _same_name(letters, key):
                found.append((key, name))
    return found


# "Is to" says nothing about Istio.
_SMALL = one_of(
    "a an the this that these those to of in on at is are was were be been and or for from with by"
    " as it its if so not no but we you i he she they my your our their has have had do does did"
    " can will would should could all any some up out off over than then there here what when who"
    " how why where which"
)


def _phrases(
    items: list[Dictated],
    words: _Words,
    names: list[tuple[str, str]],
    forms: dict[str, dict[str, _Use]],
    refused: Collection[str],
    pause: Callable[[], object],
) -> None:
    """Two or three words that add up to a name: "graph ana", "read is", "cloud code"."""

    by_sound: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for name, _ in names:
        by_sound[_sound(squashed(name))].append((squashed(name), name))
    lengths = {len(key) for group in by_sound.values() for key, _ in group}
    shortest, longest = min(lengths, default=0) - 2, max(lengths, default=0) + 3
    # What is taken for a name of one word already, by its letters: only a longer name that has
    # that name in it can still claim it ("grafanna clout" is Grafana Cloud).
    single = {squashed(name): squashed(name) for name, _ in names if " " not in name}
    single |= {heard: squashed(name) for name, group in forms.items() for heard in group}
    made_of = {
        name: {squashed(word) for word in name.split()} if " " in name else set[str]()
        for name, _ in names
    }
    in_longer = set().union(*made_of.values())
    found: dict[tuple[str, str], _Use] = defaultdict(_Use)

    @lru_cache(maxsize=200_000)
    def name_of(letters: str) -> tuple[str, float]:
        best, score = "", 0.0
        sound = _sound(letters)
        # Four consonants that agree say more than two: "cube cuddle" for kubectl.
        least = 0.55 if len(sound) > 3 else 0.8
        for key, name in by_sound.get(sound, ()):
            alike = 1.0 if letters == key else _alike(letters, key)
            if alike >= least and alike > score:
                best, score = name, alike
        return best, score

    for index, (item, said) in enumerate(zip(items, words.said, strict=True)):
        if not index % 20:
            pause()
        for first in range(len(said) - 1):
            for last in range(first + 1, min(first + 3, len(said))):
                between = item.heard[said[last - 1][2] : said[last][1]]
                if between not in (" ", "-", "'s ", "’s "):
                    break
                part = [word.casefold() for word, *_ in said[first : last + 1]]
                letters = squashed("".join(part))
                known = {single[word] for word in part if word in single}
                if len(letters) > longest or not known <= in_longer:
                    break
                if len(letters) < shortest or letters in refused or _SMALL.issuperset(part):
                    continue
                name, alike = name_of(letters)
                if name and known <= made_of[name]:
                    if last > first + 1:
                        # "Grafanna clout today", "go claud code": the name, and a word beside it.
                        fewer = [name_of(squashed("".join(p))) for p in (part[1:], part[:-1])]
                        if any(other == name and score >= alike for other, score in fewer):
                            continue
                    phrase = item.heard[said[first][1] : said[last][2]]
                    if phrase.casefold() != name.casefold():
                        use = found[name, " ".join(part)]
                        use.add(phrase, index, item.day)
                        if first and item.heard[said[first - 1][2] : said[first][1]] == " ":
                            use.before[said[first - 1][0].casefold()] += name in ALSO_SAID
    for (name, phrase), use in found.items():
        forms[name][phrase] = use


def _keys(forms: dict[str, dict[str, _Use]]) -> set[str]:
    return {heard for group in forms.values() for heard in group}


def _is_ordinary(form: str) -> bool:
    """Whether a form is made of ordinary words, or takes one of the small words beside a name with
    it ("Kriya and"), or may be a word or name of its own ("Jennings")."""

    parts = form.casefold().replace("-", " ").split()
    if len(parts) == 1 and parts[0] in NEAR_A_TOOL:
        return True
    beside = len(parts) > 1 and not _SMALL.isdisjoint((parts[0], parts[-1]))
    return beside or not any(map(_odd, parts))


# Before the name of a tool ("in home brew") and before the ordinary words ("a home brew", "to roll
# up"). Tried on public comments: some with the names written right, others with the two words.
_BEFORE_A_NAME = one_of("in on into inside from via using use used through with")
_THE = one_of(
    "a an the my your our their its his her this that these those any some no every each another"
)
_BEFORE_WORDS = one_of(
    "to i you we they he she it just then can could will would should must might please let's let"
    " don't not do does did didn't now quickly"
)


def _means_the_tool(name: str, use: _Use) -> bool:
    """Whether "click up" is ClickUp, or "codecs" Codex, by the words before it: at least three
    speak for the tool, and twice as many as speak against it."""

    if name in UNTOLD:
        return False
    here = _BEFORE_A_NAME | _THE if name in AFTER_THE else _BEFORE_A_NAME
    speaks_for = sum(count for word, count in use.before.items() if word in here)
    against = _BEFORE_WORDS | _THE - here
    speaks_against = sum(count for word, count in use.before.items() if word in against)
    return speaks_for >= 3 and speaks_for >= 2 * speaks_against


def _offer(name: str, source: str, uses: list[_Use], words: _Words) -> Offer | None:
    """The offer for a name whose spelling is known, if there is enough to go by."""

    right = words.uses.get(name.casefold()) if " " not in name else None
    said = right.count if right else 0
    forms = []
    maybe = 0  # "click up", of which nobody but the user can say whether it is the tool
    # Written with other capitals ("Github"): the name alone in the dictionary puts that right.
    if right and source != DICTIONARY:
        for spelling, count in right.spellings.items():
            if spelling != name and not spelling.islower():
                forms.append(Form(spelling, count))
    for use in uses:
        if squashed(use.written) == squashed(name):  # "git hub" can be nothing but the name
            also_said = source == TOOL and name in ALSO_SAID
            ordinary = also_said and not (use.titled or _means_the_tool(name, use))
            maybe += use.count if also_said else 0
        else:
            told = use.written.casefold() in CODECS and _means_the_tool(name, use)
            ordinary = _is_ordinary(use.written) and not told
        if use.count >= WRONG or not ordinary:
            forms.append(Form(use.written, use.count, ordinary))
    sure = [form for form in forms if not form.ordinary]
    wrong = sum(form.count for form in sure)
    dictations = set().union(*(use.dictations for use in uses), right.dictations if right else ())
    days = set().union(*(use.days for use in uses), right.days if right else ())
    if len(dictations) < DICTATIONS or len(days) < 2 or not forms:
        return None
    used = said >= WRONG and sum(form.count for form in forms) >= DICTATIONS
    if wrong < WRONG and not used and maybe < DICTATIONS:
        # Only ordinary words: they are the name misheard only if the name is used at all.
        return None
    return Offer(name, source, _shown(forms), said)


def _shown(forms: list[Form]) -> tuple[Form, ...]:
    return tuple(sorted(forms, key=lambda form: (form.ordinary, -form.count))[:FORMS])


# ---- names nobody has spelled yet ----------------------------------------------------------------


def _guesses(words: _Words, taken: set[str], pause: Callable[[], object]) -> list[Offer]:
    """Words that are no word and come back in several spellings that sound the same."""

    odd = [
        key
        for key in words.odd()
        if key not in taken and squashed(key) not in taken and not _compound(key)
    ]
    odd.sort(key=lambda key: (-words.uses[key].count, key))
    by_sound: dict[str, list[str]] = defaultdict(list)
    for key in odd:
        by_sound[_sound(key)].append(key)
    used: set[str] = set()
    offers = []
    for index, seed in enumerate(odd):
        if not index % 50:
            pause()
        if seed in used or words.uses[seed].count < WRONG:
            continue
        near = by_sound[_sound(seed)]
        group = [seed]
        for key in near if len(near) > 1 else ():
            if key != seed and key not in used and _same_name(key, seed):
                if any(_inflected(key, other) for other in group):
                    continue
                group.append(key)
        uses = [words.uses[key] for key in group]
        dictations = set().union(*(use.dictations for use in uses))
        days = set().union(*(use.days for use in uses))
        others = sum(use.count for use in uses[1:])
        # A name is written with a capital, by most recognisers and most of the time.
        if sum(use.named for use in uses) * 2 < sum(use.inside for use in uses):
            continue
        if len(group) < 2 or others < WRONG or len(dictations) < DICTATIONS or len(days) < 2:
            continue
        used.update(group)
        name = _likeliest(uses)
        forms = [
            Form(use.written, use.count)
            for use in uses
            if use.written.casefold() != name.casefold()
        ]
        right = next(use.count for use in uses if use.written.casefold() == name.casefold())
        offers.append(Offer(name, GUESS, _shown(forms), right))
    return offers


def _likeliest(uses: list[_Use]) -> str:
    """The best guess at the spelling: the one written most, as every use of it would be made wrong
    if it was right after all. Capitals only decide between two written equally often."""

    def rank(use: _Use) -> tuple[int, bool, bool]:
        written = use.written
        shouted = written.isupper()
        inside = any(char.isupper() for char in written[1:])
        return use.count, inside and not shouted, written[:1].isupper() and not shouted

    return max(uses, key=rank).written
