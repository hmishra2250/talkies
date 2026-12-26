"""A chosen file carries only words and snippets. Changes wait for revision-bound approval."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

from .config import save_snippets, state_dir

FORMAT = "talkies-shared-words-1"
MAX_BYTES = 256_000
MAX_ENTRIES = 2000


def _read(path: Path) -> tuple[dict[str, Any], str]:
    descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(descriptor, "rb") as source:
        if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
            raise ValueError("Choose a regular JSON file")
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
                not isinstance(key, str)
                or not key.strip()
                or key != key.strip()
                or len(key) > 100
                or any(ord(c) < 32 for c in key)
                or key.casefold() in seen
                or not isinstance(text, str)
                or not text.strip()
                or len(text) > limit
                or any(ord(c) < 32 and c not in "\n\t" for c in text)
            ):
                raise ValueError("Shared words has an invalid or duplicate entry")
            seen.add(key.casefold())
        result[kind] = entries
    return result


def _write(path: Path, value: dict[str, Any], *, new: bool = False, expected: str = "") -> str:
    raw = (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode()
    if len(raw) > MAX_BYTES:
        raise ValueError("Shared words file is too large")
    if new:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "wb") as target:
            target.write(raw)
    else:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as target:
            part = Path(target.name)
            try:
                target.write(raw)
                target.flush()
                os.fsync(target.fileno())
                if expected and _read(path)[1] != expected:
                    raise ValueError("Shared file changed elsewhere; publishing paused")
                os.replace(part, path)
            finally:
                part.unlink(missing_ok=True)
    return hashlib.sha256(raw).hexdigest()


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
                # No words or paths in logs. Last known words remain available offline.
                self.error = type(exc).__name__

    def _check(self, generation: int) -> None:
        if self.generation != generation:
            raise ValueError("Shared words disconnected")

    def _update(self, state: dict[str, Any], generation: int) -> None:
        path = Path(state["path"])
        payload, revision = _read(path)
        _entries(payload)
        if state["role"] == "publisher":
            if revision != state["revision"]:
                raise ValueError("Shared file changed elsewhere; publishing paused")
            for kind, current in self._current().items():
                # Publish only keys the owner originally chose. Deletions do not propagate.
                payload[kind].update({k: current[k] for k in state["keys"][kind] if k in current})
            _entries(payload)
            encoded = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode()
            if hashlib.sha256(encoded).hexdigest() != revision:
                self._check(generation)
                state["revision"] = _write(path, payload, expected=revision)
                with self.local:
                    self._check(generation)
                    _write(self.path, state)

    def _current(self) -> dict[str, dict[str, str]]:
        return {"words": self.service.config.replacements, "snippets": self.service.config.snippets}

    def command(self, request: dict[str, Any]) -> dict[str, Any]:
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
                    payload = {
                        "format": FORMAT,
                        "words": dict(self.service.config.replacements),
                        "snippets": dict(self.service.config.snippets)
                        if request.get("include_snippets") is True
                        else {},
                    }
                    _entries(payload)
                    revision = _write(path, payload, new=True)
                    state = {
                        "role": "publisher",
                        "path": str(path),
                        "revision": revision,
                        "keys": {kind: list(payload[kind]) for kind in ("words", "snippets")},
                    }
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
                self._update(state, generation)
                return {"ok": True, "connected": True, "role": "publisher", "path": state["path"]}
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
    for action in ("publish", "follow"):
        sub = actions.add_parser(action)
        sub.add_argument("path", type=Path)
        if action == "publish":
            sub.add_argument("--include-snippets", action="store_true")
    actions.add_parser("status")
    actions.add_parser("disconnect")
    apply = actions.add_parser("apply", help="approve the revision you reviewed in status")
    apply.add_argument("revision")
    apply.add_argument("--use-shared", action="append", default=[], metavar="KIND:KEY")


def run(args: argparse.Namespace, ask: Any) -> int:
    request = {"command": "shared_words", "action": args.shared_action or "status"}
    for key in ("path", "include_snippets", "revision", "use_shared"):
        if hasattr(args, key):
            value = getattr(args, key)
            request[key] = str(value.expanduser().absolute()) if isinstance(value, Path) else value
    result = ask(request)
    if result.get("not_running"):
        print(result["error"], file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1
