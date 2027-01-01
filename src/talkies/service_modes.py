"""The service's modes (modes.py says what one is and which applies): the one picked for the next
dictation, the user's changes to them, their shortcuts, and how the window and the terminal
show them."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from . import command_key, languages, modes, nano, sites, speech_model
from .cleanup import CleanupProfile
from .config import MODE_TEXTS, save_dictionaries, save_modes
from .modes import Chosen, Mode
from .platform import settings_page, tilde
from .transforms import guess

if TYPE_CHECKING:
    from .daemon import TalkiesService

LOG = logging.getLogger("talkies.daemon")

# A mode's shortcut among the listener's others, which are transforms by name.
KEY_PREFIX = "mode:"

# Said once by the page, cleaned by each mode as a dictation would be: a filler, a word said
# twice, a correction and a spoken mark. Exact leaves out the filler alone.
EXAMPLE = "Um, can we we move the review to Friday, actually Monday question mark"


class ServiceModes:
    def __init__(self, service: TalkiesService) -> None:
        self._service = service
        # Picked by hand for the next dictation. Memory only: a pick is about now.
        self.picked = ""
        for name, table in service.config.modes.items():
            if wrong := modes.trouble(name, table):
                LOG.warning("Mode %s: %s", name, wrong)

    def all(self) -> dict[str, Mode]:
        return modes.of(self._service.config)

    @property
    def default(self) -> Mode:
        name = self._service.config.behavior.default_mode
        return modes.find(name, self.all()) or modes.BUILT_IN[modes.EVERYDAY]

    def find(self, name: object) -> Mode:
        found = modes.find(str(name or ""), self.all())
        if found is None:
            raise ValueError(f"No mode called {name}")
        return found

    # ---- a dictation -------------------------------------------------------------------------

    def choose(
        self,
        app: str | None,
        held: str | None,
        *,
        answering: bool = False,
        target: str | None = None,
    ) -> Chosen:
        """The mode of the dictation starting now, into ``app``, with the shortcut of the mode
        ``held`` if one is. One ``answering`` a coding agent's question (questions.py) isn't the
        dictation a mode was picked for: the pick waits for that."""

        everything = self.all()
        # No browser read unless a user added a site and no explicit mode already wins.
        picked = "" if answering else self.picked
        host = ""
        if (
            not answering
            and not modes.find(held, everything)
            and not modes.find(picked, everything)
            and any(mode.sites for mode in everything.values())
        ):
            host = sites.front_host(target)
        chosen = modes.choose(
            everything,
            held=held or "",
            picked=picked,
            host=host,
            app=app,
            default=self._service.config.behavior.default_mode,
        )
        if chosen.mode.dictionaries or not chosen.mode.personal_dictionary:
            return replace(
                chosen, words=dict(chosen.mode.profile(self._service.config).replacements)
            )
        return chosen

    def used(self, chosen: Chosen | None) -> None:
        """A dictation in this mode is being recorded: a pick was for this one."""

        if chosen is not None and chosen.why == "picked":
            self.picked = ""

    def give_back(self, chosen: Chosen | None) -> None:
        """The dictation a mode was picked for came to nothing (cancelled, let go at once,
        turned into a note): the pick is for the next one, unless another was made since."""

        if chosen is not None and chosen.why == "picked" and not self.picked:
            self.picked = chosen.mode.name

    def label(self, chosen: Chosen | None) -> str:
        """The mode's name for the pill; "" for the default, which needs no saying."""

        if chosen is None or chosen.mode.name == self.default.name:
            return ""
        return chosen.mode.name

    # ---- the user's changes ------------------------------------------------------------------

    def pick(
        self,
        name: object,
        *,
        publish: Callable[[dict[str, Any]], None],
        again_clears: bool = False,
    ) -> dict[str, Any]:
        """Use a mode for the next dictation; "" for whichever applies by itself. Its shortcut
        tapped a second time (``again_clears``) takes the pick back."""

        wanted = self.find(name).name if str(name or "").strip() else ""
        self.picked = "" if again_clears and wanted == self.picked else wanted
        if self._service.active is None:
            detail = "For your next dictation" if self.picked else ""
            message = self.picked or "No mode picked"
            publish({"kind": "quiet", "message": message, "detail": detail})
        return {"ok": True, "next": self.picked}

    def update(
        self,
        name: str,
        fields: dict[str, Any] | None,
        *,
        previous: str = "",
        adding: bool = False,
        add_kind: str = "",
        remove_kind: str = "",
    ) -> dict[str, Any]:
        """Add, change, rename or (``fields`` None) remove a mode, and save it. A dictation under
        way keeps the mode it started with, as it was."""

        config = self._service.config
        kind = add_kind or remove_kind
        if kind:
            # handle() holds the operation lock across this check and save. A suggestion and
            # its Undo change only this category, preserving concurrent app and mode edits.
            if (
                kind not in modes.KINDS
                or (add_kind and remove_kind)
                or fields is None
                or fields
                or previous
                or adding
            ):
                raise ValueError("Change one app category at a time")
            current = self.find(name)
            if add_kind:
                owner = next((m for m in self.all().values() if kind in m.kinds), None)
                if owner is not None:
                    raise ValueError(
                        f"{owner.name} is already used for {kind}. Reload Modes to see the rule."
                    )
                kinds = (*current.kinds, kind)
            else:
                if kind not in current.kinds:
                    raise ValueError("This app rule has changed. Reload Modes to see it.")
                kinds = tuple(value for value in current.kinds if value != kind)
            fields = {"kinds": list(kinds)}
        tables, mode = modes.changed(config.modes, name, fields, previous=previous, adding=adding)
        old = " ".join((previous or name).split()).casefold()
        if mode is not None and fields and fields.get("key"):
            taken = self.keys(config.transform_keys, but=old)
            key = self._service._transform_key(mode.key, others=taken)
            tables[mode.name]["key"] = key
        save_modes(tables, was=config.modes)
        config.modes = tables
        new = mode.name if mode else ""
        if self.picked.casefold() == old:
            self.picked = new
        if previous and new:
            self._service.coding.renamed(previous, new)
        if config.behavior.default_mode.casefold() == old and config.behavior.default_mode != new:
            self._service.set_option("default_mode", new or modes.EVERYDAY)
        self._service._apply_transform_keys()
        return {"ok": True, "name": new}

    def dictionary(
        self,
        name: object,
        entries: object,
        *,
        previous: str = "",
        adding: bool = False,
        was: object = None,
    ) -> dict[str, Any]:
        """Add, change, rename (from ``previous``) or (``entries`` None) remove one named
        dictionary; the modes that use it follow. A new one (``adding``) never replaces one that
        is there, and one that isn't as it ``was`` when it was opened is left alone."""

        name = " ".join(str(name or "").split())
        if not name or len(name) > modes.MAX_NAME_CHARS:
            raise ValueError("A dictionary name must be 1–40 characters")
        config = self._service.config
        there = next((k for k in config.dictionaries if k.casefold() == name.casefold()), None)
        old = previous or name
        if there is not None and (adding or there != old) and entries is not None:
            raise ValueError(f"There is already a dictionary called {there}")
        if old not in config.dictionaries and (previous or entries is None or was is not None):
            raise ValueError(f"There is no dictionary called {old} now")
        if was is not None and config.dictionaries[old] != was:
            raise ValueError(f"{old} has changed since, so it was left as it is")
        if entries is None:
            values = {key: kept for key, kept in config.dictionaries.items() if key != old}
        else:
            if old not in config.dictionaries and len(config.dictionaries) >= 50:
                raise ValueError("Talkies keeps up to 50 named dictionaries")
            clean = _entries(entries)
            # In its place, so a renamed one doesn't change which comes first.
            values = {
                (name if key == old else key): kept for key, kept in config.dictionaries.items()
            }
            values[name] = clean
        tables = config.modes
        if entries is None or name != old:
            tables = _with_dictionary(tables, old, name if entries is not None else "")
        change = self._service.shared_words.dictionary_change
        with change(old, name if entries is not None else "") as shared:
            save_dictionaries(
                values,
                was=config.dictionaries,
                modes=tables if tables != config.modes else None,
                modes_were=config.modes,
                renamed=(old, name) if entries is not None and name != old else None,
            )
            config.dictionaries, config.modes = values, tables
        if not shared:
            return {"ok": True}
        # Nobody else would say so: those who follow the file go on with what is in it.
        file = tilde(shared)
        return {"ok": True, "unshared": file, "message": f"{file} no longer gets its words"}

    # ---- shortcuts ---------------------------------------------------------------------------

    def keys(self, transforms: dict[str, str], *, but: str = "", own: str = "") -> dict[str, str]:
        """What has each shortcut besides the mode ``but``, or the setting ``own`` that is one:
        ``transforms``, the modes, Command Mode and Read aloud."""

        taken = dict(transforms)
        for mode in self.all().values():
            if mode.key and mode.name.casefold() != but:
                taken[mode.name if mode.name not in taken else f"{mode.name} (mode)"] = mode.key
        config = self._service.config
        if own != "command_key" and (key := config.behavior.command_key):
            name = command_key.NAME
            taken[name if name not in taken else f"{name} (Talkies)"] = key
        reads = "" if own == "read_key" else config.behavior.read_key
        # One that had this key before keeps it: Read aloud then has none.
        if reads and reads not in {*config.transform_keys.values(), *taken.values()}:
            taken["Read aloud"] = reads
        return taken

    def shortcuts(self, transforms: dict[str, str]) -> dict[str, str]:
        """The modes' shortcuts for the listener, checked as Settings checks them (config.toml
        may have anything), those a transform or another mode has already left out."""

        accepted: dict[str, str] = {}
        for mode in self.all().values():
            if not mode.key:
                continue
            try:
                key = self._service._transform_key(mode.key, others={**transforms, **accepted})
            except ValueError as exc:
                LOG.warning("Mode %s: shortcut %s not used: %s", mode.name, mode.key, exc)
                continue
            accepted[mode.name] = key
        return {KEY_PREFIX + name: key for name, key in accepted.items()}

    # ---- the window and the terminal ----------------------------------------------------------

    def view(self, example: str = EXAMPLE) -> dict[str, Any]:
        """Every mode as the Modes page and ``talkies mode`` show it."""

        service = self._service
        config = service.config
        told, heard = self._languages(service._model_name)
        alternate = nano.meetings_model(config.transcription)
        meeting, note = self._languages(alternate) if alternate else (told, heard)
        return {
            "ok": True,
            "order": modes.ORDER,
            "with_a_transform": modes.WITH_A_TRANSFORM,
            "default": self.default.name,
            "next": self.picked,
            "kinds": list(modes.KINDS),
            "kind_changes": True,
            "limits": {"name": modes.MAX_NAME_CHARS, **MODE_TEXTS},
            # The languages this speech model can be told, or why it isn't told one.
            "languages": told,
            "language_note": heard,
            "meeting_languages": meeting,
            "meeting_language_note": note,
            "example": example,
            # Lists of cue words to begin from (cues.py).
            "dictionaries": dict(config.dictionaries),
            "cue_lists": [{"name": k, "cues": list(v)} for k, v in modes.CUE_LISTS.items()],
            "modes": [self._shown(mode, config, example) for mode in self.all().values()],
        }

    def _shown(self, mode: Mode, config: Any, example: str = EXAMPLE) -> dict[str, Any]:
        profile = mode.profile(config)
        return {
            "name": mode.name,
            "built_in": mode.built_in,
            "level": mode.level,
            "switches": mode.parts(config),
            # As its level has them, and those the mode says for itself.
            "base": replace(mode, switches={}).parts(config),
            "own": dict(mode.switches),
            "instruction": mode.instruction,
            # What its rewrite writes: the user's choice, if any, and what Talkies goes by without.
            "writes": mode.writes,
            "guess": guess(mode.instruction) if mode.instruction else "",
            "language": mode.language,
            "language_name": languages.name(mode.language) if mode.language else "",
            "speech_source": mode.speech_source,
            "local_model": mode.local_model,
            "apps": list(mode.apps),
            "kinds": list(mode.kinds),
            "sites": list(mode.sites),
            "key": mode.key,
            "cues": list(mode.cues),
            "dictionaries": list(mode.dictionaries),
            "personal_dictionary": mode.personal_dictionary,
            "trouble": " ".join(
                filter(
                    None,
                    (
                        modes.trouble(mode.name, config.modes.get(mode.name, {})),
                        self._not_here(mode),
                    ),
                )
            ),
            # What the cleanup makes of the example, before any model has it.
            "after": self._service._cleaned(example, profile, app_name=None),
            "model": _model_part(profile),
            # The apps whose own rewrite in Settings (Rewrite by app) applies in this mode.
            "rewrites": sorted(profile.transforms, key=str.casefold),
        }

    def _not_here(self, mode: Mode) -> str:
        """What the mode asks for that this computer doesn't have, and what happens instead."""

        service, said = self._service, []
        if mode.speech_source == "meeting":
            chosen = nano.meetings_model(service.config.transcription)
            if not chosen:
                said.append(
                    "Meetings have no speech model of their own, so this mode uses dictation’s."
                )
            elif problem := service._meeting_problem(chosen):
                if service._nano_dictation():
                    said.append(
                        f"{problem}. This mode needs a local meeting model. "
                        f"Download one in {settings_page()}."
                    )
                else:
                    said.append(f"{problem}, so this mode uses dictation’s speech model.")
        # Asked only for a mode that names a model, and where editing stays on this computer.
        asked = mode.local_model and not service._cloud_choice()[0]
        if asked and (problem := service.no_such_editor(mode.local_model)):
            said.append(f"{problem}, so nothing is rewritten in this mode.")
        return " ".join(said)

    def _languages(self, name: str) -> tuple[list[dict[str, str]], str]:
        if not speech_model.takes_language(name):
            label = speech_model.version_label(name)
            return [], f"{label} isn’t told a language, so modes don’t set one"
        codes = [code for code in languages.NAMES if speech_model.model_speaks(name, code)]
        return [
            {"code": c, "name": languages.name(c)} for c in sorted(codes, key=languages.name)
        ], ""


def _entries(given: object) -> dict[str, str]:
    """A dictionary's entries as they are kept; ValueError says, for the user, what can't be."""

    if not isinstance(given, dict) or len(given) > 1000:
        raise ValueError("A dictionary has up to 1,000 entries")
    clean: dict[str, str] = {}
    for heard, written in given.items():
        if not isinstance(heard, str) or not isinstance(written, str):
            raise ValueError("Dictionary entries are text")
        heard, written = heard.strip(), written.strip()
        if not heard or len(heard) > 200 or len(written) > 500:
            raise ValueError(
                "An entry needs words to find, up to 200 characters, and up to 500 to write"
            )
        if any(k.casefold() == heard.casefold() for k in clean):
            raise ValueError("A dictionary has the same spoken words twice")
        clean[heard] = written
    return clean


def _with_dictionary(
    tables: dict[str, dict[str, Any]], old: str, new: str
) -> dict[str, dict[str, Any]]:
    """The [modes] table with the dictionary ``old`` called ``new``, or ("") in no mode's list."""

    out = {}
    for name, table in tables.items():
        lists = table.get("dictionaries")
        if isinstance(lists, list) and old in lists:
            kept = [new if one == old else one for one in lists if new or one != old]
            table = {**table, "dictionaries": kept}
            if not kept:
                del table["dictionaries"]
            if not table and modes.find(name, modes.BUILT_IN):
                continue  # as it comes: nothing to say
        out[name] = table
    return out


def _model_part(profile: CleanupProfile) -> str:
    """What a model does after the cleanup shown: "rewrite", "polish" or nothing."""

    if profile.rewrite:
        return "rewrite" if len(profile.rewrite[1]) <= modes.MAX_INSTRUCTION_CHARS else ""
    return "polish" if profile.polish else ""
