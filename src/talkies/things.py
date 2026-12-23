"""Your things: where the words, the sound and the models are, how big, and since when; all of them
out as a folder (takeout.py); and the words and settings of another Talkies in (bring.py).

A page names what to show in Finder by a word of this list, never by a path.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import bring, companion, uninstall
from .config import data_dir, state_dir


def _tree(paths: list[Path]) -> tuple[int, int]:
    """Bytes and files under these, each once; a link in the model cache is not its file."""

    total = number = 0
    for path in paths:
        if path.is_file():
            total, number = total + path.stat().st_size, number + 1
            continue
        for folder, _folders, names in os.walk(path):
            for name in names:
                try:
                    about = os.lstat(os.path.join(folder, name))
                except OSError:
                    continue
                total, number = total + about.st_size, number + 1
    return total, number


def _words() -> list[Path]:
    state = state_dir()
    kept = [state / f"history.sqlite3{end}" for end in ("", "-wal", "-shm")]
    kept += [state / "chats", data_dir() / "meetings", data_dir() / "notes"]
    return [path for path in kept if path.exists()]


def _sound() -> list[Path]:
    return [path for path in (data_dir() / "recordings",) if path.is_dir()]


def _models() -> list[Path]:
    runtimes = data_dir() / "runtimes"
    return [*uninstall.model_folders(), *([runtimes] if runtimes.is_dir() else [])]


def _your_things(service: Any, _request: dict[str, Any]) -> dict[str, Any]:
    rows = [row for row in service.store.outlines() if not row["discarded"]]
    sounds = [row for row in rows if row["audio_path"] and Path(row["audio_path"]).is_file()]
    counts = {
        mode: sum(row["mode"] == mode for row in rows) for mode in ("dictation", "note", "meeting")
    }
    models = _models()
    return {
        "ok": True,
        "words": {
            "bytes": _tree(_words())[0],
            "since": rows[0]["created_at"] if rows else "",
            "counts": counts,
        },
        "sound": {
            "bytes": _tree(_sound())[0],
            "since": sounds[0]["created_at"] if sounds else "",
            "count": len(sounds),
        },
        "models": {"bytes": _tree(models)[0], "count": len(models)},
        "takeout": service.takeout.look(),
        "work": service.takeout.status(),
    }


def _show(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    """Open Finder (Files) at one of them."""

    what = str(request.get("what") or "")
    if what == "takeout":
        path = service.takeout.folder
    elif what in ("words", "sound", "models"):
        paths = {"words": _words, "sound": _sound, "models": _models}[what]()
        path = paths[0] if paths else None
    else:
        raise ValueError("There is nothing of that name to show")
    if path is None or not path.exists():
        raise ValueError("It isn’t there any more")
    try:
        companion.show_file(path)
    except OSError as exc:
        raise ValueError(f"The folder couldn’t be opened. It is at {path}") from exc
    return {"ok": True}


def _take_out(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    return service.takeout.start(
        str(request.get("folder") or ""),
        sound=request.get("sound") is not False,
        private=request.get("private") is True,
    )


def _take_out_state(service: Any, _request: dict[str, Any]) -> dict[str, Any]:
    return service.takeout.status()


def _take_out_stop(service: Any, _request: dict[str, Any]) -> dict[str, Any]:
    return service.takeout.stop()


def _bring_look(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    return bring.look(service, request.get("given"))


def _bring_in(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    return bring.bring(service, request.get("given"), request.get("ids"))


READS = {"/api/things": "your_things", "/api/things/out": "take_out_state"}
WRITES = {
    "/api/things/show": ("show_things", ("what",)),
    "/api/things/out": ("take_out", ("folder", "sound", "private")),
    "/api/things/out/stop": ("take_out_stop", ()),
    # What a file from another Talkies has that is not the same here, and the ticked ones in.
    "/api/things/look": ("bring_look", ("given",)),
    "/api/things/bring": ("bring_in", ("given", "ids")),
}
# The largest body, where it is more than a page usually sends.
LIMITS = {"/api/things/look": bring.MAX_BYTES, "/api/things/bring": bring.MAX_BYTES}
COMMANDS: dict[str, Callable[[Any, dict[str, Any]], dict[str, Any]]] = {
    "your_things": _your_things,
    "show_things": _show,
    "take_out": _take_out,
    "take_out_state": _take_out_state,
    "take_out_stop": _take_out_stop,
    "bring_look": _bring_look,
    "bring_in": _bring_in,
}
