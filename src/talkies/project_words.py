"""Names from the user's projects: which folders may be read, and what must be left as said.

Nothing is read from a project until the user has allowed a folder that holds it. The first
dictation into a terminal or editor working in one asks, once: "Use names from ~/Dev?". The answer
is a line of ``[project_folders]`` in config.toml, where the deepest folder that has one decides:

- ``"names"``: what git tracks there: the names of files, folders, branches and packages;
- ``"code"``: also the names written inside its source files, a second thing to allow;
- ``"never"``: nothing, and it isn't asked about again.

To ask, Talkies looks only at where the terminal works, which the system gives for any of the
user's programs, and whether there is a ``.git`` there (and for a worktree, whose). Documents,
Desktop and Downloads are not asked about: a folder there is used once the user adds it by hand.
A name the user said not to write is a line of ``[project_words_off]`` (what was said -> what was
written for it): those words are left as they were said from then on.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import threading
from collections.abc import Callable, Mapping
from concurrent.futures import Future
from pathlib import Path
from typing import Any

from .config import Config, save_project_folders, save_project_words_off, state_dir
from .platform import IS_MACOS
from .project_folder import FrontProject, asks_first, capture
from .project_names import ProjectNames, git_root
from .project_terms import Project, WrittenBefore

LOG = logging.getLogger(__name__)

NAMES, CODE, NEVER = "names", "code", "never"
RULES = (NAMES, CODE, NEVER)
OFFERS_KEPT = 50  # folders asked about, so that each is asked about once


def rule_for(directory: Path, folders: Mapping[str, str]) -> str | None:
    """What the user said about the deepest folder that holds ``directory``; None: not asked."""

    best: tuple[int, str] | None = None
    for folder, rule in folders.items():
        allowed = Path(folder).expanduser()
        if rule not in RULES or not allowed.is_absolute():
            continue
        # A program's folder is given without links, and ~/Dev may be one.
        if not directory.is_relative_to(allowed):
            allowed = Path(os.path.realpath(allowed))
            if not directory.is_relative_to(allowed):
                continue
        if best is None or len(allowed.parts) > best[0]:
            best = len(allowed.parts), rule
    return best[1] if best else None


def project_of(root: Path) -> Path:
    """The project a repository belongs to: itself, or for a worktree (which coding agents make
    in all sorts of places) the repository it was made from, whose files it holds."""

    link = root / ".git"
    with contextlib.suppress(OSError, UnicodeDecodeError):
        if link.is_file():
            target = link.read_text(encoding="utf-8")[:4000].strip()
            folder = Path(target.removeprefix("gitdir:").strip())
            if folder.is_absolute() and folder.parts[-3:-1] == (".git", "worktrees"):
                return folder.parents[2]
    return root


def folder_to_offer(project: Path, home: Path | None = None) -> Path:
    """The folder to ask about: the one in the home folder that the project is kept in, so that
    ~/Dev is asked about once and not every project in it. A project that is in the home folder
    itself, or outside it, is asked about alone."""

    home = home or Path.home()
    if not project.is_relative_to(home) or project == home:
        return project
    return home / project.relative_to(home).parts[0]


def holds_more(directory: Path, home: Path | None = None) -> bool:
    """Whether it is where people keep far more than projects, or macOS asks before it is read.
    Nobody is asked about such a folder: the user can add one by hand."""

    home = home or Path.home()
    kept = ("Desktop", "Documents", "Downloads", "Library")
    return asks_first(directory) or any(directory.is_relative_to(home / name) for name in kept)


def shown(folder: Path | str, home: Path | None = None) -> str:
    """A folder as config.toml and the window write it: "~/Dev"."""

    folder, home = Path(folder), home or Path.home()
    if folder == home or not folder.is_relative_to(home):
        return str(folder)
    return "~/" + folder.relative_to(home).as_posix()


class ProjectWords:
    """What the service asks: the project in front as a dictation starts, and the answers given
    in the window. ``config`` gives the settings as they are now; ``asked`` is told, once for
    each folder, that there is something to answer."""

    def __init__(
        self,
        config: Callable[[], Config],
        asked: Callable[[], object] = lambda: None,
        names: ProjectNames | None = None,
        offers: Path | None = None,
    ) -> None:
        self._config = config
        self._asked = asked
        self.names = names or ProjectNames()
        self._path = offers or state_dir() / "project-folders.json"
        self._lock = threading.Lock()
        self.revision = 0  # changes when there is a folder to ask about, or one was answered

    # ---- while dictating -------------------------------------------------------------------------

    def capture(self, app: str | None, target: str | None) -> Future[FrontProject | None]:
        """Start finding the project in front, in the background."""

        return capture(self.find, app, target, titles=self._config().behavior.context_awareness)

    @staticmethod
    def front(found: Future[FrontProject | None] | None) -> FrontProject | None:
        """The project found, if there is one and it was found in time."""

        if found is None:
            return None
        if not found.done():
            LOG.info("Project names: not found in time")
            return None
        return found.result()

    def find(self, directory: Path) -> Project | None:
        """The names of the project ``directory`` is in, if the user allows its folder."""

        # macOS counts looking into some folders as asking for them, and would put its own
        # question up in the middle of a dictation.
        folders = self._config().project_folders
        rule = rule_for(directory, folders)
        if rule is None and holds_more(directory):
            return None
        root = git_root(directory) if rule != NEVER else None
        if root is None or root == Path.home():
            return None
        # The whole repository is read, so all of it must be in the folder allowed.
        rule = self._rule_of(root)
        if rule is None and not holds_more(project := project_of(root)):
            self._offer(project)
        return self.names.get(root, code=rule == CODE) if rule in (NAMES, CODE) else None

    def _rule_of(self, root: Path) -> str | None:
        """The rule for a repository, or for a worktree without one of its own its repository's."""

        folders = self._config().project_folders
        return rule_for(root, folders) or rule_for(project_of(root), folders)

    def written_before(self, noted: Any, text: str) -> WrittenBefore | None:
        """The names a dictation was spelled with, from its row in History (``project_words``), to
        transcribe it again. None if it was made without a project, or no folder is allowed any
        more. Which folder they came from isn't noted, so one of several can't be told."""

        rules = self._config().project_folders.values()
        if not isinstance(noted, list) or not {NAMES, CODE}.intersection(rules):
            return None
        pairs = [
            (pair[0], pair[1])
            for pair in noted
            if isinstance(pair, list) and len(pair) == 2 and all(isinstance(w, str) for w in pair)
        ]
        return WrittenBefore(tuple(pairs), text)

    # ---- asking ----------------------------------------------------------------------------------

    def _read_offers(self) -> dict[str, Any]:
        with contextlib.suppress(OSError, ValueError):
            kept = json.loads(self._path.read_text(encoding="utf-8"))
            if isinstance(kept, dict):
                return {str(folder): str(project) for folder, project in kept.items()}
        return {}

    def _write_offers(self, offers: Mapping[str, str]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        temporary = self._path.with_suffix(".tmp")
        with contextlib.suppress(OSError):
            handle = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(handle, "w", encoding="utf-8") as file:
                json.dump(dict(offers), file, ensure_ascii=False)
            os.replace(temporary, self._path)

    def _offer(self, project: Path) -> None:
        folder = str(folder_to_offer(project))
        with self._lock:
            offers = self._read_offers()
            if folder in offers:
                return
            offers[folder] = str(project)
            self._write_offers(dict(list(offers.items())[-OFFERS_KEPT:]))
            self.revision += 1
        LOG.info("Project names: a folder to ask about")  # never which
        self._asked()

    def status(self) -> dict[str, Any]:
        """What the window shows: the folder to ask about, those answered, and the words that are
        left as they are said."""

        config = self._config()
        folders = config.project_folders
        with self._lock:
            offers = self._read_offers()
        waiting = [
            {"folder": shown(folder), "project": shown(project), "name": Path(project).name}
            for folder, project in offers.items()
            if rule_for(Path(project), folders) is None
        ]
        return {
            "ok": True,
            "offers": waiting[-1:],  # one question at a time, the latest
            "folders": [
                {"folder": folder, "rule": rule}
                for folder, rule in sorted(folders.items(), key=lambda pair: pair[0].casefold())
                if rule in RULES
            ],
            "off": [
                {"heard": heard, "written": written}
                for heard, written in sorted(
                    config.project_words_off.items(), key=lambda pair: pair[0].casefold()
                )
            ],
            "projects": self.names.count(),
            "revision": self.revision,
        }

    def answer(self, folder: str, rule: str | None) -> None:
        """What the user says about a folder, saved (None: as if it had never been asked).

        What was read and isn't allowed any more is deleted. What the folder allows is read again
        now, at the user's click: where macOS asks about a folder, it asks while the window it was
        allowed in is still in front."""

        folder = folder.strip()
        path = Path(folder).expanduser()
        if not path.is_absolute() or "\n" in folder or len(folder) > 1000:
            raise ValueError("Not a folder: give its whole path")
        path = Path(os.path.normpath(path))
        if rule is not None and rule not in RULES:
            raise ValueError(f"Not a choice for a folder: {rule}")
        if rule in (NAMES, CODE) and (path == Path.home() or path == Path(path.anchor)):
            raise ValueError("Choose a folder inside your home folder, not all of it")
        if rule in (NAMES, CODE) and not path.is_dir():
            raise ValueError(f"There is no folder {shown(path)}")
        folders = {
            kept: value
            for kept, value in self._config().project_folders.items()
            if Path(kept).expanduser() != path
        }
        if rule is not None:
            folders[shown(path)] = rule
        save_project_folders(folders, was=self._config().project_folders)
        self._config().project_folders = folders
        self.names.keep(lambda root, code: self._rule_of(root) in ((CODE,) if code else RULES[:2]))
        with self._lock:
            offers = self._read_offers()
            project = offers.get(str(path))
            if rule is None and offers.pop(str(path), None):
                self._write_offers(offers)
            self.revision += 1
        if rule in (NAMES, CODE):
            start = Path(project) if project else path
            threading.Thread(
                target=self._read_quietly, args=(start,), name="talkies-project", daemon=True
            ).start()

    def _read_quietly(self, directory: Path) -> None:
        with contextlib.suppress(OSError):
            if IS_MACOS and asks_first(directory):
                os.listdir(directory)  # macOS's own question, answered once
            self.find(directory)

    def leave(self, heard: str, written: str | None) -> None:
        """ "Don't do this": ``heard`` is left as it is said from now on (None: written again)."""

        heard = " ".join(heard.split())
        if not heard or len(heard) > 300 or (written is not None and len(written) > 300):
            raise ValueError("Those words are too long, or there are none")
        off = {
            kept: value
            for kept, value in self._config().project_words_off.items()
            if kept.casefold() != heard.casefold()
        }
        if written is not None:
            off[heard] = " ".join(written.split())
        save_project_words_off(off, was=self._config().project_words_off)
        self._config().project_words_off = off
        with self._lock:
            self.revision += 1

    def clear(self) -> None:
        """Delete every name read so far. The folders allowed stay allowed."""

        self.names.clear()
        with self._lock:
            self.revision += 1

    def command(self, request: Mapping[str, Any]) -> dict[str, Any]:
        """A request from the window: what is there now, after what it asks to change."""

        do = request.get("do")
        if do == "folder":
            rule = request.get("rule")
            self.answer(str(request.get("folder") or ""), None if rule is None else str(rule))
        elif do == "leave":
            written = request.get("written")
            self.leave(str(request.get("heard") or ""), None if written is None else str(written))
        elif do == "clear":
            self.clear()
        elif do is not None:
            raise ValueError("Unknown request")
        return self.status()
