"""Everything out: a folder anybody can read without Talkies.

    Talkies, 24 December 2026/
      Read me.txt
      2026/12 December/24 1918 Slack.md, and its sound beside it
      Dictionary.md, Snippets.md, Modes.md, Settings.md
      Words and settings.json    what another Talkies can take in (bring.py)
      Everything.json            the same, and every recording

It is written under a name that says it isn't finished and gets its own at the end, so an earlier
folder is never written over and one cut short is never taken for a whole one. Stopping, a full
disk or a disk pulled out removes what was written so far.

What goes in is named here, one field at a time, and nothing is copied whole: config.toml and the
history hold keys and addresses that whoever has them can use (Slack, Notion, webhooks, a calendar's
address), and those must never get into a folder that anybody can read.
"""

from __future__ import annotations

import contextlib
import errno
import json
import logging
import os
import re
import shutil
import threading
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

from . import destinations, exports, own_todos, templates
from .cleanup import level_of
from .config import config_dir, data_dir, option_values, state_dir, switch_values
from .importers import base, dictionary_file
from .live import speaker_label
from .notefile import as_words, without_pictures
from .platform import IS_MACOS
from .store import is_private, meeting_title

LOG = logging.getLogger(__name__)

WORDS_FILE, EVERYTHING_FILE = "Words and settings.json", "Everything.json"
TODOS_FILE = "To-dos.md"
SPARE = 200_000_000  # left free on the disk
CHUNK = 4 << 20
A_FILE = 600  # what a recording's page and its line in the JSON take beside its words
KINDS = {"dictation": "Dictation", "note": "Voice note", "meeting": "Meeting"}
UNHEARD = "Talkies couldn’t write this one down. Its sound is here, to listen to."


class TakeOutError(ValueError):
    """Why everything can't be taken out, as a sentence for the user."""


class _Stopped(Exception):
    pass


@dataclass(slots=True)
class _Plan:
    rows: list[dict[str, Any]]
    sound: dict[int, int]  # by id: bytes
    private: int = 0  # how many there are, whether they go or not
    discarded: int = 0

    @property
    def text_bytes(self) -> int:
        # The words are in the page and in the JSON, the lines of a meeting in both as well; a
        # letter that isn't Latin takes two or three bytes.
        return sum(int(row["words"]) * 3 + int(row["about"]) + A_FILE for row in self.rows)


@dataclass(slots=True)
class _Work:
    """One taking out, as the page follows it."""

    folder: Path
    of: int
    done: int = 0
    state: str = "working"  # then done, stopped or failed
    error: str = ""
    left: list[str] = field(default_factory=list)
    stop: threading.Event = field(default_factory=threading.Event)


class TakeOut:
    def __init__(self, service: Any) -> None:
        self._service = service
        self._lock = threading.Lock()
        self._work: _Work | None = None
        self._thread: threading.Thread | None = None

    # ---- told before ----

    def _plan(self, *, private: bool) -> _Plan:
        rows, sound = [], {}
        plan = _Plan(rows, sound)
        for row in self._service.store.outlines():
            if row["discarded"]:
                plan.discarded += 1
                continue
            if row["private"]:
                plan.private += 1
                if not private:
                    continue
            size = _size(row["audio_path"])
            if not size and not row["words"] and row["status"] == "failed":
                continue  # nothing was heard and nothing is kept
            rows.append(row)
            if size:
                sound[row["id"]] = size
        return plan

    def look(self) -> dict[str, Any]:
        """How big it would be, without private items and with them."""

        without, with_them = self._plan(private=False), self._plan(private=True)
        return {
            "ok": True,
            "items": len(without.rows),
            "text": without.text_bytes,
            "sound": sum(without.sound.values()),
            "sounds": len(without.sound),
            "private": {
                "items": with_them.private,
                "text": with_them.text_bytes - without.text_bytes,
                "sound": sum(with_them.sound.values()) - sum(without.sound.values()),
            },
            "discarded": with_them.discarded,
            "places": places(),
        }

    # ---- begun, followed and stopped ----

    def start(self, folder: str, *, sound: bool, private: bool) -> dict[str, Any]:
        """Begin writing it into ``folder``. What is in the way is said now, not on the way."""

        with self._lock:
            if self._work is not None and self._work.state == "working":
                raise TakeOutError("Talkies is taking everything out already")
            into = place(folder)
            plan = self._plan(private=private)
            if not sound:
                plan.sound.clear()
            _room(into, plan)
            # Redaction checks running under this same lock before marking its source.
            # Register the export atomically with that check, before any text is fetched.
            with self._service._writing_lock:
                if self._service._deleting:
                    raise TakeOutError(
                        "A recording is being removed. Try exporting again when that finishes"
                    )
                work = _Work(_unfinished(into), len(plan.rows))
                self._work = work
                self._thread = threading.Thread(
                    target=self._run,
                    args=(work, plan, private),
                    name="talkies-takeout",
                    daemon=True,
                )
                self._thread.start()
        return self.status()

    def stop(self) -> dict[str, Any]:
        with self._lock:
            if self._work is not None:
                self._work.stop.set()
        return self.status()

    @property
    def running(self) -> bool:
        return self._work is not None and self._work.state == "working"

    def close(self) -> None:
        """Talkies is ending: stop, and don't leave half a folder behind."""

        self.stop()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def status(self) -> dict[str, Any]:
        work = self._work
        if work is None:
            return {"ok": True, "state": "none"}
        return {
            "ok": True,
            "state": work.state,
            "stopping": work.state == "working" and work.stop.is_set(),
            "done": work.done,
            "of": work.of,
            "folder": _short(work.folder) if work.state == "done" else "",
            "error": work.error,
            "left": work.left,
        }

    @property
    def folder(self) -> Path | None:
        """The last one written, to show."""

        return self._work.folder if self._work is not None and self._work.state == "done" else None

    def _run(self, work: _Work, plan: _Plan, private: bool) -> None:
        unfinished = work.folder
        try:
            writer = _Writer(self._service, unfinished, work, plan, private)
            writer.write()
            # Made private after this, an item was in a folder that was whole before.
            with self._service._privacy_lock:
                writer.still_allowed()
                work.folder = _finished(unfinished)
            work.state = "done"
            LOG.info("Everything was taken out: %d recordings", work.done)
        except _Stopped:
            self._clear(unfinished)
            work.state = "stopped"
        except Exception as exc:  # noqa: BLE001 - said on the page, and never half a folder left
            LOG.warning("Taking everything out failed: %s", type(exc).__name__)
            self._clear(unfinished)
            work.error = _why(exc)
            work.state = "failed"

    @staticmethod
    def _clear(folder: Path) -> None:
        shutil.rmtree(folder, ignore_errors=True)


# ---- where ----


def _drives() -> list[Path]:
    """Disks plugged in."""

    roots = [Path("/Volumes")]
    if not IS_MACOS:
        user = Path.home().name
        roots = [Path("/media") / user, Path("/run/media") / user]
    found: list[Path] = []
    for root in roots:
        with contextlib.suppress(OSError):
            found += [path for path in sorted(root.iterdir()) if os.path.ismount(path)]
    return [path for path in found if not path.is_symlink() and os.access(path, os.W_OK)]


def places() -> list[dict[str, Any]]:
    """Where it could go: the usual folders of the home that are there, and disks plugged in."""

    home = Path.home()
    usual = [home / name for name in ("Downloads", "Documents", "Desktop")]
    listed = [path for path in usual if path.is_dir()] or [home]
    out = []
    for path in [*listed, *_drives()]:
        with contextlib.suppress(OSError):
            free = shutil.disk_usage(path).free
            name = "Your home folder" if path == home else path.name
            out.append({"path": str(path), "name": name, "free": free})
    return out


def place(folder: str) -> Path:
    """The folder a page names to save in: there, and not one of Talkies' own."""

    path = Path(folder.strip()).expanduser()
    if not folder.strip() or not path.is_absolute():
        raise TakeOutError("Say where to save it: a whole path, such as ~/Documents")
    if not path.is_dir():
        raise TakeOutError(f"There is no folder at {_short(path)}")
    real = path.resolve()
    if any(real.is_relative_to(own.resolve()) for own in (config_dir(), state_dir(), data_dir())):
        raise TakeOutError("That is Talkies’ own folder. Choose another, where you will find it")
    return path


def _room(into: Path, plan: _Plan) -> None:
    sound = sum(plan.sound.values())
    if sound and _shares(into):
        sound = 0  # a copy on the same disk takes no room until one of the two is changed
    needed = plan.text_bytes + sound
    free = shutil.disk_usage(into).free
    if free < needed + SPARE:
        smaller = ", or leave the sound out" if sound else ""
        raise TakeOutError(
            f"There isn’t room for it there: it takes {size_label(needed)}, and "
            f"{size_label(free)} is free. Choose another disk{smaller}"
        )


def _shares(into: Path) -> bool:
    """Whether a file copied there shares its blocks with the one here (APFS, Btrfs, XFS)."""

    recordings = data_dir() / "recordings"
    try:
        if recordings.stat().st_dev != into.stat().st_dev:
            return False
        source, target = recordings / ".sharing", into / f".talkies-{os.getpid()}"
        try:
            source.write_bytes(b"x")
            return base._clone(source, target)
        finally:
            source.unlink(missing_ok=True)
            target.unlink(missing_ok=True)
    except OSError:
        return False


def _dated() -> str:
    now = datetime.now()
    return f"Talkies, {now.day} {now:%B %Y}"


def _unfinished(into: Path) -> Path:
    for number in range(1, 1000):
        path = into / f"{_dated()} (not finished{'' if number == 1 else f', {number}'})"
        try:
            path.mkdir(mode=0o700)
        except FileExistsError:
            continue
        except OSError as exc:
            raise TakeOutError(
                f"Talkies can’t save in {_short(into)}: {exc.strerror or 'it was refused'}"
            ) from exc
        return path
    raise TakeOutError(f"There are too many of these in {_short(into)}")


def _finished(unfinished: Path) -> Path:
    into = unfinished.parent
    for number in range(1, 1000):
        path = into / (_dated() if number == 1 else f"{_dated()} ({number})")
        if not path.exists():
            unfinished.rename(path)
            return path
    raise TakeOutError(f"There are too many of these in {_short(into)}")


def _short(path: Path) -> str:
    with contextlib.suppress(ValueError):
        return f"~/{path.relative_to(Path.home())}"
    return str(path)


def _why(exc: Exception) -> str:
    if isinstance(exc, OSError):
        if exc.errno in (errno.ENOSPC, errno.EDQUOT):
            return "The disk filled up, so what was written is removed again. Choose another disk"
        if exc.errno in (errno.EIO, errno.ENXIO, errno.ENODEV, errno.ENOENT, errno.EROFS):
            return "The folder can’t be written to any more. Was its disk taken out?"
        return f"It couldn’t be written: {exc.strerror or type(exc).__name__}"
    return str(exc) if isinstance(exc, ValueError) else "Something went wrong. Try it again"


def _size(path: object) -> int:
    if not path:
        return 0
    try:
        return Path(str(path)).stat().st_size
    except OSError:
        return 0


def size_label(size: float) -> str:
    if size >= 1e9:
        return f"{size / 1e9:.1f} GB"
    return f"{max(1, round(size / 1e6))} MB"


# ---- written ----


class _Writer:
    def __init__(self, service: Any, folder: Path, work: _Work, plan: _Plan, private: bool) -> None:
        self._service, self._folder, self._work = service, folder, work
        self._plan, self._private = plan, private
        self._names: dict[Path, set[str]] = {}
        self._sounds = 0
        self._written: set[int] = set()  # the recordings something of which is in the folder

    def write(self) -> None:
        kept = settings(self._service.config)
        head = {"talkies": 1, "made": _now(), "private_included": self._private, **kept}
        self._save(WORDS_FILE, json.dumps(head, indent=2, ensure_ascii=False) + "\n")
        for name, text in pages(kept).items():
            self._save(name, text)
        todos = own_todos.items(own_todos.rows(self._service.store), private=self._private)
        self._written.update(one["meeting_id"] for one in todos if one["meeting_id"])
        self._save(TODOS_FILE, _page("To-dos you added", _to_do(todos), "\n", "None yet."))
        with self._open(self._folder / EVERYTHING_FILE) as file:
            # One recording at a time: all of them at once can be more than the memory there is.
            file.write(json.dumps(head, indent=2, ensure_ascii=False)[:-2] + ",\n")
            file.write(
                f'  "own_todos": {json.dumps(todos, ensure_ascii=False)},\n  "recordings": ['
            )
            first = True
            for entry in self._recordings():
                file.write("\n    " if first else ",\n    ")
                file.write(json.dumps(entry, ensure_ascii=False))
                first = False
            file.write("\n  ]\n}\n" if not first else "]\n}\n")
        self._leave_out()
        self._save("Read me.txt", self._read_me())
        self._check()

    def _recordings(self) -> Iterator[dict[str, Any]]:
        for outline in self._plan.rows:
            self._check()
            row = self._service.store.get(outline["id"])
            # Deleted, discarded or made private since this began.
            if row and row["status"] == "cancelled":
                self._plan.discarded += 1
            elif row and not self._private and is_private(row):
                self._plan.private += 1
            elif row and (entry := self._recording(row, outline["id"] in self._plan.sound)):
                self._written.add(outline["id"])
                yield entry
            self._work.done += 1

    def still_allowed(self) -> None:
        """Nothing in the folder was deleted, discarded or made private since it was written:
        "Read me.txt" says that those aren't in it, and the folder may be handed to somebody."""

        now = {row["id"]: row for row in self._service.store.outlines()}
        for number in self._written:
            row = now.get(number)
            if row is None:
                changed = "deleted" if self._service.store.get(number) is None else ""
            elif row["discarded"]:
                changed = "discarded"
            else:
                changed = "made private" if row["private"] and not self._private else ""
            if changed:
                raise TakeOutError(
                    f"A recording was {changed} while this was being written, so the folder was "
                    "removed again. Take everything out once more"
                )

    def _recording(self, row: dict[str, Any], with_sound: bool) -> dict[str, Any] | None:
        metadata = _metadata(row)
        made = datetime.fromisoformat(str(row["created_at"]))
        mode = str(row["mode"])
        app = str(row.get("app_name") or "").strip()
        title = (app or "Dictation") if mode == "dictation" else meeting_title(row)
        folder = self._folder / f"{made:%Y}" / f"{made:%m} {made:%B}"
        for one in (folder.parent, folder):  # "parents" would leave the year open to others
            one.mkdir(exist_ok=True, mode=0o700)
        name = self._free(folder, f"{made:%d %H%M} {exports.safe_name(title) or KINDS[mode]}")
        sound = None
        if with_sound:
            source = Path(str(row["audio_path"]))
            sound = folder / f"{name}{source.suffix.casefold() or '.wav'}"
            if not self._copy(source, sound):
                sound = None
        lines = self._service._shown_segments(row, metadata)
        facts = [
            KINDS[mode] if title != KINDS[mode] else "",
            app if app and app != title else "",
            _length(row.get("duration_seconds")),
            f"In the folder {row['folder_name']}" if row.get("folder_name") else "",
            "Private" if is_private(row) else "",
        ]
        about = " · ".join(filter(None, facts))
        link = f"Sound: [{sound.name}]({quote(sound.name)})" if sound else ""
        notes = self._service._summary_as_kept(row)
        try:
            text = exports.export(
                row,
                "md",
                lines=lines,
                notes=notes,
                title=title,
                facts=filter(None, (about, link)),
                unheard=UNHEARD if sound else "",
                meeting_timezone=self._service.config.behavior.meeting_timezone,
            )
        except exports.ExportError:  # no words, and its sound is gone or was left out
            return None
        chat = self._chat(metadata)
        if chat:
            text += "\n## Chat\n\n" + "\n\n".join(
                f"**You asked:** {as_words(line['text'])}"
                if line["by"] == "you"
                else f"**Answer:** {without_pictures(line['text'])}"
                for line in chat
            )
            text += "\n"
        page = folder / f"{name}.md"
        self._write(page, text)
        _made(page, made)
        voices = metadata.get("voices") or {}
        heard = str(row.get("raw_text") or "")
        entry = {
            "kind": mode,
            "made": str(row["created_at"]),
            "title": title,
            "app": app,
            "seconds": row.get("duration_seconds"),
            "text": str(row.get("text") or ""),
            "as_heard": heard if heard != row.get("text") else "",
            "changed_by_you": str(row.get("edited_at") or ""),
            "write_up": notes,
            "my_notes": str(metadata.get("notes") or ""),
            "lines": [
                {
                    "start": line.get("start"),
                    "end": line.get("end"),
                    "speaker": speaker_label(line, voices),
                    "text": line.get("text"),
                }
                for line in metadata.get("segments") or []
                if isinstance(line, dict) and "start" in line
            ],
            "chat": chat,
            "folder": row.get("folder_name") or "",
            "private": is_private(row),
            "speech_model": str(metadata.get("model") or ""),
            "page": str(page.relative_to(self._folder)),
            "sound": str(sound.relative_to(self._folder)) if sound else "",
        }
        return {key: value for key, value in entry.items() if value not in ("", None, [], False)}

    def _chat(self, metadata: dict[str, Any]) -> list[dict[str, str]]:
        thread_id = metadata.get("chat_thread")
        if not isinstance(thread_id, str) or not thread_id:
            return []
        try:
            thread = self._service.chats.load(thread_id)
        except (OSError, ValueError):
            return []
        return [
            {"by": "you" if message.get("role") == "you" else "answer", "text": text}
            for message in (thread.messages if thread else [])
            if message.get("role") in ("you", "assistant")
            and (text := str(message.get("text") or "").strip())
        ]

    def _free(self, folder: Path, name: str) -> str:
        """``name``, or the next with a number: two in one minute, on a disk where "A" is "a"."""

        taken = self._names.setdefault(folder, set())
        number, wanted = 1, name
        while wanted.casefold() in taken:
            number += 1
            wanted = f"{name} ({number})"
        taken.add(wanted.casefold())
        return wanted

    def _copy(self, source: Path, target: Path) -> bool:
        """The sound beside its page. False when it is gone since: the words still go."""

        if not source.is_file():
            return False
        if not base._clone(source, target):
            try:
                read = source.open("rb")
            except OSError:
                return False
            with read, target.open("xb") as write:
                while chunk := read.read(CHUNK):
                    self._check()
                    write.write(chunk)
        with contextlib.suppress(OSError):
            target.chmod(0o600)
            shutil.copystat(source, target)
            target.chmod(0o600)
        self._sounds += 1
        return True

    def _leave_out(self) -> None:
        def some(number: int, one: str, many: str) -> str:
            return f"{number:,} {one if number == 1 else many}"

        if self._plan.private and not self._private:
            self._work.left.append(some(self._plan.private, "private item", "private items"))
        if self._plan.discarded:
            self._work.left.append(
                some(self._plan.discarded, "discarded recording", "discarded recordings")
            )

    def _read_me(self) -> str:
        where = "Mac" if IS_MACOS else "computer"
        left = "".join(f"  - {line}\n" for line in self._work.left)
        sound = (
            f"The sound is beside its words, under the same name ({self._sounds:,} in all). Any\n"
            "music or film player opens it.\n"
            if self._sounds
            else "No sound is in this folder.\n"
        )
        now = datetime.now()
        return f"""Everything Talkies kept on this {where}, on {now.day} {now:%B %Y} at {now:%H:%M}

You don't need Talkies to read it. The files ending in .md are plain text: open them with any
text editor. Those in folders by year and month are what you said and recorded, one file each,
named by the day, the time and the app or the title: "24 1918 Slack.md" is from the 24th at 19:18.

{sound}
Dictionary.md, Snippets.md, Modes.md and Settings.md are how Talkies was set up. {TODOS_FILE}
has the to-dos you added yourself; those of a meeting's notes are with the meeting.

"{WORDS_FILE}" is for another Talkies: there, open Settings, Your things, and choose
"Bring things in". "{EVERYTHING_FILE}" is all of it in one file, for a program to read.

This folder isn't protected: whoever has it can read it, and hear it.

Not in it:
{left}  - Keys and addresses that whoever has them could use: of your calendar, Slack, Notion and
    webhooks. Set them up again where you need them.
  - The voices Talkies knows people by. They are numbers made from how somebody sounds, and
    belong to them as much as to you.
"""

    # ---- files ----

    def _check(self) -> None:
        if self._work.stop.is_set():
            raise _Stopped

    def _save(self, name: str, text: str) -> None:
        self._check()
        self._write(self._folder / name, text)

    def _write(self, path: Path, text: str) -> None:
        with self._open(path) as file:
            file.write(text)

    @staticmethod
    def _open(path: Path) -> Any:
        # Never over a file that is there; a lone surrogate from a damaged row doesn't end it.
        handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        return os.fdopen(handle, "w", encoding="utf-8", errors="replace", newline="\n")


def _metadata(row: dict[str, Any]) -> dict[str, Any]:
    try:
        kept = json.loads(str(row.get("metadata_json") or "{}"))
    except ValueError:
        return {}
    return kept if isinstance(kept, dict) else {}


def _made(path: Path, made: datetime) -> None:
    """The file is as old as what it holds, so that a folder sorted by date is in order."""

    with contextlib.suppress(OSError, ValueError, OverflowError):
        os.utime(path, (made.timestamp(), made.timestamp()))


def _length(seconds: object) -> str:
    if not isinstance(seconds, int | float) or seconds <= 0:
        return ""
    whole = round(seconds)
    if whole < 60:
        return f"{max(1, whole)} s"
    if whole < 3600:
        return f"{whole // 60} min" + (f" {whole % 60} s" if whole % 60 else "")
    return f"{whole // 3600} h {whole % 3600 // 60} min"


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


# ---- the words and the settings ----


def settings(config: Any) -> dict[str, Any]:
    """The dictionary, snippets, modes and settings, as both JSON files have them. The words are
    in the form ``talkies import file.json`` reads as well."""

    words = json.loads(dictionary_file.write(config.replacements, config.snippets, "json"))
    words.pop("talkies_dictionary", None)
    values = {**switch_values(config), **option_values(config)}
    values["cleanup_level"] = level_of(config.behavior)
    if _holds_a_key(str(values.get("notes_model_url") or "")):
        del values["notes_model_url"]
    return {
        **words,
        "styles": dict(config.styles),
        "modes": {name: dict(table) for name, table in config.modes.items()},
        "dictionaries": {name: dict(entries) for name, entries in config.dictionaries.items()},
        "rewrites_by_app": dict(config.transforms),
        "transforms": dict(config.named_transforms),
        "settings": dict(sorted(values.items())),
        "write_up_templates": [
            {
                "name": one.name,
                "instructions": one.instructions,
                "sections": list(one.sections),
            }
            for one in _templates()
        ],
    }


def _templates() -> list[templates.Template]:
    try:
        return templates.custom()
    except (OSError, ValueError):
        return []


def _holds_a_key(address: str) -> bool:
    """Whether an address carries a name and password, or anything after a "?"."""

    try:
        parts = urlsplit(address)
        return bool(parts.username or parts.password or parts.query or parts.fragment)
    except ValueError:
        return True


def pages(kept: dict[str, Any]) -> dict[str, str]:
    """The same to read: a page for each."""

    heard: dict[str, list[str]] = {word: [] for word in kept["words"]}
    for pair in kept["replacements"]:
        heard.setdefault(pair["write"], []).append(pair["heard"])
    words = [
        f"- {word}" + (f", when it hears {_said(forms)}" if forms else "")
        for word, forms in sorted(heard.items(), key=lambda entry: entry[0].casefold())
    ]
    snippets = [f"## {one['heard']}\n\n{_block(one['write'])}" for one in kept["snippets"]]
    modes = [_table(name, table) for name, table in kept["modes"].items()]
    words += [
        f"\n## {name}\n\n"
        + "\n".join(f"- {heard} → {written}" for heard, written in entries.items())
        for name, entries in kept["dictionaries"].items()
    ]
    parts = [
        ("Settings", [f"- {_plain(key)}: {_value(v)}" for key, v in kept["settings"].items()]),
        ("Style by app", [f"- {app}: {_value(style)}" for app, style in kept["styles"].items()]),
        ("Rewrite by app", [f"- {app}: {text}" for app, text in kept["rewrites_by_app"].items()]),
        ("Transforms", [f"- {name}: {text}" for name, text in kept["transforms"].items()]),
        ("Write-up templates", [f"- {one['name']}" for one in kept["write_up_templates"]]),
        # By name only: the address of one, or its key, is a way in.
        ("Send to", [f"- {name}" for name in _sends_to()]),
    ]
    return {
        "Dictionary.md": _page("Dictionary", words, "\n", "No words yet."),
        "Snippets.md": _page("Snippets", snippets, "\n\n", "No snippets yet."),
        "Modes.md": _page("Modes", modes, "\n\n", "No modes of your own yet."),
        "Settings.md": _page(
            "Settings",
            ["\n".join([f"## {name}", "", *lines]) for name, lines in parts if lines],
            "\n\n",
            "",
        ),
    }


def _sends_to() -> Iterable[str]:
    try:
        return [f"{one.name} ({destinations.KINDS[one.kind]})" for one in destinations.load()]
    except (OSError, ValueError, KeyError):
        return []


def _page(title: str, parts: list[str], between: str, none: str) -> str:
    return f"# {title}\n\n{between.join(parts) or none}\n"


def _to_do(items: list[dict[str, Any]]) -> list[str]:
    lines = []
    for item in items:
        about = [str((item.get("due") or {}).get("says") or ""), item["title"]]
        after = ", ".join(part for part in (*about, item["created_at"][:10]) if part)
        lines.append(f"- [{'x' if item['done'] else ' '}] {item['text']} ({after})")
    return lines


def _said(forms: list[str]) -> str:
    return ", ".join(f"“{form}”" for form in forms)


def _block(text: str) -> str:
    """Text as it is, line by line, whatever Markdown is in it."""

    longest = max((len(run) for run in re.findall(r"~+", text)), default=0)
    fence = "~" * max(3, longest + 1)
    return f"{fence}\n{text}\n{fence}"


def _plain(key: str) -> str:
    return key.replace("_", " ").capitalize()


def _value(value: object) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, list | tuple):
        return ", ".join(map(str, value))
    return str(value) if value not in ("", None) else "not set"


def _table(name: str, table: dict[str, Any]) -> str:
    return "\n".join([f"## {name}", "", *(f"- {_plain(k)}: {_value(v)}" for k, v in table.items())])
