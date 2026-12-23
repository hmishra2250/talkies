"""The names of the project in front: what project_terms.py spells dictation with.

Given a directory inside a git repository: the files and folders git tracks, its branches and its
packages, and only where the user allowed that too, the identifiers in its recently changed source.
Which folders may be read at all is project_words.py's.

Everything is local. ``git ls-files`` says what is tracked; ignored files, symbolic links, files
that may hold secrets, and anything outside the repository are never opened. Nothing is kept but
the names, one file per project under the state folder (0600), which ``ProjectNames.clear`` deletes.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import re
import shutil
import stat
import subprocess
import tempfile
import threading
import time
import tomllib
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path

from .config import state_dir
from .platform import IS_MACOS
from .project_terms import MOST_LETTERS, SOURCE_ENDINGS, Name, Project, parts_of

LOG = logging.getLogger(__name__)

MOST_NAMES = 12_000  # kept per project: files first, then what changed last and is rarest
MOST_FILES = 60_000  # tracked files looked at; a larger repository gives its first ones
READ_FILES = 2_000  # source files read for identifiers, the last changed first
READ_BYTES = 8_000_000  # of them in all
FILE_BYTES = 200_000  # of one: a longer one is generated, or its start is enough
SCAN_SECONDS = 3.0  # and at most this long, in the background
GIT_SECONDS = 5.0
STALE_SECONDS = 60.0  # names older than this are read again, only the files that changed
PROJECTS_KEPT = 20  # cached projects; the one used longest ago goes first
VERSION = 2

# Never opened, and left out by name too.
_SECRET = re.compile(
    r"(?:^|/)(?:\.env(?:$|[.\w-])|\.netrc$|\.npmrc$|\.pypirc$|\.pgpass$|\.htpasswd$|id_[a-z0-9]+$"
    r"|\.aws/|\.ssh/|\.gnupg/|\.kube/|secrets?/|credentials?/)"
    r"|secret|credential|passw(?:or)?d|private[_-]?key|service[_-]?account|\.tfstate|\.tfvars"
    r"|\.(?:pem|key|p12|pfx|jks|keystore|asc|gpg|kdbx?|crt|cer|der|age)$",
    re.IGNORECASE,
)
_SECRET_LINE = re.compile(
    r"^.*(?:secret|passw|token|api[_-]?key|credential|private|bearer).*$", re.IGNORECASE | re.M
)
_QUOTED = re.compile(r"\"[^\"\n]*\"|'[^'\n]*'|`[^`\n]*`")
# Names of two words or more: a hump, an underscore, or both. One plain word needs no help.
_IDENTIFIER = re.compile(
    r"(?<![\w$])(?=\w*(?:[a-z0-9][A-Z]|[A-Z][A-Z][a-z]|[A-Za-z0-9]_[A-Za-z]))\w+"
)


def git_root(directory: Path) -> Path | None:
    """The repository a directory is in, without running anything."""

    try:
        here = directory.resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    for folder in (here, *here.parents):
        if (folder / ".git").exists():
            return folder
    return None


def _git_program() -> str | None:
    """git itself. On a Mac /usr/bin/git may be a stand-in that asks to install the developer
    tools, in a window: it is never run."""

    if not IS_MACOS:
        return shutil.which("git")
    for program in (
        "/Library/Developer/CommandLineTools/usr/bin/git",
        "/Applications/Xcode.app/Contents/Developer/usr/bin/git",
        "/opt/homebrew/bin/git",
        "/usr/local/bin/git",
    ):
        if os.access(program, os.X_OK):
            return program
    found = shutil.which("git")
    return None if found == "/usr/bin/git" else found


def _git(root: Path, *arguments: str) -> str:
    """What git says about the repository. Nothing in the repository's own settings is run (a
    file-system monitor, a hook), nothing is written, and the network is never used."""

    program = _git_program()
    if program is None:
        raise OSError("git is not installed")
    environment = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": os.environ.get("HOME", ""),
        "LC_ALL": "C.UTF-8",
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_NO_LAZY_FETCH": "1",
    }
    settings = ("core.fsmonitor=false", "core.hooksPath=/dev/null", "protocol.allow=never")
    command = [program, *(part for value in settings for part in ("-c", value)), "-C", str(root)]
    done = subprocess.run(
        [*command, *arguments],
        capture_output=True,
        timeout=GIT_SECONDS,
        check=True,
        env=environment,
        stdin=subprocess.DEVNULL,
    )
    return done.stdout.decode("utf-8", "surrogateescape")


def _tracked(root: Path) -> tuple[list[str], set[str]]:
    """(tracked paths, those of them that are ignored too). No links, no submodules, and nothing
    that looks like a secret."""

    listed = _git(root, "ls-files", "-z", "--stage").split("\0")
    paths = []
    for line in listed[:MOST_FILES]:
        details, tab, path = line.partition("\t")
        if tab and details.startswith("100") and not _SECRET.search(path) and path.isprintable():
            paths.append(path)
    ignored = _git(root, "ls-files", "-z", "--cached", "--ignored", "--exclude-standard")
    return paths, set(ignored.split("\0"))


def _branches(root: Path) -> list[str]:
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        listed = _git(
            root,
            "for-each-ref",
            "--format=%(refname:short)",
            "--sort=-committerdate",
            "--count=60",
            "refs/heads",
        )
        return [line for line in listed.splitlines() if line]
    return []


def _open_inside(root: Path, path: str, inside: dict[str, bool]) -> bytes | None:
    """The start of a tracked file, if it is a plain file inside the repository. ``inside``
    remembers which of its folders are really there (a folder may have become a link)."""

    folder, _, _ = path.rpartition("/")
    if folder not in inside:
        real = os.path.realpath(root / folder)
        inside[folder] = real == os.path.join(root, folder) if folder else True
    if not inside[folder]:
        return None
    try:
        handle = os.open(root / path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return None
    with os.fdopen(handle, "rb") as file:
        if not stat.S_ISREG(os.fstat(handle).st_mode):
            return None
        return file.read(FILE_BYTES)


def identifiers_in(source: str) -> set[str]:
    """The names of two words or more in some source. What stands in quotes on a line about a
    password or a token is not looked at, and nothing that reads like a key is taken."""

    if "PRIVATE KEY" in source:
        return set()
    source = _SECRET_LINE.sub(lambda line: _QUOTED.sub("", line.group()), source)
    return {name for name in _IDENTIFIER.findall(source) if _sayable(name)}


@lru_cache(maxsize=50_000)
def _sayable(name: str) -> bool:
    """A name somebody would say, not a key, a hash or a mangled symbol."""

    if len(name) > MOST_LETTERS or not name.isascii():
        return False
    parts = parts_of(name)
    letters = [part for part in parts if part.isalpha()]
    numbers = [part for part in parts if part.isdigit()]
    if not 2 <= len(parts) <= 7 or len(numbers) > 1 or any(len(part) > 4 for part in numbers):
        return False
    if len(letters) < 2 and not numbers:
        return False
    if sum(map(len, letters)) < 4 or max(map(len, letters)) < 3:
        return False
    # Two or more letters by themselves are a hash's humps, not a name's.
    if sum(len(part) == 1 for part in letters) > 1:
        return False
    return all(len(part) < 6 or re.search(r"[aeiouy]", part) for part in letters)


def _packages(root: Path, tracked: set[str]) -> set[str]:
    """What the project depends on, from the usual lists at its root."""

    def read(name: str) -> str:
        data = _open_inside(root, name, {}) if name in tracked else None
        return data.decode("utf-8", "ignore") if data else ""

    found: set[str] = set()
    with contextlib.suppress(ValueError, TypeError, AttributeError):
        listed = json.loads(read("package.json") or "{}")
        for group in ("dependencies", "devDependencies", "peerDependencies"):
            found.update(listed.get(group) or {})
    with contextlib.suppress(tomllib.TOMLDecodeError, TypeError, AttributeError):
        project = tomllib.loads(read("pyproject.toml"))
        wanted = list(project.get("project", {}).get("dependencies", []))
        for group in project.get("project", {}).get("optional-dependencies", {}).values():
            wanted += group
        found.update(re.split(r"[\s<>=!~;\[(@]", line, maxsplit=1)[0] for line in wanted)
    with contextlib.suppress(tomllib.TOMLDecodeError, TypeError, AttributeError):
        found.update(tomllib.loads(read("Cargo.toml")).get("dependencies", {}))
    found.update(re.findall(r"^([A-Za-z0-9][\w.-]*)", read("requirements.txt"), re.M))
    return {name for name in found if 2 < len(name) <= MOST_LETTERS}


Seen = dict[str, tuple[int, int, frozenset[str]]]  # path -> (mtime, size, its identifiers)


def read_project(root: Path, seen: Seen | None = None, *, code: bool = False) -> list[Name]:
    """The project's names, the newest and rarest first. Source files are opened only for
    ``code``, their identifiers; ``seen`` carries what earlier readings found in each, so that
    only the files changed since are opened again."""

    started = time.monotonic()
    seen = {} if seen is None else seen
    tracked, ignored = _tracked(root)
    changed: dict[str, tuple[int, int]] = {}
    for path in tracked:
        with contextlib.suppress(OSError):
            info = os.lstat(root / path)
            if stat.S_ISREG(info.st_mode):
                changed[path] = (info.st_mtime_ns, info.st_size)
    newest = sorted(changed, key=lambda path: -changed[path][0])
    source = [
        path
        for path in newest
        if code and os.path.splitext(path)[1].lower() in SOURCE_ENDINGS and path not in ignored
    ]
    inside: dict[str, bool] = {}
    counts: dict[str, int] = {}
    latest: dict[str, int] = {}
    budget = READ_BYTES
    for order, path in enumerate(source[:READ_FILES]):
        known = seen.get(path)
        if known is None or known[:2] != changed[path]:
            if budget <= 0 or time.monotonic() - started > SCAN_SECONDS:
                continue
            data = _open_inside(root, path, inside) or b""
            budget -= len(data)
            known = (*changed[path], frozenset(identifiers_in(data.decode("utf-8", "ignore"))))
            seen[path] = known
        for name in known[2]:
            counts[name] = counts.get(name, 0) + 1
            latest.setdefault(name, order)
    for gone in seen.keys() - changed.keys():
        del seen[gone]

    names: list[Name] = [Name(path.rpartition("/")[2], "file", path) for path in newest]
    folders = dict.fromkeys(
        "/".join(path.split("/")[:depth])
        for path in newest
        for depth in range(1, path.count("/") + 1)
    )
    names += [Name(folder.rpartition("/")[2], "folder", folder) for folder in folders]
    names += [Name(branch, "branch") for branch in _branches(root) if len(branch) > 2]
    names += [Name(package, "package") for package in sorted(_packages(root, set(tracked)))]
    # New before old, and of the names equally new the rare ones, which say more.
    ranked = sorted(latest, key=lambda name: (latest[name] + 2 * counts[name], name))
    names += [Name(name, "identifier", seen=counts[name]) for name in ranked]
    return [
        Name(name.text, name.kind, name.path, name.seen, rank)
        for rank, name in enumerate(names[:MOST_NAMES])
    ]


# ---- the cache -----------------------------------------------------------------------------------


class ProjectNames:
    """The names of the projects dictated about lately, read in the background and remembered."""

    def __init__(self, folder: Path | None = None) -> None:
        self.folder = folder or state_dir() / "projects"
        self._lock = threading.Lock()
        # By the root, with whether identifiers were read: names are never kept from a reading
        # that was allowed more than the present one.
        self._projects: dict[tuple[Path, bool], tuple[float, Project]] = {}
        self._seen: dict[Path, Seen] = {}
        self._reading: set[tuple[Path, bool]] = set()
        self._cleared = 0  # a reading that began before a clear is not kept

    def get(self, directory: Path | str | None, *, code: bool = False) -> Project | None:
        """The names of the project ``directory`` is in, with ``code`` those in its source too:
        at once from memory or disk, however old, while newer ones are read in the background.
        Read here and now only the first time."""

        root = git_root(Path(directory)) if directory else None
        if root is None or root == Path.home():  # a home folder kept in git is no project
            return None
        with self._lock:
            held = self._projects.get((root, code))
        if held is None and (project := self._load(root, code)) is not None:
            held = (float("-inf"), project)
            with self._lock:
                self._projects.setdefault((root, code), held)
        if held is None:
            return self.read(root, code=code)
        if time.monotonic() - held[0] > STALE_SECONDS:
            self._read_later(root, code)
        return held[1]

    def read(self, root: Path, *, code: bool = False) -> Project | None:
        started = time.monotonic()
        cleared = self._cleared
        try:
            names = read_project(root, self._seen.setdefault(root, {}) if code else None, code=code)
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            LOG.debug("Couldn't read the project's names: %s", type(exc).__name__)
            return None
        project = Project.of(root, names)
        with self._lock:
            if cleared != self._cleared:
                return project
            self._projects[(root, code)] = (time.monotonic(), project)
            self._save(project, code)
        # Counts only: a project's names are never logged.
        LOG.info("Project names: %d, read in %.2f s", len(names), time.monotonic() - started)
        return project

    def _read_later(self, root: Path, code: bool) -> None:
        with self._lock:
            if (root, code) in self._reading:
                return
            self._reading.add((root, code))

        def work() -> None:
            try:
                self.read(root, code=code)
            finally:
                with self._lock:
                    self._reading.discard((root, code))

        threading.Thread(target=work, name="talkies-project", daemon=True).start()

    def _path(self, root: Path) -> Path:
        return self.folder / (hashlib.sha256(str(root).encode()).hexdigest()[:24] + ".json")

    def _load(self, root: Path, code: bool) -> Project | None:
        path = self._path(root)
        try:
            kept = json.loads(path.read_text(encoding="utf-8"))
            if (kept["version"], kept["root"], kept["code"]) != (VERSION, str(root), code):
                return None
            names = [Name(*fields, rank) for rank, fields in enumerate(kept["names"])]
        except (OSError, ValueError, TypeError, KeyError):
            return None
        return Project.of(root, names)

    def _save(self, project: Project, code: bool) -> None:
        kept = {
            "version": VERSION,
            "root": str(project.root),
            "code": code,
            "names": [[name.text, name.kind, name.path, name.seen] for name in project.names],
        }
        try:
            self.folder.mkdir(parents=True, exist_ok=True, mode=0o700)
            handle, temporary = tempfile.mkstemp(dir=self.folder, suffix=".tmp")  # 0600
            with os.fdopen(handle, "w", encoding="utf-8") as file:
                json.dump(kept, file, ensure_ascii=False, separators=(",", ":"))
            os.replace(temporary, self._path(project.root))
            old = sorted(self.folder.glob("*.json"), key=lambda path: -path.stat().st_mtime)
            for path in old[PROJECTS_KEPT:]:
                path.unlink(missing_ok=True)
        except OSError as exc:
            LOG.debug("Couldn't keep the project's names: %s", type(exc).__name__)

    def count(self) -> int:
        """How many projects' names are kept."""

        return sum(1 for _ in self.folder.glob("*.json"))

    def keep(self, allowed: Callable[[Path, bool], bool]) -> None:
        """Delete what was read from every project but those still ``allowed``: asked with a
        project's root, and whether the names inside its source files are among those kept."""

        with self._lock:
            self._cleared += 1
            for root, code in list(self._projects):
                if not allowed(root, code):
                    del self._projects[(root, code)]
            for root in list(self._seen):
                if not allowed(root, True):
                    del self._seen[root]
            for path in self.folder.glob("*.json"):
                try:
                    kept = json.loads(path.read_text(encoding="utf-8"))
                    stays = allowed(Path(kept["root"]), bool(kept["code"]))
                except (OSError, ValueError, TypeError, KeyError):
                    stays = False  # unreadable, or from before: nothing to keep it for
                if not stays:
                    with contextlib.suppress(OSError):
                        path.unlink()

    def clear(self) -> int:
        """Forget every project; how many files were deleted."""

        gone = 0
        with self._lock:
            self._cleared += 1
            self._projects.clear()
            self._seen.clear()
            for path in (*self.folder.glob("*.json"), *self.folder.glob("*.tmp")):
                with contextlib.suppress(OSError):
                    path.unlink()
                    gone += 1
        return gone
