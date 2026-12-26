"""Words and settings from another Talkies, taken in one by one (Your things).

The page reads "Words and settings.json" of a folder that takeout.py wrote and sends what is in
it. ``look`` says what would be new here, what is different here, and what is the same; ``bring``
adds what the user ticked. Nothing here is replaced unless that one was ticked, and what was
changed is said afterwards. Neither keeps anything between the two: ``bring`` looks again.

A setting only comes if it means the same on any computer and lets nothing more be heard, seen,
sent or deleted than before (SETTINGS). The rest are left as they are here, whatever the file says.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, replace
from typing import Any

from . import modes, templates, words
from .cleanup import CLEANUP_SWITCHES, CUSTOM, LEVEL_SWITCHES, level_of
from .config import (
    MODE_CHOICES,
    MODE_CUES,
    MODE_LISTS,
    MODE_SWITCHES,
    MODE_TEXTS,
    Config,
    option_values,
    switch_values,
)
from .importers import base, dictionary_file
from .text import CATEGORIES, STYLES

MAX_BYTES = 4_000_000
PARTS = (
    "words",
    "replacements",
    "snippets",
    "styles",
    "modes",
    "rewrites_by_app",
    "transforms",
    "settings",
    "write_up_templates",
    "dictionaries",
)
SETTINGS = (
    "fit_cursor",
    "readable_terminals",
    "paste_where",
    "look_over",
    "dictation_text",
    # Not context_awareness, the sixth of the cleanup's: it reads what is on the screen.
    "remove_fillers",
    "remove_verbal_tics",
    "backtrack",
    "spoken_lists",
    "spell_vocabulary",
    "press_enter_command",
    "return_finishes",
    "spoken_edits",
    "check_edits",
    "spoken_commands",
    "spoken_code",
    "spoken_numbers",
    "latin_hindi",
    "file_mentions",
    "sound_cues",
    "other_sound",
    "live_words",
    "finish_when_quiet",
    "open_live_panel",
    "typing_wpm",
    "app_aliases",
    "default_mode",
)
OTHER_COMPUTER = "another computer"  # where the Dictionary page says a word came from
MOST = 5000


class BringError(ValueError):
    """Why nothing can be taken from that file, as a sentence for the user."""


@dataclass(slots=True)
class _One:
    """One thing of the file that isn't the same here."""

    group: str
    name: str
    there: str  # as the other computer has it, to read
    here: str | None  # as it is here; None when there is none, or only what Talkies came with
    add: Callable[[], str | None]  # what else to say of it, once it is added
    note: str = ""

    @property
    def id(self) -> str:
        return f"{self.group}:{self.name.casefold()}"

    def shown(self) -> dict[str, Any]:
        out = {"id": self.id, "group": self.group, "name": self.name, "there": self.there}
        if self.here is not None:
            out["here"] = self.here
        return out | ({"note": self.note} if self.note else {})


class _Bring:
    def __init__(self, service: Any, given: object) -> None:
        if not isinstance(given, dict) or not any(given.get(part) for part in PARTS):
            raise BringError(
                "There is nothing for Talkies in that file. Choose “Words and settings.json”, "
                "in the folder the other Talkies wrote"
            )
        self._service, self._config, self._given = service, service.config, given
        self._came = Config()  # as Talkies comes, to know what was never chosen here
        self.same = 0
        self.left = base.Left()
        self.added: dict[str, str] = {}  # dictionary entries, saved together
        self.ones = [
            *self._words(),
            *self._snippets(),
            *self._dictionaries(),
            *self._modes(),
            *self._rewrites(),
        ]
        self.ones += [*self._transforms(), *self._templates(), *self._styles(), *self._settings()]
        del self.ones[MOST:]

    def _table(self, part: str) -> dict[str, Any]:
        table = self._given.get(part)
        return {str(k): v for k, v in table.items()} if isinstance(table, dict) else {}

    # ---- the dictionary ----

    def _words(self) -> Iterator[_One]:
        kept = base.Settings(self.left)
        given = {part: self._given[part] for part in PARTS[:3] if self._given.get(part)}
        if given:
            dictionary_file._from_json(given, kept)
        self._saved = kept
        here = {heard.casefold(): text for heard, text in self._config.replacements.items()}
        for heard, text in {**kept.words, **kept.replacements}.items():
            now = here.get(heard.casefold())
            if now == text:
                self.same += 1
                continue

            def add(heard: str = heard, text: str = text) -> None:
                self.added[heard] = text

            yield _One("words", heard, text, now, add)

    def _snippets(self) -> Iterator[_One]:
        here = {said.casefold(): text for said, text in self._config.snippets.items()}
        for said, text in self._saved.snippets.items():
            now = here.get(said.casefold())
            if now is not None and now.strip() == text.strip():
                self.same += 1
                continue

            def add(said: str = said, text: str = text) -> None:
                self._service.update_snippet(said, text)

            yield _One("snippets", said, text, now, add)

    def _listed(self, name: str) -> str | None:
        """The named dictionary here that ``name`` means, whatever its capitals."""

        tidy = " ".join(name.split())
        return next((key for key in self._config.dictionaries if _same(key, tidy)), None)

    def _dictionaries(self) -> Iterator[_One]:
        for given, entries in self._table("dictionaries").items():
            name = self._listed(given) or given
            if not isinstance(entries, dict):
                self.left.count("dictionary Talkies can’t read", "dictionaries Talkies can’t read")
                continue
            now = self._config.dictionaries.get(name)
            if entries == now:
                self.same += 1
                continue

            def add(name: str = name, entries: Any = entries) -> None:
                self._service.modes.dictionary(name, entries)

            def said(value: Any) -> str:
                return "\n".join(f"{heard} → {written}" for heard, written in value.items())

            yield _One(
                "dictionaries", name, said(entries), said(now) if now is not None else None, add
            )

    # ---- modes ----

    def _modes(self) -> Iterator[_One]:
        for given, table in self._table("modes").items():
            name = " ".join(given.split())
            if not name or len(name) > modes.MAX_NAME_CHARS or not isinstance(table, dict):
                self.left.count("mode Talkies can’t read", "modes Talkies can’t read")
                continue
            mode = modes.from_table(name, table)
            mode = replace(
                mode, dictionaries=tuple(self._listed(one) or one for one in mode.dictionaries)
            )
            saved = next(
                (key for key in self._config.modes if key.casefold() == name.casefold()), None
            )
            now = modes.from_table(saved, self._config.modes[saved]) if saved else None
            if mode.table() == (now.table() if now else {}) and (now or not mode.table()):
                self.same += 1
                continue

            def add(name: str = name, new: bool = now is None, mode: Any = mode) -> str | None:
                return self._add_mode(name, mode, new=new)

            there, before = _mode_line(mode), _mode_line(now) if now else None
            yield _One("modes", now.name if now else mode.name, there, before, add)

    def _add_mode(self, name: str, mode: Any, *, new: bool) -> str | None:
        """The mode as the file has it, without what another of the user's own here has already:
        an app or a shortcut given to this one would be taken from that one."""

        table = mode.table()
        built_in = modes.find(name, modes.BUILT_IN) is not None
        own = (*MODE_SWITCHES, *MODE_CHOICES, *MODE_TEXTS, MODE_CUES)
        keys = (
            (*MODE_LISTS, "dictionaries", "personal_dictionary")
            if built_in
            else (*MODE_LISTS, *own, "dictionaries", "personal_dictionary")
        )
        # What the file doesn't say is as in a mode that says nothing, not as it is here.
        plain = {"level": "settings", "writes": "", "instruction": "", "language": "", "key": ""}
        plain.update(speech_source="", local_model="")
        plain[MODE_CUES] = ""
        plain["dictionaries"] = []
        plain["personal_dictionary"] = True
        fields = {key: table.get(key, [] if key in MODE_LISTS else plain.get(key)) for key in keys}
        others = [
            other
            for other in modes.of(self._config).values()
            if other.name.casefold() != name.casefold()
        ]
        dropped = []
        for key in MODE_LISTS:
            taken = {str(one).casefold() for other in others for one in getattr(other, key)}
            fields[key] = [one for one in fields[key] or [] if str(one).casefold() not in taken]
            dropped += [str(one) for one in table.get(key, []) if str(one).casefold() in taken]
        said = [f"{', '.join(dropped)} stays with the mode that has it here"] if dropped else []
        # Its lists came before it, if they were to come: never one that isn't there.
        lists = {one: self._listed(one) for one in fields["dictionaries"] or []}
        fields["dictionaries"] = list(dict.fromkeys(here for here in lists.values() if here))
        if gone := [one for one, here in lists.items() if here is None]:
            word = "dictionaries" if len(gone) > 1 else "dictionary"
            aren = "aren’t" if len(gone) > 1 else "isn’t"
            said.append(f"it comes without its {word} {', '.join(gone)}, which {aren} here")
        shortcut = str(table.get("key") or "")
        fields.pop("key", None)
        # A switch the file doesn't name goes back to its level's (None says so).
        fields = {k: v for k, v in fields.items() if v is not None or k in MODE_SWITCHES}
        adding = new and not built_in
        self._service.modes.update(name, fields, adding=adding)
        if shortcut:
            try:
                self._service.modes.update(name, {"key": shortcut})
            except ValueError:
                said.append(f"its shortcut, {shortcut}, is in use here")
        return "; ".join(said) or None

    # ---- rewriting ----

    def _rewrites(self) -> Iterator[_One]:
        yield from self._instructions(
            "rewrites",
            self._table("rewrites_by_app"),
            self._config.transforms,
            lambda name, text, _new: self._service.update_transform(name, text),
        )

    def _transforms(self) -> Iterator[_One]:
        keys = self._config.transform_keys

        def add(name: str, text: str, new: bool) -> None:
            key = None if new else next((k for n, k in keys.items() if _same(n, name)), None)
            self._service.update_named_transform(name, text, key=key, adding=new)

        yield from self._instructions(
            "transforms", self._table("transforms"), self._config.named_transforms, add
        )

    def _instructions(
        self, group: str, given: dict[str, Any], here: dict[str, str], save: Any
    ) -> Iterator[_One]:
        for name, value in given.items():
            text = " ".join(str(value).split())
            name = " ".join(name.split())
            if not name or not text:
                continue
            now = next((one for key, one in here.items() if _same(key, name)), None)
            if now == text:
                self.same += 1
                continue

            def add(name: str = name, text: str = text, new: bool = now is None) -> None:
                save(name, text, new)

            yield _One(group, name, text, now, add)

    def _templates(self) -> Iterator[_One]:
        given = self._given.get("write_up_templates")
        here = {one.name.casefold(): one for one in templates.all_templates()}
        for one in given if isinstance(given, list) else []:
            if not isinstance(one, dict) or not str(one.get("name") or "").strip():
                continue
            name = " ".join(str(one["name"]).split())
            text = str(one.get("instructions") or "").strip()
            sections = [str(part) for part in one.get("sections") or [] if str(part).strip()]
            now = here.get(name.casefold())
            if now and (now.builtin or (now.instructions, list(now.sections)) == (text, sections)):
                self.same += 1
                continue

            def add(
                name: str = name,
                text: str = text,
                sections: list[str] = sections,
                id: str | None = now.id if now else None,
            ) -> None:
                templates.save(name=name, instructions=text, sections=sections, template_id=id)

            before = (now.instructions or ", ".join(now.sections)) if now else None
            yield _One("templates", name, text or ", ".join(sections), before, add)

    # ---- settings ----

    def _styles(self) -> Iterator[_One]:
        for name, style in self._table("styles").items():
            name = " ".join(name.split())
            if style not in STYLES or not name or len(name) > base.MAX_APP_NAME:
                continue
            now = next((v for k, v in self._config.styles.items() if _same(k, name)), None)
            if now == style:
                self.same += 1
                continue
            if now == self._came.styles.get(name):
                now = None

            def add(name: str = name, style: str = style) -> None:
                kind = name in CATEGORIES
                (self._service.set_style if kind else self._service.set_app_style)(name, style)

            yield _One("styles", name, str(style), now, add)

    def _settings(self) -> Iterator[_One]:
        given = self._table("settings")
        level = given.get("cleanup_level")
        here = _values(self._config)
        came = _values(self._came)
        # A level sets the switches of the cleanup by itself; only a cleanup of one's own has any.
        leveled = level in LEVEL_SWITCHES and level != CUSTOM
        for key in ("cleanup_level", *SETTINGS):
            value = given.get(key)
            if key == "cleanup_level" and not leveled:
                continue
            if key in CLEANUP_SWITCHES and (leveled or level != CUSTOM):
                continue
            if value is None or key not in here:
                continue
            if type(value) is not type(here[key]):
                self.left.count("setting Talkies can’t read", "settings Talkies can’t read")
                continue
            if value == here[key]:
                self.same += 1
                continue

            def add(key: str = key, value: Any = value) -> None:
                self._service.set_option(key, value)

            now = None if here[key] == came.get(key) else _said(here[key])
            yield _One("settings", key, _said(value), now, add)

    # ---- both ----

    def shown(self) -> dict[str, Any]:
        return {
            "ok": True,
            "items": [one.shown() for one in self.ones],
            "same": self.same,
            "left": self.left.lines(),
        }

    def bring(self, ids: Iterable[str]) -> dict[str, Any]:
        wanted = set(ids)
        done: list[dict[str, Any]] = []
        refused: list[dict[str, Any]] = []
        entries: list[_One] = []
        for one in self.ones:
            if one.id not in wanted:
                continue
            try:
                note = one.add()
            except (ValueError, OSError) as exc:
                refused.append({**one.shown(), "note": str(exc)})
                continue
            if one.group == "words":
                entries.append(one)
            else:
                done.append({**one.shown(), **({"note": note} if note else {})})
        if self.added:
            try:
                self._service.add_replacements(self.added)
                words.remember(self.added, OTHER_COMPUTER, self._config.replacements)
                done = [*(one.shown() for one in entries), *done]
            except (ValueError, OSError) as exc:
                refused += [{**one.shown(), "note": str(exc)} for one in entries]
        return {"ok": True, "done": done, "refused": refused}


def _same(one: str, other: str) -> bool:
    return one.casefold() == other.casefold()


def _values(config: Any) -> dict[str, Any]:
    return {
        **switch_values(config),
        **option_values(config),
        "cleanup_level": level_of(config.behavior),
    }


def _said(value: object) -> str:
    return ("on" if value else "off") if isinstance(value, bool) else str(value)


def _mode_line(mode: Any) -> str:
    """A mode in a line: what it does, then where."""

    table = mode.table()
    parts = [str(table.get("instruction") or "")]
    if level := table.get("level"):
        parts.append(f"cleanup: {level}")
    if mode.speech_source:
        parts.append("meeting speech model")
    if mode.local_model:
        parts.append(f"local writing model {mode.local_model}")
    if lists := table.get("dictionaries"):
        parts.append("dictionaries: " + ", ".join(lists))
    if table.get("personal_dictionary") is False:
        parts.append("without personal dictionary")
    where = [*table.get("apps", []), *table.get("kinds", [])]
    if where:
        parts.append(f"in {', '.join(map(str, where))}")
    if hosts := table.get("sites"):
        parts.append(f"on {', '.join(hosts)} (allows reading the browser address)")
    if key := table.get("key"):
        parts.append(f"shortcut {key}")
    return " · ".join(part for part in parts if part) or "As it comes"


def look(service: Any, given: object) -> dict[str, Any]:
    return _Bring(service, given).shown()


def bring(service: Any, given: object, ids: object) -> dict[str, Any]:
    if not isinstance(ids, list) or not ids:
        raise BringError("Tick what to bring in")
    return _Bring(service, given).bring(str(one) for one in ids)
