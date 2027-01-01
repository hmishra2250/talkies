from __future__ import annotations

import contextlib
import functools
import json
import os
import re
import stat
import tempfile
import threading
import tomllib
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import settings_file
from .cleanup import CLEANUP_SWITCHES, CUSTOM, LEVEL_SWITCHES, LEVELS
from .platform import IS_MACOS

# macOS mirrors Wispr Flow: hold Fn (Globe). MacBook keyboards have no Right Control.
DEFAULT_HOLD_KEY = "Fn" if IS_MACOS else "Control_R"


def _xdg_path(variable: str, fallback: str) -> Path:
    configured = os.environ.get(variable)
    return Path(configured or Path.home() / fallback).expanduser()


# Kept in step with text.DEFAULT_STYLES (config does not import the text module).
_DEFAULT_STYLES = {"messages": "casual", "email": "as-said", "code": "as-said", "other": "as-said"}


def config_dir() -> Path:
    return _xdg_path("XDG_CONFIG_HOME", ".config") / "talkies"


def state_dir() -> Path:
    return _xdg_path("XDG_STATE_HOME", ".local/state") / "talkies"


def data_dir() -> Path:
    return _xdg_path("XDG_DATA_HOME", ".local/share") / "talkies"


def runtime_dir() -> Path:
    root = os.environ.get("XDG_RUNTIME_DIR")
    return Path(root) / "talkies" if root else state_dir() / "run"


@dataclass(slots=True)
class AudioConfig:
    # "auto": the best microphone connected (a headset, then an external one, then the built-in;
    # see audio.rank_microphones). "default": the one the system has chosen. Or a device by name,
    # used whenever it is connected.
    microphone: str = "auto"
    sample_rate: int = 16000
    channels: int = 1
    # "auto": the ffmpeg program on Linux, Talkies' own microphone helper on a Mac (mic.py).
    # "ffmpeg" or "pyav" picks one (on a Mac, ffmpeg loses about a tenth of the sound); the
    # TALKIES_RECORDER environment variable overrides this.
    recorder: str = "auto"
    # Exact macOS app bundle ID, or empty for all system audio.
    system_audio_app: str = ""


@dataclass(slots=True)
class TranscriptionConfig:
    # "auto": Parakeet v3 for English and 24 other European languages where it is installed
    # (faster, more accurate), Whisper for English on a working NVIDIA GPU (large-v3-turbo where
    # it has 6 GB, else small.en), else Whisper small (see transcriber.candidates). Or a Whisper
    # model by name ("whisper:small.en", "large-v3-turbo") or a Parakeet one
    # ("parakeet-tdt-0.6b-v3", "parakeet-tdt-0.6b-v2").
    # Cohere models are chosen by name (nano.py), but for the next setting.
    model: str = "auto"
    # "auto" may be Cohere Nano 4-bit for English dictation on Apple silicon (nano.automatic). Only
    # a new install has it on: load_config turns it on where there is no file yet, and a file
    # from before it, which doesn't name it, keeps Parakeet.
    auto_nano: bool = False
    # The model meetings are transcribed with, while they record, when they are saved and when
    # transcribed again: empty for the one dictation uses, or a model named as ``model`` is.
    # A Whisper on the GPU for quick dictation and Parakeet on the CPU for meetings, say.
    # Voice notes use dictation's. With Nano for dictation, empty means Parakeet v3, for
    # meetings and voice notes alike (nano.meetings_model).
    meeting_model: str = ""
    device: str = "auto"
    compute_type: str = "auto"
    language: str | None = "en"
    beam_size: int = 1
    vad_filter: bool = True
    initial_prompt: str = ""
    # Transcribing never contacts the network. The one exception is downloading the speech
    # model when the user asks (the window's Download button, the menu bar, or
    # `talkies download-model`); nothing downloads it on its own.
    offline: bool = True
    # Explicitly reused cached model. Its loader stays offline even if offline is false.
    local_model: str = ""
    # Idle seconds before freeing the speech model: 0 never, -1 adaptive (30 min, 5 under pressure).
    model_idle_timeout_seconds: int = 1800
    # CPU threads for transcription; 0 picks the fastest for this machine.
    cpu_threads: int = 0
    # Research-only v3 log-mel offset on Apple Silicon. No waveform gain.
    experimental_v3_log_offset: bool = False
    # Explicit native Nano dictation languages only. Automatic selection stays unchanged.
    native_language_beta: bool = False


@dataclass(slots=True)
class BehaviorConfig:
    paste: bool = True
    # Where a dictation is pasted when the keyboard has moved since it started (landing.py):
    # "follow" pastes where the keyboard is now; "ask" pastes only in the field it started in,
    # and otherwise the pill asks; "return" goes back to that field first, when it can be told
    # from the others there, and asks when it can't.
    paste_where: str = "follow"
    # A hands-free dictation of a minute or more, looked over in blocks (look_over.py): "offer" has
    # the pill offer it once it is pasted, "always" waits for it before anything is pasted.
    look_over: str = "offer"
    # Coding agents fold a long paste away as "[Pasted text]" (terminal_paste.py): one is pasted
    # there in pieces short enough to stay readable, about a third of a second apart.
    readable_terminals: bool = False
    # The first capital, the space before and the full stop fit the text around the cursor
    # (cursor_fit.py). Read as it is pasted, not kept.
    fit_cursor: bool = False
    # "Type in Slack, running late" goes to Slack, when it is running (voice_route.py).
    voice_routing: bool = False
    # And "press enter" at the end of one sends it, in an app that wasn't in front.
    voice_routing_return: bool = False
    # What you call your apps: "editor = Visual Studio Code, chat = Slack".
    app_aliases: str = ""
    # What others call you: "You" in a write-up is this in notes given to them (share.py).
    your_name: str = ""
    restore_clipboard: bool = True
    clipboard_restore_delay_ms: int = 350
    keep_dictation_audio: bool = True
    dictation_audio_retention_days: int = 14
    # Dictations older than this are deleted whole, words and all; 0 keeps them always. Not those
    # in a folder, and no meeting or voice note (retention.py).
    dictation_text_retention_days: int = 0
    # Voice note and meeting audio is kept until these many days have passed; 0 keeps it always.
    # The text stays, and one that failed keeps its audio (retention.py has the three together).
    keep_note_audio: bool = True
    note_audio_retention_days: int = 0
    keep_meeting_audio: bool = True
    meeting_audio_retention_days: int = 0
    # Transcribe meetings and voice notes while they record (live view, MCP, fast stop).
    live_transcription: bool = True
    # When a call app (Zoom, Teams, Meet in a browser, ...) uses the microphone:
    # "notify" offers to record it, "auto" records it and stops when the call ends, "off".
    # "zoom_meet" records Zoom and Google Meet automatically and offers other calls.
    # "calendar" records the calls the calendar confirms (an event under way whose call link is
    # that app's) as "auto" does and offers the rest; with the calendar off, as "notify".
    meeting_detection: str = "notify"
    # Calls recorded by themselves whatever ``meeting_detection`` says (unless it is "off"):
    # their names, with commas ("Zoom, Google Meet"). Empty until the user names one here or
    # says yes to "Always record Zoom calls" on the pill, offered once (callwatch.py).
    always_record: str = ""
    # A meeting recording running when its call ends stops then, however it was started.
    stop_with_call: bool = True
    # The live panel (a small window over the call: the live transcript and the meeting's
    # chat) opens by itself when a meeting starts.
    open_live_panel: bool = False
    # Meeting write-ups on this computer: an OpenAI-compatible server on localhost. Empty finds
    # Ollama, LM Studio or llama-server by itself, and its first model.
    notes_model_url: str = ""
    notes_model: str = ""
    # Who writes up meetings: "local" (the model above), or a subscription the user already has
    # through its CLI: "claude-cli" (Claude Code) or "codex-cli" (OpenAI Codex). Those send the
    # transcript to Anthropic or OpenAI; a private meeting is never sent. The model is the
    # CLI's name for one ("sonnet"); empty for its default (Sonnet for Claude Code).
    notes_provider: str = "local"
    notes_provider_model: str = ""
    # New meetings get notes from a model on this computer once their transcript and speakers
    # are ready. Past meetings are only analysed when asked; cloud providers stay manual.
    auto_analyze_meetings: bool = True
    # Dates in meeting titles: an IANA time zone, or empty for fixed EST (UTC-05:00).
    meeting_timezone: str = ""
    # Name meetings after the calendar event they are, and keep who was invited (offered as
    # speaker names). Off by default. Read on this computer: "system" is Calendar on a Mac
    # (EventKit; macOS asks once) or GNOME Calendar on Linux (Evolution Data Server); "ics" is
    # the address in calendar_ics (https, e.g. a Google Calendar secret address, or an .ics
    # file's path), which Talkies fetches itself at most every 15 minutes.
    calendar_names: bool = False
    calendar_source: str = "system"
    calendar_ics: str = ""
    # With the calendar on: a brief before each meeting (earlier meetings with the same name or
    # people, their decisions and open action items), from history on this computer.
    meeting_brief: bool = False
    # With the calendar on: a minute before a meeting with a call link, an offer to join it and
    # record it; as a meeting in person (invitees, no link) starts, an offer to record it. Once
    # per meeting each, and never recorded without a click.
    meeting_reminder: bool = True
    spoken_commands: bool = True
    # "Camel case user id", "dash dash dry run" and "src slash index dot ts" are written as code
    # (spoken_code.py). Off by default in the user's own cleanup; the Exact cleanup has it on.
    spoken_code: bool = False
    # "Port eighty eighty" is port 8080, "Python three point twelve" 3.12: numbers the recogniser
    # left in words, only where they are surely read as digits (spoken_numbers.py).
    spoken_numbers: bool = True
    # Hindi in Latin letters, as people type it: "kal milte hain", not "कल मिलते हैं" (roman.py).
    # The recogniser writes Devanagari.
    latin_hindi: bool = False
    # "At file auth provider" is written as @src/AuthProvider.tsx, which coding agents read as the
    # file itself. Only for projects whose names may be read.
    file_mentions: bool = False
    # Drop hesitation sounds (um, uh, er, hmm) from transcripts.
    remove_fillers: bool = True
    # "Scratch that", "never mind" and "2, actually 3" take back what was just said (not in
    # meetings, where someone else may say it).
    backtrack: bool = True
    # Ending a dictation with "press enter" pastes it and then presses Return.
    press_enter_command: bool = True
    # A dictation that is only "change X to Y", "delete that", "make that a list" (edits.py)
    # edits the dictation pasted just before, when Talkies can check it is still there. Off
    # until it has been measured against more real dictations; see docs/guide.md.
    spoken_edits: bool = False
    # "First, milk. Second, eggs." and "bullet point ..." are written as lists.
    spoken_lists: bool = True
    # Tell apart the people on a call after a meeting (Speaker 1, 2, ...; name them in History).
    separate_speakers: bool = True
    # With separate_speakers, the call's voices are told apart during the meeting too, so the
    # live transcript says Speaker 1, 2, ... (live_speakers.py); the separation after the
    # meeting still replaces those labels. Off by default: it missed its memory gate (about
    # 0.7 GB, against 0.6 allowed) and, on a hot laptop, its 5 s delay (docs/meetings.md).
    live_speakers: bool = False
    # How: "nemotron" (Nemotron finds who spoke when, voiceprints split anyone it ran together),
    # "classic" (pyannote segmentation and clustering), or "auto": Nemotron once downloaded.
    speaker_separation: str = "auto"
    # A meeting's microphone and call transcribed each by itself, rather than mixed with each line
    # labelled You or Them by the louder side. It keeps more of two people talking at once (60%
    # of their words against 36%, against human transcripts) but takes about 1.6x the time, over
    # the 1.5x allowed for it, so it is off until tried on real calls; see live.py.
    separate_channels: bool = False
    # Only split likely interruptions when channel separation is enabled.
    adaptive_channels: bool = False
    # Opt in to learning your voice and recognising named speakers across meetings locally.
    remember_voices: bool = False
    # Ask your meetings finds lines by what they mean, not only by their words (meaning.py).
    # Off until the user downloads the model it needs (EmbeddingGemma 2, 207 MB) in Settings.
    search_by_meaning: bool = False
    # ... in meetings from before the last 90 days too: for a long history, hours of work.
    search_by_meaning_older: bool = False
    # "you know", "I mean", filler "like", a stray "yeah" and words said twice, in dictations
    # and notes (meetings stay verbatim); see text.remove_verbal_tics.
    remove_verbal_tics: bool = True
    # Spell names and terms as the window dictated into shows them (read locally, not kept).
    context_awareness: bool = True
    # A dictation fixed by hand where it was pasted (in the message, the email) suggests a
    # dictionary entry, as a fix in History does. The field is read again a few seconds after
    # the paste and when the focus leaves it, through the same Accessibility (macOS) or AT-SPI
    # (Linux) reading as context_awareness; only the dictation is compared and nothing is kept
    # but the suggestion, which waits for the user to add it. Two reads of one field per
    # dictation, so on by default.
    learn_from_edits: bool = True
    # macOS: when the app dictated into shows next to no text to Accessibility (Electron apps,
    # remote desktops, PDFs), read its window's text from the screen with Vision, on this Mac.
    # Needs the Screen Recording permission, so it is off until the user turns it on.
    screen_ocr: bool = False
    # Words from the dictionary and the glossary are spelled the user's way when the transcript
    # nearly has them ("PostgresQL", "type script"); see text.apply_vocabulary.
    spell_vocabulary: bool = True
    # What becomes of other sound while dictating or recording a note (not a meeting), until it
    # ends: one of OTHER_SOUND (see hush.py). "leave" by default: a call or music shouldn't cut
    # out each time someone dictates. A file from when there was only mute_while_dictating
    # keeps what that said.
    other_sound: str = "leave"
    # A short tone when a dictation or note starts and stops (not meetings: the call would hear it).
    sound_cues: bool = True
    # Spoken before hands-free dictation or a voice note starts, and after it stops.
    # Held dictation and commands use short tones, so key release never waits for speech.
    spoken_cues: bool = False
    # Spoken locally before opening a meeting and after closing it. Others may hear the speakers.
    meeting_prompts: bool = False
    # The pill shows the words heard so far while you dictate (the pasted text is still the
    # final transcription). Off until it is verified on the real pill on both platforms.
    live_words: bool = False
    # Cached Parakeet live words on Apple silicon. Finals keep whole-file recognition.
    streaming_dictation: bool = False
    # Let a provisional prefix settle before showing it on the pill.
    stable_live_words: bool = False
    # A hands-free dictation ends, and is pasted, once nothing has been said for a while
    # (stopping.py): "off", "short" (2.5 s), "normal" (3.5 s) or "long" (6 s).
    finish_when_quiet: str = "off"
    # On a Mac, Return ends a hands-free dictation, pastes it and is pressed after it, as "press
    # enter" does; with Shift it only ends and pastes. The app in front doesn't get that Return.
    return_finishes: bool = False
    # What is copied while dictating goes into the text, at the "this" it was copied at
    # (while_talking.py; Mac only). Off: a copy can be for something else, and the text for
    # somebody who shouldn't see it.
    copy_while_talking: bool = False
    # Where a dictation that is transcribed in pieces while it is spoken gets its text (whole.py):
    # "whole", the recording transcribed again in one go once the key is up, when that is
    # expected to add under 0.3 s, and joined from the pieces otherwise; "pieces", always joined;
    # "pauses", the whole so far at each pause, so that it is ready when the key comes up.
    dictation_text: str = "whole"
    # A dictation stops (and is transcribed) after this many minutes: a stuck or missed key
    # release can't record forever. 0 for no limit. Notes and meetings have none.
    max_dictation_minutes: int = 10
    # Insights' "time saved" compares each dictation with typing it at this many words a minute.
    typing_wpm: int = 40
    hold_key: str = DEFAULT_HOLD_KEY
    hold_hotkey: bool = True
    # On a Mac, this key pressed with the hold key held records a voice note (Fn+N), and again
    # saves it. Empty turns the chord off. Linux has a desktop shortcut instead (Ctrl+Super+N).
    note_key: str = "n"
    # On a Mac, Control and Command with this key pause what is being recorded without a key held,
    # and go on with it. Empty for none.
    pause_key: str = "p"
    # On a Mac, this key pressed with Control and Command opens the panel of what was said last over
    # any app (panel.py). Empty turns it off.
    panel_key: str = "k"
    # On a Mac, Control and Command with this key go to the coding agent that has waited longest,
    # while one waits (agents.py). Empty for none.
    agent_key: str = "j"
    # A mouse's side button that talks as the hold key does, beside it: "back", "forward" or
    # "off" (hotkeys.TALK_BUTTONS). The app in front doesn't get the click, except on Wayland.
    talk_button: str = "off"
    # Held with the hold key, what you say corrects the last dictation instead of adding to it:
    # "shift", "control", "alt" (Option), "super" (Command) or "off" (hotkeys.CORRECT_KEYS).
    correct_key: str = "shift"
    # Command Mode: pressed with text selected, it listens for what to do with it; again does it
    # (command_key.py). Empty for no key, as it comes.
    command_key: str = ""
    # Reads the selected text aloud, or the last dictation; again, or Esc, stops it (readback.py).
    # Empty for no key. The voice is the system's own by its name there; empty for its default.
    read_key: str = "Control+Super+r"
    read_voice: str = ""
    read_speed: float = 1.0
    # How long a rewrite by app (see Config.transforms) may take, finding the local model
    # included, before the dictation is pasted as spoken instead.
    transform_timeout_seconds: float = 4.0
    # Who edits text: Command Mode, transforms, Rewrite by app and the Polished cleanup level.
    # "local" (the notes model above, on this computer), or "claude-cli" / "codex-cli": these
    # send the text being edited to Anthropic or OpenAI, so they are only ever chosen by the
    # user in Settings. The model is the CLI's name for one; empty for its default.
    edit_provider: str = "local"
    edit_provider_model: str = ""
    # An edit that answers, does what was said, or loses or changes a fact is not pasted: the
    # words as spoken are, and History keeps the model's version (edit_guard.py).
    check_edits: bool = True
    # How long a subscription CLI may take over a dictation's rewrite or polish before it is
    # pasted as spoken (they take 2 to 10 seconds; the local model has the timeout above).
    cloud_edit_timeout_seconds: float = 30.0
    # Shadow cleanup (shadow.py): after a dictation is pasted, a second editor rewrites it in the
    # background and its version is kept beside the real one in History, to compare models on
    # real use. It never changes or delays what is pasted, and never sees a private dictation
    # or a meeting. "" is off; "editor" is the Talkies cleanup editor, a .gguf file (shadow_model)
    # that llama.cpp's llama-server runs on this computer; "local" is the notes model server
    # above (shadow_model names its model); "claude" / "codex" send each dictation to Anthropic
    # or OpenAI through the CLI, so they are only ever chosen by the user.
    shadow_provider: str = ""
    shadow_model: str = ""
    # Where llama-server is, when it isn't on PATH or where Homebrew puts it. Set in config.toml
    # only: the window never chooses a program for Talkies to run.
    shadow_llama_server: str = ""
    # How much a dictation is cleaned up: "none", "light", "standard" (the switches as they
    # come), "polished" (standard, then the edit provider smooths it), or "custom" (the
    # switches as the user set them). Empty: whichever level the switches match (see cleanup.py).
    cleanup_level: str = ""
    # The mode a dictation uses when no shortcut, pick or app says another (modes.choose):
    # "Everyday" is how the settings here clean one. A name that is no mode's means Everyday.
    default_mode: str = "Everyday"
    # Let AI assistants using Talkies' MCP server (``talkies mcp``) rename a meeting's speakers
    # and add to its typed notes. Off: the server only reads. Never for a private or discarded
    # meeting, and always through the daemon (mcp.py).
    mcp_allow_changes: bool = False
    # Ask GitHub once a day whether there is a newer Talkies, and say so when there is
    # (updater.py). Off: Talkies asks only when the user does. Nothing is ever downloaded unasked.
    check_for_updates: bool = False
    # Let coding agents using that server ask one question at a time, shown on the pill and
    # answered by holding the talk key (questions.py). Off: the tool isn't there.
    mcp_ask_by_voice: bool = False
    # Nothing leaves this computer, whatever else is chosen: no cloud assistant, no send, no
    # reading through MCP, no calendar address, no download, no link opened. Every process reads
    # it from config.toml as something is about to leave (outbound.never).
    never_send: bool = False
    # The menu bar's menu says how many words were said, not which (menu_rows.py).
    hide_words_in_menu: bool = False
    # How long a line stays in the record of what left this computer (ledger.py), in days from
    # when it was last added to. 0: always. The record holds no words, and lines that went by
    # themselves would weaken what it is for, so that is how Talkies comes.
    left_retention_days: int = 0


# behavior.shadow_provider's values (shadow.py): off, then who writes the shadow version.
SHADOW_PROVIDERS = ("", "editor", "local", "claude", "codex")


# Transforms a new install starts with: no shortcut each, and nothing is sent anywhere until one
# is used (with the edit provider chosen in Settings; a model on this computer by default).
DEFAULT_NAMED_TRANSFORMS = {
    "Fix grammar": "Fix spelling, grammar and punctuation. Change nothing else.",
    "Make it formal": "Rewrite this in a clear, formal tone.",
    "Make it shorter": "Make this shorter and clearer, keeping every fact.",
}


# Settings the window changes without a restart (daemon.set_option), by kind. Each is read
# where it is used, so the next dictation, recording or meeting has it.
SWITCHES = (
    "paste",
    "readable_terminals",
    "fit_cursor",
    "voice_routing",
    "voice_routing_return",
    "restore_clipboard",
    "remove_fillers",
    "remove_verbal_tics",
    "separate_speakers",
    "live_speakers",
    "remember_voices",
    "search_by_meaning",
    "search_by_meaning_older",
    "backtrack",
    "press_enter_command",
    "return_finishes",
    "spoken_edits",
    "check_edits",
    "spoken_lists",
    "spoken_commands",
    "spoken_code",
    "spoken_numbers",
    "latin_hindi",
    "file_mentions",
    "spell_vocabulary",
    "context_awareness",
    "learn_from_edits",
    "screen_ocr",
    "sound_cues",
    "spoken_cues",
    "meeting_prompts",
    "keep_dictation_audio",
    "keep_note_audio",
    "keep_meeting_audio",
    "live_transcription",
    "live_words",
    "streaming_dictation",
    "stable_live_words",
    "copy_while_talking",
    "separate_channels",
    "adaptive_channels",
    "stop_with_call",
    "open_live_panel",
    "auto_analyze_meetings",
    "hold_hotkey",
    "vad_filter",
    "offline",
    "native_language_beta",
    "mcp_allow_changes",
    "check_for_updates",
    "mcp_ask_by_voice",
    "never_send",
    "hide_words_in_menu",
)
# behavior.other_sound's values: leave it, turn it down, mute it, pause players and mute the rest.
OTHER_SOUND = ("leave", "lower", "mute", "pause")
# One of a few values. speaker_separation's are diarize.METHODS (config doesn't import it);
# recorder's are audio.RECORDERS and "auto". Which of the recorders, devices and compute types
# this computer has is the service's to say (TalkiesService.option_choices).
CHOICES: dict[str, tuple[str | int, ...]] = {
    "paste_where": ("follow", "ask", "return"),
    "look_over": ("offer", "always", "off"),
    "meeting_detection": ("notify", "calendar", "auto", "zoom_meet", "off"),
    "speaker_separation": ("auto", "nemotron", "classic"),
    "dictation_text": ("pieces", "whole", "pauses"),
    "other_sound": OTHER_SOUND,
    "finish_when_quiet": ("off", "short", "normal", "long"),
    "recorder": ("auto", "ffmpeg", "pyav"),
    "sample_rate": (16000, 22050, 32000, 44100, 48000),
    "channels": (1, 2),
    "device": ("auto", "cpu", "cuda"),
    "compute_type": ("auto", "int8", "int8_float16", "float16", "float32"),
    "talk_button": ("off", "back", "forward"),
    "correct_key": ("shift", "control", "alt", "super", "off"),
}
# A number: (section, int or float, lowest, highest).
NUMBERS: dict[str, tuple[str, type, float, float]] = {
    "dictation_audio_retention_days": ("behavior", int, 0, 3650),
    "dictation_text_retention_days": ("behavior", int, 0, 3650),
    "note_audio_retention_days": ("behavior", int, 0, 3650),
    "meeting_audio_retention_days": ("behavior", int, 0, 3650),
    "left_retention_days": ("behavior", int, 0, 3650),
    "max_dictation_minutes": ("behavior", int, 0, 240),
    "typing_wpm": ("behavior", int, 10, 200),
    "read_speed": ("behavior", float, 0.5, 3),
    "clipboard_restore_delay_ms": ("behavior", int, 0, 5000),
    "transform_timeout_seconds": ("behavior", float, 1, 60),
    "cloud_edit_timeout_seconds": ("behavior", float, 5, 300),
    "model_idle_timeout_seconds": ("transcription", int, -1, 7 * 86400),
    "beam_size": ("transcription", int, 1, 10),
    "cpu_threads": ("transcription", int, 0, 64),
}
# A line of text, at most this long.
TEXTS: dict[str, int] = {
    "system_audio_app": 200,
    "app_aliases": 500,
    "always_record": 200,
    "meeting_timezone": 100,
    "your_name": 60,
    "notes_model_url": 300,
    "notes_model": 200,
    "notes_provider_model": 200,
    "edit_provider_model": 200,
    "shadow_model": 500,
    "note_key": 1,
    "pause_key": 1,
    "command_key": 60,
    "read_key": 60,
    "read_voice": 200,
    "panel_key": 1,
    "agent_key": 1,
    "initial_prompt": 1000,
    "default_mode": 40,
}
# A mode's own settings (its line in [modes]; modes.py), by kind as the settings above are:
# parts of the cleanup it has on or off whatever its level says,
MODE_SWITCHES = (
    *CLEANUP_SWITCHES,
    "hesitations",
    "spoken_commands",
    "spoken_code",
    "spoken_numbers",
    "latin_hindi",
    "project_names",
    "file_mentions",
    "spoken_edits",
    "press_enter_command",
    "look_over",
    "snippets",
    "styles",
)
# one of a few values (its level: as Settings has the cleanup, as spoken, or one of the levels;
# what its rewrite writes: an edit of what was said, or something new, and without it Talkies
# goes by the instruction),
MODE_CHOICES: dict[str, tuple[str, ...]] = {
    "level": ("settings", "exact", *LEVELS),
    "speech_source": ("", "meeting"),
    "writes": ("edit", "new"),
}
# text, at most this long (an instruction may have several lines, the others one),
MODE_TEXTS: dict[str, int] = {"instruction": 4_000, "language": 10, "key": 60, "local_model": 160}
# and lists: the apps it applies in, by name and by kind (text.CATEGORIES, but for "other").
MODE_LISTS = ("apps", "kinds", "sites")
# Its cue words (cues.py): a list too, or one line of words between commas.
MODE_CUES = "cues"
# The table each switch, choice and text above is in, when it isn't [behavior] (a number's is
# in NUMBERS). [audio] applies at the next recording; [transcription] reloads the speech model
# between recordings (daemon.TalkiesService._speech_changed).
SECTIONS: dict[str, str] = {
    "recorder": "audio",
    "system_audio_app": "audio",
    "sample_rate": "audio",
    "channels": "audio",
    "device": "transcription",
    "compute_type": "transcription",
    "vad_filter": "transcription",
    "offline": "transcription",
    "native_language_beta": "transcription",
    "initial_prompt": "transcription",
}


def section_of(key: str) -> str:
    """The config.toml table a setting from SWITCHES, CHOICES, NUMBERS or TEXTS is in."""

    return NUMBERS[key][0] if key in NUMBERS else SECTIONS.get(key, "behavior")


def option_values(config: Any) -> dict[str, Any]:
    """The current value of each setting in CHOICES, NUMBERS and TEXTS, for the window (those
    the configuration has)."""

    values: dict[str, Any] = {}
    for key in (*CHOICES, *NUMBERS, *TEXTS):
        section = getattr(config, section_of(key), None)
        if hasattr(section, key):
            values[key] = getattr(section, key)
    return values


def switch_values(config: Any) -> dict[str, bool]:
    """The current value of each switch in SWITCHES, for the window (those the configuration
    has)."""

    values: dict[str, bool] = {}
    for key in SWITCHES:
        value = getattr(getattr(config, section_of(key), None), key, None)
        if isinstance(value, bool):
            values[key] = value
    return values


# The field of colour behind the window (design system v2, "Glass and gradient"): the rich
# shoreline gradient, a quieter one, or a flat colour. Reduce Transparency and Increase Contrast
# turn it off whatever is chosen here.
BACKGROUNDS = ("rich", "subtle", "off")


@dataclass(slots=True)
class WindowConfig:
    background: str = "rich"


@dataclass(slots=True)
class Config:
    audio: AudioConfig = field(default_factory=AudioConfig)
    transcription: TranscriptionConfig = field(default_factory=TranscriptionConfig)
    behavior: BehaviorConfig = field(default_factory=BehaviorConfig)
    replacements: dict[str, str] = field(default_factory=dict)
    # Named vocabulary sets selected explicitly by a dictation mode.
    dictionaries: dict[str, dict[str, str]] = field(default_factory=dict)
    # Spoken trigger -> saved text, pasted in its place ("my calendar link" -> a URL).
    snippets: dict[str, str] = field(default_factory=dict)
    # How dictations read per kind of app (messages, email, code, other) or per app by name:
    # "as-said", "formal", "casual" (no final full stop) or "lowercase".
    styles: dict[str, str] = field(default_factory=lambda: dict(_DEFAULT_STYLES))
    # Folder -> which names of the projects in it dictation is spelled with: "names" (files,
    # folders, branches, packages), "code" (those inside the source files too) or "never".
    # A folder that isn't here is asked about once, and not read (project_words.py).
    project_folders: dict[str, str] = field(default_factory=dict)
    # What was said -> the project's name Talkies wrote for it, for the ones the user said not
    # to: these words are left as they are said.
    project_words_off: dict[str, str] = field(default_factory=dict)
    # A folder recordings arrive in -> what they are: "mine" (the user's own thoughts: voice notes
    # that assistants may read) or "private" (conversations). Each is looked through once a minute
    # (recording_inbox.py); none until one is chosen.
    recording_folders: dict[str, str] = field(default_factory=dict)
    # App name -> an instruction a local model applies to every dictation into that app before
    # it is pasted ("Slack" -> "Turn this into a short, friendly Slack message"). None by
    # default; see transforms.py.
    transforms: dict[str, str] = field(default_factory=dict)
    # Transforms by name: an instruction applied to the selected text, or to a dictation, when
    # its shortcut is pressed or held ("Make it formal" -> "Rewrite this in a formal tone").
    # A config with no [named_transforms] table has these; an empty table has none.
    named_transforms: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_NAMED_TRANSFORMS))
    # Transform name -> its shortcut, in the hold key's key names ("Control+Alt+f"); optional.
    transform_keys: dict[str, str] = field(default_factory=dict)
    # Mode name -> its settings, as config.toml has them (modes.py reads them): the modes the
    # user made, and where the built-in ones apply once that has been said.
    modes: dict[str, dict[str, Any]] = field(default_factory=dict)
    window: WindowConfig = field(default_factory=WindowConfig)
    # What of the file couldn't be used, for the window, the menu and `talkies status` to say
    # (settings_file.py). Not a setting.
    troubles: list[dict[str, Any]] = field(default_factory=list, compare=False, repr=False)


DEFAULT_CONFIG = f"""# Talkies stays offline after its speech model has been downloaded.

[audio]
# "auto" picks the best microphone connected: a headset, then an external microphone, then the
# built-in one (never a virtual device or an iPhone). "default" uses the system's choice; or
# name one, as Settings lists it.
microphone = "auto"
sample_rate = 16000
channels = 1

[transcription]
# Benchmark other models on corrected recordings before changing the default.
# "auto" uses Parakeet v3 when installed (faster and more accurate; English and 24 other European
# languages), Whisper for English on an NVIDIA GPU (large-v3-turbo if it has 6 GB, otherwise
# small.en), else Whisper small. auto_nano lets it use Cohere Nano 4-bit for English dictation on
# Apple silicon with more than 8 GB of memory, unless Parakeet was here first. Or by name:
# "cohere-transcribe-2.0-nano-4bit" or "cohere-transcribe-2.0-4bit" for English dictation
# on Apple silicon. Choose one in Speech settings. Meetings and notes default to Parakeet v3.
model = "auto"
auto_nano = true
# The model meetings are transcribed with: empty for the one above, or a model named as above
# ("parakeet-tdt-0.6b-v3", "whisper:small.en"). Settings, Meetings.
meeting_model = ""
device = "auto"
compute_type = "auto"
language = "en"
beam_size = 1
vad_filter = true
initial_prompt = ""
# Transcribing never contacts the network. The speech model is downloaded only when you ask:
# the Download button on the window's Home page, or `talkies download-model`.
offline = true
# Release the model's memory (about 1 GB) after this many idle seconds; the next dictation then
# waits for it to load again. Set to 0 to keep the model warm indefinitely, or -1 for Adaptive:
# 30 minutes normally, or 5 minutes when system memory is low. Never releases a model in use.
model_idle_timeout_seconds = 1800
# Optional Mac Parakeet v3 experiment. Applies to every v3 use, including meetings.
experimental_v3_log_offset = false
# Native Nano dictation only, with explicit de, fr, es, it, pt, nl or pl.
native_language_beta = false

[behavior]
paste = true
# If you move while a dictation is transcribed: "follow" pastes where you are now, "ask" pastes
# only where you started and otherwise asks on the pill, "return" goes back there by itself.
paste_where = "follow"
# After a hands-free dictation of a minute or more: "offer" to look it over in blocks once it is
# pasted, "always" do so before anything is pasted, or "off".
look_over = "offer"
# Paste a long dictation into a coding agent in pieces, so that it stays readable there.
readable_terminals = false
# Fit the first capital, the space and the full stop to the text around the cursor.
fit_cursor = false
# "Type in Slack, running late" pastes in Slack, if it is running. Whether "press enter" at the
# end of one sends it, and your own names for apps ("editor = Visual Studio Code, chat = Slack").
voice_routing = false
voice_routing_return = false
app_aliases = ""
# What others call you: "You" in a write-up reads so in the notes you share.
your_name = ""
restore_clipboard = true
clipboard_restore_delay_ms = 350
keep_dictation_audio = true
dictation_audio_retention_days = 14
# Days to keep dictations at all, words included; 0 keeps them always. Those in a folder stay.
# Typed here, older ones are deleted at the next start without asking; Settings asks first.
dictation_text_retention_days = 0
keep_note_audio = true
# Days to keep voice note and meeting audio; 0 keeps it always. The text stays. Typed here,
# audio already older is deleted at the next start without asking; Settings asks first.
note_audio_retention_days = 0
keep_meeting_audio = true
meeting_audio_retention_days = 0
live_transcription = true
# "zoom_meet" records Zoom and Google Meet and offers other calls.
# "notify" offers to record a call that starts, "auto" records it, "off" ignores calls.
# "calendar" records calls your calendar has a meeting for and offers the others (needs
# calendar_names; without it, as "notify").
meeting_detection = "notify"
# Calls to record by themselves whatever is chosen above: "Zoom, Google Meet".
always_record = ""
# Stop a meeting recording when the call it records ends (when calls are detected).
stop_with_call = true
# Open the live panel (the live transcript and the meeting's chat, over the call) when a
# meeting starts.
open_live_panel = false
# Write up meetings with a model on this computer (Ollama, LM Studio, llama-server). Empty
# finds one by itself; set e.g. "http://127.0.0.1:11434/v1" and "llama3.2" to choose.
notes_model_url = ""
notes_model = ""
# Or write them up with a subscription you already have: "claude-cli" (Claude Code) or
# "codex-cli" (OpenAI Codex). These send the meeting's transcript to Anthropic or OpenAI;
# private meetings never are. "local" uses the model above.
notes_provider = "local"
notes_provider_model = ""
# Analyse new meetings automatically with a model on this computer. Older meetings are only
# analysed when asked. Cloud note providers are used only when you ask for notes.
auto_analyze_meetings = true
# Dates in meeting titles. Empty means EST (UTC-05:00 all year). A region such as
# "America/New_York" follows its daylight-saving rules; "Asia/Kolkata" and "UTC" work too.
meeting_timezone = ""
# Name meetings after your calendar's events, and offer who was invited as speaker names.
# Read on this computer: "system" (Calendar on a Mac, GNOME Calendar on Linux) or "ics" (the
# https address or .ics file in calendar_ics, fetched by Talkies at most every 15 minutes).
calendar_names = false
calendar_source = "system"
calendar_ics = ""
# Before a meeting: earlier meetings with the same name or people, decisions, open actions.
meeting_brief = false
# A minute before a meeting with a call link, Join opens it and records. As a meeting in
# person starts, an offer to record it. Never records without a click.
meeting_reminder = true
spoken_commands = true
# Drop um, uh, er and hmm from transcripts.
remove_fillers = true
# "Scratch that", "never mind" and "at 2, actually 3" take back what you just said.
backtrack = true
# End a dictation with "press enter" to paste it and press Return (to send a chat message).
press_enter_command = true
# On a Mac, in a hands-free dictation: Return ends it, pastes it and presses Return; Shift and
# Return ends and pastes it.
return_finishes = false
# Say only "change Tuesday to Wednesday", "delete that" or "make that a list" to edit the
# dictation you just pasted (within 2 minutes, in the same app).
spoken_edits = false
spoken_code = false
spoken_numbers = true
# Hindi in Latin letters, as people type it: "kal milte hain" instead of Devanagari.
latin_hindi = false
file_mentions = false
# Spoken lists ("First, ... Second, ...", "bullet point ...") are written as lists.
spoken_lists = true
# Leave out "you know", "I mean", filler "like" and words said twice (not in meetings).
remove_verbal_tics = true
# After a meeting, tell apart the people on the call (Speaker 1, 2, ...; name them in History).
separate_speakers = true
# And during the meeting: Speaker 1, 2, ... in the live transcript (needs Nemotron; about
# 0.7 GB of memory while a meeting records).
live_speakers = false
# How: "auto" (Nemotron once downloaded, else the classic way), "nemotron" or "classic".
speaker_separation = "auto"
# Transcribe your microphone and the call each by itself: more of two people talking at once
# is kept, but it takes longer.
separate_channels = false
# With separate_channels, split only likely interruptions. Experimental, stereo meetings only.
adaptive_channels = false
# Opt in after getting permission to remember voices across meetings, including your own.
# Voiceprints stay on this computer. Audio retention does not enable this.
remember_voices = false
# Ask your meetings finds lines by what they mean, not only by their words. It needs a model
# (EmbeddingGemma 2, 207 MB), which Settings downloads; everything stays on this computer.
search_by_meaning = false
# Read meetings from before the last 90 days for that too. Otherwise they are found by their words
# alone. Per hour of talk, about 3 minutes of an Apple M5's processor, on mains power only.
search_by_meaning_older = false
# Your dictionary words are spelled your way when the transcript nearly has them.
spell_vocabulary = true
# Spell names as the window you dictate into shows them (read there, never stored).
context_awareness = true
# Fixing a dictation where it was pasted suggests adding the word to your dictionary.
learn_from_edits = true
# On a Mac, read an app's window from the screen when it shows no text otherwise (needs the
# Screen Recording permission; the picture is never kept).
screen_ocr = false
# Other sound while you dictate or record a note (not meetings): "leave" it, "lower" it, "mute"
# it, or "pause" music and mute the rest. Put back as it was afterwards.
other_sound = "leave"
# A short tone when a dictation or note starts and stops.
sound_cues = true
# Say the start and stop of hands-free dictation and voice notes. Held dictation uses tones.
spoken_cues = false
# Say "Starting recording" before opening meeting inputs and "Recording stopped" after closing.
meeting_prompts = false
# Show the words heard so far in the pill while you dictate.
live_words = false
# Experimental cached Parakeet live words on Apple silicon; final recognition is unchanged.
streaming_dictation = false
# Wait for about 400 ms of stable streaming words before previewing them on the pill.
stable_live_words = false
# End a hands-free dictation, and paste it, once you have stopped talking: "off", or after a
# "short" (2.5 seconds), "normal" (3.5) or "long" (6) silence.
finish_when_quiet = "off"
# Put what you copy while you dictate into the text: "why is this null" with a copy at "this" is
# "why is [1] null", and what you copied follows (Mac only).
copy_while_talking = false
# A long dictation (over 12 or 24 seconds, by how fast this computer is): "whole" transcribes it
# again in one go once you let go, if that adds under 0.3 seconds, which makes fewer mistakes;
# "pieces" joins what was transcribed as you spoke; "pauses" transcribes all of it at each pause
# too, so that it is ready when you let go, and uses more battery (Linux only; on a Mac it is
# "whole").
dictation_text = "whole"
# Dictations stop and are transcribed after this many minutes (0: no limit).
max_dictation_minutes = 10
# Insights' time saved compares each dictation with typing it at this many words a minute.
typing_wpm = 40
hold_key = "{DEFAULT_HOLD_KEY}"
hold_hotkey = true
# On a Mac, the hold key and this key record a voice note, and again save it ("" for none).
note_key = "n"
# On a Mac, Control + Command + this key pauses a recording, and goes on with it ("" for none).
pause_key = "p"
# On a Mac, Control, Command and this key open the panel of what you said last ("" for none).
panel_key = "k"
# On a Mac, Control + Command + this key goes to the coding agent waiting longest ("" for none).
agent_key = "j"
# A mouse's side button that talks as the hold key does: "back", "forward" or "off".
talk_button = "off"
# With this key held too, the hold key corrects the last dictation: say the right word, and only
# that is changed. "shift", "control", "alt" (Option), "super" (Command) or "off".
correct_key = "shift"
# Command Mode: press this key with text selected, say what to do with it, and press it again
# ("" for none), such as "Control+Super+e".
command_key = ""
# This key reads the selected text aloud, or the last dictation; again, or Esc, stops it ("" for
# none). read_voice is a voice of this computer ("" for its default); read_speed 1 is a normal pace.
read_key = "Control+Super+r"
read_voice = ""
read_speed = 1.0
# Seconds a rewrite by app (below) may take before the dictation is pasted as spoken.
transform_timeout_seconds = 4
# Who edits text (Command Mode, transforms, Rewrite by app, the Polished level): "local" (the
# model above), or "claude-cli" / "codex-cli", which send that text to Anthropic or OpenAI.
edit_provider = "local"
# Check each edit a model makes before it is pasted: one that answers you, does what you said, or
# loses or changes a name, a number or a "not" is held back, and your words are pasted instead.
check_edits = true
# Shadow cleanup: a second cleanup of each pasted dictation, kept beside it in History to compare
# (never pasted). "" is off; "editor" (a .gguf file in shadow_model, run by llama-server on this
# computer), "local" (the model above), or "claude" / "codex", which send each dictation to
# Anthropic or OpenAI. Private dictations and meetings never have one.
shadow_provider = ""
shadow_model = ""
# Ask GitHub once a day whether there is a newer Talkies. Off, Talkies asks only when you do
# (Settings, General, or `talkies update`). Nothing is downloaded either way until you say so.
check_for_updates = false
# Nothing leaves this computer while this is true, whatever else is chosen here: no Claude Code
# or Codex, no send to Slack, Notion or a webhook, no assistant reading through MCP, no calendar
# address, no download. What has left is listed in the window under "What left this computer".
never_send = false
# The menu bar's menu shows how your last dictations begin, to paste one again. True: it says how
# many words each has instead, for a screen that others see.
hide_words_in_menu = false
# Days a line stays in that list; 0 keeps them all. The list says since when it counts.
left_retention_days = 0
# How much dictations are cleaned up: "none", "light", "standard", "polished" or "custom".
# A level sets the six cleanup switches above (they apply only with "custom"); empty follows
# the switches.
cleanup_level = ""
# The mode a dictation uses unless its shortcut, your pick or the app says another ([modes]).
default_mode = "Everyday"

# Modes: ways to dictate. Everyday is the settings above, Exact keeps every word, and Polished
# has a model smooth it. A mode applies in its apps, and in its kinds of app: "messages", "email"
# or "code" (terminals, code editors and coding agents). Add your own, or say where one applies,
# one line each, such as:
# "Client email" = {{ level = "polished", apps = ["Mail"], key = "Control+Alt+e" }}
# "Exact" = {{ kinds = ["code"] }}
# "Ask" = {{ instruction = "Answer my question in two sentences.", writes = "new" }}
# "Brief" = {{ cues = ["Goal", "What I see", "Leave alone", "Done when"] }}
[modes]

[window]
# The colour behind the window: "rich" (the shoreline gradient), "subtle" or "off".
background = "rich"

# Rewrite dictations into an app before they are pasted, with the model behavior.edit_provider
# names (this computer's unless you chose Claude Code or Codex). None by default; for example:
# "Slack" = "Turn this into a short, friendly Slack message". If the model isn't running or takes
# too long, the dictation is pasted as said.
[transforms]

# Transforms: select text and press a transform's shortcut to rewrite it, or hold the shortcut and
# speak to dictate and then rewrite. Shortcuts go under [transform_keys], e.g. "Fix grammar" =
# "Control+Alt+g". An empty table here means no transforms.
[named_transforms]
"Fix grammar" = "Fix spelling, grammar and punctuation. Change nothing else."
"Make it formal" = "Rewrite this in a clear, formal tone."
"Make it shorter" = "Make this shorter and clearer, keeping every fact."

[transform_keys]

[styles]
# How dictations read in each kind of app: "as-said", "formal", "casual" (no final full stop)
# or "lowercase". Give one app its own by name, for example: "Slack" = "lowercase"
messages = "casual"
email = "as-said"
code = "as-said"
other = "as-said"

# Exact, case-insensitive phrase substitutions applied after transcription.
[replacements]
"talkies" = "Talkies"
"""


def _section(source: dict[str, Any], name: str) -> dict[str, Any]:
    value = source.get(name, {})
    return value if isinstance(value, dict) else {}


# Installer-written values of an old default, replaced by the current default when read. Releasing
# the model after 60 s idle meant most dictations started with a cold model (and a restart), and
# small.en was the default model before Parakeet; "whisper:small.en" chooses it explicitly.
_OLD_DEFAULTS: dict[str, object] = {"model_idle_timeout_seconds": 60, "model": "small.en"}


def _upgraded(section: dict[str, Any]) -> dict[str, Any]:
    fresh = TranscriptionConfig()
    return {
        key: getattr(fresh, key) if _OLD_DEFAULTS.get(key) == value else value
        for key, value in section.items()
    }


# Where a setting that can't be read would let more out, or delete or keep more, than the file asked
# for: what it is until it can be. The two at the top hold whatever else the file says while some of
# it can't be read, with everything that deletes (retention.DAYS, retention.WORDS).
_SAFE_ALWAYS: dict[str, object] = {
    "never_send": True,
    "mcp_allow_changes": False,
    "dictation_audio_retention_days": 0,
    "dictation_text_retention_days": 0,
    "note_audio_retention_days": 0,
    "meeting_audio_retention_days": 0,
    "left_retention_days": 0,
}
_SAFE: dict[str, object] = {
    **_SAFE_ALWAYS,
    "hide_words_in_menu": True,
    "keep_dictation_audio": False,
    "keep_note_audio": False,
    "keep_meeting_audio": False,
    "remember_voices": False,
    "context_awareness": False,
    "learn_from_edits": False,
}
# Values that aren't in CHOICES, most as the window has a way of its own to change those settings.
_MORE_CHOICES: dict[str, tuple[str, ...]] = {
    "shadow_provider": SHADOW_PROVIDERS,
    "cleanup_level": ("", *LEVELS, CUSTOM),
    "calendar_source": ("system", "ics"),
    # Those of CTranslate2 that Settings doesn't offer.
    "compute_type": ("int8_float32", "int8_bfloat16", "int16", "bfloat16"),
}
_TABLES = (
    "audio",
    "transcription",
    "behavior",
    "window",
    "replacements",
    "dictionaries",
    "snippets",
    "styles",
    "project_folders",
    "project_words_off",
    "recording_folders",
    "transforms",
    "named_transforms",
    "transform_keys",
    "modes",
)


def _safe_side(found: settings_file.Read) -> dict[str, object]:
    """The settings a file that can't all be read has until it can."""

    behavior = _section(found.values, "behavior")
    return {
        key: value
        for key, value in _SAFE.items()
        if key in _SAFE_ALWAYS
        or not found.text
        or (key not in behavior and settings_file.mentions(found.text, key))
    }


def _fits(key: str, value: object, default: object) -> bool:
    """Whether a setting may have this value, as set_option would check it."""

    if isinstance(default, bool):
        return isinstance(value, bool)
    if isinstance(value, bool):
        return False
    if key in CHOICES or key in _MORE_CHOICES:
        return value in (*CHOICES.get(key, ()), *_MORE_CHOICES.get(key, ()))
    if key in NUMBERS:
        _table, kind, low, high = NUMBERS[key]
        if not isinstance(value, int | float) or not low <= value <= high:
            return False  # (nan is neither)
        return kind is float or value == int(value)
    if key == "meeting_timezone":
        from .meeting_time import valid_zone

        return isinstance(value, str) and valid_zone(value)
    return isinstance(value, str)  # the rest is text


def _checked(
    table: str, values: dict[str, Any], defaults: Any, found: settings_file.Read, path: Path
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """The settings of one table that Talkies knows, and what is wrong with the others' values:
    they are as Talkies comes, or on the safe side."""

    good: dict[str, Any] = {}
    troubles = []
    for key, value in values.items():
        if key not in type(defaults).__annotations__:
            continue
        default = getattr(defaults, key)
        if _fits(key, value, default):
            whole = key in NUMBERS and NUMBERS[key][1] is int
            good[key] = int(value) if whole or type(default) is int else value
            continue
        good[key] = _SAFE.get(key, default)
        line = settings_file.line_of(found.text, table, key)
        troubles.append(settings_file.wrong_value(path, line, key, good[key]))
    return good, troubles


def load_config(path: Path | None = None) -> Config:
    """The settings, whatever became of the file: what can't be read of it is as Talkies comes, or
    on the safe side (``_safe_side``), and ``troubles`` says so."""

    path = path or config_dir() / "config.toml"
    if not path.exists() and not path.is_symlink():
        return Config(transcription=TranscriptionConfig(auto_nano=True))  # as DEFAULT_CONFIG
    try:
        found = settings_file.read(path)
        troubles = [] if found.whole else [settings_file.damaged(path, found)]
    except OSError as exc:
        found = settings_file.Read({}, "", (1,))
        troubles = [settings_file.closed(path, exc)]
    raw = dict(found.values)
    for name in _TABLES:
        if not isinstance(raw.get(name, {}), dict):
            line = settings_file.line_of(found.text, name)
            troubles.append(settings_file.not_a_table(path, line, name))
            del raw[name]
            if name == "behavior":  # it may have asked for any of them
                raw[name] = dict(_SAFE)
    audio = _section(raw, "audio")
    transcription = _section(raw, "transcription")
    behavior = _section(raw, "behavior")
    # Existing files from before tones were offered stay quiet through a reinstall or update.
    behavior = {"sound_cues": False, **behavior}
    if not found.whole:
        behavior = {**behavior, **_safe_side(found)}
    replacements = _section(raw, "replacements")
    snippets = _section(raw, "snippets")
    styles = {**_DEFAULT_STYLES, **{str(k): str(v) for k, v in _section(raw, "styles").items()}}
    transforms = {
        str(app).strip(): str(instruction).strip()
        for app, instruction in _section(raw, "transforms").items()
        if str(app).strip() and str(instruction).strip()
    }
    named = (
        {
            " ".join(str(name).split()): " ".join(str(instruction).split())
            for name, instruction in _section(raw, "named_transforms").items()
            if str(name).strip() and str(instruction).strip()
        }
        if "named_transforms" in raw
        else dict(DEFAULT_NAMED_TRANSFORMS)
    )
    keys = {
        " ".join(str(name).split()): str(binding).strip()
        for name, binding in _section(raw, "transform_keys").items()
        if str(binding).strip()
    }
    modes = {
        " ".join(str(name).split()): dict(mode)
        for name, mode in _section(raw, "modes").items()
        if str(name).strip() and isinstance(mode, dict)
    }
    background = _section(raw, "window").get("background")
    # Files from before these settings keep what they meant: the system default microphone,
    # and no field reads for someone who turned context off (DEFAULT_CONFIG names both).
    audio = {"microphone": "default", **audio}
    if behavior.get("context_awareness") is False:
        behavior = {"learn_from_edits": False, **behavior}
    if "other_sound" not in behavior and behavior.get("mute_while_dictating") is True:
        behavior = {**behavior, "other_sound": "mute"}
    audio, wrong = _checked("audio", audio, AudioConfig(), found, path)
    troubles += wrong
    transcription, wrong = _checked(
        "transcription", _upgraded(transcription), TranscriptionConfig(), found, path
    )
    troubles += wrong
    behavior, wrong = _checked("behavior", behavior, BehaviorConfig(), found, path)
    troubles += wrong
    if background is not None and background not in BACKGROUNDS:
        line = settings_file.line_of(found.text, "window", "background")
        troubles.append(settings_file.wrong_value(path, line, "background", "rich"))
    behavior_config = BehaviorConfig(**behavior)
    # A level (other than custom) is the six cleanup switches: it sets them, whatever the
    # file says for each.
    for switch, on in LEVEL_SWITCHES.get(behavior_config.cleanup_level, {}).items():
        setattr(behavior_config, switch, on)
    return Config(
        audio=AudioConfig(**audio),
        transcription=TranscriptionConfig(**transcription),
        behavior=behavior_config,
        replacements={str(k): str(v) for k, v in replacements.items()},
        dictionaries={
            str(name): {str(k): str(v) for k, v in entries.items()}
            for name, entries in _section(raw, "dictionaries").items()
            if isinstance(entries, dict)
        },
        snippets={str(k): str(v) for k, v in snippets.items()},
        project_folders={str(k): str(v) for k, v in _section(raw, "project_folders").items()},
        project_words_off={str(k): str(v) for k, v in _section(raw, "project_words_off").items()},
        recording_folders={str(k): str(v) for k, v in _section(raw, "recording_folders").items()},
        styles=styles,
        transforms=transforms,
        named_transforms=named,
        transform_keys={name: key for name, key in keys.items() if name in named},
        modes=modes,
        window=WindowConfig(background=background if background in BACKGROUNDS else "rich"),
        troubles=troubles,
    )


def user_dirs() -> tuple[Path, ...]:
    return (config_dir(), state_dir(), data_dir(), runtime_dir())


def ensure_user_dirs() -> None:
    # Talkies' folders hold history, recordings, notes and voiceprints: the owner's alone, so
    # another account on the computer can't read them whatever the home folder's mode is.
    for path in user_dirs():
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        _make_private(path)
    config_path = config_dir() / "config.toml"
    if not config_path.exists():
        with contextlib.suppress(FileExistsError):
            fd = os.open(config_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(DEFAULT_CONFIG)


def _make_private(path: Path) -> None:
    """Take group and other access off ``path`` (never following a link), keeping the owner's."""

    try:
        mode = path.lstat().st_mode
    except OSError:
        return
    if stat.S_ISLNK(mode) or not mode & 0o077:
        return
    with contextlib.suppress(OSError):
        path.chmod(stat.S_IMODE(mode) & 0o700)


def secure_user_dirs(extra: tuple[Path, ...] = ()) -> None:
    """Repair what an older Talkies left readable to others (it ran under umask 022): its
    folders become 0700 and the files in them 0600, keeping the owner's execute bit. Only
    Talkies' own folders, without following links out of them; the helper apps it builds in
    data/bin are left alone (they hold nothing private, and they are signed as they are)."""

    skip = data_dir() / "bin"
    for root in (*user_dirs(), *extra):
        if not root.is_dir() or root.is_symlink():
            continue
        for folder, folders, files in os.walk(root):
            here = Path(folder)
            _make_private(here)
            folders[:] = [name for name in folders if here / name != skip]
            for name in files:
                _make_private(here / name)


def dashboard_token_path() -> Path:
    """The dashboard's key for this launch of the daemon (see dashboard.py): only the owner
    can read it, and the Talkies windows read it to open the page."""

    return state_dir() / "dashboard-token"


def dashboard_port_path() -> Path:
    """The port the dashboard is bound to for this launch, next to its key. The Mac window
    takes the dashboard's address from here alone: a talkies-window:// link can come from any
    web page, and must not point the window (and the key it hands the page) at a listener
    another account left on some loopback port."""

    return state_dir() / "dashboard-port"


def _write_owner_only(path: Path, text: str) -> Path:
    """Write ``text``, created 0600 from the start (never readable to anyone else, not even
    for a moment), and put in place whole."""

    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}")
    temporary.unlink(missing_ok=True)
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="ascii") as handle:
            handle.write(text)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return path


def write_private_file(path: Path, text: str) -> Path:
    """Write a file of the user's own (templates, destinations and their keys) that only they
    can read: 0600 from the start, and put in place whole. ``text`` must be ASCII (JSON written
    with ensure_ascii, say)."""

    return _write_owner_only(path, text)


@contextlib.contextmanager
def locked_file(path: Path, *, wait: bool = True) -> Iterator[None]:
    """Hold a lock on ``path`` (through ``<path>.lock``) while it is read, changed and
    written: the window and a terminal command changing it at once don't undo each other.
    ``wait=False``: BlockingIOError, at once, while somebody else holds it."""

    import fcntl

    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor = os.open(path.with_name(path.name + ".lock"), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(descriptor)  # closing it releases the lock


def write_dashboard_token(token: str) -> Path:
    return _write_owner_only(dashboard_token_path(), token + "\n")


def write_dashboard_port(port: int) -> Path:
    return _write_owner_only(dashboard_port_path(), f"{int(port)}\n")


def read_dashboard_token() -> str | None:
    try:
        token = dashboard_token_path().read_text(encoding="ascii").strip()
    except (OSError, UnicodeDecodeError):
        return None
    return token if re.fullmatch(r"[A-Za-z0-9_-]{32,128}", token) else None


# Every save reads the whole file and writes it back: two at once would undo one another.
_SAVING = threading.RLock()


def _one_at_a_time(save: Callable[..., None]) -> Callable[..., None]:
    @functools.wraps(save)
    def saved(*args: Any, **how: Any) -> None:
        with _SAVING, contextlib.ExitStack() as held:
            # Nor a command in the terminal and the service. The lock isn't beside the file, which
            # may be among somebody's dotfiles; where there can be none, it is saved all the same.
            with contextlib.suppress(OSError):
                held.enter_context(locked_file(state_dir() / "config.toml"))
            save(*args, **how)

    return saved


def _to_change(path: Path) -> str:
    """The file's text, for a change to be written into. Of one that can't all be read, what can
    be, on the safe side in writing too: the person's own is kept beside it first."""

    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists() and not path.is_symlink():
        return DEFAULT_CONFIG
    try:
        found = settings_file.read(path)
    except FileNotFoundError:  # a link to nothing: what the file asked for can't be told
        text = DEFAULT_CONFIG
        for key, value in _safe_side(settings_file.Read({}, "")).items():
            text = _with_setting(text, "behavior", key, value)
        return text
    if found.whole:
        return found.text
    text = found.text or DEFAULT_CONFIG
    for key, value in _safe_side(found).items():
        text = _with_setting(text, "behavior", key, value)
    tomllib.loads(text)
    settings_file.keep(path)
    return text


def _atomic_write_toml(path: Path, content: str) -> None:
    """Validate TOML, then replace the file atomically, keeping its permissions. Where ``path`` is
    a link (dotfiles kept elsewhere), the file it points to is written, and the link stays."""
    tomllib.loads(content)
    path = Path(os.path.realpath(path))
    handle = tempfile.NamedTemporaryFile(  # noqa: SIM115 - closed below
        mode="w", encoding="utf-8", dir=path.parent, prefix=path.name + ".", delete=False
    )
    temporary = Path(handle.name)
    try:
        with handle:
            handle.write(content)
        temporary.chmod(stat.S_IMODE(path.stat().st_mode) if path.exists() else 0o600)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


# What Talkies had of a table before a change: whatever else its text says by now was written in the
# file by hand, and stays (_with_values). None: the values given are all there is.
Was = Mapping[str, Any] | None


def save_replacements(
    replacements: dict[str, str], path: Path | None = None, *, was: Was = None
) -> None:
    _save_table("replacements", replacements, path, was=was)


def save_snippets(snippets: dict[str, str], path: Path | None = None, *, was: Was = None) -> None:
    _save_table("snippets", snippets, path, was=was)


def save_project_folders(
    folders: dict[str, str], path: Path | None = None, *, was: Was = None
) -> None:
    """The folders whose projects' names may be read, or never."""

    _save_table("project_folders", folders, path, was=was)


def save_project_words_off(
    words: dict[str, str], path: Path | None = None, *, was: Was = None
) -> None:
    _save_table("project_words_off", words, path, was=was)


def save_recording_folders(
    folders: dict[str, str], path: Path | None = None, *, was: Was = None
) -> None:
    """The folders whose recordings are brought in by themselves."""

    _save_table("recording_folders", folders, path, was=was)


def save_styles(styles: dict[str, str], path: Path | None = None, *, was: Was = None) -> None:
    """How dictations read in each kind of app, and in apps by name."""

    _save_table("styles", styles, path, was=was)


def save_transforms(
    transforms: dict[str, str], path: Path | None = None, *, was: Was = None
) -> None:
    _save_table("transforms", transforms, path, was=was)


@_one_at_a_time
def save_named_transforms(
    transforms: dict[str, str],
    keys: dict[str, str],
    path: Path | None = None,
    *,
    was: tuple[Was, Was] = (None, None),
) -> None:
    """The transforms and their shortcuts, each its own table (an empty one: none at all)."""

    path = path or config_dir() / "config.toml"
    original = _to_change(path)
    # Both in one write: a rename never lands without its shortcut.
    updated = _with_values(original, "named_transforms", transforms, was[0])
    updated = _with_values(updated, "transform_keys", keys, was[1])
    _atomic_write_toml(path, updated)


@_one_at_a_time
def save_modes(
    modes: dict[str, dict[str, Any]], path: Path | None = None, *, was: Was = None
) -> None:
    """The [modes] table, one line per mode, in the order the window lists them. A mode written by
    hand as a table of its own ([modes."Client email"]) becomes a line like the others."""

    path = path or config_dir() / "config.toml"
    original = _to_change(path)
    _atomic_write_toml(path, _with_modes(original, modes, was))


def _with_modes(original: str, modes: dict[str, dict[str, Any]], was: Was) -> str:
    modes = _with_typed(modes, was, original, "modes")
    while own := re.search(_header(r"modes[ \t]*\.[^\n\]]+"), plain := _plain(original)):
        after = re.search(_ANY_SECTION, plain[own.end() :])
        end = own.end() + after.start() if after else len(original)
        comments = re.search(_LAST_COMMENTS, plain[own.end() : end]) if after else None
        about_next = original[end - len(comments.group(0)) : end] if comments else ""
        original = original[: own.start()] + about_next + original[end:]
    return _with_table(original, "modes", modes, in_order=True)


@_one_at_a_time
def save_dictionaries(
    values: dict[str, dict[str, str]],
    path: Path | None = None,
    *,
    was: Was = None,
    modes: dict[str, dict[str, Any]] | None = None,
    modes_were: Was = None,
    renamed: tuple[str, str] | None = None,
) -> None:
    """Save named sets in one table, preserving all other settings; with ``modes``, those that
    use them too, in the same write: a rename never lands without its modes. ``renamed``: the old
    name of one and its new one, so that words typed under the old one go with it."""
    path = path or config_dir() / "config.toml"
    original = _to_change(path)
    if modes is not None:
        original = _with_modes(original, modes, modes_were)
    values = _with_typed(values, was, original, "dictionaries", renamed)
    while own := re.search(_header(r"dictionaries[ \t]*\.[^\n\]]+"), plain := _plain(original)):
        after = re.search(_ANY_SECTION, plain[own.end() :])
        end = own.end() + after.start() if after else len(original)
        original = original[: own.start()] + original[end:]
    _atomic_write_toml(path, _with_table(original, "dictionaries", values))


def _header(name: str) -> str:
    """A table's header line, which TOML lets carry spaces and a comment ("[a] # note")."""
    return rf"(?m)^[ \t]*\[[ \t]*{name}[ \t]*\][ \t]*(?:#[^\n]*)?$"


# Any header, the next table's or an array of tables' ("[[servers]]").
_ANY_SECTION = _header(r"\[?[^\n\]]+\]?")
# The comment lines a table's text ends with, which are about the table after it.
_LAST_COMMENTS = r"(?m)(?:^[ \t]*#[^\n]*\n)+\Z"
# Strings and comments, so that the quotes of one are never taken for another's.
_STRINGS_AND_COMMENTS = re.compile(
    r'"""(?:\\.|[^\\])*?"{3,5}|' r"'''.*?'{3,5}|" r'"(?:\\.|[^"\\\n])*"|' r"'[^'\n]*'|#[^\n]*",
    re.DOTALL,
)


def _plain(text: str) -> str:
    """The file's text, as long as it was, with every string of several lines blanked: a line
    of someone's instruction such as "[Tone]" is no table's header."""

    return _STRINGS_AND_COMMENTS.sub(
        lambda found: "x" * len(found[0]) if found[0].startswith(('"""', "'''")) else found[0],
        text,
    )


@_one_at_a_time
def _save_table(
    name: str, values: dict[str, str], path: Path | None = None, *, was: Was = None
) -> None:
    """Rewrite one [name] table of string pairs, leaving the rest of the file as it was."""

    path = path or config_dir() / "config.toml"
    original = _to_change(path)
    _atomic_write_toml(path, _with_values(original, name, values, was))


def _with_values(original: str, name: str, values: dict[str, Any], was: Was) -> str:
    return _with_table(original, name, _with_typed(values, was, original, name))


def _with_typed(
    values: dict[str, Any],
    was: Was,
    original: str,
    name: str,
    renamed: tuple[str, str] | None = None,
) -> dict[str, Any]:
    """``values``, and what the file's [name] table says that Talkies never read: lines written
    by hand while it runs, which it uses once it is started again."""

    if was is None or original == DEFAULT_CONFIG:  # as Talkies writes it: nobody's hand
        return values
    typed = tomllib.loads(original).get(name)  # (_to_change: it can be read)
    if not isinstance(typed, dict):
        return values
    if renamed:
        old, new = renamed
        was, typed = ({new if k == old else k: v for k, v in one.items()} for one in (was, typed))
    return _merged(values, was, typed)


def _merged(
    values: Mapping[str, Any], was: Mapping[str, Any], typed: Mapping[str, Any]
) -> dict[str, Any]:
    """``values`` with each entry ``typed`` by hand that isn't as it ``was``, unless ``values``
    has another change to the same one."""

    merged, taken = dict(values), {key.casefold() for key in values}
    for key, text in typed.items():
        if key not in was:
            if key.casefold() not in taken:
                merged[key] = text
        elif key in values and all(isinstance(one, dict) for one in (values[key], was[key], text)):
            merged[key] = _merged(values[key], was[key], text)
        elif key in values and values[key] == was[key]:
            merged[key] = text
    return merged


def _toml(value: Any) -> str:
    """A value as TOML on one line. JSON's strings (line breaks as \\n included), numbers,
    booleans and lists are TOML's; a table is written inline."""

    if isinstance(value, dict):
        pairs = ", ".join(f"{_toml_key(key)} = {_toml(inner)}" for key, inner in value.items())
        return f"{{ {pairs} }}" if pairs else "{}"
    return json.dumps(value, ensure_ascii=False, default=str)


def _toml_key(key: str) -> str:
    return key if re.fullmatch(r"[A-Za-z0-9_-]+", key) else json.dumps(key, ensure_ascii=False)


def _as_section(original: str, name: str) -> str:
    """The file's text with a table written in another of TOML's ways, "behavior.paste = false" or
    "behavior = { paste = false }", under a [behavior] heading, where changes are written. One that
    isn't a table ("behavior = 5") stays as a comment, with the safe side, as it is read
    (load_config)."""

    if re.search(_header(re.escape(name)), _plain(original)):
        return original
    try:
        there = tomllib.loads(original).get(name)
    except tomllib.TOMLDecodeError:
        return original
    if there is None:
        return original
    first = re.search(_ANY_SECTION, _plain(original))
    top = original[: first.start()] if first else original
    line = rf"(?m)^[ \t]*{re.escape(name)}[ \t]*[.=][^\n]*(?:\n|\Z)"
    if not isinstance(there, dict):
        kept = re.sub(line, lambda found: f"{settings_file.UNREAD}{found[0].strip()}\n", top)
        made = kept + original[len(top) :]
        return _with_table(made, name, _SAFE) if name == "behavior" else made
    # Line by line as they are, less "behavior.": with what the person noted beside them. Else (as
    # for one in braces) written anew, below those notes.
    lines = [found[0].strip() for found in re.finditer(line, top)]
    prefix = rf"^{re.escape(name)}[ \t]*\.[ \t]*"
    as_were = "".join(f"{re.sub(prefix, '', one)}\n" for one in lines)
    parts = (part for one in lines for part in _STRINGS_AND_COMMENTS.findall(one))
    notes = "".join(f"{part}\n" for part in parts if part.startswith("#"))
    values = "".join(f"{_toml_key(key)} = {_toml(value)}\n" for key, value in there.items())
    rest = f"{re.sub(line, '', top)}{original[len(top) :].rstrip()}"
    for body in (as_were, notes + values):
        made = f"{rest}\n\n[{name}]\n{body}"
        # A value over several lines, or [behavior.more] further down: left as it was.
        with contextlib.suppress(tomllib.TOMLDecodeError):
            if tomllib.loads(made) == tomllib.loads(original):
                return made
    return original


def _with_table(original: str, name: str, values: dict[str, Any], *, in_order: bool = False) -> str:
    """The file's text with its [name] table of strings (or inline tables) replaced or added: by
    name, or ``in_order`` as ``values`` has them."""

    original = _as_section(original, name)
    plain = _plain(original)
    section = re.search(_header(re.escape(name)), plain)
    lines = "".join(
        f"{json.dumps(source, ensure_ascii=False)} = {_toml(target)}\n"
        for source, target in (
            values.items()
            if in_order
            else sorted(values.items(), key=lambda pair: pair[0].casefold())
        )
    )
    if section:
        next_section = re.search(_ANY_SECTION, plain[section.end() :])
        end = section.end() + next_section.start() if next_section else len(original)
        # A blank line before the next table (its comments included), as the file had.
        rest = original[end:]
        if next_section:
            comments = re.search(_LAST_COMMENTS, plain[section.end() : end])
            if comments:
                rest = comments.group(0) + rest
            rest = "\n" + rest
        return original[: section.end()] + "\n" + lines + rest
    return original.rstrip() + f"\n\n[{name}]\n" + lines


@_one_at_a_time
def save_setting(
    section_name: str, key: str, value: str | bool | int | float, path: Path | None = None
) -> None:
    """Persist one string, boolean or number setting without rewriting unrelated TOML settings."""
    path = path or config_dir() / "config.toml"
    _atomic_write_toml(path, _with_setting(_to_change(path), section_name, key, value))


def _with_setting(original: str, section_name: str, key: str, value: object) -> str:
    """The file's text with one setting replaced or added."""

    original = _as_section(original, section_name)
    section = re.search(_header(re.escape(section_name)), original)
    setting = f"{key} = {json.dumps(value, ensure_ascii=False)}\n"
    if section:
        next_section = re.search(_ANY_SECTION, original[section.end() :])
        end = section.end() + next_section.start() if next_section else len(original)
        body = original[section.end() : end]
        match = re.search(rf"(?m)^[ \t]*{re.escape(key)}[ \t]*=[^\n]*(?:\n|$)", body)
        if match:
            body = body[: match.start()] + setting + body[match.end() :]
        else:
            body = body.rstrip() + "\n" + setting
        return original[: section.end()] + body + original[end:]
    return original.rstrip() + f"\n\n[{section_name}]\n" + setting


def save_hold_key(binding: str, path: Path | None = None) -> None:
    """Persist the selected hold-key binding without rewriting unrelated TOML settings."""
    save_setting("behavior", "hold_key", binding, path)


def save_background(background: str, path: Path | None = None) -> None:
    """Persist the window's background ("rich", "subtle" or "off")."""
    if background not in BACKGROUNDS:
        raise ValueError(f"Not a background: {background}")
    save_setting("window", "background", background, path)


def save_initial_prompt(prompt: str, path: Path | None = None) -> None:
    save_setting("transcription", "initial_prompt", prompt, path)
