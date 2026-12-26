"""Modes: ways to dictate, each with a name, and the one place that says which applies.

Superwhisper's modes are its best-liked idea and setting them up its most disliked part. Three
come ready here, and nobody has to open this page of the window:

- **Everyday** is the cleanup, styles and rewrites chosen in Settings, exactly as before modes.
- **Exact** writes the words as spoken but for "um" and "uh" (cleanup.EXACT): no other filler taken
  out, no correction applied, no style, snippet, rewrite or model. A spoken mark ("comma") is
  still written as the mark, and the user's own dictionary still corrects what was misheard.
- **Polished** is the Polished cleanup level for one dictation.

The user can copy one and change the copy. A mode is one line of ``[modes]`` in config.toml and
holds only what it says itself; the rest is Settings'. A built-in mode's line says only where it
applies (its apps and its shortcut), and without one it applies when picked. None is set for any
app to begin with, terminals included: what Everyday takes out there is nearly always clutter.

Which mode a dictation has is decided once, by ``choose``, as its key goes down, and kept on the
recording: changing apps while speaking doesn't change it. finishing.py turns it into the
``CleanupProfile`` its stages read, and History keeps it, so Transcribe again cleans the same way.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from . import languages, sites
from .cleanup import EXACT as EXACT_FIELDS
from .cleanup import LEVEL_SWITCHES, CleanupProfile
from .config import MODE_CHOICES, MODE_CUES, MODE_LISTS, MODE_SWITCHES, MODE_TEXTS, TEXTS
from .injector import TERMINAL_APPS, TERMINAL_WINDOW_CLASSES
from .platform import settings_page
from .text import APP_CATEGORIES
from .wayland import WAYLAND_TERMINALS

EVERYDAY, EXACT, POLISHED = "Everyday", "Exact", "Polished"
MAX_NAME_CHARS = TEXTS["default_mode"]
MAX_INSTRUCTION_CHARS = MODE_TEXTS["instruction"]
TOO_LONG = "The mode’s rewrite is too long"  # the pill's, and History's
MAX_MODES = 30
MAX_APPS = 50

# Cue words, shown one at a time on the pill while a hands-free dictation runs (cues.py).
FEWEST_CUES, MOST_CUES = 2, 6
MAX_CUE_CHARS = 24  # each: a heading, and the pill has one line for two of them
# Lists to begin from. No mode has one until it is chosen.
CUE_LISTS: dict[str, tuple[str, ...]] = {
    "For an agent": ("Goal", "What I see", "Leave alone", "Done when"),
    "A bug": ("What I did", "What happened", "What I expected"),
    "An update": ("Done", "Next", "Stuck"),
}

# The order ``choose`` follows, as the window and the guide say it.
ORDER = (
    "Talkies uses the mode whose shortcut you hold, then the one you picked for the next "
    "dictation, then the one for the website, then the app in front, then your default."
)
# A transform's shortcut held while dictating, whatever the mode (daemon._rewrite_for_app).
WITH_A_TRANSFORM = (
    "A transform’s shortcut works in every mode: the mode cleans what you said, then the "
    "transform rewrites it in place of the mode’s own rewrite."
)

# The kinds of app a mode may apply in: Style by app's, by the same names. Every
# terminal Talkies knows counts as "code" here, though Style by app lists fewer (adding them
# there would change how existing dictations read).
KINDS = ("messages", "email", "code")
_KIND_APPS: dict[str, frozenset[str]] = {
    kind: frozenset(
        name.casefold()
        for name in (
            *APP_CATEGORIES[kind],
            *(
                (*TERMINAL_APPS, *TERMINAL_WINDOW_CLASSES, *WAYLAND_TERMINALS)
                if kind == "code"
                else ()
            ),
        )
    )
    for kind in KINDS
}


@dataclass(frozen=True, slots=True)
class Mode:
    """One mode, as the user has it. What it doesn't say is as in Settings."""

    name: str
    # "settings": the cleanup chosen there; "exact": as spoken; or a cleanup level (cleanup.py).
    level: str = "settings"
    switches: Mapping[str, bool] = field(default_factory=dict)  # MODE_SWITCHES, over the level's
    instruction: str = ""  # its own rewrite, by the model Settings edits text with
    # What that writes, where the user chose: "edit" or "new". "": as the instruction reads, which
    # is never saved, so that a better guess reaches everyone who hasn't chosen (transforms.guess).
    writes: str = ""
    speech_source: str = ""  # "meeting" uses the second engine already managed by the daemon
    local_model: str = ""  # override only the model name, never where the text is sent
    language: str = ""  # for a speech model that is told one (transcriber.in_language)
    apps: tuple[str, ...] = ()  # where it applies by itself, by name
    kinds: tuple[str, ...] = ()  # and by kind of app (KINDS)
    sites: tuple[str, ...] = ()  # exact hostnames; adding one allows reading the browser address
    key: str = ""  # its shortcut: held, a dictation in it; tapped, it is picked for the next
    dictionaries: tuple[str, ...] = ()
    personal_dictionary: bool = True
    cues: tuple[str, ...] = ()  # what to speak through, hands-free (cues.py)

    @property
    def built_in(self) -> bool:
        return self.name in BUILT_IN

    def profile(self, config: Any) -> CleanupProfile:
        """How a dictation in this mode is cleaned, with the dictionary, snippets and styles as
        Settings has them now."""

        settings = CleanupProfile.from_config(config, "dictation")
        if self.level == "exact":
            profile = replace(settings, **_exactly(settings))
        elif self.level in LEVEL_SWITCHES:
            level = LEVEL_SWITCHES[self.level]
            profile = replace(settings, **level, polish=self.level == "polished")
        else:
            profile = settings
        own: dict[str, Any] = dict(self.switches)
        replacements = (
            {k.casefold(): (k, v) for k, v in settings.replacements.items()}
            if self.personal_dictionary
            else {}
        )
        for name in self.dictionaries:
            # A client spelling overrides a personal spelling, including capitalization.
            replacements.update(
                {
                    heard.casefold(): (heard, written)
                    for heard, written in config.dictionaries.get(name, {}).items()
                }
            )
        own["replacements"] = dict(replacements.values())
        if "snippets" in own:
            own["snippets"] = settings.snippets if own["snippets"] else {}
        if "styles" in own:
            own["styles"] = settings.styles if own["styles"] else None
        if self.local_model:
            own["local_model"] = self.local_model
        if self.language:
            own["language"] = self.language
        if self.instruction:
            # One rewrite at most: its own, not the app's in Settings nor Polished's.
            own.update(rewrite=(self.name, self.instruction), transforms={}, polish=False)
            own["writes"] = self.writes
        return replace(profile, **own) if own else profile

    def parts(self, config: Any) -> dict[str, bool]:
        """Each of MODE_SWITCHES as it is in this mode, its level and Settings counted."""

        profile = self.profile(config)
        whole = {
            "snippets": self.switches.get("snippets", self.level != "exact"),
            "styles": profile.styles is not None,
        }
        return {key: whole.get(key, bool(getattr(profile, key))) for key in MODE_SWITCHES}

    def table(self) -> dict[str, Any]:
        """Its line in config.toml: what differs from a mode that says nothing."""

        said: dict[str, Any] = {}
        if not self.built_in:
            said["level"] = self.level
            said.update({key: self.switches[key] for key in MODE_SWITCHES if key in self.switches})
            said.update({key: value for key in MODE_TEXTS if (value := getattr(self, key))})
            if self.speech_source:
                said["speech_source"] = self.speech_source
            if self.writes and self.instruction:
                said["writes"] = self.writes
            if self.cues:
                said[MODE_CUES] = list(self.cues)
        elif self.key:
            said["key"] = self.key
        if self.dictionaries:
            said["dictionaries"] = list(self.dictionaries)
        if not self.personal_dictionary:
            said["personal_dictionary"] = False
        if self.apps:
            said["apps"] = list(self.apps)
        if self.kinds:
            said["kinds"] = list(self.kinds)
        if self.sites:
            said["sites"] = list(self.sites)
        return said


def _exactly(settings: CleanupProfile) -> dict[str, Any]:
    """What Exact changes of Settings' profile: cleanup.EXACT. Spoken marks, numbers as digits
    and the dictionary's spelling, which are on to begin with, stay off for a user who has them
    off. Code said aloud is off to begin with, and on here whatever Settings says."""

    on_to_begin_with = ("spoken_commands", "spoken_numbers", "spell_vocabulary")
    return EXACT_FIELDS | {key: getattr(settings, key) for key in on_to_begin_with}


BUILT_IN: dict[str, Mode] = {
    EVERYDAY: Mode(EVERYDAY),
    EXACT: Mode(EXACT, level="exact"),
    POLISHED: Mode(POLISHED, level="polished"),
}


# ---- which one ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Chosen:
    """The mode of one dictation, and what chose it: "shortcut", "picked", "app" or "default"."""

    mode: Mode
    why: str = "default"
    words: Mapping[str, str] | None = None  # the chosen sets, fixed when the key goes down


def choose(
    modes: Mapping[str, Mode],
    *,
    held: str = "",
    picked: str = "",
    app: str | None = None,
    host: str = "",
    default: str = "",
) -> Chosen:
    """The mode of a dictation starting now. The whole of the choosing order is here (and in
    ORDER, in words): the shortcut held, then the mode picked by hand for the next dictation,
    then the app in front, then the default. A name that is no mode's is passed over."""

    for why, mode in (
        ("shortcut", find(held, modes)),
        ("picked", find(picked, modes)),
        ("site", for_site(host, modes)),
        ("app", for_app(app, modes)),
        ("default", find(default, modes)),
    ):
        if mode is not None:
            return Chosen(mode, why)
    return Chosen(BUILT_IN[EVERYDAY])


def find(name: str | None, modes: Mapping[str, Mode]) -> Mode | None:
    """The mode called ``name``, in any case."""

    wanted = _tidy(name).casefold()
    return next((mode for key, mode in modes.items() if wanted and key.casefold() == wanted), None)


def for_app(app: str | None, modes: Mapping[str, Mode]) -> Mode | None:
    """The mode set for ``app``: by its name (in any case), else by its kind."""

    name = _tidy(app).casefold()
    if not name:
        return None
    for mode in modes.values():
        if any(name == entry.casefold() for entry in mode.apps):
            return mode
    kind = kind_of(name)
    return next((mode for mode in modes.values() if kind in mode.kinds), None)


def for_site(host: str, modes: Mapping[str, Mode]) -> Mode | None:
    """A mode for precisely this hostname; no suffix, wildcard or path matching."""

    host = sites.hostname(host)
    if not host:
        return None
    return next((mode for mode in modes.values() if host in mode.sites), None)


def kind_of(app: str) -> str | None:
    """The kind of app ``app`` is ("code" for a terminal), or None for one of no kind here."""

    name = app.strip().casefold()
    return next((kind for kind, apps in _KIND_APPS.items() if name in apps), None)


# ---- a dictation's -----------------------------------------------------------------------------


def of_recording(chosen: Chosen | None, config: Any, kind: str) -> CleanupProfile:
    """The profile a finished recording is cleaned with: its mode's for a dictation, and
    Settings' for a note, a meeting, or a dictation from before there were modes."""

    if chosen is None or kind != "dictation":
        return CleanupProfile.from_config(config, kind)
    profile = chosen.mode.profile(config)
    return (
        replace(profile, replacements=dict(chosen.words)) if chosen.words is not None else profile
    )


def kept(chosen: Chosen | None) -> dict[str, Any]:
    """What History keeps of a dictation's mode. Nothing for Everyday, which is how every
    dictation without one was cleaned."""

    if chosen is None or (
        chosen.mode.name == EVERYDAY
        and not chosen.mode.dictionaries
        and chosen.mode.personal_dictionary
    ):
        return {}
    mode = chosen.mode
    # What it was, so that it can be used again once the user has removed it. Not its
    # instruction, which may be long, nor what it writes: the rewrite's own record has those
    # (daemon._rewrite_for_app).
    # Its cues are kept with where they were, once two of them have words (cues.py).
    left_out = (_WHERE - {"dictionaries", "personal_dictionary"}) | {
        "instruction",
        "writes",
        MODE_CUES,
    }
    said = {k: v for k, v in mode.table().items() if k not in left_out}
    return {"dictation_mode": {"name": mode.name, "why": chosen.why, **said}}


_WHERE = frozenset({*MODE_LISTS, "key", "dictionaries", "personal_dictionary"})


def of_row(metadata: Mapping[str, Any], config: Any) -> Chosen | None:
    """The mode a dictation in History was made in: as it is now, or as it was then if the user
    has removed it since. One that kept none was made in Everyday (``kept``): that, if it has a
    dictionary of its own now, else None, Settings' cleanup."""

    record = metadata.get("dictation_mode")
    if not isinstance(record, dict) or not _tidy(record.get("name")):
        everyday = Chosen(of(config)[EVERYDAY])
        return everyday if kept(everyday) else None
    name, why = _tidy(record["name"]), str(record.get("why") or "default")
    return Chosen(find(name, of(config)) or from_table(name, record), why)


def learns(
    metadata: Mapping[str, Any], config: Any, kind: str = "dictation"
) -> tuple[dict[str, str], tuple[str, ...]]:
    """For a word the user corrects in History: the replacements its text is cleaned with, and the
    dictionaries the word may be added to, the mode's own lists first; "" is the personal one.

    Only those the mode uses: elsewhere the word would be wrong again there, and a client's name
    would be written into everybody else's dictations and meetings."""

    chosen = of_row(metadata, config) if kind == "dictation" else None
    if chosen is None:
        return dict(config.replacements), ("",)
    mode = chosen.mode
    lists = [name for name in mode.dictionaries if name in config.dictionaries]
    return (
        dict(mode.profile(config).replacements),
        (*lists, *([""] if mode.personal_dictionary else [])),
    )


def offered(pairs: list[dict[str, Any]], lists: tuple[str, ...]) -> list[dict[str, Any]]:
    """Words to learn, each with the dictionaries to choose from ("lists") unless that is the
    personal one alone. None where the mode uses no dictionary at all."""

    if lists == ("",):
        return pairs
    return [{**pair, "lists": list(lists)} for pair in pairs] if lists else []


# ---- config.toml -------------------------------------------------------------------------------


def of(config: Any) -> dict[str, Mode]:
    """Every mode there is, by name: the built-in ones, then the user's, in the file's order."""

    saved = getattr(config, "modes", None) or {}
    modes = dict(BUILT_IN)
    for name, table in saved.items():
        known = find(name, BUILT_IN)
        mode = from_table(known.name if known else name, table)
        modes[mode.name] = mode
    return modes


def from_table(name: str, table: Mapping[str, Any]) -> Mode:
    """A mode from its line in config.toml, which may say anything: what Talkies doesn't know,
    or can't be so, is left out and the rest used, since a dictation can't wait for it. What the
    user should hear of is ``trouble``'s to say."""

    built_in = find(name, BUILT_IN)
    apps, kinds, hosts = (
        [entry for entry in map(_tidy, listed) if entry]
        if isinstance(listed := table.get(key), list)
        else []
        for key in MODE_LISTS
    )
    where: dict[str, Any] = {
        "apps": tuple(dict.fromkeys(apps)),
        "kinds": tuple(kind for kind in KINDS if kind in kinds),
        "sites": tuple(dict.fromkeys(host for value in hosts if (host := sites.hostname(value)))),
        "key": str(table.get("key") or "").strip(),
        "dictionaries": _known_dictionaries(table.get("dictionaries", [])),
        "personal_dictionary": table.get("personal_dictionary") is not False,
    }
    if built_in is not None:
        return replace(built_in, **where)
    level = table.get("level", "settings")
    return Mode(
        name,
        level=level if level in MODE_CHOICES["level"] else "settings",
        switches={k: table[k] for k in MODE_SWITCHES if isinstance(table.get(k), bool)},
        instruction=_lines(table.get("instruction")),
        writes=writes if (writes := table.get("writes")) in MODE_CHOICES["writes"] else "",
        speech_source="meeting" if table.get("speech_source") == "meeting" else "",
        local_model=_tidy(table.get("local_model")),
        language=_language(table.get("language")) or "",
        cues=_known_cues(table.get(MODE_CUES)),
        **where,
    )


def trouble(name: str, table: Mapping[str, Any]) -> str:
    """What of a mode's line in config.toml Talkies doesn't use, for the window and the log; ""
    for nothing. An instruction over the limit is kept whole and not used: half of one can ask
    for something else."""

    if find(name, BUILT_IN) is not None:
        return ""
    said = []
    if (level := table.get("level", "settings")) not in MODE_CHOICES["level"]:
        said.append(
            f"There is no cleanup level called {level}, so it cleans as in {settings_page()}."
        )
    if (writes := table.get("writes") or "") not in ("", *MODE_CHOICES["writes"]):
        said.append(f"What it writes is edit or new, not {writes}, so the instruction decides.")
    if (size := len(_lines(table.get("instruction")))) > MAX_INSTRUCTION_CHARS:
        said.append(
            f"Its rewrite is {size:,} characters and the most is {MAX_INSTRUCTION_CHARS:,}, so "
            "dictations aren’t rewritten until you shorten it."
        )
    try:
        cue_words(table.get(MODE_CUES))
    except ValueError as exc:
        said.append(f"Its cue words aren’t used. {exc}.")
    return " ".join(said)


def changed(
    saved: Mapping[str, dict[str, Any]],
    name: str,
    fields: Mapping[str, Any] | None,
    *,
    previous: str = "",
    adding: bool = False,
) -> tuple[dict[str, dict[str, Any]], Mode | None]:
    """The [modes] table with one mode added (``adding``: never over another), changed, renamed
    (from ``previous``) or removed (``fields`` None), and the mode as it is then. ``fields`` are
    those to change; the rest stays. ValueError says, for the user, what can't be.

    An app or a kind of app belongs to one mode: given to this one, it leaves the mode that had
    it. The shortcut is the service's to check, against its others."""

    name = _tidy(name)
    tables = {key: dict(table) for key, table in saved.items()}
    old_name = _tidy(previous) or name
    old_key = next((key for key in tables if key.casefold() == old_name.casefold()), None)
    built_in = find(old_name, BUILT_IN)
    if fields is None:
        if built_in is not None:
            raise ValueError(
                f"{built_in.name} comes with Talkies: it can be left unused, not removed"
            )
        if old_key is None:
            raise ValueError(f"No mode called {name}")
        del tables[old_key]
        return tables, None
    if not name or len(name) > MAX_NAME_CHARS:
        raise ValueError(f"The name must be 1–{MAX_NAME_CHARS} characters")
    if adding:
        old_key = built_in = None
    elif old_key is None and built_in is None:
        raise ValueError(f"No mode called {old_name}")
    if built_in is not None and name.casefold() != built_in.name.casefold():
        raise ValueError(f"{built_in.name} keeps its name: copy it to make your own")
    others = {*(key.casefold() for key in tables if key != old_key)}
    others |= {key.casefold() for key in BUILT_IN if built_in is None or key != built_in.name}
    if name.casefold() in others:
        raise ValueError(f"There is already a mode called {name}")
    if old_key is None and built_in is None and len(tables) >= MAX_MODES:
        raise ValueError(f"Talkies keeps up to {MAX_MODES} modes of your own")
    if built_in is not None:
        name = built_in.name
        if not set(fields) <= _WHERE:
            raise ValueError(f"{name} stays as it is: copy it, and change the copy")
    before = from_table(name, tables.get(old_key, {}) if old_key else {})
    mode = replace(before, **_checked(fields, before))
    table = {**(tables.get(old_key, {}) if old_key else {})}
    for key in (
        *MODE_SWITCHES,
        *MODE_CHOICES,
        *MODE_TEXTS,
        *MODE_LISTS,
        MODE_CUES,
        "dictionaries",
        "personal_dictionary",
    ):
        table.pop(key, None)  # what a newer Talkies added stays in the file
    table = {**table, **mode.table()}
    if old_key is not None:
        # In its place, so a renamed mode doesn't change which comes first.
        tables = {name if key == old_key else key: value for key, value in tables.items()}
    tables[name] = table
    if built_in is not None and not table:
        del tables[name]  # as it comes: nothing to say
    for key in MODE_LISTS:
        taken = {entry.casefold() for entry in getattr(mode, key)}
        for other, theirs in tables.items():
            if other != name and isinstance(theirs.get(key), list):
                theirs[key] = [e for e in theirs[key] if _tidy(e).casefold() not in taken]
    return tables, mode


def _checked(fields: Mapping[str, Any], before: Mode) -> dict[str, Any]:
    """The fields asked for, each checked as its kind of setting is (config.MODE_*)."""

    out: dict[str, Any] = {}
    switches = dict(before.switches)
    if fields.get("level", before.level) != before.level:
        switches = {}  # another level: its own switches, not the last one's exceptions
    for key, value in fields.items():
        if key == "dictionaries":
            out[key] = _listed(value)
        elif key == "personal_dictionary":
            if not isinstance(value, bool):
                raise ValueError("Personal dictionary is true or false")
            out[key] = value
        elif key in MODE_SWITCHES:
            if value is None:
                switches.pop(key, None)  # as its level has it
            elif isinstance(value, bool):
                switches[key] = value
            else:
                raise ValueError("A switch is true or false")
        elif key in {"writes", "speech_source"} and not value:
            out[key] = ""  # back to the guess
        elif key in MODE_CHOICES:
            if value not in MODE_CHOICES[key]:
                raise ValueError(f"{key}: one of " + ", ".join(MODE_CHOICES[key]))
            out[key] = value
        elif key == "sites":
            if not isinstance(value, list | tuple) or not all(isinstance(x, str) for x in value):
                raise ValueError("Websites are a list of hostnames")
            if len(value) > MAX_APPS:
                raise ValueError(f"A mode has up to {MAX_APPS} websites")
            hosts = [sites.hostname(x) for x in value]
            if not all(hosts):
                raise ValueError(
                    "Use a hostname such as mail.google.com, without a path or wildcard"
                )
            out[key] = tuple(dict.fromkeys(hosts))
        elif key in MODE_LISTS:
            out[key] = _listed(value)
            if key == "kinds" and not set(out[key]) <= set(KINDS):
                raise ValueError("Kinds of app: " + ", ".join(KINDS))
        elif key == MODE_CUES:
            out[key] = cue_words(value)
        elif key in MODE_TEXTS:
            text = _lines(value) if key == "instruction" else _tidy(value)
            if len(text) > MODE_TEXTS[key]:
                most = f"at most {MODE_TEXTS[key]:,} characters, and this is {len(text):,}"
                raise ValueError(f"The {key} must be {most}")
            if key == "language" and text and (text := _language(text) or "") == "":
                raise ValueError("Not a language Talkies knows")
            out[key] = text
        else:
            raise ValueError(f"A mode has no setting called {key}")
    return {**out, "switches": switches}


def cue_words(value: object) -> tuple[str, ...]:
    """Cue words as typed, between commas or on lines of their own, or as a list; ValueError says
    what can't be. () for none."""

    if value is None or value == "":
        return ()
    listed = value if isinstance(value, list | tuple) else re.split(r"[,;\n]", str(value))
    if not all(isinstance(word, str) for word in listed):
        raise ValueError("Cue words are words")
    words: dict[str, str] = {}
    for word in listed:
        # What a heading is written with is Talkies' to add.
        word = _tidy(re.sub(r"[\x00-\x1f\x7f]", " ", word)).strip("#:").strip()
        if word:
            words.setdefault(word.casefold(), word)
    if long := next((word for word in words.values() if len(word) > MAX_CUE_CHARS), ""):
        raise ValueError(f"“{long[:40]}” is longer than {MAX_CUE_CHARS} characters")
    if words and not FEWEST_CUES <= len(words) <= MOST_CUES:
        most = f"{FEWEST_CUES} to {MOST_CUES} cue words, and this has {len(words)}"
        raise ValueError(f"A list has {most}")
    return tuple(words.values())


def _known_cues(value: object) -> tuple[str, ...]:
    try:
        return cue_words(value)
    except ValueError:
        return ()  # ``trouble`` says so


def _listed(value: object) -> tuple[str, ...]:
    if not isinstance(value, list | tuple) or not all(isinstance(app, str) for app in value):
        raise ValueError("Apps are a list of names")
    apps: dict[str, str] = {}
    for app in map(_tidy, value):
        if not app or len(app) > 100:
            raise ValueError("An app’s name must be 1–100 characters")
        apps.setdefault(app.casefold(), app)
    if len(apps) > MAX_APPS:
        raise ValueError(f"A mode has up to {MAX_APPS} apps")
    return tuple(apps.values())


def _language(value: object) -> str | None:
    code = str(value or "").strip().lower()
    return code if code in languages.NAMES else None


def _tidy(value: object) -> str:
    return " ".join(str(value or "").split())


def _lines(value: object) -> str:
    """An instruction as it was written, its line breaks and indents kept: a long one is a list
    of rules. Only spaces that end a line, and characters that are no text, go."""

    text = re.sub(r"\r\n?", "\n", str(value or ""))
    text = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", text)
    return re.sub(r"[ \t]+$", "", text, flags=re.MULTILINE).strip()


def _known_dictionaries(value: object) -> tuple[str, ...]:
    try:
        return _listed(value)
    except ValueError:
        return ()
