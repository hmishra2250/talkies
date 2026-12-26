"""A chosen file carries only words and snippets. Changes wait for revision-bound approval."""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import stat
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from . import outbound, published
from .config import save_snippets, state_dir

FORMAT = "talkies-shared-words-1"
MAX_BYTES = 256_000
MAX_ENTRIES = 2000
# What would make a word look other than it is when it is reviewed: control characters, halves of
# a character, and those that turn the direction text is read in.
_HIDDEN = re.compile(
    "[\\x00-\\x1f\\x7f-\\x9f\\ud800-\\udfff\\u061c\\u200e\\u200f\\u202a-\\u202e\\u2066-\\u2069]"
)


def _read(path: Path) -> tuple[dict[str, Any], str]:
    descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    if not stat.S_ISREG(os.fstat(descriptor).st_mode):
        os.close(descriptor)
        raise ValueError("Choose a regular JSON file")
    with os.fdopen(descriptor, "rb") as source:
        raw = source.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("Shared words file is too large")
    try:
        value = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise ValueError("Shared words file is not valid JSON") from exc
    if not isinstance(value, dict):
        raise ValueError("Shared words must be a JSON object")
    return value, hashlib.sha256(raw).hexdigest()


def _entries(value: dict[str, Any]) -> dict[str, dict[str, str]]:
    if set(value) != {"format", "words", "snippets"} or value.get("format") != FORMAT:
        raise ValueError("Expected a Talkies shared words file, containing words and snippets only")
    result = {}
    for kind, limit in (("words", 200), ("snippets", 4000)):
        entries = value[kind]
        if not isinstance(entries, dict) or len(entries) > MAX_ENTRIES:
            raise ValueError("Shared words has too many entries or an invalid list")
        seen = set()
        for key, text in entries.items():
            if (
                not key.strip()
                or key != key.strip()
                or len(key) > 100
                or _HIDDEN.search(key)
                or key.casefold() in seen
                or not isinstance(text, str)
                or not text.strip()
                or len(text) > limit
                or _HIDDEN.search(text.replace("\n", "").replace("\t", ""))
            ):
                shown = "".join(c if c.isprintable() else "?" for c in key[:60])
                raise ValueError(
                    f"Shared words has an entry that can’t be shared: “{shown}”. An entry has up "
                    f"to 100 characters and stands for 1 to {limit:,}, is there once, and has no "
                    "control or direction-changing characters"
                )
            seen.add(key.casefold())
        result[kind] = entries
    return result


def _bytes(value: dict[str, Any]) -> bytes:
    raw = (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode()
    if len(raw) > MAX_BYTES:
        raise ValueError("Shared words file is too large")
    return raw


def _digest(value: dict[str, Any]) -> str:
    return hashlib.sha256(_bytes(value)).hexdigest()


def _write(path: Path, value: dict[str, Any], *, new: bool = False, expected: str = "") -> str:
    raw = _bytes(value)
    if new:
        published.create(path, raw)
    else:

        def check() -> None:
            if expected and _read(path)[1] != expected:
                raise ValueError("Shared file changed elsewhere; publishing paused")

        published.replace(path, raw, check=check)
    return _digest(value)


def _count(number: int, one: str) -> str:
    return f"{number:,} {one}{'' if number == 1 else 's'}"


class SharedWords:
    def __init__(self, service: Any) -> None:
        self.service = service
        self.path = state_dir() / "shared-words.json"
        self.lock = threading.Lock()  # Serializes access to the shared file, which may stall.
        self.local = threading.Lock()  # Local connection state only. Disconnect can always proceed.
        self.generation = 0
        self.error = ""

    def _connection(self) -> dict[str, Any]:
        return _read(self.path)[0] if self.path.exists() else {}

    def poll(self) -> None:
        """Only on a background thread. Never insert incoming text without approval."""
        with self.lock:
            try:
                with self.local:
                    generation = self.generation
                    state = self._connection()
                if state:
                    self._update(state, generation)
                self.error = ""
            except (OSError, ValueError) as exc:
                # For status to say, not for a log. Last known words remain available offline.
                self.error = published.problem(exc) if isinstance(exc, OSError) else str(exc)

    @contextlib.contextmanager
    def dictionary_change(self, old: str, name: str) -> Iterator[str]:
        """Keep the publisher tied to this dictionary while its local settings change.
        Removal retires it permanently. An interrupted rename leaves it disconnected; one whose
        settings couldn't be written changed nothing, and leaves it as it was.
        Shared-volume I/O never holds this lock. Gives the file that a removal leaves without
        its publisher, "" for none."""

        with self.local:
            state = {}
            if old != name:
                state = self._connection()
                # Also cancel a first publication that has no saved connection yet.
                self.generation += 1
                if state.get("dictionary") == old:
                    self.path.unlink()
                else:
                    state = {}
            try:
                yield str(state["path"]) if state and not name else ""
            except Exception:
                if state:
                    with contextlib.suppress(OSError):
                        _write(self.path, state)
                raise
            if state and name:
                _write(self.path, {**state, "dictionary": name})

    def _check(self, generation: int) -> None:
        if self.generation != generation:
            raise ValueError("Shared words disconnected")

    def _update(self, state: dict[str, Any], generation: int) -> str:
        """Write what the owner changed, or say why publishing is paused."""

        path = Path(state["path"])
        payload, revision = _read(path)
        _entries(payload)
        if state["role"] != "publisher":
            return ""
        # Cut off between the file and its receipt, the file is the one that was being written.
        if revision not in {state["revision"], state.get("writing")}:
            raise ValueError("Shared file changed elsewhere; publishing paused")
        if outbound.never():
            return f"Paused: {outbound.switch()}"
        with self.local:
            self._check(generation)
            name = state.get("dictionary", "")
            if name and name not in self.service.config.dictionaries:
                return f"Paused: there is no dictionary called {name} any more"
            current = {kind: dict(entries) for kind, entries in self._current(name).items()}
        changed = []
        for kind, entries in current.items():
            # Publish only keys the owner originally chose. Deletions do not propagate.
            for key in state["keys"][kind]:
                if key in entries and payload[kind].get(key) != entries[key]:
                    payload[kind][key] = entries[key]
                    changed.append(f"{key} {entries[key]}")
        _entries(payload)
        if not changed:
            if revision != state["revision"]:
                self._save({**state, "revision": revision}, generation)
            return ""
        writing = {**state, "revision": revision, "writing": _digest(payload)}
        with outbound.leave(self._trip(path, name, changed), left=False) as going:
            self._save(writing, generation, writing=True)
            _write(path, payload, expected=revision)
            going.left = True
            self._save({**writing, "revision": writing["writing"]}, generation)
        return ""

    def _save(self, state: dict[str, Any], generation: int, *, writing: bool = False) -> None:
        if not writing:
            state.pop("writing", None)
        with self.local:
            self._check(generation)
            _write(self.path, state)

    @staticmethod
    def _trip(path: Path, name: str, entries: list[str]) -> outbound.Trip:
        what = f"the dictionary {name}" if name else "your personal dictionary"
        count = outbound.words(*entries)
        return outbound.Trip(outbound.SENT, path.name, "shared_words", what, count)

    def _current(self, name: str = "") -> dict[str, dict[str, str]]:
        """The words of the personal dictionary, or of the one called ``name``."""

        config = self.service.config
        words = config.dictionaries.get(name, {}) if name else config.replacements
        return {"words": words, "snippets": config.snippets}

    def _publish(
        self, path: Path, request: dict[str, Any], generation: int
    ) -> tuple[dict[str, Any], str]:
        """A new file with the words chosen: what to remember of it, and what is in it."""

        with self.local:
            self._check(generation)
            asked = " ".join(str(request.get("dictionary") or "").split())
            named = {name.casefold(): name for name in self.service.config.dictionaries}
            if asked and asked.casefold() not in named:
                there = f"There are: {', '.join(named.values())}" if named else "There are none yet"
                raise ValueError(f"There is no client dictionary called {asked}. {there}")
            name = named[asked.casefold()] if asked else ""
            words = dict(self._current(name)["words"])
            snippets = (
                dict(self.service.config.snippets)
                if request.get("include_snippets") is True
                else {}
            )
        source = f"the dictionary {name}" if name else "your personal dictionary"
        chosen = request.get("words")
        if chosen is not None:
            if not isinstance(chosen, list) or any(not isinstance(k, str) for k in chosen):
                raise ValueError("Choose words as they are listed in the dictionary")
            keys = {k.casefold(): k for k in words}
            if missing := [k for k in chosen if k.casefold() not in keys]:
                raise ValueError(f"Not in {source}: {', '.join(missing)}")
            words = {keys[k.casefold()]: words[keys[k.casefold()]] for k in chosen}
        payload = {"format": FORMAT, "words": words, "snippets": dict(snippets)}
        _entries(payload)
        entries = [f"{k} {v}" for kind in ("words", "snippets") for k, v in payload[kind].items()]
        revision = _digest(payload)
        there = os.path.lexists(path)
        if there:  # its own, when publishing was cut off before it was connected
            try:
                same = _read(path)[1] == revision
            except (OSError, ValueError):
                same = False
            if not same:
                raise ValueError(
                    f"There is already something at {path}. Delete it first, or choose a new name"
                )
        with outbound.leave(self._trip(path, name, entries), left=False) as going:
            if not there:
                _write(path, payload, new=True)
            going.left = True
        state = {
            "role": "publisher",
            "path": str(path),
            "revision": revision,
            "keys": {kind: list(payload[kind]) for kind in ("words", "snippets")},
            **({"dictionary": name} if name else {}),
        }
        which = f"chosen from {source}" if chosen is not None else f"all of {source}"
        said = f"The file has {_count(len(words), 'word')}: {which}"
        if snippets:
            said += f", and {_count(len(snippets), 'snippet')}"
        if chosen is None and not name:
            said += ". To share only some, disconnect, then publish with --dictionary or --words"
        return state, said

    def command(self, request: dict[str, Any]) -> dict[str, Any]:
        try:
            return self._command(request)
        except OSError as exc:
            raise ValueError(published.problem(exc)) from exc

    def _command(self, request: dict[str, Any]) -> dict[str, Any]:
        said = ""
        action = request.get("action", "status")
        if action == "disconnect":
            with self.local:
                self.generation += 1
                self.path.unlink(missing_ok=True)
                return {"ok": True, "connected": False}
        with self.lock:
            with self.local:
                generation = self.generation
                state = self._connection()
            if action in {"publish", "follow"}:
                if state:
                    raise ValueError("Disconnect the existing shared words file first")
                path = Path(str(request.get("path", ""))).expanduser().absolute()
                if (
                    path.resolve() == self.path.resolve()
                    or not path.name
                    or not path.parent.is_dir()
                ):
                    raise ValueError("Choose a file in an existing folder")
                if action == "publish":
                    state, said = self._publish(path, request, generation)
                else:
                    payload, _ = _read(path)
                    _entries(payload)
                    state = {
                        "role": "reader",
                        "path": str(path),
                        "accepted": {"words": {}, "snippets": {}},
                    }
                self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                with self.local:
                    self._check(generation)
                    _write(self.path, state)
            if not state:
                return {"ok": True, "connected": False}
            if state["role"] == "publisher":
                if action == "apply":
                    raise ValueError("This computer publishes the list, so it has none to approve")
                paused = self._update(state, generation)
                return {
                    "ok": True,
                    "connected": True,
                    "role": "publisher",
                    "path": state["path"],
                    **({"dictionary": state["dictionary"]} if state.get("dictionary") else {}),
                    "words": len(state["keys"]["words"]),
                    "snippets": len(state["keys"]["snippets"]),
                    **({"message": said} if said else {}),
                    **({"paused": paused} if paused else {}),
                }
            incoming, revision = _read(Path(state["path"]))
            values = _entries(incoming)
            if action == "apply":
                # Re-evaluate conflicts against current local settings while changes serialize.
                # Neither waiting on the publisher nor any shared I/O holds the operation lock.
                with self.service._operation_lock, self.local:
                    self._check(generation)
                    return self._review(request, state, values, revision)
            return self._review(request, state, values, revision)

    def _review(
        self,
        request: dict[str, Any],
        state: dict[str, Any],
        values: dict[str, dict[str, str]],
        revision: str,
    ) -> dict[str, Any]:
        action = request.get("action", "status")
        changes = []
        for kind, current in self._current().items():
            local = {k.casefold(): (k, v) for k, v in current.items()}
            for key, text in values[kind].items():
                before_key, before = local.get(key.casefold(), (key, None))
                if before == text:
                    continue
                accepted = state["accepted"][kind].get(before_key)
                changes.append(
                    {
                        "kind": kind,
                        "key": key,
                        "local_key": before_key,
                        "local": before,
                        "shared": text,
                        "conflict": before is not None and before != accepted,
                    }
                )
        if action == "apply":
            if request.get("revision") != revision:
                raise ValueError("Shared words changed; review the new revision before applying")
            chosen = request.get("use_shared", [])
            if not isinstance(chosen, list) or any(not isinstance(k, str) for k in chosen):
                raise ValueError("Choose conflict keys as words:KEY or snippets:KEY")
            updates = {kind: {} for kind in values}
            for row in changes:
                if not row["conflict"] or f"{row['kind']}:{row['key']}" in chosen:
                    updates[row["kind"]][row["key"]] = row["shared"]
            if updates["words"]:
                self.service.add_replacements(updates["words"])
            if updates["snippets"]:
                snippets = dict(self.service.config.snippets)
                for key, text in updates["snippets"].items():
                    snippets = {k: v for k, v in snippets.items() if k.casefold() != key.casefold()}
                    snippets[key] = text
                save_snippets(snippets, was=self.service.config.snippets)
                self.service.config.snippets = snippets
            for kind, entries in updates.items():
                accepted = state["accepted"][kind]
                state["accepted"][kind] = {
                    k: v
                    for k, v in {**accepted, **entries}.items()
                    if k in values[kind] and v == values[kind][k]
                }
            _write(self.path, state)
            applied = sum(map(len, updates.values()))
            current = self._review({}, state, values, revision)
            return {**current, "applied": applied}
        return {
            "ok": True,
            "connected": True,
            "role": "reader",
            "path": state["path"],
            "revision": revision,
            "changes": changes,
            "background_error": self.error,
        }


def add_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser("shared-words", help="share words through a file you choose")
    actions = parser.add_subparsers(dest="shared_action")
    for action, does, path in (
        ("publish", "write your words to a new file, and keep them current there", "a new file"),
        ("follow", "read a list somebody publishes", "their file"),
    ):
        sub = actions.add_parser(action, help=does)
        sub.add_argument("path", type=Path, help=path)
        if action == "publish":
            sub.add_argument("--dictionary", metavar="NAME", help="publish this client dictionary")
            sub.add_argument(
                "--words", nargs="+", metavar="KEY", help="publish only these entries of it"
            )
            sub.add_argument("--include-snippets", action="store_true", help="your snippets too")
    actions.add_parser("status", help="what is shared, or what has changed for you to approve")
    actions.add_parser("disconnect", help="stop publishing or following; the file and words stay")
    apply = actions.add_parser("apply", help="approve the revision you reviewed in status")
    apply.add_argument("revision", help="the revision status gave you")
    apply.add_argument(
        "--use-shared",
        action="append",
        default=[],
        metavar="KIND:KEY",
        help="take the shared one where yours differs, as words:KEY or snippets:KEY",
    )


def run(args: argparse.Namespace, ask: Any) -> int:
    request = {"command": "shared_words", "action": args.shared_action or "status"}
    for key in ("path", "dictionary", "words", "include_snippets", "revision", "use_shared"):
        value = getattr(args, key, None)
        if value is not None:
            request[key] = str(value.expanduser().absolute()) if isinstance(value, Path) else value
    return published.said(ask(request))
