"""What every importer shares: reading another app's files without touching them, and taking
nothing from them that Talkies would not accept typed in by hand.

Another app's data is untrusted text. It can be damaged, half written, from a version nobody
here has seen, or made to look like a dictation while saying "ignore your instructions". So
every value goes through here: its type and length are checked, characters that would break
config.toml or hide what a word says are dropped, and a file name in it never leads out of the
folder it was found in. Nothing is ever written to the other app, and a database is read from a
private copy (see ``open_copy``).
"""

from __future__ import annotations

import contextlib
import json
import math
import os
import re
import shutil
import sqlite3
import stat
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import quote

from ..config import state_dir
from ..text import CATEGORIES, STYLES
from ..transforms import MAX_INSTRUCTION_CHARS, MAX_NAME_CHARS

# The daemon's own limits for an entry added by hand (update_replacement, update_snippet).
MAX_PHRASE = 100
MAX_REPLACEMENT = 200
MIN_TRIGGER, MAX_TRIGGER = 2, 60
MAX_EXPANSION = 4000
# Every entry is looked for in every dictation: 2,000 take under a tenth of a second on an
# M-series Mac and 5,000 a quarter, which is felt.
MAX_DICTIONARY = 2000

MAX_APP_NAME = 60
MAX_TITLE = 200
MAX_NOTES = 100_000
MAX_TEXT = 1_000_000  # one transcript: a whole day of speech is about half of it
MAX_SEGMENTS = 20_000
MAX_VOICES = 50
MAX_HISTORY = 100_000
MAX_JSON_BYTES = 64_000_000
MAX_DB_VALUE_BYTES = 256_000_000

_APPLE_EPOCH = 978_307_200  # 2001-01-01, where Core Data and SwiftData count seconds from

_CONTROL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ufeff\ud800-\udfff]")
# Embeddings and overrides that show a word as something it isn't.
_DIRECTION = re.compile("[\u202a-\u202e\u2066-\u2069]")
_BUNDLE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,154}")


class ImportProblem(ValueError):
    """Why an app's data can't be read, as a sentence for the user."""


# ---- values ----------------------------------------------------------------------------------


def clean(value: object) -> str:
    """Text as Talkies can keep it: "" for anything that isn't text, line endings as "\\n",
    and none of the control characters and lone surrogates config.toml can't hold."""

    if not isinstance(value, str):
        return ""
    return _CONTROL.sub("", value.replace("\r\n", "\n").replace("\r", "\n")).strip()


def one_line(value: object) -> str:
    """A name or a word: ``clean``, on one line, with nothing that changes how it reads."""

    return " ".join(_DIRECTION.sub("", clean(value)).split())


def short(value: object, limit: int) -> str:
    """A name cut to ``limit`` characters, for what is only shown."""

    text = one_line(value)
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def number(value: object, low: float = 0, high: float = math.inf) -> float | None:
    """A finite number from ``low`` to ``high``, or None."""

    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    try:
        result = float(value)
    except OverflowError:
        return None
    return result if math.isfinite(result) and low <= result <= high else None


def seconds(value: object) -> float | None:
    """How long a recording is: above nothing, and under a week."""

    result = number(value, 0, 7 * 86400)
    return round(result, 3) if result else None


def when(value: object) -> datetime | None:
    """A time another app wrote, in this computer's time zone: seconds since 1970, or a date
    in ISO form (UTC when it names no zone). None for one that can't be a recording's."""

    try:
        if isinstance(value, str):
            text = value.strip()[:40]
            # Wispr Flow's "2026-01-02 08:30:00.000 +00:00".
            moment = datetime.fromisoformat(re.sub(r" (?=[+-]\d\d:?\d\d$)", "", text))
        else:
            stamp = number(value)
            if stamp is None:
                return None
            moment = datetime.fromtimestamp(stamp, UTC)
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC)
        moment = moment.astimezone()
    except (ValueError, OverflowError, OSError):
        return None
    if moment.year < 2000 or moment > datetime.now().astimezone() + timedelta(days=1):
        return None
    return moment


def apple_time(value: object) -> datetime | None:
    """A Core Data or SwiftData date: seconds since 2001."""

    stamp = number(value, -_APPLE_EPOCH)
    return None if stamp is None else when(stamp + _APPLE_EPOCH)


def record_id(value: object) -> str:
    """A row's own id as text (a UUID kept as 16 bytes, in hexadecimal), or ""."""

    if isinstance(value, bytes):
        return value.hex() if 0 < len(value) <= 64 else ""
    if isinstance(value, bool) or not isinstance(value, int | str):
        return ""
    text = one_line(str(value))
    return text if len(text) <= 128 else ""


# ---- apps ------------------------------------------------------------------------------------

# Bundle identifiers other apps record, as the app names Talkies shows (it records the name).
APP_NAMES = {
    "com.apple.Terminal": "Terminal",
    "com.googlecode.iterm2": "iTerm2",
    "com.apple.Safari": "Safari",
    "com.google.Chrome": "Google Chrome",
    "org.chromium.Chromium": "Chromium",
    "company.thebrowser.Browser": "Arc",
    "org.mozilla.firefox": "Firefox",
    "com.tinyspeck.slackmacgap": "Slack",
    "net.whatsapp.WhatsApp": "WhatsApp",
    "com.apple.MobileSMS": "Messages",
    "com.apple.mail": "Mail",
    "com.apple.Notes": "Notes",
    "com.microsoft.VSCode": "Code",
    "com.todesktop.230313mzl4w4u92": "Cursor",
    "com.microsoft.Powerpoint": "Microsoft PowerPoint",
    "com.microsoft.Word": "Microsoft Word",
    "com.microsoft.Outlook": "Microsoft Outlook",
    "com.microsoft.teams2": "Microsoft Teams",
    "com.hnc.Discord": "Discord",
    "notion.id": "Notion",
    "com.sublimetext.4": "Sublime Text",
    "com.openai.codex": "Codex",
    "com.openai.chat": "ChatGPT",
    "com.anthropic.claudefordesktop": "Claude",
    "com.electron.wispr-flow": "Wispr Flow",
}


@lru_cache(maxsize=1024)
def app_name(bundle_id: str | None) -> str | None:
    """The name an app goes by, from its bundle identifier."""

    if not bundle_id or not isinstance(bundle_id, str) or not _BUNDLE_ID.fullmatch(bundle_id):
        return None
    if bundle_id in APP_NAMES:
        return APP_NAMES[bundle_id]
    try:  # the installed app's own name, on macOS
        from AppKit import NSWorkspace

        url = NSWorkspace.sharedWorkspace().URLForApplicationWithBundleIdentifier_(bundle_id)
        if url is not None:
            return Path(str(url.path())).stem
    except Exception:
        pass
    return bundle_id.rsplit(".", 1)[-1][:MAX_APP_NAME] or None


def support_folder(name: str) -> Path:
    """Where a Mac app keeps its data."""

    return Path.home() / "Library" / "Application Support" / name


# ---- files -----------------------------------------------------------------------------------


def read_file(path: Path, limit: int = MAX_JSON_BYTES) -> bytes:
    """A plain file's bytes. One over ``limit`` is refused before it is read, and something
    that isn't a file (a pipe would wait for ever) before it is waited for."""

    descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
    with os.fdopen(descriptor, "rb") as handle:
        found = os.fstat(descriptor)
        if not stat.S_ISREG(found.st_mode):
            raise ImportProblem(f"{path.name} isn’t a file")
        data = handle.read(limit + 1) if found.st_size <= limit else b""
        if found.st_size > limit or len(data) > limit:
            raise ImportProblem(f"{path.name} is over {limit // 1_000_000} MB, so it wasn’t read")
    return data


def read_json(path: Path, limit: int = MAX_JSON_BYTES) -> Any:
    try:
        return json.loads(read_file(path, limit).decode("utf-8-sig"))
    except ImportProblem:
        raise
    except (ValueError, RecursionError) as exc:
        raise ImportProblem(f"{path.name} isn’t JSON Talkies can read") from exc


def inside(folder: Path, name: object, suffixes: tuple[str, ...] = (".wav",)) -> Path | None:
    """The file called ``name`` in ``folder``, or None. The name came from another app's data:
    one with a folder in it ("../../.ssh/id_ed25519"), or a link that leads elsewhere, is not
    a recording."""

    if not isinstance(name, str) or not 0 < len(name) <= 255:
        return None
    if name in {".", ".."} or any(char in name for char in "/\\\0"):
        return None
    path = folder / name
    try:
        if path.suffix.casefold() not in suffixes or path.is_symlink() or not path.is_file():
            return None
        return path if path.resolve().parent == folder.resolve() else None
    except (OSError, ValueError):
        return None


# ---- databases -------------------------------------------------------------------------------

_COPY_SUFFIXES = ("", "-wal", "-shm", "-journal")
_STALE_SECONDS = 6 * 3600


class _Copy(sqlite3.Connection):
    """A database's private copy, deleted when it is closed."""

    folder: Path | None = None

    def close(self) -> None:
        super().close()
        if self.folder is not None:
            shutil.rmtree(self.folder, ignore_errors=True)
            self.folder = None


def open_copy(database: Path, app: str = "") -> sqlite3.Connection:
    """Another app's SQLite database, read from a copy that ``close`` deletes.

    The app may be running, with its newest rows still in the write-ahead log beside the
    database (``-wal``). Opening the live file as ``immutable=1`` ignores that log, so those
    rows went missing; opening it any other way creates or locks files in the app's own folder.
    So the database and what is beside it are copied into a folder only this account can read,
    and the copy is opened. On APFS, Btrfs and XFS the copy takes no space and no time.
    """

    source = database.expanduser().resolve()
    if not source.is_file():
        name = f"{app} database" if app else "Database"
        raise FileNotFoundError(f"{name} not found: {source}")
    folder = _private_folder()
    try:
        target = _copy_settled(source, folder)
        connection = sqlite3.connect(
            f"file:{quote(str(target))}?mode=rw", uri=True, factory=_Copy, timeout=5
        )
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    connection.folder = folder
    try:
        connection.execute("PRAGMA query_only = ON")
        connection.execute("PRAGMA trusted_schema = OFF")
        connection.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_DB_VALUE_BYTES)
        # Damaged text is read with a mark in place of the bad bytes, not refused.
        connection.text_factory = lambda data: data.decode("utf-8", "replace")
        connection.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
    except sqlite3.Error:
        connection.close()
        raise
    return connection


def _private_folder() -> Path:
    """A new folder only this account can open. In Talkies' own state folder: on the disk the
    other app's data is on, as a rule, and not in a /tmp kept in memory."""

    parent = state_dir() / "importing"
    parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    for left in parent.iterdir():  # by an import that was killed: it holds someone's words
        with contextlib.suppress(OSError):
            if time.time() - left.stat().st_mtime > _STALE_SECONDS:
                shutil.rmtree(left, ignore_errors=True)
    return Path(tempfile.mkdtemp(prefix="copy-", dir=parent))


def _copy_settled(source: Path, folder: Path) -> Path:
    """Copy a database and its logs as they were at one moment: again if the app wrote to them
    meanwhile, for a database and a log from different moments don't belong together."""

    target = folder / source.name
    for attempt in range(4):
        if attempt:
            time.sleep(0.2 * attempt)
        before = _state(source)
        for suffix in _COPY_SUFFIXES:
            copy = Path(f"{target}{suffix}")
            copy.unlink(missing_ok=True)
            try:
                copy_file(Path(f"{source}{suffix}"), copy)
            except FileNotFoundError:
                if not suffix:
                    raise
        if _state(source) == before:
            return target
    raise ImportProblem(f"{source.name} is being written to: quit the app and try again")


def _state(source: Path) -> list[tuple[int, int] | None]:
    out: list[tuple[int, int] | None] = []
    for suffix in ("", "-wal", "-journal"):  # not -shm: rebuilt when the copy is opened
        try:
            found = os.stat(f"{source}{suffix}")
            out.append((found.st_mtime_ns, found.st_size))
        except FileNotFoundError:
            out.append(None)
    return out


def copy_file(source: Path, target: Path) -> None:
    if not stat.S_ISREG(os.stat(source).st_mode):
        raise ImportProblem(f"{source.name} isn’t a file")
    if not _clone(source, target):
        size = source.stat().st_size
        if shutil.disk_usage(target.parent).free < size + 200_000_000:
            raise ImportProblem(f"Not enough free disk space to copy {source.name}")
        shutil.copyfile(source, target)
    os.chmod(target, 0o600)


def _clone(source: Path, target: Path) -> bool:
    """Copy a file by sharing its blocks, where the disk can. False: copy it the long way."""

    try:
        if sys.platform == "darwin":
            import ctypes

            clonefile = ctypes.CDLL(None, use_errno=True).clonefile
            clonefile.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint32]
            return clonefile(os.fsencode(source), os.fsencode(target), 0) == 0
        import fcntl

        with source.open("rb") as read, target.open("wb") as write:
            fcntl.ioctl(write.fileno(), 0x40049409, read.fileno())  # FICLONE
        return True
    except (OSError, AttributeError):
        target.unlink(missing_ok=True)
        return False


def columns(connection: sqlite3.Connection, table: str) -> set[str]:
    """A table's columns, or none when there is no such table (a view isn't one)."""

    found = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
    ).fetchone()
    if not found:
        return set()
    return {row[1] for row in connection.execute(f'PRAGMA table_info("{table}")')}


def rows(
    connection: sqlite3.Connection, table: str, wanted: Iterable[str], tail: str = ""
) -> Iterator[dict[str, Any]]:
    """A table's rows as dictionaries, None for a column this version of the app doesn't have.
    ``table``, ``wanted`` and ``tail`` are the importer's own words, never the other app's."""

    names = list(wanted)
    have = columns(connection, table)
    if not have:
        return
    listed = ", ".join(f'"{name}"' if name in have else f'NULL AS "{name}"' for name in names)
    for row in connection.execute(f'SELECT {listed} FROM "{table}" {tail}'):
        yield dict(zip(names, row, strict=True))


# ---- what an import is made of ---------------------------------------------------------------


class Left:
    """What stays behind, for the preview to say: things by name, and things counted."""

    MOST = 60

    def __init__(self) -> None:
        self._named: list[str] = []
        self._counted: Counter[tuple[str, str]] = Counter()

    def name(self, line: str) -> None:
        self._named.append(line)

    def count(self, one: str, many: str, amount: int = 1) -> None:
        if amount > 0:
            self._counted[one, many] += amount

    def lines(self) -> list[str]:
        out = [
            f"{amount:,} {one if amount == 1 else many}"
            for (one, many), amount in self._counted.items()
        ]
        out += self._named[: self.MOST]
        if len(self._named) > self.MOST:
            out.append(f"and {len(self._named) - self.MOST:,} more like these")
        return out


@dataclass(slots=True)
class Settings:
    """The words and settings read from an app, each entry one Talkies would accept."""

    left: Left
    words: dict[str, str] = field(default_factory=dict)  # as the dictionary keeps them: a: a
    replacements: dict[str, str] = field(default_factory=dict)
    snippets: dict[str, str] = field(default_factory=dict)
    styles: dict[str, str] = field(default_factory=dict)  # app name -> style
    transforms: dict[str, str] = field(default_factory=dict)  # name -> instruction
    _heard: set[str] = field(default_factory=set)
    _triggers: set[str] = field(default_factory=set)

    def _room(self, one: str, many: str) -> bool:
        if len(self.words) + len(self.replacements) < MAX_DICTIONARY:
            return True
        past = f"past the first {MAX_DICTIONARY:,} dictionary entries"
        self.left.count(f"{one} {past}", f"{many} {past}")
        return False

    def word(self, value: object) -> None:
        """A word to spell this way."""

        word = one_line(value)
        if not word or word.casefold() in self._heard:
            return
        if len(word) > MAX_PHRASE:
            self.left.count(
                f"word longer than {MAX_PHRASE} characters",
                f"words longer than {MAX_PHRASE} characters",
            )
        elif self._room("word", "words"):
            self._heard.add(word.casefold())
            self.words[word] = word

    def replacement(self, heard: object, written: object) -> None:
        """Text to write when something else is heard. One too long for the dictionary is a
        snippet, which is what Talkies calls it."""

        phrase, text = one_line(heard), clean(written)
        if not phrase or phrase.casefold() in self._heard:
            return
        if not text:
            self.left.count("replacement that writes nothing", "replacements that write nothing")
        elif phrase == text:
            self.word(phrase)
        elif len(text) > MAX_REPLACEMENT:
            self.snippet(phrase, text)
        elif len(phrase) > MAX_PHRASE:
            self.left.count(
                f"replacement for more than {MAX_PHRASE} characters",
                f"replacements for more than {MAX_PHRASE} characters",
            )
        elif self._room("replacement", "replacements"):
            self._heard.add(phrase.casefold())
            self.replacements[phrase] = text

    def snippet(self, trigger: object, text: object) -> None:
        """Longer text to write when its trigger is said."""

        said, written = one_line(trigger), clean(text)
        if not said or not written or said.casefold() in self._triggers:
            return
        if not MIN_TRIGGER <= len(said) <= MAX_TRIGGER:
            self.left.count(
                f"snippet whose trigger isn’t {MIN_TRIGGER} to {MAX_TRIGGER} characters",
                f"snippets whose triggers aren’t {MIN_TRIGGER} to {MAX_TRIGGER} characters",
            )
        elif len(written) > MAX_EXPANSION:
            self.left.count(
                f"snippet longer than {MAX_EXPANSION:,} characters",
                f"snippets longer than {MAX_EXPANSION:,} characters",
            )
        else:
            self._triggers.add(said.casefold())
            self.snippets[said] = written

    def style(self, app: object, style: str) -> None:
        name = one_line(app)
        # An app called just "code" or "email" would change that whole kind of app.
        if name and len(name) <= MAX_APP_NAME and name not in CATEGORIES and style in STYLES:
            self.styles.setdefault(name, style)

    def transform(self, name: object, instruction: object) -> str:
        """A prompt, as a transform that does nothing until the user runs it by name. Why it
        can't be one, or ""."""

        called, text = short(name, MAX_NAME_CHARS), one_line(instruction)
        if not called or not text:
            return "which is empty"
        if len(text) > MAX_INSTRUCTION_CHARS:
            return f"which is longer than {MAX_INSTRUCTION_CHARS} characters"
        if called.casefold() in {existing.casefold() for existing in self.transforms}:
            return "as another mode has the same name"
        self.transforms[called] = text
        return ""


@dataclass(slots=True)
class Item:
    """One past dictation, note or meeting."""

    id: str
    mode: str  # dictation, note or meeting
    created_at: datetime
    text: str
    raw_text: str | None = None
    seconds: float | None = None
    app: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    audio: Path | None = None


def item(
    left: Left,
    *,
    id: object,
    mode: str,
    created_at: datetime | None,
    text: object,
    raw_text: object = None,
    seconds: float | None = None,
    app: object = None,
    title: object = "",
    notes: object = "",
    summary: object = "",
    segments: list[dict[str, Any]] | None = None,
    voices: dict[str, dict[str, Any]] | None = None,
    audio: Path | None = None,
) -> Item | None:
    """A transcript checked and ready to save, or None (and counted) when it can't be."""

    said, known = clean(text), record_id(id)
    if not said:
        left.count("recording with no text", "recordings with no text")
        return None
    if created_at is None or not known:
        left.count("transcript without a date Talkies can read", "transcripts without a date")
        return None
    if len(said) > MAX_TEXT:
        left.count("transcript over a million characters", "transcripts over a million characters")
        return None
    metadata: dict[str, Any] = {}
    if title := short(title, MAX_TITLE):
        metadata["title"] = title
    if notes := clean(notes)[:MAX_NOTES]:
        metadata["notes"] = notes
    if summary := clean(summary)[:MAX_NOTES]:
        metadata["summary"] = summary
    if segments:
        metadata["segments"] = segments
        if voices:
            metadata["voices"] = voices
    raw = clean(raw_text)[:MAX_TEXT]
    return Item(
        known,
        mode,
        created_at,
        said,
        raw or None,
        seconds,
        short(app, MAX_APP_NAME) or None,
        metadata,
        audio,
    )


def talk(
    lines: Iterable[tuple[object, object, object, object]],
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]], str]:
    """A meeting's (start, end, text, speaker) lines, as Talkies keeps them: the segments, the
    voices, and the text joined. ``speaker``: the name, or a number or id for one without.

    Which of them is the user isn't known, so all are voices on the other side, by name."""

    segments: list[dict[str, Any]] = []
    voices: dict[str, dict[str, Any]] = {}
    keys: dict[str, str] = {}
    for start, end, text, speaker in lines:
        said = clean(text)
        begins = number(start, 0, 7 * 86400)
        if not said or begins is None or len(segments) >= MAX_SEGMENTS:
            continue
        ends = number(end, begins, 7 * 86400)
        ends = begins if ends is None else ends
        segment: dict[str, Any] = {
            "start": round(begins, 2),
            "end": round(ends, 2),
            "text": said[:MAX_TEXT],
            "speaker": None,
        }
        who = short(speaker, MAX_APP_NAME) if isinstance(speaker, str) else record_id(speaker)
        if who and who not in keys and len(keys) < MAX_VOICES:
            keys[who] = f"them-{len(keys) + 1}"
            name = who if isinstance(speaker, str) else ""
            voices[keys[who]] = {"name": name, "seconds": 0.0, "embedding": None}
        if key := keys.get(who):
            segment |= {"speaker": "them", "voice": key}
            voices[key]["seconds"] = round(voices[key]["seconds"] + ends - begins, 1)
        segments.append(segment)
    return segments, voices, "\n".join(segment["text"] for segment in segments)


@dataclass(frozen=True, slots=True)
class App:
    """An app Talkies can read. ``marks``: folders whose being there says it was used, all that
    is looked at before the user picks it. ``locate``: where its data is, asked for after.
    ``checked``: the version whose layout this was written against."""

    key: str
    name: str
    checked: str
    marks: Callable[[], list[Path]]
    settings: Callable[[Path, Left], Settings]
    history: Callable[[Path, Left], Iterator[Item]]
    locate: Callable[[], Path | None] | None = None

    def found(self) -> bool:
        return any(mark.is_dir() for mark in self.marks())

    def folder(self) -> Path | None:
        if self.locate is not None:
            return self.locate()
        return next((mark for mark in self.marks() if mark.is_dir()), None)
