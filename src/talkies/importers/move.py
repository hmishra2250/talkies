"""Show what an app has, bring it over, and take exactly that out again.

Dictionary entries, snippets, styles and modes go in config.toml, where nothing says who put
an entry there, so what an import added is written down in ``imports.json`` beside the history.
A History row says it itself, in its metadata: ``source`` and ``source_id`` (the app and its own
id for it) and ``imported``. With both, a second run adds nothing twice, nothing the user has
since removed comes back, and Remove takes out what the import added and nothing else.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .. import notefile
from ..config import (
    data_dir,
    locked_file,
    save_named_transforms,
    save_replacements,
    save_snippets,
    save_styles,
    state_dir,
    write_private_file,
)
from ..retention import DAYS
from ..store import as_imported
from ..text import style_for
from . import aqua, dictionary_file, handy, macwhisper, superwhisper, to_modes, voiceink, wispr
from .base import MAX_HISTORY, App, ImportProblem, Item, Left, Settings, copy_file, short

APPS: dict[str, App] = {
    module.APP.key: module.APP
    for module in (superwhisper, voiceink, macwhisper, handy, aqua, wispr)
}
FILE = dictionary_file.APP

# What can be brought over, in the order shown: its name, one of it, and whether it starts on.
# Modes are off: a prompt was written for another model, and can send words to one. Audio is off:
# it can be many gigabytes.
KINDS: dict[str, tuple[str, str, bool]] = {
    "words": ("Words", "word", True),
    "replacements": ("Replacements", "replacement", True),
    "snippets": ("Snippets", "snippet", True),
    "styles": ("Styles by app", "style", True),
    "modes": ("Modes", "mode", False),
    "apps": ("Apps they switch on in", "app", False),
    "dictations": ("Dictations", "dictation", True),
    "notes": ("Transcribed files", "file", True),
    "meetings": ("Meetings", "meeting", True),
    "audio": ("Recordings", "recording", False),
}
SETTINGS = ("words", "replacements", "snippets", "styles")
PAST = {"dictations": "dictation", "notes": "note", "meetings": "meeting"}
SAMPLES = 3
WORD_SAMPLES = 8  # on one line
SAMPLE_CHARS = 90
_FREE_DISK = 1_000_000_000  # left over after copying recordings


# ---- what was added before -------------------------------------------------------------------


def _ledger_path() -> Path:
    return state_dir() / "imports.json"


def _read_ledger() -> dict[str, dict[str, Any]]:
    try:
        kept = json.loads(_ledger_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    kept = kept.get("apps") if isinstance(kept, dict) else None
    if not isinstance(kept, dict):
        return {}
    return {str(key): value for key, value in kept.items() if isinstance(value, dict)}


def _write_ledger(ledger: dict[str, dict[str, Any]]) -> None:
    write_private_file(_ledger_path(), json.dumps({"version": 1, "apps": ledger}) + "\n")


def _added(entry: dict[str, Any], kind: str) -> dict[str, str]:
    value = entry.get(kind)
    return {str(k): str(v) for k, v in value.items()} if isinstance(value, dict) else {}


def added_words() -> dict[str, dict[str, str]]:
    """The dictionary entries each app's import added, by the app's name, as they were then."""

    return {
        APPS[key].name if key in APPS else FILE.name: _added(entry, "words")
        | _added(entry, "replacements")
        for key, entry in _read_ledger().items()
    }


def _added_ids(entry: dict[str, Any]) -> set[str]:
    value = entry.get("ids")
    return {str(one) for one in value} if isinstance(value, list) else set()


def _added_modes(entry: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The modes added, by the app's own id for each: its name here, and its line as it was."""

    value = entry.get("modes")
    return {
        str(id): one
        for id, one in (value.items() if isinstance(value, dict) else ())
        if isinstance(one, dict) and isinstance(one.get("name"), str)
    }


def _removed(entry: dict[str, Any] | None) -> bool:
    """Whether what the entry was of has been removed, but for transcripts worked on since."""

    return entry is not None and "stayed" in entry


def _stayed(entry: dict[str, Any] | None) -> dict[str, int]:
    """How many transcripts stayed then, by kind."""

    counts = entry.get("stayed") if entry else None
    counts = counts if isinstance(counts, dict) else {}
    return {kind: n for kind in PAST if isinstance(n := counts.get(kind), int) and n > 0}


def _write_stayed(ledger: dict[str, dict[str, Any]], app: App, counts: dict[str, int]) -> None:
    ledger.pop(app.key, None)
    _write_ledger(ledger | ({app.key: {"stayed": counts}} if counts else {}))


# ---- what there is to add --------------------------------------------------------------------


@dataclass(slots=True)
class _Plan:
    app: App
    left: Left
    new: dict[str, dict[str, str]] = field(default_factory=dict)  # by kind: what isn't here yet
    known: dict[str, int] = field(default_factory=dict)  # by kind: how many are
    modes: list[to_modes.Ready] = field(default_factory=list)
    items: list[Item] = field(default_factory=list)
    audio: dict[str, int] = field(default_factory=dict)  # by item id: bytes


def _app(key: object) -> App:
    app = APPS.get(str(key)) or (FILE if key == FILE.key else None)
    if app is None:
        names = ", ".join(APPS)
        raise ImportProblem(f"Talkies can’t import from “{short(str(key), 40)}”. It reads {names}")
    return app


def _source(app: App, folder: Path | None) -> Path:
    if folder is not None:
        if app is FILE:
            if not folder.is_file():
                raise ImportProblem(f"There is no file at {folder}")
        elif not folder.is_dir():
            raise ImportProblem(f"There is no folder at {folder}")
        return folder
    place = app.folder()
    if place is None:
        raise ImportProblem(f"{app.name}’s data isn’t on this computer, or isn’t where it keeps it")
    return place


def _read(app: App, folder: Path | None, config: Any, store: Any) -> _Plan:
    """Everything the app has that Talkies can keep, told apart from what is already here."""

    plan = _Plan(app, Left())
    entry = _read_ledger().get(app.key, {})
    try:
        place = _source(app, folder)
        settings = app.settings(place, plan.left)
        _sort_settings(plan, settings, entry, config)
        known = store.imported_ids(app.key) | _added_ids(entry)
        counted = dict.fromkeys(PAST.values(), 0)
        seen: set[str] = set()
        # They come with the days they were said on: ones Talkies would delete within the hour, as
        # old as they are, aren't brought in to begin with.
        days = int(getattr(config.behavior, "dictation_text_retention_days", 0) or 0)
        oldest = datetime.now().astimezone() - timedelta(days=days) if days else None
        for item in app.history(place, plan.left):
            if item.id in seen:
                continue
            seen.add(item.id)
            if item.id in known:
                counted[item.mode] += 1
            elif oldest and item.mode == "dictation" and item.created_at.astimezone() < oldest:
                plan.left.count(
                    "dictation older than Talkies keeps them",
                    "dictations older than Talkies keeps them",
                )
            elif len(plan.items) >= MAX_HISTORY:
                plan.left.count("more transcript", "more transcripts")
            else:
                plan.items.append(item)
                if size := _audio_bytes(item, config.behavior):
                    plan.audio[item.id] = size
        plan.known |= {kind: counted[mode] for kind, mode in PAST.items()}
    except PermissionError as exc:
        raise ImportProblem(
            f"Talkies isn’t allowed to read {app.name}’s files. On a Mac, allow it in System "
            "Settings, Privacy & Security, Files & Folders (or Full Disk Access), and try again"
        ) from exc
    except sqlite3.Error as exc:
        raise ImportProblem(f"{app.name}’s database couldn’t be read ({exc})") from exc
    except ImportProblem:
        raise
    except OSError as exc:
        raise ImportProblem(f"{app.name}’s files couldn’t be read ({exc.strerror or exc})") from exc
    plan.items.sort(key=lambda item: item.created_at)
    return plan


def _here(config: Any) -> dict[str, dict[str, str]]:
    """The settings each kind goes into, as they are now."""

    return {
        "words": config.replacements,
        "replacements": config.replacements,
        "snippets": config.snippets,
        "styles": config.styles,
    }


def _sort_settings(plan: _Plan, settings: Settings, entry: dict[str, Any], config: Any) -> None:
    """New entries from ones already here. The user's own entry for the same thing stays as it
    is, and one an earlier import added that they have removed since stays removed."""

    here = _here(config)
    for kind in SETTINGS:
        taken = {name.casefold() for name in here[kind]}
        taken |= {name.casefold() for name in _added(entry, kind)}
        entries: dict[str, str] = getattr(settings, kind)
        if plan.app is FILE:
            current = {name.casefold(): value for name, value in here[kind].items()}
            conflicts = sum(
                name.casefold() in current and current[name.casefold()] != value
                for name, value in entries.items()
            )
            plan.left.count(
                "dictionary entry conflicts with an existing entry. Your entry is kept",
                "dictionary entries conflict with existing entries. Your entries are kept",
                conflicts,
            )
        new = {name: value for name, value in entries.items() if name.casefold() not in taken}
        if kind == "styles":  # what the app gets already is nothing to add
            new = {app: style for app, style in new.items() if style_for(app, here[kind]) != style}
        plan.new[kind] = new
        plan.known[kind] = sum(name.casefold() in taken for name in entries)
    # Known by the app's id, since the name may have changed on the way. A prompt an earlier
    # version of this brought over as a transform is here already.
    added = _added_modes(entry)
    prompts = {name.casefold() for name in _added(entry, "transforms")}
    drafts = [
        draft
        for draft in settings.modes
        if draft.id not in added
        and not (draft.fields.get("instruction") and draft.name.casefold() in prompts)
    ]
    plan.known["modes"] = len(settings.modes) - len(drafts)
    plan.modes = to_modes.fit(drafts, config.modes, plan.app.name, plan.left)


def _audio_bytes(item: Item, behavior: Any) -> int:
    """The size of a recording Talkies would keep: it follows the same settings as Talkies' own,
    so none is copied that would be deleted for its age the same day."""

    if item.audio is None or not getattr(behavior, f"keep_{item.mode}_audio"):
        return 0
    days = getattr(behavior, DAYS[item.mode])
    if days and item.created_at < datetime.now().astimezone() - timedelta(days=days):
        return 0
    try:
        return item.audio.stat().st_size
    except OSError:
        return 0


# ---- shown first -----------------------------------------------------------------------------


def found() -> list[dict[str, Any]]:
    """Every app Talkies can read, whether its folder is here, and what of it is in Talkies, as
    written down then: neither the app nor History is opened for a list."""

    ledger = _read_ledger()
    out = [
        {
            "key": app.key,
            "name": app.name,
            "found": app.found(),
            "imported": _summary(ledger, app),
            "worked_on": _stayed(ledger.get(app.key)),
        }
        for app in APPS.values()
    ]
    if imported := _summary(ledger, FILE):
        file = {"key": FILE.key, "name": FILE.name, "found": False}
        out.append({**file, "imported": imported, "worked_on": {}})
    return out


def worked_on(key: str, store: Any) -> dict[str, Any]:
    """How many of the transcripts from this app the user has worked on: counted when they ask
    to remove them, since it reads each one."""

    app = _app(key)
    with locked_file(_ledger_path()):
        counts = _worked_on(store.imported_rows(app.key))
        ledger = _read_ledger()
        if _removed(ledger.get(app.key)):  # some may have been deleted one by one since
            _write_stayed(ledger, app, counts)
    return {"app": app.key, "name": app.name, "worked_on": counts}


def _worked_on(rows: Iterable[Any]) -> dict[str, int]:
    """How many of these rows the user has worked on since, by kind."""

    counts = dict.fromkeys(PAST, 0)
    kinds = {mode: kind for kind, mode in PAST.items()}
    for row in rows:
        if row.worked_on and row.mode in kinds:
            counts[kinds[row.mode]] += 1
    return {kind: count for kind, count in counts.items() if count}


def _summary(ledger: dict[str, dict[str, Any]], app: App) -> dict[str, Any] | None:
    entry = ledger.get(app.key)
    if entry is None or _removed(entry):
        return None
    counts = {kind: len(_added(entry, kind)) for kind in SETTINGS}
    counts["modes"] = len(_added_modes(entry))
    counts["history"] = len(_added_ids(entry))
    return {"at": str(entry.get("at") or ""), "counts": counts}


def preview(key: str, config: Any, store: Any, folder: Path | None = None) -> dict[str, Any]:
    """What an import would add, with a few examples of each kind, and what would stay behind.
    Nothing is changed."""

    app = _app(key)
    plan = _read(app, folder, config, store)
    kinds = []
    for kind in KINDS:
        name, _one, on = KINDS[kind]
        shown: dict[str, Any] = {"key": kind, "name": name, "on": on}
        if kind == "audio":
            shown |= {"new": len(plan.audio), "already": 0, "bytes": sum(plan.audio.values())}
            shown["samples"] = []
        elif kind in PAST:
            items = [item for item in plan.items if item.mode == PAST[kind]]
            shown |= {"new": len(items), "already": plan.known[kind]}
            shown["samples"] = [_sample(item) for item in reversed(items[-SAMPLES:])]
        elif kind == "modes":
            shown |= {"new": len(plan.modes), "already": plan.known[kind]}
            shown["note"] = to_modes.note(plan.modes)
            shown["samples"] = [
                short(f"{mode.name}: {_mode_sample(mode)}", SAMPLE_CHARS)
                for mode in plan.modes[:SAMPLES]
            ]
        elif kind == "apps":
            pairs = [f"{app} → {mode.name}" for mode in plan.modes for app in mode.apps]
            shown |= {"new": len(pairs), "already": 0, "note": to_modes.BY_ITSELF}
            shown["samples"] = [short(pair, SAMPLE_CHARS) for pair in pairs[:SAMPLES]]
        else:
            entries = plan.new[kind]
            shown |= {"new": len(entries), "already": plan.known[kind]}
            if kind == "words":
                some = ", ".join(list(entries)[:WORD_SAMPLES])
                shown["samples"] = [short(some, SAMPLE_CHARS)] if some else []
            else:
                shown["samples"] = [
                    short(f"{name} → {value}", SAMPLE_CHARS)
                    for name, value in list(entries.items())[:SAMPLES]
                ]
        if shown["new"] or shown["already"]:
            kinds.append(shown)
    return {
        "app": app.key,
        "name": app.name,
        "kinds": kinds,
        "left": plan.left.lines(),
        "imported": _summary(_read_ledger(), app),
    }


def _mode_sample(mode: to_modes.Ready) -> str:
    return mode.fields.get("instruction") or "your words with no cleanup"


def _sample(item: Item) -> str:
    day = f"{item.created_at.day} {item.created_at:%b %Y}"
    return f"{day}: {short(item.metadata.get('title') or item.text[:400], SAMPLE_CHARS)}"


# ---- brought over ----------------------------------------------------------------------------


def carry(
    key: str,
    kinds: Iterable[str],
    config: Any,
    store: Any,
    folder: Path | None = None,
    update_mode: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Import the chosen kinds: how many of each were added. ``update_mode`` adds a mode, when
    not here (ServiceModes.update)."""

    app = _app(key)
    chosen = {str(kind) for kind in kinds}
    if unknown := chosen - set(KINDS):
        raise ImportProblem(f"Not something an import has: {', '.join(sorted(unknown))}")
    if "apps" in chosen and "modes" not in chosen:
        raise ImportProblem("Apps come with the modes that switch on in them: choose modes too")
    if not chosen - {"audio"}:
        raise ImportProblem("Choose what to import")
    with locked_file(_ledger_path()):
        plan = _read(app, folder, config, store)
        past = {mode for kind, mode in PAST.items() if kind in chosen}
        items = [item for item in plan.items if item.mode in past]
        audio = {i.id for i in items if i.id in plan.audio} if "audio" in chosen else set()
        if audio:
            _make_room(sum(plan.audio[id] for id in audio))
        counts = dict.fromkeys(KINDS, 0)
        new = {kind: plan.new[kind] for kind in SETTINGS if kind in chosen and plan.new[kind]}
        made = plan.modes if "modes" in chosen else []
        if "apps" not in chosen:
            made = [mode.without_apps() for mode in made]
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        before = _read_ledger()
        again = app.key in before and not _removed(before[app.key])
        entry = dict(before[app.key]) if again else {"at": now}
        if new or made or items:
            # Written down first, so an import cut short can still be undone. What then fails
            # is struck out: what was never added must not count as already here.
            earlier = {kind: _added(entry, kind) for kind in new}
            entry |= {kind: earlier[kind] | entries for kind, entries in new.items()}
            had = _added_modes(entry)
            if made:
                entry["modes"] = had | {m.id: {"name": m.name, "table": m.table} for m in made}
            _write_ledger(before | {app.key: entry})
            try:
                _add_settings(new, config)
                for mode in made:
                    (update_mode or to_modes.updater(config))(mode.name, mode.fields, adding=True)
            except BaseException:
                here = _here(config)
                landed = {
                    kind: {n: v for n, v in entries.items() if here[kind].get(n) == v}
                    for kind, entries in new.items()
                }
                entry |= {kind: earlier[kind] | landed[kind] for kind in new}
                if made:
                    there = [m for m in made if config.modes.get(m.name) == m.table]
                    landed["modes"] = {m.id: {"name": m.name, "table": m.table} for m in there}
                    entry["modes"] = had | landed["modes"]
                kept = again or any(landed.values())
                _write_ledger(before | {app.key: entry} if kept else before)
                raise
        counts |= {kind: len(entries) for kind, entries in new.items()}
        counts |= {"modes": len(made), "apps": sum(len(mode.apps) for mode in made)}
        if items:
            # A row says itself where it came from, so its id is written down only once it is
            # saved: that is for when the user deletes it, so that it doesn't come back.
            counts["audio"] = _add_history(app, items, audio, now, store)
            entry["ids"] = sorted(_added_ids(entry) | {item.id for item in items})
            _write_ledger(before | {app.key: entry})
        for kind, mode in PAST.items():
            counts[kind] = sum(item.mode == mode for item in items)
    return {"app": app.key, "name": app.name, "added": counts}


def _make_room(size: int) -> None:
    """The folder recordings are copied to, with space for them, and without what an import cut
    short left half copied."""

    recordings = data_dir() / "recordings"
    recordings.mkdir(parents=True, exist_ok=True)
    for part in recordings.glob("*.importing"):
        part.unlink(missing_ok=True)
    if shutil.disk_usage(recordings).free < size + _FREE_DISK:
        raise ImportProblem("There isn’t enough free disk space for the recordings")


def _add_settings(new: dict[str, dict[str, str]], config: Any) -> None:
    """Into config.toml and the settings in use, the user's own entries as they are."""

    if words := new.get("words", {}) | new.get("replacements", {}):
        values = words | config.replacements
        save_replacements(values, was=config.replacements)
        config.replacements = values
    if new.get("snippets"):
        values = new["snippets"] | config.snippets
        save_snippets(values, was=config.snippets)
        config.snippets = values
    if new.get("styles"):
        values = config.styles | new["styles"]
        save_styles(values, was=config.styles)
        config.styles = values


def _add_history(app: App, items: list[Item], audio: set[str], now: str, store: Any) -> int:
    copied = 0
    batch: list[dict[str, Any]] = []
    for number, item in enumerate(items):
        path = _copy_recording(item, number) if item.id in audio else None
        copied += path is not None
        metadata = {
            **item.metadata,
            "source": app.key,
            "source_id": item.id,
            "imported": now,
            "model": app.name,
        }
        metadata["imported_as"] = as_imported(item.text, metadata)
        batch.append(
            {
                "mode": item.mode,
                "text": item.text,
                "status": "pasted" if item.mode == "dictation" else "saved",
                "raw_text": item.raw_text,
                "duration_seconds": item.seconds,
                "app_name": item.app,
                "created_at": item.created_at,
                "audio_path": path,
                "metadata": metadata,
            }
        )
        # A recording Talkies finds in its folder with no row is taken for one cut short, so a
        # copied one gets its row at once.
        if path or len(batch) >= 500 or number == len(items) - 1:
            store.save_many(batch)
            batch = []
    if batch:
        store.save_many(batch)
    return copied


def _copy_recording(item: Item, number: int) -> Path | None:
    """The recording, copied to Talkies' own folder under a name of Talkies' making."""

    if item.audio is None:
        return None
    # Named as Talkies names its own, with the item's place in the import for the microseconds.
    name = f"{item.created_at:%Y-%m-%d_%H-%M-%S}-{number:06d}-{item.mode}.wav"
    target = data_dir() / "recordings" / name
    part = target.with_suffix(".importing")
    if target.exists():
        return None
    try:
        copy_file(item.audio, part)
        with part.open("rb") as handle:
            head = handle.read(12)
        if head[:4] != b"RIFF" or head[8:] != b"WAVE":
            return None
        os.replace(part, target)
        return target
    except (OSError, ImportProblem):
        return None
    finally:
        part.unlink(missing_ok=True)


# ---- taken out again -------------------------------------------------------------------------


def undo(
    key: str,
    config: Any,
    store: Any,
    remove: Callable[[str, bool], int] | None = None,
    update_mode: Callable[..., Any] | None = None,
    *,
    worked_on: bool = False,
) -> dict[str, Any]:
    """Take out what imports from this app added. An entry the user has changed since is theirs
    now, and stays; so does a transcript they have worked on, unless they choose to delete those
    too (``worked_on``). ``remove`` deletes the app's rows from History, and ``update_mode``
    removes a mode, when not here."""

    app = _app(key)
    with locked_file(_ledger_path()):
        ledger = _read_ledger()
        entry = ledger.get(app.key)
        if (entry is None or _removed(entry)) and not store.imported_rows(app.key):
            if entry is not None:
                _write_stayed(ledger, app, {})
            raise ImportProblem(f"Nothing from {app.name} was imported")
        entry = entry or {}
        # History first: it is refused while one of its meetings is being worked on, and then
        # nothing has been taken out.
        gone = remove(app.key, worked_on) if remove else remove_rows(app.key, store, worked_on)
        removed = {"history": gone}
        removed["settings"], kept = _remove_settings(
            entry, config, update_mode or to_modes.updater(config)
        )
        rows = store.imported_rows(app.key)
        stayed = _worked_on(rows)
        _write_stayed(ledger, app, stayed)
        older = len(store.imported_ids(app.key)) - len(rows)
    return {
        "app": app.key,
        "name": app.name,
        "removed": removed,
        "kept": kept,
        "worked_on": stayed,
        "older": older,
    }


def _remove_settings(
    entry: dict[str, Any], config: Any, update_mode: Callable[..., Any]
) -> tuple[int, int]:
    """How many entries were removed, and how many stay because the user changed them."""

    removed = kept = 0

    def without(values: dict[str, str], added: dict[str, str], own: Iterable[str] = ()) -> Any:
        nonlocal removed, kept
        same = {name for name, value in added.items() if values.get(name) == value} - set(own)
        removed += len(same)
        kept += sum(name in values for name in added) - len(same)
        return {name: value for name, value in values.items() if name not in same}

    if words := _added(entry, "words") | _added(entry, "replacements"):
        values = without(config.replacements, words)
        save_replacements(values, was=config.replacements)
        config.replacements = values
    if snippets := _added(entry, "snippets"):
        values = without(config.snippets, snippets)
        save_snippets(values, was=config.snippets)
        config.snippets = values
    if styles := _added(entry, "styles"):
        values = without(config.styles, styles)
        save_styles(values, was=config.styles)
        config.styles = values
    if transforms := _added(entry, "transforms"):
        # Prompts came over as these before there were modes. One with a shortcut is in use.
        values = without(config.named_transforms, transforms, config.transform_keys)
        keys = config.transform_keys
        save_named_transforms(values, keys, was=(config.named_transforms, keys))
        config.named_transforms = values
    default = config.behavior.default_mode.casefold()
    for mode in _added_modes(entry).values():
        # Its whole line is compared, so one given a shortcut or an app since stays as well. So
        # does the default: taking it away would change how every dictation comes out.
        now = config.modes.get(mode["name"])
        if now == mode.get("table") and mode["name"].casefold() != default:
            update_mode(mode["name"], None)
            removed += 1
        elif now is not None:
            kept += 1
    return removed, kept


def remove_rows(key: str, store: Any, worked_on: bool = False) -> int:
    """Delete an app's rows from History, and the files Talkies has kept for them."""

    ids = {row.id for row in store.imported_rows(key)}
    deleted = store.delete_imported(key, ids, worked_on=worked_on)
    remove_files(deleted, store)
    return len(deleted)


def remove_files(deleted: list[dict[str, Any]], store: Any) -> None:
    """The recordings and notes of rows no longer in History."""

    in_use = store.files_in_use()
    for row in deleted:
        if row.get("audio_path") or row.get("note_path"):
            notefile.delete_meeting_assets(row, in_use=in_use)


# ---- asked for by the window or the command line ---------------------------------------------


def handle(
    request: dict[str, Any],
    config: Any,
    store: Any,
    remove: Callable[[str, bool], int] | None = None,
    update_mode: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """The service's ``import`` command: ``action`` is list, preview, apply, worked_on or undo."""

    action = request.get("action") or "list"
    if action == "list":
        return {"ok": True, "apps": found()}
    key = str(request.get("app") or "")
    folder = Path(str(request["folder"])) if request.get("folder") else None
    if folder is not None and not folder.is_absolute():
        raise ImportProblem("The folder must be a full path")
    if action == "preview":
        return {"ok": True, **preview(key, config, store, folder)}
    if action == "apply":
        kinds = request.get("kinds")
        if not isinstance(kinds, list):
            raise ImportProblem("Choose what to import")
        return {"ok": True, **carry(key, kinds, config, store, folder, update_mode)}
    if action == "worked_on":
        return {"ok": True, **worked_on(key, store)}
    if action == "undo":
        worked = request.get("worked_on") is True
        done = undo(key, config, store, remove, update_mode, worked_on=worked)
        return {"ok": True, **done}
    raise ImportProblem(f"Not something an import does: {short(str(action), 40)}")
