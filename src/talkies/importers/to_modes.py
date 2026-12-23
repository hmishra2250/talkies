"""An app's modes, as modes of Talkies' own (modes.py).

One brought over waits to be picked: it has no shortcut, is never the default, and is used by
itself in its apps only if the user asks for that as well. A prompt comes whole or not at all,
since half of one can say something else.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Sequence
from dataclasses import dataclass, field, replace
from types import SimpleNamespace
from typing import Any

from .. import modes
from ..config import save_modes, save_setting
from .base import Left, short

# What the preview says beside them. A prompt is the one thing an import brings that can later
# send words anywhere.
WAITS = "Each waits until you pick it"
SENDS = (
    "Nothing is sent until you use one. A prompt is then run by the model in Settings, Edit "
    "text with: with Claude Code or Codex, your words leave this computer"
)
BY_ITSELF = "Dictating in one then uses its mode without asking, prompt included"


@dataclass(frozen=True, slots=True)
class Draft:
    """A mode as an app has it, said in the fields Talkies' modes have."""

    id: str  # the app's own, to know it by the next time
    name: str
    fields: dict[str, Any]
    apps: tuple[str, ...] = ()
    stays: tuple[str, ...] = ()  # what of it Talkies has nothing for
    unfilled: tuple[str, ...] = ()  # what its prompt uses beside the dictation, all it gets here


@dataclass(frozen=True, slots=True)
class Ready:
    """A mode Talkies would accept: what to add it with, and its line in config.toml then."""

    id: str
    name: str
    fields: dict[str, Any]
    table: dict[str, Any] = field(default_factory=dict)
    unfilled: tuple[str, ...] = ()

    @property
    def apps(self) -> list[str]:
        return list(self.table.get("apps", ()))

    def without_apps(self) -> Ready:
        def rest(values: dict[str, Any]) -> dict[str, Any]:
            return {key: value for key, value in values.items() if key != "apps"}

        return replace(self, fields=rest(self.fields), table=rest(self.table))


def fit(
    drafts: Iterable[Draft], saved: dict[str, dict[str, Any]], app: str, left: Left
) -> list[Ready]:
    """These modes beside the user's own (``saved``), added one at a time to a copy, so that names,
    lengths and the room there is are settled before any is saved. What can't come goes in
    ``left``, with why."""

    out: list[Ready] = []
    for draft in drafts:
        if len(saved) >= modes.MAX_MODES:
            past = f"past the {modes.MAX_MODES} of your own that Talkies keeps"
            left.count(f"mode {past}", f"modes {past}")
            continue
        name = _free_name(draft.name, saved, app)
        # An app has one mode. One of the user's keeps it: Remove couldn't give it back.
        now = modes.of(SimpleNamespace(modes=saved))
        apps = [one for one in draft.apps if modes.for_app(one, now) is None]
        fields = draft.fields | ({"apps": apps} if apps else {})
        try:
            saved, mode = modes.changed(saved, name, fields, adding=True)
        except ValueError as exc:
            why = str(exc)
            left.name(f"Mode “{short(draft.name, 60)}”: {why[:1].lower()}{why[1:]}")
            continue
        out.append(Ready(draft.id, mode.name, fields, saved[mode.name], draft.unfilled))
        stays = list(draft.stays)
        if len(apps) < len(draft.apps):
            theirs = [one for one in draft.apps if one not in apps]
            have = "has" if len(theirs) == 1 else "have"
            listed = short(", ".join(theirs), 90)
            stays.append(f"switching on in {listed}, which {have} a mode already")
        if stays:
            left.name(f"Mode “{short(draft.name, 60)}”: {', '.join(stays)}")
        if draft.unfilled:
            uses = _listed(draft.unfilled, "and")
            left.name(
                f"Mode “{short(draft.name, 60)}” can come over as it is, but its prompt uses "
                f"{uses}, which Talkies doesn’t fill in"
            )
    return out


def note(ready: Sequence[Ready]) -> str:
    """What the preview says beside these modes."""

    if not any(mode.fields.get("instruction") for mode in ready):
        return WAITS
    lacking = [mode for mode in ready if mode.unfilled]
    if not lacking:
        return SENDS
    parts = _listed(list(dict.fromkeys(part for mode in lacking for part in mode.unfilled)), "or")
    who = (
        f"{len(lacking)} prompts use" if lacking[1:] else f"The prompt of “{lacking[0].name}” uses"
    )
    return f"{SENDS}. {who} {parts}, which Talkies doesn’t fill in"


def _listed(parts: Sequence[str], last: str) -> str:
    return f" {last} ".join(filter(None, (", ".join(parts[:-1]), parts[-1])))


def _free_name(name: str, saved: Collection[str], app: str) -> str:
    """``name`` if no mode has it, else with the app's after it, and a number if need be."""

    taken = {one.casefold() for one in (*saved, *modes.BUILT_IN)}
    wanted, number = short(name, modes.MAX_NAME_CHARS), 1
    while wanted.casefold() in taken:
        end = f" ({app})" if number == 1 else f" ({app} {number})"
        wanted = short(name, modes.MAX_NAME_CHARS - len(end)) + end
        number += 1
    return wanted


def updater(config: Any) -> Callable[..., Any]:
    """ServiceModes.update, for when no service is running: there are then no shortcuts to
    listen for and nothing is picked, which leaves the file and the default."""

    def update(name: str, fields: dict[str, Any] | None, *, adding: bool = False) -> None:
        tables, _mode = modes.changed(config.modes, name, fields, adding=adding)
        save_modes(tables)
        config.modes = tables
        if fields is None and config.behavior.default_mode.casefold() == name.casefold():
            save_setting("behavior", "default_mode", modes.EVERYDAY)
            config.behavior.default_mode = modes.EVERYDAY

    return update
