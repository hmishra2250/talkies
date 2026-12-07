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
"""

from __future__ import annotations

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
