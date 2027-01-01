"""Project names in dictation: "auth provider dot tsx" becomes AuthProvider.tsx, if it exists.

Into a terminal or an editor people say a file's or a function's name and mean the one in the
project in front. Given that project's names (project_names.py collects them), this module
corrects a stretch of a transcript to one of them, but only on strong evidence:

- **The letters are all there.** The words said, run together, are the name's letters ("use session
  hook"), or are with one word taken for another that sounds the same ("cash manager dot py").
- **And it was said as a name.** Its extension or folder was said, the recogniser already wrote part
  of it as code, a word beside it says what it is ("the user profile *component*"), or its own words
  are not ordinary ones ("auth", "ctx"). "Update user profile" stays English though the project has
  an ``updateUserProfile``: nothing in it says that the function was meant.

The work is a lookup for every run of a few words, so a long dictation and a large project cost
little (the time is pinned in tests/test_project_terms.py).
"""

from __future__ import annotations

import contextlib
import os
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from functools import lru_cache
from itertools import combinations
from pathlib import Path

WINDOW = 8  # the most words one name is said in


def one_of(*words: str) -> frozenset[str]:
    return frozenset(word for group in words for word in group.split())


_PARTS = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+|[^\W\d_]+")
MOST_LETTERS = 48  # of a name: a longer one is generated

_DIGITS = dict(
    zip(
        ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"],
        map(str, range(11)),
        strict=True,
    )
)


@dataclass(frozen=True, slots=True)
class Name:
    text: str  # as the project writes it: "useSessionHook", "AuthProvider.tsx"
    kind: str  # "file", "folder", "identifier", "branch" or "package"
    path: str = ""  # a file's or folder's, from the root
    seen: int = 1  # how many files have it
    rank: int = 0  # among the project's names, the newest and rarest first


@dataclass(slots=True)
class Project:
    """One project's names, ready to be looked up by what was said."""

    root: Path
    names: list[Name]
    by_key: dict[str, list[Name]] = field(default_factory=dict)
    # With one word left out ("use|*|value"), for a word that was heard as none.
    by_rest: dict[str, list[tuple[str, Name]]] = field(default_factory=dict)
    texts: frozenset[str] = frozenset()

    @classmethod
    def of(cls, root: Path, names: Iterable[Name]) -> Project:
        project = cls(root, list(names))
        for name in project.names:
            for key in _keys(name):
                project.by_key.setdefault(key, []).append(name)
            for rest, part in _rests(name):
                project.by_rest.setdefault(rest, []).append((part, name))
        project.texts = frozenset(name.text for name in project.names)
        return project

    def __contains__(self, key: object) -> bool:
        """Whether a name is spelled with these letters: what spoken_code.py asks."""

        return key in self.by_key


# ---- what a name is said like --------------------------------------------------------------------


def parts_of(text: str) -> list[str]:
    """ "useSessionHook" -> use, session, hook; "OAuth2Client" -> oauth, 2, client."""

    found: list[str] = []
    for part in _PARTS.findall(text):
        if found and len(found[-1]) == 1 and found[-1].isupper() and part[:1].isupper():
            found[-1] += part  # the O of OAuth
        else:
            found.append(part)
    return [_DIGITS.get(part.lower(), part.lower()) for part in found]


def _run_together(text: str) -> str:
    return "".join(parts_of(text))


@lru_cache(maxsize=50_000)
def _segment_key(segment: str) -> str:
    return ".".join(_run_together(piece) for piece in segment.split("."))


def _path_key(path: str) -> str:
    """ "src/AuthProvider.tsx" -> "src/authprovider.tsx": the dots and slashes are said."""

    return "/".join(map(_segment_key, path.split("/")))


def _keys(name: Name) -> set[str]:
    if name.kind == "identifier":
        return {_run_together(name.text)}
    if name.kind == "branch":
        return {_path_key(name.text), _run_together(name.text)}
    if name.kind == "package":
        return {_path_key(name.text.lstrip("@"))}
    segments = name.path.split("/")
    keys = {_path_key("/".join(segments[-count:])) for count in range(1, min(len(segments), 5) + 1)}
    if name.kind == "file":
        stem, dot, ending = segments[-1].rpartition(".")
        if dot and stem:
            keys.add(_path_key(stem))
            # "vite config dot ts": the dot inside is not always said.
            keys.add(f"{_run_together(stem)}.{ending.lower()}")
    keys.discard("")
    return keys


def _rests(name: Name) -> Iterable[tuple[str, str]]:
    """(the name with one of its words left out, that word), for files and identifiers of three
    words or more, and for files of two by their ending."""

    if name.kind not in ("identifier", "file"):
        return
    stem, dot, ending = name.text.rpartition(".") if name.kind == "file" else (name.text, "", "")
    parts = parts_of(stem if dot and stem else name.text)
    for tail in ("", "." + ending.lower()) if dot and stem else ("",):
        if len(parts) + bool(tail) > 2:
            for at, part in enumerate(parts):
                if len(part) > 3:
                    yield "|".join((*parts[:at], "*", *parts[at + 1 :])) + tail, part


# ---- how a word sounds ---------------------------------------------------------------------------

# Words that are said the same as one that code is full of: from the CMU Pronouncing Dictionary,
# the everyday ones, and a few that speech models write for words they don't know ("off provider").
_SAID_AS: dict[str, str] = dict(
    pair.split("=")
    for pair in one_of(
        "ad=add bass=base bite=byte bites=bytes brake=break caller=color cash=cache"
        " cashed=cached cashing=caching cereal=serial cite=site colonel=kernel"
        " corps=core cue=queue cues=queues devise=device dialogue=dialog disc=disk"
        " gait=gate idol=idle knew=new led=lead lite=light male=mail pain=pane pare=pair"
        " pear=pair peak=peek plane=plain pole=poll q=queue quay=key rap=wrap"
        " rapper=wrapper red=read read=red reed=read right=write role=roll roll=role"
        " rolls=roles root=route roots=routes route=root routes=roots sail=sale"
        " sell=cell sells=cells sight=site sine=sign sink=sync some=sum stile=style"
        " tale=tail wait=weight weight=wait weak=week whole=hole write=right off=auth"
        " oath=auth author=auth jason=json sequel=sql pie=py pi=py sense=cents"
        " source=src you=use model=modal modal=model node=note note=node"
    )
)


# ---- correcting a transcript ---------------------------------------------------------------------


SOURCE_ENDINGS = one_of(
    ".py .pyi .ts .tsx .js .jsx .mjs .cjs .vue .svelte .astro .go .rs .java .kt .kts"
    " .swift .m .mm .c .h .cc .cpp .hpp .cs .rb .php .scala .clj .ex .exs .erl .hs .ml"
    " .lua .dart .r .jl .sh .bash .zsh .sql .graphql .gql .proto .prisma .css .scss .html"
    " .toml"
)
# Said beside a name, they say what it is: "the user profile component", "call get user by id".
_CUES_AFTER = {
    **dict.fromkeys(one_of("component class struct enum"), "Upper"),
    **dict.fromkeys(one_of("function method hook variable decorator prop"), "lower"),
    **dict.fromkeys(one_of("column param parameter"), "any"),
    "constant": "CAPS",
    **dict.fromkeys(one_of("file"), "file"),
    **dict.fromkeys(one_of("folder directory"), "folder"),
    **dict.fromkeys(one_of("branch"), "branch"),
}
_CUES_BEFORE = {
    word: _CUES_AFTER[word]
    for word in one_of(
        "component class struct enum function method hook variable constant file branch"
    )
}
# These are said of names too, and of much else: "a clipboard manager", "the voice note key".
_HINTS_AFTER = one_of(
    "interface protocol helper field table argument property key module script package"
    " library dependency test tests service endpoint"
)
_HINTS_BEFORE = one_of("called named import rename set interface module package")
# The last word of many names, and of few English phrases said without an article.
_CODE_NOUNS = one_of(
    "hook provider handler controller manager reducer store factory util utils helper"
    " helpers worker schema props middleware serializer validator parser formatter wrapper"
    " adapter repository dto ctx config settings modal dialog dropdown navbar sidebar"
    " tooltip selector resolver mutation query endpoint listener observer callback"
    " registry loader renderer tokenizer payload enum mixin fixture fixtures migration"
    " token"
)
# What stands before an English noun phrase, and seldom before a name said by itself.
_DETERMINERS = one_of(
    "a an the this that these those our my your its their his her new old each every both another"
    " some any no two three"
)
# Never English, whatever the word list says of them.
_JARGON = one_of(
    "auth oauth ctx async param params init impl util utils repo env jwt sql json yaml"
    " toml regex mutex enum struct config configs jsx tsx npm grpc http https url uri uuid"
    " crud orm cli sdk webhook websocket middleware localhost stdin stdout stderr argv"
    " kwargs args dto dao ssr csr redis postgres sqlite graphql nginx docker kubectl"
    " kubernetes webpack vite eslint pytest numpy tokenizer serializer deserialize"
    " dropdown navbar tooltip iframe onclick usestate"
)
# Everyday words that older word lists lack: not jargon.
_MODERN = one_of(
    "endpoint endpoints clipboard formatter macos ios github android hotkey hotkeys toolkit"
    " email online offline website internet app apps blog login logout signup username"
    " password laptop smartphone video videos audio podcast download downloads upload"
    " uploads database databases screenshot desktop homepage inbox checkout chat bot bots"
    " ai ok okay api apis ui ux id ids url urls pdf csv usb wifi tv pc os workflow"
    " workflows feedback backend frontend dashboard software hardware server servers"
    " browser browsers user users toolbar keyboard shortcut shortcuts plugin plugins setup"
    " startup lookup backup backups popup timeout reboot update updates unmute unread"
    " hashtag selfie google github slack zoom talkies claude codex chatgpt openai whisper"
)
# Names that begin with these are told apart from orders only by a cue: "create user form".
_ORDERS = one_of(
    "retry add build call change check clear close commit copy create delete deploy disable do"
    " download drop edit enable export fetch find fix format generate get handle hide"
    " import insert install list load log make merge move open parse print push read"
    " refresh remove rename render reset restart run save search select send set show sort"
    " start stop submit test toggle track update upload validate view watch write keep"
    " pass take turn use wait"
)
_SMALL = one_of(
    "a an the this that to of in on at is are was be and or for from with by as it its if"
    " not no my your our their his her we you i he she they so do does can all any some"
    " each up out off over should would could must will has have had"
)
_BEFORE_ORDER = one_of(
    "to and then please should can could must will would let's lets just also now first"
    " next you we i need want help don't not never or"
)
# "Test parse order total", "call create order": after these a second verb begins a name.
_BEFORE_NAME = one_of("test call calls mock stub invoke debug refactor into inside")
_CONNECTED = {"dot": ".", "slash": "/", "underscore": "_", "dash": "-", "hyphen": "-"}
_HUMP = re.compile(r"[a-z][A-Z]|^[A-Z]{2,}[a-z]{2}")
_HEARD = re.compile(r"[^\W_]+(?:['’][^\W\d_]+)?")


@dataclass(slots=True)
class _Heard:
    text: str
    key: str
    start: int
    end: int
    meant: str = ""  # the word it may be instead: "cache" for "cash"
    strange: bool = False  # no everyday word: it may be one misheard
    # What stands between it and the next word: " ", ".", "/", "_" or "-"; "" is a pause.
    join: str = ""


def _words(text: str) -> list[_Heard]:
    """The transcript's words, with what joins each to the next. A spoken "dot" or "slash"
    between two of them is that join."""

    found = [
        _Heard(match.group(), _run_together(match.group()), *match.span())
        for match in _HEARD.finditer(text)
    ]
    for word in found:
        word.meant = _SAID_AS.get(word.key, "")
        word.strange = len(word.key) > 3 and not everyday_word(word.key)
    for one, two in zip(found, found[1:], strict=False):
        between = text[one.end : two.start]
        one.join = between if between in (" ", ".", "/", "_", "-") else ""
    words: list[_Heard] = []
    index = 0
    while index < len(found):
        word = found[index]
        mark = _CONNECTED.get(word.text.casefold())
        if mark and words and words[-1].join == " " and word.join == " ":
            words[-1].join = mark
        else:
            words.append(word)
        index += 1
    return words


# Names written with capitals inside that are nobody's identifier.
_BRANDS = one_of(
    "github gitlab chatgpt openai typescript javascript macos ios ipados youtube linkedin"
    " postgresql mysql mongodb webrtc websocket facetime powerpoint iphone ipad deepseek"
    " openrouter whatsapp paypal airpods coffeescript graphql devops wordpress stackoverflow"
    " icloud"
)


def everyday_word(word: str) -> bool:
    """An everyday word (so its being in a name proves nothing). Without the system's word list
    every word outside _JARGON is taken for one."""

    from . import text as language

    if word in _JARGON:
        return False
    if len(word) < 4 or word in _MODERN or not word.isalpha() or not language.known_word("the"):
        return True
    if language.known_word(word):
        return True
    for ending, root in (
        ("ed", ""),
        ("ed", "e"),
        ("ing", ""),
        ("ing", "e"),
        ("er", ""),
        ("er", "e"),
    ):
        if word.endswith(ending) and language.known_word(word[: -len(ending)] + root):
            return True
    return word.endswith("ies") and language.known_word(word[:-3] + "y")


_LETTERS = re.compile(r"[^\W_]+")


def apply_project_terms(
    text: str,
    project: Project | None,
    *,
    keep: Iterable[str] = (),
    leave: Iterable[str] = (),
    changed: list[tuple[str, str]] | None = None,
    mentions: bool = False,
    directory: Path | None = None,
) -> str:
    """The text with what was said as one of the project's names written as that name.

    ``keep`` are the user's own words, which win, and ``leave`` what they said that they don't
    want written as a name. Each change is added to ``changed``, as (heard, written).

    With ``mentions``, "at file auth provider" becomes ``@src/AuthProvider.tsx``, which coding
    agents read as the file itself; the path is from ``directory``, the terminal's, or else from
    the project's root.
    """

    if project is None or not text or not project.by_key:
        return text
    if mentions:
        text = _mention_files(text, project, directory, changed)
    words = _words(text)
    kept = {word.casefold() for word in keep}
    left = {" ".join(_LETTERS.findall(phrase.casefold())) for phrase in leave}
    out: list[str] = []
    position = index = 0
    doubtful = 0  # up to this word there is a name that was not surely meant
    while index < len(words):
        written, size = _best_name(text, words, index, project, kept, doubtful)
        heard = text[words[index].start : words[index + size - 1].end] if written else ""
        if left and written and " ".join(_LETTERS.findall(heard.casefold())) in left:
            written = None
        if written is None:
            doubtful = max(doubtful, index + size)
            index += 1
            continue
        out.append(text[position : words[index].start] + written)
        if changed is not None:
            changed.append((heard, written))
        position = words[index + size - 1].end
        index += size
    return "".join(out) + text[position:]


@dataclass(frozen=True, slots=True)
class WrittenBefore:
    """The names a dictation was spelled with, for when it is transcribed again: ``pairs`` of what
    was heard and what was written for it, and its ``text`` as it reads now."""

    pairs: tuple[tuple[str, str], ...]
    text: str = ""


def _alone(pattern: str) -> str:
    """``pattern`` where it is no part of a longer word, path or address."""

    return rf"(?<![\w./@-])(?:{pattern})(?![\w/@-]|\.\w)"


def _as_heard(key: str) -> str:
    return r"\s+".join(map(re.escape, key.split()))


def apply_written_before(
    text: str,
    before: WrittenBefore,
    *,
    keep: Iterable[str] = (),
    leave: Iterable[str] = (),
    mentions: bool = False,
) -> str:
    """The names of ``before`` written again where the text has the same words. The project isn't
    looked at: it may be closed, moved or no longer allowed. The rest is as in
    apply_project_terms().

    Words that ``before.text`` has both ways ("the order total", and the function order_total) are
    written as there, one by one; and not at all when their number differs."""

    kept = {word.casefold() for word in keep}
    left = {" ".join(_LETTERS.findall(phrase.casefold())) for phrase in leave}
    names: dict[str, str] = {}
    for heard, written in before.pairs:
        key = " ".join(heard.casefold().split())
        off = " ".join(_LETTERS.findall(key)) in left or key in kept
        if key and not off and (mentions or not written.startswith("@")):
            names[key] = written if names.get(key, written) == written else ""
    names = {key: written for key, written in names.items() if written}
    if not names:
        return text
    was_written = {
        key: [
            match["name"] is not None
            for match in re.finditer(
                f"(?P<name>{_alone(re.escape(written))})|(?i:{_alone(_as_heard(key))})", before.text
            )
        ]
        for key, written in names.items()
    }
    longest_first = sorted(names, key=len, reverse=True)
    any_of_them = re.compile(_alone("|".join(map(_as_heard, longest_first))), re.I)
    found = [
        (match, " ".join(match.group().casefold().split())) for match in any_of_them.finditer(text)
    ]
    out: list[str] = []
    position = 0
    seen: dict[str, int] = {}
    for match, key in found:
        written, then = names[key], was_written[key]
        nth = seen[key] = seen.get(key, -1) + 1
        said = sum(other == key for _, other in found)
        both_ways = True in then and False in then
        if both_ways and (len(then) != said or not then[nth]):
            continue
        if match.group() == written:
            continue
        lead = text[position : match.start()]
        # "Look at file auth provider" was heard with its own "at".
        own_at = written.startswith("@") and _LOOKED.search(lead) is not None
        out.append(lead + ("at " if own_at else "") + written)
        position = match.end()
    return "".join(out) + text[position:]


def _key_of(words: list[_Heard]) -> str:
    joined = [word.key + (word.join if word.join in "./" else "") for word in words[:-1]]
    return "".join(joined) + words[-1].key


@dataclass(slots=True)
class _Said:
    """A stretch of the transcript that has the letters of a name, and what stands around it."""

    words: list[_Heard]
    heard: str
    key: str
    before: str  # the word before, if nothing separates them
    after: str
    misheard: bool = False  # one everyday word was taken for another ("cash" for "cache")

    @property
    def path(self) -> list[str]:
        return [word.join for word in self.words[:-1] if word.join in "./"]


def _best_name(
    text: str,
    words: list[_Heard],
    index: int,
    project: Project,
    kept: set[str],
    doubtful: int,
) -> tuple[str | None, int]:
    """(the name to write, how many words it replaces) for the longest name said from ``index``
    on. (None, words) when none is to be written: so many words are a name that may not have been
    meant, and no part of them is one either ("show recording timer" with a showRecordingTimer
    is not "show RecordingTimer"), unless its folder or ending was said."""

    before = words[index - 1].text.casefold() if index and words[index - 1].join == " " else ""
    longest = 0
    reach = 1
    while reach < min(WINDOW, len(words) - index) and words[index + reach - 1].join:
        reach += 1
    around = words[index : index + reach]
    doubt = any(word.meant or word.strange or word.join == "/" for word in around)
    for size in range(reach, 0, -1):
        window = words[index : index + size]
        key = _key_of(window)
        names = project.by_key.get(key)
        exact = bool(names)
        if not exact and doubt:
            names, key = _said_alike(window, project)
        if not names:
            continue
        last = window[-1]
        follows = index + size < len(words) and last.join == " "
        after = words[index + size].text.casefold() if follows else ""
        misheard = not exact and not any(word.strange for word in window)
        said = _Said(window, text[window[0].start : last.end], key, before, after, misheard)
        inside = longest or index + size <= doubtful
        if exact:
            longest = max(longest, size)
        edges = text[: window[0].start][-1:], text[last.end :][:1]
        if (inside and not said.path) or _is_written(said, edges, project, kept):
            continue
        written = _name_meant(said, names)
        if written not in (None, said.heard) and not _other_signs(said.heard, written):
            return written, size
    return None, longest if longest > 1 else 0


def _is_written(said: _Said, edges: tuple[str, str], project: Project, kept: set[str]) -> bool:
    """Whether it is code as it stands: the project's own spelling, the user's own word, part
    of something longer ("--flag", "@name"), or one token with a mark inside ("created_at"). A path
    may still differ from the file's in its capitals ("summary_q3.json" for Summary_Q3.json)."""

    return (
        said.heard in project.texts
        or said.heard.casefold() in kept
        or edges[0] in tuple("@$-_\\#")
        or edges[1] in tuple("_-$")
        or (" " not in said.heard and not said.path and ("_" in said.heard or "-" in said.heard))
    )


def _other_signs(heard: str, written: str) -> bool:
    """Whether what stands as code has a "_" or a "-" where the name has another sign or none:
    "rename src/user-service.ts to src/user_service.ts" is about a file there isn't yet."""

    signs = re.findall("[_-]", heard)
    return " " not in heard and bool(signs) and signs != re.findall("[_-]", written)


def _said_alike(window: list[_Heard], project: Project) -> tuple[list[Name], str]:
    """The names these words are with one of them misheard, or two in a path, if that is one
    spelling only; and the key they then have."""

    path = any(word.join and word.join in "./" for word in window[:-1])
    swaps = []
    for word in window:
        if word.meant:
            swaps.append((word, word.meant))
        elif path and word.join == "/":  # "source slash component slash ..."
            swaps.append((word, word.key + "s"))
    found: dict[str, list[Name]] = {}
    for count in range(1, min(len(swaps), 2 if path else 1) + 1):
        for chosen in combinations(swaps[:4], count):
            heard = [word.key for word, _ in chosen]
            for word, meant in chosen:
                word.key = meant
            key = _key_of(window)
            for (word, _), was in zip(chosen, heard, strict=True):
                word.key = was
            if names := project.by_key.get(key):
                found[key] = names
        if found:
            break
    if not found:
        return _nearly(window, project)
    spellings = {_stem(name) for names in found.values() for name in names}
    return (next(iter(found.values())), next(iter(found))) if len(spellings) == 1 else ([], "")


def _nearly(window: list[_Heard], project: Project) -> tuple[list[Name], str]:
    """The name these words are when the one that is no word at all ("devounced") is taken for
    the name's own that it is nearly spelled like."""

    ended = len(window) > 1 and window[-2].join == "."
    stem = window[:-1] if ended else window
    if len(window) < 3 or any(word.join != " " for word in stem[:-1]):
        return [], ""
    ending = "." + window[-1].key if ended else ""
    strange = [at for at, word in enumerate(stem) if word.strange]
    for at in strange if len(strange) < 3 else ():
        keys = [word.key for word in stem]
        heard, keys[at] = keys[at], "*"
        near = [
            (part, name)
            for part, name in project.by_rest.get("|".join(keys) + ending, ())
            if SequenceMatcher(None, heard, part).ratio() >= 0.75
        ]
        if near and len({_stem(name) for _, name in near}) == 1:
            keys[at] = near[0][0]
            return [name for _, name in near], "".join(keys) + ending
    return [], ""


def _name_meant(said: _Said, names: list[Name]) -> str | None:
    """What to write for it, if it was surely said as one of the ``names``."""

    if said.path:
        names = [name for name in names if name.kind in ("file", "folder", "branch", "package")]
        name = _only(names)
        cue = None
    else:
        # A document is said with its ending, or as a file: its title is English.
        cue = _CUES_AFTER.get(said.after) or _CUES_BEFORE.get(said.before)
        names = [name for name in names if cue == "file" or not _is_document(name)]
        fits = [_fits(name, cue) for name in names] if cue else [0]
        best = max(fits, default=0)
        fitting = [name for name, fit in zip(names, fits, strict=False) if fit and fit == best]
        cue = cue if fitting else None
        name = _only(fitting or names)
    if name is None:
        return None
    written = _as_said(name, said.key)
    return written if _strength(said, name, written, cue) - said.misheard >= 2 else None


def _is_document(name: Name) -> bool:
    return name.kind == "file" and "." + name.text.rpartition(".")[2].lower() not in SOURCE_ENDINGS


def _fits(name: Name, cue: str) -> int:
    """How well a name is of the kind the word beside it says: 0 is not at all."""

    if cue in ("file", "branch"):
        return int(name.kind == cue)
    if cue == "folder":
        return int(name.kind in ("folder", "package"))
    if name.kind not in ("identifier", "file"):
        return 0
    text = _stem(name)
    code = 1 + (name.kind == "identifier")  # before a file called the same
    if cue == "CAPS":
        return code * text.isupper()
    if cue == "Upper":
        return code * (text[:1].isupper() and not text.isupper())
    if cue == "lower":
        return 0 if text.isupper() else code + 2 * (text[:1].islower() or text[:1] == "_")
    return code


def _stem(name: Name) -> str:
    if name.kind != "file":
        return name.text
    stem, dot, _ = name.text.rpartition(".")
    return stem if dot and stem else name.text


def _only(names: list[Name]) -> Name | None:
    """The one spelling these letters have in the project; None when it has several: then which
    was meant can't be told, however often each is used."""

    spellings = {_stem(name) for name in names}
    return names[0] if len(spellings) == 1 else None


def _as_said(name: Name, key: str) -> str:
    """The name as far as it was said: a file's with its folders and its ending only if said."""

    if name.kind not in ("file", "folder"):
        return name.text
    segments = name.path.split("/")
    written = "/".join(segments[-(key.count("/") + 1) :])
    if name.kind == "file":
        stem, dot, ending = written.rpartition(".")
        if dot and stem and not key.endswith("." + ending.lower()):
            return stem
    return written


def _strength(said: _Said, name: Name, written: str, cue: str | None) -> int:
    """How surely the words were said as a name. Two is enough."""

    path = said.path
    words = [word.text.casefold() for word in said.words]
    ending = "." + name.text.rpartition(".")[2].lower()
    if name.kind == "file" and "." in path and said.key.endswith(ending):
        return 4  # its ending was said
    if "/" in path:
        return 3
    if len(words) == 1:
        return _strength_of_one(said.heard, written, cue)
    parts = parts_of(written)
    aligned = len(words) == len(parts) and said.key == "".join(parts)
    # Written half as code already, by the recogniser: "userProfile card".
    if any(_HUMP.search(word.text) and word.key not in _BRANDS for word in said.words):
        return 3
    unusual = sum(not everyday_word(word) for word in words)
    strength = 2 * (cue is not None) + min(unusual, 2)
    strength += (len(parts) > 2) + (len(parts) > 3) + (aligned and words[-1] in _CODE_NOUNS)
    strength -= not aligned
    if cue is not None:
        # "The is loading variable" is no English; "what is loading" before "file" is.
        small = words[0] in _SMALL or words[-1] in _SMALL - {"id"}
        return strength - (small and said.before not in ("the", "a", "an"))
    strength += said.after in _HINTS_AFTER or said.before in _HINTS_BEFORE
    if not unusual and set(words) & _SMALL:
        strength -= 2
    # "Environment Variables Reference", "the Mac App Store": a title.
    if sum(word.text[:1].isupper() for word in said.words) > 1 and words[-1] not in _CODE_NOUNS:
        strength -= 2
    if name.kind in ("folder", "branch", "package"):
        strength -= 1
    if words[0] in _ORDERS:
        if aligned and said.before in _BEFORE_NAME:
            return strength + 1
        hook = words[0] == "use" and len(parts) > 2 and written.startswith("use")
        if not hook and (not said.before or said.before in _BEFORE_ORDER):
            return strength - 2
    return strength - (said.before in _DETERMINERS)


def _strength_of_one(heard: str, written: str, cue: str | None) -> int:
    """For one word, run together: "Authprovider", "authProvider"."""

    word, parts = heard.casefold(), parts_of(written)
    if len(parts) < 2 or word in _BRANDS:
        return 0
    if _HUMP.search(heard):
        # The recogniser's capitals are better evidence of a product than the project's lack of
        # them: only the first letter may change, or the words be parted ("order_total").
        alike = word != written.casefold() or (heard[1:] == written[1:] and heard[0].islower())
        return 3 if alike and written != written.casefold().replace("_", "") else 0
    if len(word) < 7 or everyday_word(word) or _compound(word, parts):
        return 0
    # "Fastrepl" is a company; "Authprovider" ends as names in code do.
    return 1 + (cue is not None or parts[-1] in _CODE_NOUNS)


def _compound(word: str, parts: list[str]) -> bool:
    """Two everyday words that English also writes as one: "filename", "timestamp"."""

    return len(parts) == 2 and all(everyday_word(part) for part in parts) and len(word) < 12


# ---- files as "@path" ----------------------------------------------------------------------------

_MENTION = re.compile(r"(?:\bat|@) ?file (?=\w)", re.IGNORECASE)
_LOOKED = re.compile(r"\b(?:look|looks|looked|looking|stare|glance|good|arrive|start|stop) $", re.I)
_TESTS = re.compile(
    r"(?:^|[/._-])(?:tests?|spec|stories|mocks?|fixtures?|snap)(?:[/._-]|$)|\.d\.ts$", re.I
)


def _mention_files(
    text: str,
    project: Project,
    directory: Path | None,
    changed: list[tuple[str, str]] | None = None,
) -> str:
    out: list[str] = []
    position = 0
    for match in _MENTION.finditer(text):
        if match.start() < position:
            continue
        words = _words(text[match.end() : match.end() + 200])
        for size in range(min(WINDOW, len(words)), 0, -1):
            if any(not word.join for word in words[: size - 1]):
                continue
            file = _one_file(project.by_key.get(_key_of(words[:size]), []))
            if file is None:
                continue
            lead = text[position : match.start()]
            said_at = _LOOKED.search(lead) is not None  # "look at file ...": its own "at"
            written = "@" + _from(file, project.root, directory)
            out.append(lead + ("at " if said_at else "") + written)
            position = match.end() + words[size - 1].end
            if changed is not None:
                changed.append((text[match.start() : position], written))
            break
    return "".join(out) + text[position:]


def _one_file(names: list[Name]) -> Name | None:
    files = [name for name in names if name.kind == "file"]
    if len(files) > 1:
        files = [name for name in files if not _TESTS.search(name.path)]
    return files[0] if len(files) == 1 else None


def _from(file: Name, root: Path, directory: Path | None) -> str:
    if directory is None:
        return file.path
    with contextlib.suppress(OSError, ValueError):
        return os.path.relpath(root / file.path, directory.resolve())
    return file.path
