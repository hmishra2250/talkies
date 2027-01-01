"""One choice, "I dictate to coding agents" (Settings › Cleanup, and setup's assistants step).

It turns on three things that were each to be found by themselves: code said aloud written as
code, files as @ mentions, and long pastes kept readable. The first two go into a mode of their
own that applies in terminals, code editors and coding agents, so mail and chat stay as they
were. The third only ever concerns terminals (terminal_paste.py).

What was there before is kept in a file until it is undone, so Undo works after a restart too. It
puts back what this changed and nothing else: a mode the user has edited since is kept, and only
stops applying by itself.
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any

from . import modes
from .config import MODE_CUES, state_dir, write_private_file
from .modes import Mode

if TYPE_CHECKING:
    from pathlib import Path

    from .daemon import TalkiesService

LOG = logging.getLogger("talkies.daemon")

NAME = "Coding agents"
KIND = "code"  # modes.KINDS': terminals, code editors and coding agents
# What the mode has on. Mentions need the project's names, which one of the user's own modes may
# have off; which folders may be read is still asked (project_words.py).
SWITCHES = ("spoken_code", "file_mentions", "project_names")
READABLE = "readable_terminals"


class CodingChoice:
    def __init__(self, service: TalkiesService) -> None:
        self._service = service

    @property
    def _path(self) -> Path:
        return state_dir() / "coding-agents.json"

    def _before(self) -> dict[str, Any] | None:
        """What was there when it was turned on; None while it is off."""

        try:
            kept = json.loads(self._path.read_text("utf-8"))
        except (OSError, ValueError):
            return None
        return kept if isinstance(kept, dict) else None

    def _base(self) -> Mode:
        """The mode dictations into terminals and editors have now."""

        everything = self._service.modes.all().values()
        owner = next((mode for mode in everything if KIND in mode.kinds), None)
        return owner or self._service.modes.default

    def _missing(self) -> list[str]:
        """Which of the three are off there now."""

        config = self._service.config
        parts = self._base().parts(config)
        missing = [key for key in SWITCHES if not parts[key]]
        return missing if config.behavior.readable_terminals else [*missing, READABLE]

    def view(self) -> dict[str, Any]:
        """For the window: whether it is on, and what it changed or would change."""

        before, missing = self._before(), self._missing()
        if before is not None:
            lines = [str(line) for line in before.get("changed") or []]
            return {"ok": True, "on": True, "lines": lines, "whole": not missing}
        return {"ok": True, "on": False, "lines": self._lines(missing), "whole": not missing}

    def _lines(self, missing: list[str]) -> list[str]:
        lines = []
        if set(missing) & set(SWITCHES):
            base = self._base().name
            lines.append(
                f"A new mode, {self._name()}, for terminals, code editors and coding agents. "
                f"Otherwise it is as {base}, the mode those apps had"
            )
        if "spoken_code" in missing:
            lines.append("In that mode, “dash dash force” is written as --force")
        if {"file_mentions", "project_names"} & set(missing):
            lines.append(
                "In that mode, “at file auth provider” is written as @src/AuthProvider.tsx, "
                "in folders you allow"
            )
        if READABLE in missing:
            lines.append("In terminals, a long dictation is pasted in short pieces you can read")
        return lines

    def _name(self) -> str:
        everything = self._service.modes.all()
        name, number = NAME, 2
        while modes.find(name, everything):
            name, number = f"{NAME} {number}", number + 1
        return name

    def switch(self, on: bool) -> dict[str, Any]:
        """Turn it on, or put back what was there. The service's operation lock is held."""

        if on and self._before() is None:
            self._turn_on()
        elif not on and (before := self._before()) is not None:
            self._put_back(before)
            self._path.unlink(missing_ok=True)
        return self.view()

    def renamed(self, old: str, new: str) -> None:
        """A mode has another name: Undo goes on finding it. The new mode is then the user's own,
        as after any other edit."""

        before = self._before()
        if before is None or old == new:
            return
        ours = {
            key: new
            for key in ("mode", "owner")
            if str(before.get(key) or "").casefold() == " ".join(old.split()).casefold()
        }
        if ours:
            if "mode" in ours:
                before.pop("table", None)
            write_private_file(self._path, json.dumps({**before, **ours}) + "\n")

    def _turn_on(self) -> None:
        missing = self._missing()
        if not missing:
            return
        base = self._base()
        before: dict[str, Any] = {
            "changed": self._lines(missing),
            "readable": READABLE not in missing,
        }
        fields: dict[str, Any] = {}
        if set(missing) & set(SWITCHES):
            own = {"spoken_code", "file_mentions", *missing} & set(SWITCHES)
            fields = {**_copied(base), **dict.fromkeys(own, True), "kinds": [KIND]}
            before |= {"mode": self._name(), "owner": base.name if KIND in base.kinds else ""}
        # Kept first: whatever fails after this can be put back.
        write_private_file(self._path, json.dumps(before) + "\n")
        try:
            if fields:
                self._service.modes.update(before["mode"], fields, adding=True)
                before["table"] = self._service.config.modes[before["mode"]]
                write_private_file(self._path, json.dumps(before) + "\n")
            if READABLE in missing:
                self._service.set_option(READABLE, True)
        except Exception:
            self._put_back(before)
            self._path.unlink(missing_ok=True)
            raise

    def _put_back(self, before: dict[str, Any]) -> None:
        service = self._service
        name = str(before.get("mode") or "")
        mode = modes.find(name, service.modes.all()) if name else None
        if mode is not None:
            if service.config.modes.get(mode.name) == before.get("table"):
                service.modes.update(mode.name, None)
            elif KIND in mode.kinds:  # edited since: the user's own now, which only stops applying
                kinds = [kind for kind in mode.kinds if kind != KIND]
                service.modes.update(mode.name, {"kinds": kinds})
        # Also when the user has removed the new mode. Apps given to another mode since stay there.
        everything = service.modes.all()
        owner = modes.find(str(before.get("owner") or ""), everything)
        if owner is not None and not any(KIND in mode.kinds for mode in everything.values()):
            service.modes.update(owner.name, {"kinds": [*owner.kinds, KIND]})
        if before.get("readable") is False and service.config.behavior.readable_terminals:
            service.set_option(READABLE, False)


def _copied(mode: Mode) -> dict[str, Any]:
    """How ``mode`` writes, for a mode of its own: not where it applies, nor its shortcut."""

    return {
        "level": mode.level,
        **mode.switches,
        "instruction": mode.instruction,
        "writes": mode.writes,
        "speech_source": mode.speech_source,
        "local_model": mode.local_model,
        "language": mode.language,
        "dictionaries": list(mode.dictionaries),
        "personal_dictionary": mode.personal_dictionary,
        MODE_CUES: list(mode.cues),
    }
