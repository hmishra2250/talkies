"""What Talkies keeps, as one choice instead of eight settings.

Three presets cover the audio of dictations, voice notes and meetings, and the voices the user
names. Each is only a name for a set of ordinary settings (config.toml, Settings › Privacy),
so nothing new decides what is deleted: the switches decide whether audio is saved at all, and
the three numbers of days decide when saved audio is pruned (store.prune_audio). Settings that
match no preset are "custom", which is also what a fresh install is until somebody chooses.

None of them deletes text. A fourth number does, for dictations only and never unless chosen
(WORDS): an old dictation goes whole, words, audio and all, unless it was put in a folder. Until
then the audio of a recording that failed is kept: it is all there is of it, and Retry needs it.
No preset reaches what has already left Talkies: text pasted into an app, a meeting sent to a
destination or an assistant, a file the user copied. The window says so.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

EVERYTHING, AUDIO_FOR_DAYS, TEXT_ONLY, CUSTOM = "everything", "audio_days", "text_only", "custom"
PRESETS = (EVERYTHING, AUDIO_FOR_DAYS, TEXT_ONLY)
DEFAULT_DAYS = 30
LONGEST_DAYS = 3650

KEEPS = {
    "dictation": "keep_dictation_audio",
    "note": "keep_note_audio",
    "meeting": "keep_meeting_audio",
}
DAYS = {
    "dictation": "dictation_audio_retention_days",
    "note": "note_audio_retention_days",
    "meeting": "meeting_audio_retention_days",
}
VOICES = "remember_voices"
WORDS = "dictation_text_retention_days"  # 0: always


def settings_for(preset: str, days: int = DEFAULT_DAYS) -> dict[str, bool | int]:
    """The settings a preset stands for, in the order they are saved."""

    if preset == EVERYTHING:
        days = 0  # always
    elif preset == AUDIO_FOR_DAYS:
        if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= LONGEST_DAYS:
            raise ValueError(f"Keep audio for 1 to {LONGEST_DAYS} days")
    elif preset == TEXT_ONLY:
        # The numbers of days stay as they are: they say when audio already kept is deleted,
        # and choosing to save none from now on must not change that unasked.
        return {**dict.fromkeys(KEEPS.values(), False), VOICES: False}
    else:
        raise ValueError(f"What to keep is one of {', '.join(PRESETS)}")
    return {
        **dict.fromkeys(DAYS.values(), days),
        **dict.fromkeys(KEEPS.values(), True),
        VOICES: True,
    }


def current(behavior: Any) -> dict[str, Any]:
    """The preset the settings amount to, and each part of it for the window to say."""

    keeps = {mode: bool(getattr(behavior, key, True)) for mode, key in KEEPS.items()}
    days = {mode: int(getattr(behavior, key, 0) or 0) for mode, key in DAYS.items()}
    voices = bool(getattr(behavior, VOICES, True))
    preset, shared = CUSTOM, None
    if not any(keeps.values()) and not voices:
        preset = TEXT_ONLY
    elif all(keeps.values()) and voices and len(set(days.values())) == 1:
        shared = days["dictation"]
        preset = AUDIO_FOR_DAYS if shared else EVERYTHING
    return {
        "preset": preset,
        "days": shared or DEFAULT_DAYS,
        # None: that audio isn't kept. 0: always. Else for that many days.
        "audio": {mode: days[mode] if keeps[mode] else None for mode in KEEPS},
        "voices": voices,
        "words": int(getattr(behavior, WORDS, 0) or 0),
    }


def deletes_now(store: Any, wanted: dict[str, bool | int]) -> int:
    """How many saved recordings would lose their audio as soon as ``wanted`` is saved."""

    return sum(
        store.count_prunable(int(wanted[key]), mode) for mode, key in DAYS.items() if key in wanted
    )


def words_deleted_now(store: Any, wanted: dict[str, bool | int]) -> int:
    """How many dictations would be deleted, words and all, as soon as ``wanted`` is saved."""

    return len(store.old_dictations(int(wanted.get(WORDS, 0))))


def one_setting(key: str, days: int) -> dict[str, bool | int]:
    """One kind's number of days, changed by itself in Settings."""

    if key not in {*DAYS.values(), WORDS}:
        raise ValueError(f"Not a number of days to keep audio: {key}")
    if isinstance(days, bool) or not isinstance(days, int) or not 0 <= days <= LONGEST_DAYS:
        raise ValueError(f"Keep it for up to {LONGEST_DAYS} days, or 0 for always")
    return {key: days}


def save(
    wanted: dict[str, bool | int],
    *,
    store: Any,
    behavior: Any,
    set_option: Callable[[str, object], object],
    confirmed: bool = False,
) -> dict[str, Any]:
    """Save these settings. When audio, or dictations, already saved are older than the days
    chosen, saving would delete them: nothing changes then until the user has been told how much
    and says yes."""

    changed = {key: value for key, value in wanted.items() if getattr(behavior, key) != value}
    doomed, words = deletes_now(store, changed), words_deleted_now(store, changed)
    if (doomed or words) and not confirmed:
        return {"saved": False, "deletes": doomed, "deletes_words": words}
    for key, value in changed.items():
        set_option(key, value)
    return {"saved": True, "deletes": doomed, "deletes_words": words}
