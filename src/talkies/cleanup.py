"""Cleanup levels: one choice in Settings in place of six switches.

Wispr Flow, Superwhisper and Spokenly each offer cleanup as a level (none, light, a fuller
cleanup, and one where a language model edits). Talkies' deterministic cleanup is a set of
switches (fillers, verbal tics, corrections, lists, spelling); each level below is a set of
those switches, so a dictation cleaned at a level is exactly what those switches give. Only
Polished goes further: after the Standard cleanup, the edit provider chosen in Settings (a model
on this computer unless the user chose Claude or ChatGPT) smooths the dictation, and if it
can't, the Standard text is pasted.

"Custom" is the switches as the user sets them one by one. A config without a level follows
its switches: they show as the level they match, or as Custom.

``CleanupProfile`` is all of these choices for one recording, as the stages that clean it take
them (finishing.py). A dictation's are its mode's (modes.py).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# The switches a level sets, in the order Settings lists them under Custom.
CLEANUP_SWITCHES = (
    "remove_fillers",
    "remove_verbal_tics",
    "backtrack",
    "spoken_lists",
    "spell_vocabulary",
    "context_awareness",
)

_OFF = dict.fromkeys(CLEANUP_SWITCHES, False)
_STANDARD = dict.fromkeys(CLEANUP_SWITCHES, True)
# Level -> the switches it sets. Standard is every switch on: Talkies' defaults before levels.
LEVEL_SWITCHES: dict[str, dict[str, bool]] = {
    "none": dict(_OFF),
    "light": {**_OFF, "remove_fillers": True, "spell_vocabulary": True, "context_awareness": True},
    "standard": dict(_STANDARD),
    "polished": dict(_STANDARD),
}
LEVELS = ("none", "light", "standard", "polished")
CUSTOM = "custom"
CHOICES = (*LEVELS, CUSTOM)
DEFAULT_LEVEL = "standard"

# What Polished asks of the edit provider, with transforms.TRANSFORM_SYSTEM.
POLISH_INSTRUCTION = (
    "Edit this dictation as a careful copy editor would: fix grammar, punctuation and "
    "capitalisation, and smooth out false starts and repeated words. Keep the speaker's own "
    "words, tone and meaning; don't add, summarise or reorder anything."
)


def switches_of(behavior: Any) -> dict[str, bool]:
    return {key: bool(getattr(behavior, key)) for key in CLEANUP_SWITCHES}


def matching_level(switches: dict[str, bool]) -> str:
    """The level these switches are (Standard before Polished, which sets the same), or Custom."""

    for level in ("none", "light", "standard"):
        if all(switches.get(key) == value for key, value in LEVEL_SWITCHES[level].items()):
            return level
    return CUSTOM


def level_of(behavior: Any) -> str:
    """The level Settings shows: the one chosen, while the switches still match it; Custom when
    chosen, or when the switches were changed since (in config.toml, say)."""

    chosen = str(getattr(behavior, "cleanup_level", "") or "")
    matched = matching_level(switches_of(behavior))
    if chosen == CUSTOM:
        return CUSTOM
    if chosen == "polished":
        return "polished" if matched == "standard" else CUSTOM
    return matched


def polishes(behavior: Any) -> bool:
    """Whether dictations are edited by the edit provider after the cleanup (Polished)."""

    return level_of(behavior) == "polished"


@dataclass(frozen=True, slots=True)
class CleanupProfile:
    """Every choice about how one recording's words are cleaned, taken from the config once.

    The stages that clean a recording read these and never the config, so one can be cleaned
    another way by handing them another profile. The switches are named as in config.toml, so
    a level is ``replace(profile, **LEVEL_SWITCHES["none"], polish=False)``. Whether the text is
    pasted, and where, is not cleanup: see ``finishing.choose_route``.
    """

    spoken_commands: bool = False  # "new line", "comma"
    spoken_code: bool = False  # "dash dash dry run", "snake case user id" (spoken_code.py)
    spoken_numbers: bool = False  # "port eighty eighty" is port 8080 (spoken_numbers.py)
    latin_hindi: bool = False  # "kal milte hain", not Devanagari (roman.py)
    # Names as the project in front spells them, for a project the user has allowed
    # (project_terms.py). On its own it reads nothing.
    project_names: bool = False
    file_mentions: bool = False  # "at file auth provider" -> @src/AuthProvider.tsx, with them
    remove_fillers: bool = False
    hesitations: bool = False  # "um" and "uh" alone, where remove_fillers is off (Exact)
    remove_verbal_tics: bool = False
    backtrack: bool = False
    spoken_lists: bool = False
    spell_vocabulary: bool = False
    # Spell names as the window showed them, when it was read as the dictation started
    # (behavior.context_awareness decided that then).
    context_awareness: bool = True
    spoken_edits: bool = False  # "delete that" edits the dictation before
    press_enter_command: bool = False
    look_over: bool = False  # a long one waits to be looked over (look_over.py)
    polish: bool = False  # the edit provider smooths it, where no app's instruction applies
    replacements: dict[str, str] = field(default_factory=dict)
    snippets: dict[str, str] = field(default_factory=dict)
    styles: dict[str, str] | None = None  # None: no style, whatever the app
    transforms: dict[str, str] = field(default_factory=dict)  # app -> its instruction
    rewrite: tuple[str, str] | None = None  # a mode's (name, instruction), whatever the app
    writes: str = ""  # what that writes, if the user chose: "edit" or "new" (transforms.rewrite)
    local_model: str = ""  # optional choice for local rewrites in this mode
    language: str = ""  # the one set, if any: "um" is a word in German (other_languages.py)

    @classmethod
    def from_config(cls, config: Any, mode: str) -> CleanupProfile:
        """As Settings has it, for a ``mode`` recording. In a meeting "period" or "new line" is
        what someone said, not a command; only a dictation is styled, edited or sent."""

        behavior = config.behavior
        dictation, own_words = mode == "dictation", mode != "meeting"
        return cls(
            spoken_commands=behavior.spoken_commands and own_words,
            spoken_code=behavior.spoken_code and dictation,
            spoken_numbers=behavior.spoken_numbers and dictation,
            latin_hindi=behavior.latin_hindi and own_words,
            project_names=dictation,
            file_mentions=behavior.file_mentions and dictation,
            remove_fillers=behavior.remove_fillers,
            remove_verbal_tics=behavior.remove_verbal_tics and own_words,
            backtrack=behavior.backtrack and own_words,
            spoken_lists=behavior.spoken_lists and own_words,
            spell_vocabulary=behavior.spell_vocabulary,
            spoken_edits=behavior.spoken_edits and dictation,
            press_enter_command=behavior.press_enter_command and dictation,
            look_over=behavior.look_over == "always" and dictation,
            polish=dictation and polishes(behavior),
            replacements=config.replacements,
            snippets=config.snippets if own_words else {},
            styles=config.styles if dictation else None,
            transforms=config.transforms if dictation else {},
            language=config.transcription.language or "",
        )


# Exact: the words as spoken. ``replace(profile, **EXACT)`` makes any profile exact.
#
# Every other level trades a little risk for smoother prose, and in an instruction to a coding
# agent that is the wrong trade: "like" may be the operator, "delete that" the task, "um" the
# unit, and "first ... second ..." an order of work that must not come out as a list. So nothing
# here guesses which words were meant, and no model sees them. What stays are the things that
# write what was said the way it is written:
#
# - spoken_commands: "comma" and "new line" are commands; talked about ("the word comma") they
#   stay words, and "literal comma" insists (spoken_marks.py);
# - spoken_code: "dash dash dry run", "snake case user id" (spoken_code.py);
# - spoken_numbers: "port eighty eighty" is port 8080, as the recogniser mostly writes it itself;
# - project_names: "auth provider dot tsx", in a project the user has allowed (project_terms.py);
# - spell_vocabulary: the user's own dictionary, which corrects the recogniser, not the speaker.
#
# One thing goes: "um" and "uh" said as hesitations, never the unit, a name or a quoted one.
#
# Not named here, so as the user has them: replacements (their dictionary too), file mentions, and
# "press enter" at the end, which is a key press and not cleanup.
EXACT: dict[str, Any] = {
    "spoken_commands": True,
    "spoken_code": True,
    "spoken_numbers": True,
    "project_names": True,
    "spell_vocabulary": True,
    "remove_fillers": False,
    "hesitations": True,
    "remove_verbal_tics": False,
    "backtrack": False,
    "spoken_lists": False,
    "context_awareness": False,
    "spoken_edits": False,
    "polish": False,
    "snippets": {},
    "styles": None,
    "transforms": {},
}
