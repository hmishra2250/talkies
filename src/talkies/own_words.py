"""The user's own words, checked against the sound.

Parakeet takes no list of words, so a name it doesn't know comes out as something near it
("superbase" for Supabase). The dictionary can put spelling right afterwards (text.py), but only
from the letters. Here the model is asked as well: where the text nearly has one of the user's
words, both spellings are scored on the same stretch of sound, by every way their pieces can lie
on it, and the user's is written when it fits about as well as what was heard.

How much worse it may fit depends on what was heard (``_allowed``):

- the same letters, only in another case or spacing ("cursor", "lang chain"): hardly at all. The
  model tells the editor from the thing on the screen by the words around it.
- no word of English ("superbase"): more, and more still the more alike the two sound.
- a name that is also a word ("Versal"): some, in the middle of a sentence.
- ordinary words with other letters ("cloud" for Claude): never. That would put words in
  somebody's mouth.
- what is a term of its own (``_another``): never. An API isn't one of the user's APIs, nor a CPU
  a GPU, nor GPT-4 their GPT-5, and in a sentence that isn't English a word the English list
  doesn't have is most likely just a word.

The limits were set on one half of a test set and tried once on the other; docs/benchmark.md has
the numbers. The words come with each recording (``listening_for``), as a meeting adds the names
of the people on it.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from . import other_languages
from .project_terms import one_of
from .text import common_word, known_word

SHORTEST = 4  # letters: a shorter word is in too much of what people say
LONGEST = 4  # words heard in place of one of the user's
ALIKE = 0.75  # letters or sounds in common, from which two spellings are compared by ear
NEAREST = 4  # of the user's words tried in one place
AFTER = 2  # words after the place that both spellings go on with, so that both end alike
MOST_WORDS = 2000  # of the user's, the first ones: what a dictionary can be brought over with

# How many points a piece of the user's word may cost (a natural logarithm).
SAME_LETTERS = 1.1
NAME_OR_WORD = 3.0
NO_WORD = 3.0
NO_WORD_ALIKE = 10.0  # and so much more for each 1.0 they are more alike than ALIKE_FROM
ALIKE_FROM = 0.7

# Abbreviations the model writes by itself: one of them in the text, in capitals, was said. None of
# two letters, which can be a piece of a name it doesn't know.
KNOWN_ABBREVIATIONS = one_of(
    "ACL AJAX AMD API ARM ASCII AWS BIOS CDN CEO CFO CLI CMS CORS CPU CRD CRM CRUD CSS CSV"
    " CTO CVE DDOS DHCP DNS DOM ERP ETL FAQ FTP GCP GDPR GPU GRPC GUI HDMI HIPAA HTML HTTP"
    " HTTPS IAM IDE IOT IPC ISO JPEG JPG JSON JWT KPI LLM LLVM MCP MFA MVP NAT NFS NLP NPM"
    " NPU OCR OKR OOM ORM PDF PHP PNG POC PRD RAG RAID RAM RBAC RDP REGEX RFC RGB ROI RPC RSS"
    " SAAS SDK SEO SKU SLA SLO SMTP SOC SQL SRE SSD SSH SSL SSO SVG TCP TLS TOML TPU TTL TTS"
    " UDP URI URL USB UTC UTF UUID VAT VLAN VPC VPN WASM XML XSS YAML ZIP"
)

_MARKS = '.,?!;:"'
_ABBREVIATION = re.compile(r"[A-Z][A-Z0-9]{1,6}s?")
_WORDS: ContextVar[tuple[str, ...]] = ContextVar("talkies_own_words", default=())


@contextmanager
def listening_for(words: Iterable[str]) -> Iterator[None]:
    """What is transcribed inside, on this thread, is checked for ``words``."""

    token = _WORDS.set(tuple(dict.fromkeys(words))[:MOST_WORDS])
    try:
        yield
    finally:
        _WORDS.reset(token)


def wanted() -> tuple[str, ...]:
    return _WORDS.get()


def checked(hear: Any, words: Callable[[], Iterable[str] | None]) -> Any:
    """``hear`` (an engine's transcribe_samples, say), listening for ``words``. They are asked for
    each time: a meeting's calendar can answer after it began. None stays None."""

    if hear is None:
        return None

    def listening(*args: Any, **options: Any) -> Any:
        with listening_for(words() or ()):
            return hear(*args, **options)

    return listening


@dataclass(frozen=True, slots=True)
class Heard:
    """A word as it was transcribed, and its pieces: tokens[first:last]."""

    text: str
    first: int
    last: int


@dataclass(frozen=True, slots=True)
class Place:
    """Words heard, ``size`` of them from ``at``, and the user's words they may have been."""

    at: int
    size: int
    heard: str
    near: tuple[tuple[float, str], ...]  # how alike, and which


# ---- what is alike, from the letters ----------------------------------------------------------

_SOUNDS = [
    (re.compile(heard), sound)
    for heard, sound in (
        ("ph", "f"),
        ("ck", "k"),
        ("qu", "k"),
        ("q", "k"),
        ("x", "ks"),
        ("c(?=[eiy])", "s"),
        ("c", "k"),
        ("z", "s"),
        ("v", "w"),
        ("gh", "g"),
        ("j", "g"),
        ("dg", "g"),
        ("[aeiouyh]+", "a"),
        (r"(.)\1+", r"\1"),
    )
]
_SOUND_COUNTS = 0.95  # alike in sound only is a little less than alike in letters
_LETTERS = {letter: at for at, letter in enumerate("abcdefghijklmnopqrstuvwxyz0123456789")}


@lru_cache(65536)
def _squash(text: str) -> str:
    plain = unicodedata.normalize("NFKD", text)
    return "".join(letter for letter in plain if letter.isalnum()).casefold()


@lru_cache(65536)
def _sound(text: str) -> str:
    value = _squash(text)
    for pattern, sound in _SOUNDS:
        value = pattern.sub(sound, value)
    return value


@lru_cache(65536)
def alike(heard: str, word: str) -> float:
    """How alike two spellings are, by letters or by a rough idea of their sound: 0 to 1."""

    from difflib import SequenceMatcher

    letters = SequenceMatcher(None, _squash(heard), _squash(word), autojunk=False).ratio()
    if _ABBREVIATION.fullmatch(word):
        return letters  # said letter by letter: "a PaaS" is nothing like APIs
    sounds = SequenceMatcher(None, _sound(heard), _sound(word), autojunk=False).ratio()
    return max(letters, _SOUND_COUNTS * sounds)


def _counts(strings: Iterable[str]) -> Any:
    import numpy as np

    rows = list(strings)
    table = np.zeros((len(rows), len(_LETTERS) + 1), np.int16)
    for row, string in enumerate(rows):
        for letter in string:
            table[row, _LETTERS.get(letter, len(_LETTERS))] += 1
    return table


@lru_cache(8)
def _listed(words: tuple[str, ...]) -> tuple[Any, Any, Any, Any]:
    """The user's words' letters and sounds counted, their length, and how far off one may be."""

    import numpy as np

    lengths = np.array([len(_squash(word)) for word in words])
    slack = np.array([max(2, len(word) // 3) for word in words])
    return _counts(map(_squash, words)), _counts(map(_sound, words)), lengths, slack


def _could_be(spans: list[str], words: tuple[str, ...]) -> Any:
    """Which pairs have enough letters in common to be alike: for a list of a thousand words,
    comparing them all one by one would take longer than the transcription."""

    import numpy as np

    letters, sounds, lengths, slack = _listed(words)
    result = np.zeros((len(spans), len(words)), bool)
    for theirs, form, counts in ((letters, _squash, 1.0), (sounds, _sound, _SOUND_COUNTS)):
        mine = _counts(map(form, spans))
        both = np.minimum(mine[:, None], theirs[None]).sum(-1)
        total = np.maximum(1, mine.sum(1)[:, None] + theirs.sum(1)[None])
        result |= counts * 2 * both / total >= ALIKE
    mine = np.array([len(_squash(span)) for span in spans])
    return result & (np.abs(mine[:, None] - lengths[None]) <= slack[None])


@lru_cache(65536)
def _one_ordinary(word: str) -> bool:
    if known_word(word):
        return True
    for end in ("ing", "ed", "er", "ers", "ly"):
        stem = word[: -len(end)]
        if word.endswith(end) and len(stem) >= 3:
            doubled = stem[-1] == stem[-2]
            if known_word(stem) or known_word(stem + "e") or doubled and known_word(stem[:-1]):
                return True
    return False


def ordinary(text: str) -> bool:
    """All words of English, also with an ending the word list leaves out ("launching")."""

    words = [word.strip(_MARKS).casefold().removesuffix("'s") for word in text.split()]
    return all(_one_ordinary(word) for word in words)


@lru_cache(4096)
def _worth_it(word: str) -> bool:
    """Whether to listen for one of the user's words: not for an address or a number, nor for a
    phrase of plain English ("by the way"), which the model writes by itself."""

    if len(_squash(word)) < SHORTEST or len(word.split()) > LONGEST:
        return False
    if any(mark in word for mark in "@/\\_") or not any(letter.isalpha() for letter in word):
        return False
    return not (word.islower() and ordinary(word))


def places(heard: Sequence[str], words: tuple[str, ...]) -> list[Place]:
    """Where the text nearly has one of the user's ``words``, and may have been that word."""

    listed = set(words)  # the short ones too: an "Ana" that is right isn't also an "Anna"
    words = tuple(word for word in words if _worth_it(word))
    if not words or not heard:
        return []

    def is_there(word: str) -> bool:
        bare = word.strip(_MARKS)
        return bare in listed or bare.removesuffix("'s") in listed

    there = [is_there(word) for word in heard]
    spans: list[tuple[int, int, str]] = []
    for at in range(len(heard)):
        for size in range(1, min(LONGEST, len(heard) - at) + 1):
            # Not across a comma or a full stop, nor over a word that is right already.
            if there[at + size - 1] or size > 1 and heard[at + size - 2][-1:] in _MARKS:
                break
            core = " ".join(heard[at : at + size]).strip(_MARKS).removesuffix("'s")
            if core:
                spans.append((at, size, core))
    if not spans:
        return []
    near = []
    for span, listed_at in zip(
        *_could_be([core for *_, core in spans], words).nonzero(), strict=True
    ):
        (at, size, core), word = spans[span], words[listed_at]
        score = alike(core, word)
        if score < ALIKE or not _may_change(heard, at, size, core, word):
            continue
        near.append((score, -size, at, word))
    # Each word where it fits best: "superbase", not "the superbase" as well.
    taken: dict[str, list[set[int]]] = {}
    found: dict[tuple[int, int], list[tuple[float, str]]] = {}
    for score, size, at, word in sorted(near, reverse=True):
        span = set(range(at, at - size))
        if any(span & other for other in taken.get(word, [])):
            continue
        taken.setdefault(word, []).append(span)
        found.setdefault((at, -size), []).append((score, word))
    return [
        Place(at, size, " ".join(heard[at : at + size]), tuple(several[:NEAREST]))
        for (at, size), several in found.items()
    ]


def _may_change(heard: Sequence[str], at: int, size: int, core: str, word: str) -> bool:
    """Whether these words may have been the user's at all: ordinary ones with other letters are
    left as they are, but where each has a capital in the middle of a sentence, a name there."""

    if core.casefold() == word.casefold() and word[:1].islower():
        # "Kubectl get pods": the capital is the sentence's.
        return at > 0 and heard[at - 1][-1:] not in ".?!"
    if _squash(core) == _squash(word):
        return True
    if _another(core, word) or _foreign(tuple(heard), core, word):
        return False
    return not ordinary(core) or _is_name(heard, at, core)


def _another(core: str, word: str) -> bool:
    """Whether what was heard is a term of its own beside the user's ``word``, however near: with
    another number in it, an abbreviation, or an ordinary word with another ending."""

    if _digits(core) != _digits(word):
        return True  # GPT-4 for GPT-5
    parts = core.split()
    if any(part.removesuffix("s") in KNOWN_ABBREVIATIONS for part in parts):
        return True  # an API for APIs, JSON for Jason
    short = _ABBREVIATION.fullmatch(word) is not None
    if short and any(map(_ABBREVIATION.fullmatch, parts)):
        return True
    if not short and not (ordinary(core) and _common(word)):
        return False  # "Clauding Chrome" is Claude in Chrome
    return _stem(core) == _stem(word)  # the Computing for Compute


def _common(word: str) -> bool:
    """A word of English, or several of one, and not a name."""

    plain = word.casefold()
    return common_word(plain) or common_word(plain.removesuffix("s"))


def _digits(text: str) -> str:
    return "".join(letter for letter in text if letter.isdigit())


def _stem(text: str) -> str:
    return re.sub("(?:ings?|ed|ers?|es|e|s)$", "", _squash(text))


@lru_cache(64)
def _language(heard: tuple[str, ...]) -> str:
    return other_languages.not_english(" ".join(heard))


def _foreign(heard: tuple[str, ...], core: str, word: str) -> bool:
    """Whether it says nothing here that a word is none of English, as the rest isn't either: so
    for a word without a capital and, in German, for any noun. A full name is still a name."""

    language = _language(heard)
    return bool(language) and (core.islower() or language == "de" and " " not in word)


def _is_name(heard: Sequence[str], at: int, core: str) -> bool:
    """Written as a name: "Swift", or each word of "Orbit Lane", and not because a sentence
    starts there. "So I" and "C A" have capitals too: several words have three letters each."""

    words = core.split()
    if not all(word[:1].isupper() and (len(words) == 1 or len(word) > 2) for word in words):
        return False
    return at > 0 and heard[at - 1][-1:] not in ".?!"


def _allowed(
    heard: Sequence[str], place: Place, score: float, word: str, *, factor: float = 1.0
) -> float:
    """How many points each piece of the user's word may cost here."""

    core = place.heard.strip(_MARKS).removesuffix("'s")
    if "".join(core.split()).casefold() == word.replace(" ", "").casefold():
        return SAME_LETTERS * factor
    if not ordinary(core):
        return NO_WORD * factor + max(0.0, score - ALIKE_FROM) * NO_WORD_ALIKE
    return NAME_OR_WORD * factor if _is_name(heard, place.at, core) else float("-inf")


# ---- the sound --------------------------------------------------------------------------------


def total(emit: Any, blank: Any, lasting: Any, lengths: Sequence[int], steps: Sequence[int]) -> Any:
    """How likely each spelling is over a stretch of sound, in points (a natural logarithm): the
    sum over every way its pieces can lie on the frames.

    ``emit[b, t, u]``: spelling b's piece u at frame t; ``blank``: none there; ``lasting[..., k]``:
    that the model then moves on by ``steps[k]`` frames. ``lengths``: the pieces of each."""

    import numpy as np

    several, frames, columns = emit.shape
    size = np.asarray(lengths)
    emit = np.where(np.arange(columns)[None, None] < size[:, None, None], emit, -np.inf)
    ways = np.full((frames + 1, several, columns), -np.inf)
    ways[0, :, 0] = 0.0
    stay = steps.index(0) if 0 in steps else None
    for t in range(frames):
        if stay is not None:  # several pieces on one frame
            for u in range(columns - 1):
                more = ways[t, :, u] + emit[:, t, u] + lasting[:, t, u, stay]
                ways[t, :, u + 1] = np.logaddexp(ways[t, :, u + 1], more)
        for k, step in enumerate(steps):
            if not step:
                continue
            then = min(frames, t + step)
            none = ways[t] + blank[:, t] + lasting[:, t, :, k]
            piece = (ways[t] + emit[:, t] + lasting[:, t, :, k])[:, :-1]
            ways[then] = np.logaddexp(ways[then], none)
            ways[then, :, 1:] = np.logaddexp(ways[then, :, 1:], piece)
    return ways[frames, np.arange(several), size]


class Pieces:
    """How a model writes a word: its vocabulary's pieces, "▁" standing for a space."""

    def __init__(self, vocabulary: Sequence[str]) -> None:
        self.vocabulary = list(vocabulary)
        numbered = reversed(list(enumerate(self.vocabulary)))
        self._ids = {piece: at for at, piece in numbered if not piece.startswith("<")}
        self._longest = max(map(len, self._ids), default=0)
        self.ways = lru_cache(4096)(self._ways)

    def _ways(self, text: str, keep: int = 2) -> tuple[tuple[int, ...], ...]:
        """The likeliest ways to write ``text``, those of the fewest pieces; none if it can't."""

        whole = "▁" + text.replace(" ", "▁")
        best: list[list[tuple[int, ...]]] = [[()]] + [[] for _ in whole]
        for at in range(len(whole)):
            ends = range(at + 1, min(len(whole), at + self._longest) + 1)
            for end in ends:
                piece = self._ids.get(whole[at:end])
                if piece is not None:
                    best[end] += [(*way, piece) for way in best[at]]
            for end in ends:
                best[end] = sorted(set(best[end]), key=len)[: keep * 3]
        return tuple(best[-1][:keep])

    def words(self, ids: Sequence[int]) -> list[Heard]:
        found: list[Heard] = []
        for at, one in enumerate(ids):
            piece = self.vocabulary[one]
            if piece.startswith("▁") or not found:
                found.append(Heard(piece.lstrip("▁"), at, at + 1))
            else:
                last = found[-1]
                found[-1] = Heard(last.text + piece, last.first, at + 1)
        return found


@dataclass(frozen=True, slots=True)
class Change:
    """The pieces to write in place of tokens[first:last]."""

    first: int
    last: int
    ids: tuple[int, ...]
    heard: str
    word: str


class Listener:
    """Asks a Parakeet model on MLX (parakeet-mlx). To be used on the model's own thread."""

    def __init__(self, model: Any) -> None:
        self.model = model
        self.pieces = Pieces(model.vocabulary)
        self.steps = [int(step) for step in model.durations]

    def changes(self, features: Any, tokens: Sequence[Any], words: tuple[str, ...]) -> list[Change]:
        """What to write otherwise in ``tokens`` (parakeet-mlx's), heard in ``features``."""

        import mlx.core as mx

        ids = [int(token.id) for token in tokens]
        heard = self.pieces.words(ids)
        texts = [word.text for word in heard]
        found = places(texts, words)
        if not found:
            return []
        ratio, frames = self.model.time_ratio, features.shape[1]
        states = self._states(ids)
        asked = []
        for place in found:
            span = heard[place.at : place.at + place.size]
            first, last = span[0].first, span[-1].last
            after = heard[place.at + place.size : place.at + place.size + AFTER]
            end = after[-1].last if after else last
            begins = round(tokens[first - 1].end / ratio) if first else 0
            ends = min(frames, round(tokens[end - 1].end / ratio)) if end < len(ids) else frames
            begins = min(begins, frames - 1)
            rest = tuple(ids[last:end])
            spellings, whose = [(*ids[first:last], *rest)], [""]
            for _score, word in place.near:
                for way in self.pieces.ways(_with_marks(place.heard, word)):
                    spellings.append((*way, *rest))
                    whose.append(word)
            stretch = features[:, begins : max(ends, begins + 1)]
            asked.append(
                (place, first, last, spellings, whose, self._ask(stretch, states, first, spellings))
            )
        mx.eval([answer for *_, answer in asked])
        fits = []
        for place, first, last, spellings, whose, answer in asked:
            points = self._points(answer, spellings)
            for score, word in place.near:
                ways = [at for at, one in enumerate(whose) if one == word]
                if not ways:
                    continue
                best = max(ways, key=lambda at: points[at])
                count = len(self.pieces.ways(word)[0])
                spare = (points[best] - points[0]) / count + _allowed(texts, place, score, word)
                written = spellings[best][
                    : len(spellings[best]) - (len(spellings[0]) - (last - first))
                ]
                fits.append((spare, Change(first, last, written, place.heard, word)))
        chosen: list[Change] = []
        for spare, change in sorted(fits, key=lambda fit: -fit[0]):
            if spare >= 0 and all(change.last <= c.first or c.last <= change.first for c in chosen):
                chosen.append(change)
        return sorted(chosen, key=lambda change: change.first)

    def _states(self, ids: list[int]) -> list[tuple[Any, Any]]:
        """The predictor after each piece of what was heard, run once for all places: the hidden
        state and the cell of each of its layers. (The library's own way in takes one step at a
        time: given more, it mixes up the steps and the batch.)"""

        import mlx.core as mx

        network = self.model.decoder.prediction
        value = network["embed"](mx.array([ids]))
        value = mx.concatenate([mx.zeros((1, 1, value.shape[-1]), value.dtype), value], axis=1)
        states = []
        for layer in network["dec_rnn"].lstm:
            value, cell = layer(value)
            states.append((value, cell))
        return states

    def _ask(self, stretch: Any, states: Any, first: int, spellings: list[tuple[int, ...]]) -> Any:
        import mlx.core as mx

        several, longest = len(spellings), max(map(len, spellings))
        padded = [[*one, *[0] * (longest - len(one))] for one in spellings]
        network = self.model.decoder.prediction
        value = network["embed"](mx.array(padded))
        for layer, (hidden, cell) in zip(network["dec_rnn"].lstm, states, strict=True):
            value, _cell = layer(
                value,
                hidden=mx.repeat(hidden[:, first], several, axis=0),
                cell=mx.repeat(cell[:, first], several, axis=0),
            )
        before = mx.repeat(states[-1][0][:, first : first + 1], several, axis=0)
        value = mx.concatenate([before, value], axis=1).astype(stretch.dtype)
        joint = self.model.joint(mx.repeat(stretch, several, axis=0), value).astype(mx.float32)
        blank = len(self.pieces.vocabulary)
        pieces, lasting = joint[..., : blank + 1], joint[..., blank + 1 :]
        norm = mx.logsumexp(pieces, axis=-1)
        targets = mx.array([[*one, 0] for one in padded]).reshape(several, 1, longest + 1, 1)
        targets = mx.broadcast_to(targets, (*norm.shape, 1))
        return (
            mx.take_along_axis(pieces, targets, axis=-1)[..., 0] - norm,
            pieces[..., blank] - norm,
            lasting - mx.logsumexp(lasting, axis=-1, keepdims=True),
        )

    def _points(self, answer: Any, spellings: list[tuple[int, ...]]) -> list[float]:
        import numpy as np

        emit, blank, lasting = (np.array(part) for part in answer)
        points = total(emit, blank, lasting, [len(one) for one in spellings], self.steps)
        return [float(value) for value in points]


def _with_marks(heard: str, word: str) -> str:
    """``word`` with the possessive, the quotes and the comma or full stop heard with it."""

    core = heard.strip(_MARKS)
    first, tail = heard[: -len(heard.lstrip(_MARKS))], heard[len(heard.rstrip(_MARKS)) :]
    whose = "'s" if core.endswith("'s") and not word.endswith("'s") else ""
    return first + word + whose + tail
