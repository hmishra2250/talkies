"""Read Superwhisper: its vocabulary and replacements, its modes, and its recordings, meetings
with their speakers among them.

It keeps plain JSON files in a folder the user can move: ``settings/settings.json``,
``modes/<name>.json`` and ``recordings/<time>/meta.json`` with ``output.wav`` beside it.
Written against the published layout of Superwhisper 2.18 and notes on 3.0.2.

Superwhisper has a command that exports these. It isn't used: that would run another app's
program, and the files say the same.
"""

from __future__ import annotations

import os
import plistlib
import re
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from .. import languages
from .base import (
    App,
    ImportProblem,
    Item,
    Left,
    Settings,
    app_name,
    clean,
    inside,
    item,
    number,
    one_line,
    prose,
    read_file,
    read_json,
    record_id,
    seconds,
    short,
    support_folder,
    talk,
    when,
)
from .to_modes import Draft

FOLDER = "superwhisper"
PREFERENCES = "Library/Preferences/com.superduper.superwhisper.plist"
MAX_MODES = 200
MAX_META_BYTES = 32_000_000

_RECORDING = re.compile(r"[A-Za-z0-9._-]{1,80}")
_BUNDLE = re.compile(r"[a-z]{2,}\.[A-Za-z0-9-]+\.[A-Za-z0-9.-]+")
# Its tone slider runs from casual to formal. Only the two ends are what Talkies' styles of
# the same names do; the steps between them are not.
_TONES = {"casual": "casual", "formal": "formal"}
_KINDS = {
    "message": "its message formatting",
    "email": "its email formatting",
    "note": "its note formatting",
    "super": "its AI formatting",
    "meeting": "its meeting summary",
    "custom": "its AI prompt, which is empty",
}


def _marks() -> list[Path]:
    # Not ~/Documents, where older versions keep the folder: looking there makes macOS ask for
    # permission, before the user has said which app they come from.
    return [Path.home() / FOLDER, support_folder(FOLDER)]


def _holds_data(folder: Path) -> bool:
    return any((folder / name).is_dir() for name in ("settings", "modes", "recordings"))


def _chosen_folder() -> Path | None:
    """The folder set in Superwhisper's own settings, which names the one it is inside."""

    try:
        kept = plistlib.loads(read_file(Path.home() / PREFERENCES, 5_000_000))
        value = kept.get("appFolderDirectory") if isinstance(kept, dict) else None
    except Exception:  # no such file, or one plistlib can't read (it raises several kinds)
        return None
    if not isinstance(value, str) or not value:
        return None
    path = Path(unquote(urlsplit(value).path) if value.startswith("file:") else value).expanduser()
    return path / FOLDER if path.is_absolute() else None


def _locate() -> Path | None:
    places = [_chosen_folder(), Path.home() / FOLDER, Path.home() / "Documents" / FOLDER]
    return next((place for place in places if place and _holds_data(place)), None)


def _root(folder: Path) -> Path:
    """``folder``, or the superwhisper folder in it."""

    return folder / FOLDER if not _holds_data(folder) and _holds_data(folder / FOLDER) else folder


def _settings(folder: Path, left: Left) -> Settings:
    root = _root(folder)
    out = Settings(left)
    path = root / "settings" / "settings.json"
    kept = read_json(path) if path.is_file() else {}
    if not isinstance(kept, dict):
        raise ImportProblem("Superwhisper’s settings.json isn’t laid out as expected")
    for entry in _list(kept, "replacements"):
        if isinstance(entry, dict):
            out.replacement(entry.get("original"), entry.get("with"))
    for word in _list(kept, "vocabulary"):
        out.word(word)
    for key, mode in _modes(root, left):
        _mode(key, mode, out, left)
    return out


def _list(kept: dict[str, Any], key: str) -> list[Any]:
    value = kept.get(key)
    return value if isinstance(value, list) else []


def _modes(root: Path, left: Left) -> Iterator[tuple[str, dict[str, Any]]]:
    """Each mode, by its file's name, which is Superwhisper's own key for it."""

    folder = root / "modes"
    if not folder.is_dir():
        return
    paths = sorted(path for path in folder.iterdir() if path.suffix.casefold() == ".json")
    left.count("mode past the first 200", "modes past the first 200", len(paths) - MAX_MODES)
    for path in paths[:MAX_MODES]:
        try:
            mode = read_json(path, 2_000_000)
        except (ImportProblem, OSError):
            mode = None
        if isinstance(mode, dict):
            yield path.stem, mode
        else:
            left.count("mode that can’t be read", "modes that can’t be read")


# What Superwhisper can send with the dictation, the switch for it in a mode's file, and how a
# prompt names it. It has no placeholders to fill in: its documentation has prompts name the parts
# ("Selected Text", "Clipboard Context", "Application Context"), and users' published prompts do so
# in prose, as tags ("<clipboard_context>") and by the headings they are sent under ("USER
# CLIPBOARD CONTENT"). The last goes with the app's. "User Message" is the dictation itself, the
# one part a mode's prompt gets here.
_CONTEXT = (
    (
        "the selected text",
        "contextFromSelection",
        re.compile(
            r"(?<![a-z])(?:(?:selected|highlighted)[\s_-]*text|(?:text[\s_-]*)?selection[\s_-]*context)",
            re.IGNORECASE,
        ),
    ),
    (
        "the clipboard",
        "contextFromClipboard",
        re.compile(r"clipboard|(?<![a-z])copied[\s_-]*text", re.IGNORECASE),
    ),
    (
        "the app in front",
        "contextFromActiveApplication",
        re.compile(r"(?<![a-z])app(?:lication)?[\s_-]*context|focused element", re.IGNORECASE),
    ),
    (
        "the date and your name",
        "",
        # As headings only: in lower case these are ordinary words.
        re.compile(r"\b(?:SYSTEM CONTEXT|System Context|USER INFORMATION|User Information)\b"),
    ),
)


def _unfilled(mode: dict[str, Any], prompt: str) -> tuple[str, ...]:
    """What this mode's prompt names, or is sent without naming it, that it won't get here."""

    return tuple(
        part for part, switch, named in _CONTEXT if mode.get(switch) is True or named.search(prompt)
    )


def _mode(key: str, mode: dict[str, Any], out: Settings, left: Left) -> None:
    """Carry over what a mode says in words Talkies also has, and name the rest.

    Plain dictation, and a prompt of the user's own, are modes here too. The prompts of the
    other kinds aren't in the file: of those, the tone at either end of its slider is a style for
    the apps it switches on in. A script never comes over.
    """

    kind = one_line(mode.get("type")).casefold()
    name = one_line(mode.get("name")) or key
    apps = _apps(mode.get("activationApps"))
    prompt = prose(mode.get("prompt"))
    stays: list[str] = []
    if mode.get("scriptEnabled") is True and clean(mode.get("script")):
        stays.append("its script")
    if mode.get("translateToEnglish") is True:
        stays.append("translating to English")
    if isinstance(mode.get("activationSites"), list) and mode["activationSites"]:
        stays.append("switching by website")
    if kind == "voice" or (kind == "custom" and prompt):
        fields: dict[str, Any] = {"level": "none"}
        unfilled: tuple[str, ...] = ()
        if kind == "custom":
            fields = {"level": "settings", "instruction": prompt}
            unfilled = _unfilled(mode, prompt)
            if isinstance(mode.get("promptExamples"), list) and mode["promptExamples"]:
                stays.append("the prompt’s examples")
        if mode.get("literalPunctuation") is True:
            # Marks said aloud are written as marks: so its users describe it on its feedback
            # board. Its own documentation doesn't say.
            fields["spoken_commands"] = True
        if code := _language(mode.get("language"), stays):
            fields["language"] = code
        out.modes.append(Draft(key, name, fields, tuple(apps), tuple(stays), unfilled))
        return
    style = _TONES.get(one_line(mode.get("tone")).casefold())
    if kind in {"message", "email", "note"} and style and apps:
        for app in apps:
            out.style(app, style)
        stays.insert(0, f"{_KINDS[kind]} (its {style} tone can come over)")
    elif kind in _KINDS:
        stays.insert(0, _KINDS[kind])
    if stays:
        left.name(f"Mode “{short(name, 60)}”: {', '.join(stays)}")


def _language(value: object, stays: list[str]) -> str:
    """Its language as Talkies has it ("en-US" is "en"), or "" for one it finds by itself."""

    code = one_line(value).casefold()
    if not code or code == "auto":
        return ""
    for one in (code, re.split("[-_]", code)[0]):
        if one in languages.NAMES:
            return one
    stays.append(f"its language ({short(code, 20)})")
    return ""


def _apps(value: object) -> list[str]:
    """The apps a mode switches on in. Files written by hand name them; no file saved by the
    app with any in was seen, so a bundle identifier, or an object with either, is read too."""

    out: list[str] = []
    for entry in value if isinstance(value, list) else []:
        if isinstance(entry, dict):
            entry = entry.get("name") or entry.get("bundleIdentifier") or entry.get("bundleId")
        name = one_line(entry)
        if _BUNDLE.fullmatch(name):
            name = app_name(name) or ""
        if name and len(name) <= 100 and name not in out:
            out.append(name)
    return out[:50]


def _history(folder: Path, left: Left) -> Iterator[Item]:
    recordings = _root(folder) / "recordings"
    if not recordings.is_dir():
        return
    with os.scandir(recordings) as entries:
        names = sorted(
            entry.name
            for entry in entries
            if entry.is_dir(follow_symlinks=False) and _RECORDING.fullmatch(entry.name)
        )
    for name in names:
        place = recordings / name
        try:
            meta = read_json(place / "meta.json", MAX_META_BYTES)
        except FileNotFoundError:
            continue
        except (ImportProblem, OSError):
            meta = None
        if not isinstance(meta, dict):
            left.count("recording that can’t be read", "recordings that can’t be read")
            continue
        made = _recording(name, place, meta, left)
        if made:
            yield made


def _recording(name: str, place: Path, meta: dict[str, Any], left: Left) -> Item | None:
    meeting = meta.get("kind") == "meeting"
    segments, voices, spoken = talk(_lines(meta)) if meeting else ([], {}, "")
    raw = clean(meta.get("rawResult"))
    if meeting:  # there llmResult is the summary, not what was said
        text = spoken or clean(meta.get("result")) or raw
    else:
        text = clean(meta.get("llmResult")) or clean(meta.get("result")) or raw
    context = meta.get("promptContext")
    context = context.get("applicationContext") if isinstance(context, dict) else None
    context = context if isinstance(context, dict) else {}
    length = number(meta.get("duration")) or number(meta.get("durationMs"))
    return item(
        left,
        id=name,
        mode="meeting" if meeting else "dictation",
        created_at=_time(name, meta),
        text=text,
        raw_text=None if meeting else raw,
        seconds=seconds(length / 1000 if length else None),
        app=None if meeting else context.get("name"),
        title=meta.get("title") if meeting else "",
        notes=meta.get("privateNotes") if meeting else "",
        summary=meta.get("llmResult") if meeting else "",
        segments=segments,
        voices=voices,
        audio=inside(place, "output.wav"),
    )


def _time(name: str, meta: dict[str, Any]) -> datetime | None:
    """When it was made: ``datetime`` (UTC, though it doesn't say so), else the folder's name,
    which is the same moment in seconds."""

    return when(meta.get("datetime")) or (
        when(int(name)) if re.fullmatch(r"\d{9,11}", name) else None
    )


def _lines(meta: dict[str, Any]) -> Iterator[tuple[object, object, object, object]]:
    names: dict[str, str] = {}
    for speaker in _list(meta, "speakers"):
        if isinstance(speaker, dict) and (key := record_id(speaker.get("number"))):
            names[key] = one_line(speaker.get("name"))
    for segment in _list(meta, "segments"):
        if isinstance(segment, dict):
            who = segment.get("speaker")
            named = names.get(record_id(who))
            yield segment.get("start"), segment.get("end"), segment.get("text"), named or who


APP = App(
    key="superwhisper",
    name="Superwhisper",
    checked="2.18, and notes on 3.0.2",
    marks=_marks,
    locate=_locate,
    settings=_settings,
    history=_history,
)
