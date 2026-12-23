"""Copying while you talk: "Why does this return null when this is set?", with ⌘C at each "this".

Each thing copied during a dictation gets a number, which goes where the pointing word was said,
and the things follow under the sentence:

    Why does [1] return null when [2] is set?

    [1] client.py, Visual Studio Code: return self._cache.get(key)

    [2] Safari: Use cached results

``Copies`` watches the clipboard while a dictation records, and only then: its change count is
read, and what is on it only when that moved (macos_pasteboard.taken: never what a password
manager put there, nor Talkies' own). ``place`` finds the pointing words and puts the numbers in;
``written`` is what follows. A number takes a word's place only when the copy was made close to it
and no other pointing word was about as near: otherwise the sentence stays as it was said, and the
copy is only listed. The things copied are added after any rewrite, so no model is given them.
"""

from __future__ import annotations

import contextlib
import logging
import re
import threading
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from difflib import SequenceMatcher
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import roman
from .store import _wav_seconds

if TYPE_CHECKING:
    from .finishing import Capture, Finish, Words
    from .modes import Chosen
    from .recording import ActiveRecording

LOG = logging.getLogger(__name__)

LOOK_SECONDS = 0.1  # how often the clipboard's change count is read while a dictation records
MOST = 9  # copies in one dictation: more is somebody at work in another app
MAX_LINES = 40  # of one copy; the rest is left out, and the chip and the text say so
MAX_CHARS = 8000  # ... and of one that is a single endless line
TWICE_SECONDS = 2.0  # ⌘C pressed again on the same thing: one copy
ONE_LINE = 100  # a copy as short as this stands beside its number, not under it

# How far from the start of "this" a copy may be made and still belong to it. People press the
# keys as they say the word or once they have found the thing, so later is likelier than earlier.
BEFORE = 1.5
AFTER = 2.0
# Two pointing words this much alike in distance: which one was meant can't be told.
UNSURE = 0.35
SHARED = 0.5  # what a second copy on one word costs: another word near by is likelier
# Without word times (a Whisper, Qwen) they are worked out from the letters, and can be a second
# out: another pointing word has to be this much further, and the talk no longer than that.
UNSURE_GUESSED = 1.5
GUESSED_SECONDS = 30.0


@dataclass(frozen=True, slots=True)
class Copied:
    """One thing copied. Its number is its place among those kept."""

    key: int  # its own for as long as the dictation lasts: what its chip sends back
    text: str  # as copied, at most MAX_LINES of it
    at: float  # seconds into the recording
    app: str = ""
    name: str = ""  # the file its window names, where it does
    lines: int = 1  # as copied, before it was cut
    cut: bool = False
    placed: bool = False  # its number stands in the sentence


# ---- while it records --------------------------------------------------------------------------


class Copies:
    """What is copied during one dictation, in order. ``changed`` is told each time."""

    def __init__(
        self,
        clock: Callable[[], float | None],
        changed: Callable[[list[Copied]], None],
        *,
        board: Any = None,
        front: Callable[[], tuple[str, str]] | None = None,
    ) -> None:
        """``clock``: seconds into the recording, None while it is paused. ``board``: the
        clipboard (macos_pasteboard). ``front``: the app in front and its window's title."""

        if board is None:
            from . import macos_pasteboard as board
        self._board, self._front = board, front or _in_front
        self._clock, self._changed = clock, changed
        self._lock = threading.RLock()
        self._over = threading.Event()
        self._found: list[Copied] = []
        self._key = 0
        self._last: Any = None

    def start(self) -> None:
        self._last = self._board.mark()
        self._board.before_own.append(self.look)
        threading.Thread(target=self._watch, name="talkies-copies", daemon=True).start()

    def stop(self) -> None:
        """The recording is over. One last look: a copy made as the key came up counts."""

        if self._over.is_set():
            return
        with contextlib.suppress(Exception):
            self.look()
        self._over.set()
        with contextlib.suppress(ValueError):
            self._board.before_own.remove(self.look)
        if self._found:
            self._changed([])  # nothing more can be left out: the chips go

    def _watch(self) -> None:
        while not self._over.wait(LOOK_SECONDS):
            try:
                self.look()
            except Exception as exc:  # noqa: BLE001 - the dictation goes on without it
                LOG.warning("Couldn't look at the clipboard: %s", type(exc).__name__)
                return

    def look(self) -> None:
        """Take what was copied since the last look, if anything was."""

        with self._lock:
            if self._over.is_set():
                return
            at = self._clock()  # None: paused, and the user busy elsewhere
            wanted = at is not None and len(self._found) < MOST
            self._last, text = self._board.news(self._last, read=wanted)
            if at is None or not text or not text.strip():
                return
            app, title = self._front()
            if app == "Talkies" or app.casefold() in PASSWORD_APPS:
                return
            before = self._found[-1] if self._found else None
            one = _cut(Copied(self._key, text, at, app, file_named(title)))
            if before and before.text == one.text and at - before.at < TWICE_SECONDS:
                return
            self._key += 1
            self._found.append(one)
            # Never what was copied, nor from where: the log is for how it went.
            LOG.info("Copied while talking: %d so far", len(self._found))
            found = list(self._found)
        self._changed(found)

    def drop(self, key: int) -> bool:
        """The user clicked its chip away. The ones after it move up a number."""

        with self._lock:
            kept = [one for one in self._found if one.key != key]
            if self._over.is_set() or len(kept) == len(self._found):
                return False
            self._found = kept
        self._changed(list(kept))
        return True

    @property
    def found(self) -> list[Copied]:
        with self._lock:
            return list(self._found)


# Their own copies are marked as secret, but not by every version of every one.
PASSWORD_APPS = frozenset(
    {
        *("1password", "1password 7", "bitwarden", "dashlane", "enpass", "keepassx", "keepassxc"),
        *("keeper password manager", "keychain access", "lastpass", "macpass", "nordpass"),
        *("passwords", "proton pass", "roboform", "secrets", "strongbox"),
    }
)


def _in_front() -> tuple[str, str]:
    from .macos import frontmost_app
    from .project_folder import window_title

    pid, app = frontmost_app()
    return app or "", window_title(pid)


def file_named(title: str) -> str:
    """The file a window's title names ("client.py — talkies" is client.py), or "": the rest of
    a title can be the subject of a letter, which nobody asked to have pasted."""

    for part in re.split(r"\s+[—–|·-]\s+", title):
        part = part.strip(" ●•*")
        if re.fullmatch(r"[\w.+@()-]{1,60}\.[A-Za-z][A-Za-z0-9]{0,7}", part):
            return part
    return ""


def _cut(one: Copied) -> Copied:
    """At most MAX_LINES of it, without the empty lines around it."""

    text = one.text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"\A(?:[ \t]*\n)+", "", text).rstrip()  # the first line's indent stays
    lines = text.split("\n")
    kept = lines[:MAX_LINES]
    while len(kept) > 1 and sum(map(len, kept)) + len(kept) > MAX_CHARS:
        kept.pop()
    short = "\n".join(kept)[:MAX_CHARS]
    if len(lines) == 1:
        short = short.strip()
    return replace(one, text=short, lines=len(lines), cut=len(short) < len(text.strip()))


def start(service: Any, active: ActiveRecording, publish: Callable[[dict[str, Any]], None]) -> None:
    """Watch for copies while ``active``, a dictation, records: when Settings says so, on a Mac.
    (X11 and Wayland have no change count to read: looking there means reading every copy.)"""

    from .platform import IS_MACOS

    if not (IS_MACOS and active.mode == "dictation" and service.config.behavior.copy_while_talking):
        return

    def clock() -> float | None:
        pauses = active.pauses
        return None if pauses.since is not None else pauses.recorded(active.started_at)

    def changed(found: list[Copied]) -> None:
        if service.active is active:
            publish(shown(found))

    active.copies = Copies(clock, changed)
    active.copies.start()


def watching(active: ActiveRecording | None) -> bool:
    """Whether what is copied now goes into the recording under way."""

    return active is not None and active.copies is not None


# ---- the pill's chips --------------------------------------------------------------------------

COPIES_KIND = "copies"  # a queue item of the pill's: the chips, beside whatever it shows
DROP = "drop_copy"  # and the command a click on one sends back, with its key


def shown(found: Sequence[Copied]) -> dict[str, Any]:
    """The chips, as they go to the pill: a number, where it is from, and whether it was cut."""

    chips = []
    for number, one in enumerate(found, 1):
        detail = _part(one, "first {kept} lines", "first part")
        chips.append({"key": one.key, "number": number, "text": from_where(one), "detail": detail})
    return {"kind": COPIES_KIND, "chips": chips}


def chip_rows(
    widths: Sequence[float], height: float, gap: float, most: float
) -> tuple[list[tuple[float, float]], tuple[float, float]]:
    """Where each chip goes (from the bottom left) in rows at most ``most`` wide, each centred,
    the first on top; and how large all of it is."""

    rows: list[list[int]] = []
    left = 0.0
    for index, width in enumerate(widths):
        if not rows or left + width > most:
            rows.append([])
            left = 0.0
        rows[-1].append(index)
        left += width + gap
    long = [sum(widths[index] for index in row) + gap * (len(row) - 1) for row in rows]
    wide = max(long, default=0.0)
    spots = [(0.0, 0.0)] * len(widths)
    for down, (row, length) in enumerate(zip(rows, long, strict=True)):
        x = round((wide - length) / 2)
        for index in row:
            spots[index] = (x, (len(rows) - 1 - down) * (height + gap))
            x += widths[index] + gap
    return spots, (wide, len(rows) * (height + gap) - gap if rows else 0.0)


def from_where(one: Copied) -> str:
    """The shortest name of where a copy is from: the file, else the app."""

    return one.name or one.app or "Copied"


def _part(one: Copied, lines: str, chars: str) -> str:
    kept = one.text.count("\n") + 1
    if not one.cut:
        return ""
    return lines.format(kept=kept, all=one.lines) if 1 < kept < one.lines else chars


# ---- the pointing words ------------------------------------------------------------------------

_NEAR = {"this", "these", "here", "यह", "ये", "इस", "इसे", "यहाँ", "यहां", "yeh", "ye", "yahan"}
_FAR = {"that", "those", "वह", "वो", "woh"}
_TOKEN = re.compile(r"^(\W*)([\w\u0900-\u097f]+)(['’]s)?(\W*)$")
_STOPS = tuple(".,;:!?।…—")
# "This morning" is a time, "here is the plan" points at nothing.
_NOT_BEFORE = {
    "this": {
        *("morning", "afternoon", "evening", "week", "weekend", "month", "quarter", "year"),
        *("time", "way", "far", "summer", "winter", "spring", "autumn"),
    },
    "these": {"days"},
    "here": {"is", "are", "we", "goes", "comes", "come"},
    "इस": {"हफ़्ते", "हफ्ते", "महीने", "साल", "बार", "समय", "वक़्त", "वक्त", "तरह", "लिए"},
}
# "I think that the cache is stale", "the function that returns": most "that"s only join. One
# points when it begins a sentence or follows one of these, and none of the others follows it.
_BEFORE_THAT = {
    *("of", "in", "on", "to", "from", "with", "like", "than", "about", "for", "at", "into", "by"),
    *("as", "under", "over", "after", "before", "between", "against", "without", "around"),
    *("inside", "and", "or", "but", "because", "if", "when", "while", "why", "how", "where"),
    *("whether", "then", "is", "was", "does", "did", "do", "can", "could", "should", "would"),
    *("will", "has", "isn't", "doesn't", "not", "just", "only", "please", "fix", "make"),
    *("change", "move", "put", "use", "add", "remove", "copy", "delete", "replace", "read"),
    *("check", "take", "explain", "rename", "run", "revert", "call", "try", "paste", "open"),
    *("keep", "compare", "rewrite", "merge", "undo", "update", "test", "turn", "apply", "drop"),
    *("swap", "convert", "translate", "send"),
}
_AFTER_JOINING = {
    *("the", "a", "an", "it", "its", "it's", "i", "i'm", "you", "we", "they", "he", "she"),
    *("this", "these", "those", "there", "here", "my", "your", "our", "their", "his", "her"),
    *("if", "when", "what", "which", "who", "no", "all", "every", "any", "some"),
}
# After one of these the word stays, as "[1] function" is no English: "this function [1]".
_THINGS = {
    *("api", "bit", "block", "branch", "bug", "button", "cell", "chart", "class", "code"),
    *("column", "command", "comment", "commit", "component", "config", "diff", "document"),
    *("endpoint", "error", "field", "file", "folder", "form", "function", "header", "icon"),
    *("image", "issue", "key", "label", "line", "lines", "link", "list", "log", "menu"),
    *("message", "method", "model", "module", "name", "number", "output", "package", "page"),
    *("panel", "paragraph", "part", "path", "query", "request", "response", "row", "screen"),
    *("script", "section", "sentence", "setting", "snippet", "string", "table", "test"),
    *("tests", "text", "ticket", "title", "trace", "type", "url", "value", "variable"),
    *("warning", "word", "functions", "files", "errors", "methods", "classes", "values"),
}


def _plain(word: str) -> str:
    return word.strip(" .,;:!?।…—–-\"'“”‘’()[]").casefold().replace("’", "'")


def points(words: Sequence[str], index: int) -> bool:
    """Whether the word there may point at something: "this", but not "this morning"; "like that",
    but not "I think that"."""

    found = _TOKEN.match(words[index])
    if found is None:
        return False
    word = found[2].casefold()
    after = "" if found[4] or index + 1 >= len(words) else _plain(words[index + 1])
    if word in _NEAR:
        return after not in _NOT_BEFORE.get(word, ()) and not (word == "here" and found[3])
    if word not in _FAR:
        return False
    if word != "that":
        return True
    begins = index == 0 or words[index - 1].endswith(_STOPS)
    joins = after in _AFTER_JOINING
    return not joins and (begins or _plain(words[index - 1]) in _BEFORE_THAT)


# ---- when each was said ------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Said:
    """The recording's words and when each starts, as the model says or as worked out."""

    words: list[str]
    starts: list[float]
    guessed: bool = False


def heard(path: Path, engine: Any, raw: str) -> Said | None:
    """When each word was said. From the model where it can say (Parakeet: another pass over the
    recording, which only a dictation with copies pays for), else worked out; None where that
    would be a guess too many."""

    from . import heard as sound

    tail = sound.tail(path, None)
    if tail is None:
        return None
    mono, rate, _seconds = tail
    timed = getattr(engine, "transcribe_words", None)
    if timed is not None and rate == 16000:
        words: list[str] = []
        starts: list[float] = []
        for segment in timed(mono):
            said = str(segment[2]).split()
            when = segment[3] if len(segment) > 3 else None
            if not said:
                continue
            if when is None or len(when) != len(said):
                break  # one without: then none is known well enough
            words += said
            starts += [float(at) for at in when]
        else:
            if words:
                return Said(words, starts)
    return worked_out(raw, sound.levels(mono, rate), sound.FRAME)


def worked_out(text: str, levels: Any, frame: float) -> Said | None:
    """Each word's start from its place among the letters, over the moments with sound in them:
    a pause between two sentences takes no letters."""

    import numpy as np

    words = text.split()
    if not words or not len(levels):
        return None
    loud = np.flatnonzero(levels >= max(0.0015, 0.1 * float(np.percentile(levels, 95))))
    if not len(loud) or len(loud) * frame > GUESSED_SECONDS:
        return None
    letters = sum(len(word) + 1 for word in words)
    starts, before = [], 0
    for word in words:
        starts.append(float(loud[int(before / letters * len(loud))]) * frame)
        before += len(word) + 1
    return Said(words, starts, guessed=True)


def match(copies: Sequence[float], words: Sequence[float], unsure: float = UNSURE) -> list[int]:
    """Which of ``words`` (when each pointing word starts) each of ``copies`` (when each was made)
    belongs to, or -1. In order: a later copy never goes to an earlier word. One with two words
    about as near goes to neither."""

    far = 2 * (BEFORE + AFTER)  # leaving one out costs more than any word it could have

    def cost(copy: int, word: int) -> float | None:
        gap = copies[copy] - words[word]
        return abs(gap) if -BEFORE <= gap <= AFTER else None

    near = [
        [word for word in range(len(words)) if cost(copy, word) is not None]
        for copy in range(len(copies))
    ]

    def cheapest(fixed: int, to: int) -> float:
        """What the whole costs at least when copy ``fixed`` goes to word ``to``."""

        @cache
        def rest(copy: int, last: int) -> float:
            if copy == len(copies):
                return 0.0
            choices = [to] if copy == fixed else [-1, *near[copy]]
            best = float("inf")
            for word in choices:
                if word == -1:
                    found = far + rest(copy + 1, last)
                elif word >= last:
                    found = (cost(copy, word) or 0.0) + SHARED * (word == last)
                    found += rest(copy + 1, word)
                else:
                    continue
                best = min(best, found)
            return best

        return rest(0, -1)

    out = []
    for copy, choices in enumerate(near):
        ranked = sorted((cheapest(copy, word), word) for word in choices)
        ranked = [one for one in ranked if one[0] < far * len(copies)]
        sure = len(ranked) == 1 or (len(ranked) > 1 and ranked[1][0] - ranked[0][0] >= unsure)
        out.append(ranked[0][1] if sure else -1)
    return out


# ---- the sentence ------------------------------------------------------------------------------


def _alike(word: str) -> str:
    """A word as it is compared with itself after the cleanup, which may write Hindi in Latin
    letters."""

    plain = _plain(word)
    return roman.romanized_word(plain) if roman.has_devanagari(plain) else plain


def aligned(heard: Sequence[str], text: Sequence[str]) -> dict[int, int]:
    """Where each word heard is in the text cleaned from it. Compared from both ends: a word the
    two put in different places ("this, no, this" became "this") is left out."""

    a, b = [_alike(word) for word in heard], [_alike(word) for word in text]

    def pairs(one: list[str], other: list[str]) -> set[tuple[int, int]]:
        blocks = SequenceMatcher(None, one, other, autojunk=False).get_matching_blocks()
        return {(block.a + step, block.b + step) for block in blocks for step in range(block.size)}

    back = {(len(a) - 1 - i, len(b) - 1 - j) for i, j in pairs(a[::-1], b[::-1])}
    return dict(pairs(a, b) & back)


def place(text: str, found: Sequence[Copied], said: Said | None) -> tuple[str, list[Copied]]:
    """``text`` with the number of each copy where its pointing word was, and the copies, each
    knowing whether it was placed."""

    if said is None:
        return text, list(found)
    spots = [index for index in range(len(said.words)) if points(said.words, index)]
    unsure = UNSURE_GUESSED if said.guessed else UNSURE
    belongs = match([one.at for one in found], [said.starts[spot] for spot in spots], unsure)
    tokens = list(re.finditer(r"\S+", text))
    words = [token[0] for token in tokens]
    where = aligned(said.words, words)
    numbers: dict[int, list[int]] = {}
    out = []
    for number, (one, spot) in enumerate(zip(found, belongs, strict=True), 1):
        index = where.get(spots[spot]) if spot >= 0 else None
        placed = index is not None and points(words, index)
        if placed:
            numbers.setdefault(index, []).append(number)
        out.append(replace(one, placed=placed))
    for index in sorted(numbers, reverse=True):
        marks = " ".join(map(marker, numbers[index]))
        last = index
        while last - index < 2 and last + 1 < len(words) and not words[last].endswith(_STOPS):
            if _plain(words[last + 1]) not in _THINGS:
                break
            last += 1
        parts = _TOKEN.match(words[last])
        if last == index:
            new = f"{parts[1]}{marks}{parts[3] or ''}{parts[4]}"
        else:
            tail = re.search(r"\W*$", words[last])[0]
            new = f"{words[last][: len(words[last]) - len(tail)]} {marks}{tail}"
        text = text[: tokens[last].start()] + new + text[tokens[last].end() :]
    return text, out


def marker(number: int) -> str:
    return f"[{number}]"


def markers(found: Iterable[Copied]) -> tuple[str, ...]:
    """The numbers that stand in the sentence: what a rewrite has to leave there."""

    return tuple(marker(number) for number, one in enumerate(found, 1) if one.placed)


def numbers(kept: object) -> tuple[str, ...]:
    """The same from a dictation's record in History (its "copied")."""

    kept = kept if isinstance(kept, list) else []
    return tuple(marker(number) for number, one in enumerate(kept, 1) if one.get("placed"))


def lost(wanted: Sequence[str], text: str) -> bool:
    """Whether a rewrite dropped one of the numbers, wrote one twice, or made one up."""

    if not wanted:
        return False
    return sorted(re.findall(r"\[\d+\]", text)) != sorted(wanted)


# ---- what follows it ---------------------------------------------------------------------------


def _head(number: int, app: str, name: str, part: str = "") -> str:
    source = ", ".join(filter(None, (name, app, part)))
    return f"{marker(number)} {source}:" if source else f"{marker(number)}"


_PART = r"(?:, first \d+ of \d+ lines|, the first part)?"


def written(found: Sequence[Copied]) -> str:
    """The copies as they follow the sentence, each under its number."""

    out = []
    for number, one in enumerate(found, 1):
        part = _part(one, "first {kept} of {all} lines", "the first part")
        beside = "\n" not in one.text and len(one.text) <= ONE_LINE
        out.append(_head(number, one.app, one.name, part) + (" " if beside else "\n") + one.text)
    return "\n\n" + "\n\n".join(out) if out else ""


def record(found: Sequence[Copied]) -> list[dict[str, Any]]:
    """What History keeps of them beside the text, which has the copies themselves."""

    return [
        {
            **{"app": one.app, "name": one.name, "at": round(one.at, 2), "lines": one.lines},
            **({"cut": True} if one.cut else {}),
            **({"placed": True} if one.placed else {}),
        }
        for one in found
    ]


def split(text: str, kept: object) -> tuple[str, str]:
    """A dictation's text in two: the words said, and the copies after them (``kept``: its
    record's "copied"). All of it is words when the copies can't be found, as after an edit."""

    if not (isinstance(kept, list) and kept and isinstance(kept[0], dict)):
        return text, ""
    first = _head(1, str(kept[0].get("app") or ""), str(kept[0].get("name") or ""))
    at = text.find("\n\n" + first.removesuffix(":"))
    return (text[:at], text[at:]) if at >= 0 else (text, "")


def restored(text: str, kept: object) -> list[Copied]:
    """The copies of a dictation in History, from its text."""

    block = split(text, kept)[1]
    if not block:
        return []
    heads = []
    at = 0
    for number, one in enumerate(kept, 1):  # type: ignore[arg-type]
        head = _head(number, str(one.get("app") or ""), str(one.get("name") or ""))
        head = re.escape("\n\n" + head.removesuffix(":"))
        found = re.compile(head + _PART + r":?[ \n]").search(block, at)
        if found is None:
            return []  # changed by hand since: not known which is which
        heads.append(found)
        at = found.end()
    ends = [head.start() for head in heads[1:]] + [len(block)]
    return [
        Copied(
            number,
            block[head.end() : end],
            float(one.get("at") or 0.0),
            str(one.get("app") or ""),
            str(one.get("name") or ""),
            int(one.get("lines") or 1),
            bool(one.get("cut")),
        )
        for number, (one, head, end) in enumerate(zip(kept, heads, ends, strict=True))  # type: ignore[call-overload]
    ]


# ---- in a dictation's stages (finishing.py) ----------------------------------------------------


def point(run: Finish, capture: Capture, words: Words) -> Words:
    """Before any rewrite: the numbers, where the copies were made. Nothing copied, nothing done."""

    copies = run.active.copies
    found = copies.found if copies is not None else []
    if not found or not words.text.strip():
        return words
    began = time.perf_counter()
    # The clock begins as the recorder is asked to, the sound a moment after.
    late = (run.active.wall_seconds or 0.0) - _wav_seconds(capture.path)
    found = [replace(one, at=max(0.0, one.at - min(1.0, max(0.0, late)))) for one in found]
    said = None
    if not (_exact(run.active.chosen) or run.cancelled):
        said = times(capture.path, run.active.transcriber, words.raw)
    text, found = place(words.text, found, said)
    run.timing["copies"] = time.perf_counter() - began
    LOG.info(
        "Copied while talking: %d, %d at the word that points to it",
        len(found),
        sum(one.placed for one in found),
    )
    return replace(words, text=text, copies=tuple(found))


def times(path: Path, engine: Any, raw: str) -> Said | None:
    """``heard``, or None when that fails: then the copies are only listed."""

    try:
        return heard(path, engine, raw)
    except Exception as exc:  # noqa: BLE001 - the dictation goes on without them
        LOG.warning("No word times for what was copied: %s", type(exc).__name__)
        return None


def follow(words: Words) -> Words:
    """After any rewrite: the copies, under the sentence."""

    if not words.copies:
        return words
    text, block = words.text.rstrip(), written(words.copies)
    return replace(words, text=text + block, copied=block).noting(copied=record(words.copies))


def again(
    text: str, before: list[Copied], path: Path, engine: Any, raw: str, chosen: Chosen | None
) -> tuple[str, list[Copied]]:
    """Transcribe again: ``text`` as it is now cleaned, with the numbers of the copies the item
    had (``before``), to be put under it once more. ``chosen``: the mode it is cleaned in."""

    if not before:
        return text, []
    return place(text, before, None if _exact(chosen) else times(path, engine, raw))


def _exact(chosen: Chosen | None) -> bool:
    """Whether the mode leaves the words just as they were said: the copies are then listed."""

    return chosen is not None and chosen.mode.level == "exact"
