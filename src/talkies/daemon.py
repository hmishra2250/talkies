from __future__ import annotations

import contextlib
import functools
import gc
import json
import logging
import math
import os
import re
import secrets
import signal
import socket
import sqlite3
import struct
import subprocess
import sys
import threading
import time
import traceback
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path
from types import FrameType
from typing import Any
from urllib.parse import urlsplit

from . import (
    again,
    agents,
    ask,
    ask_todos,
    calendars,
    callwatch,
    chunks,
    cleanup,
    collections,
    command_key,
    context,
    crm,
    cues,
    destinations,
    diarize,
    earlier_text,
    edits,
    field_watch,
    files,
    finishing,
    fixed_lines,
    heard,
    hearing,
    history_rescue,
    importers,
    keylayout,
    landing,
    languages,
    live_speakers,
    macos_notify,
    macos_pasteboard,
    macos_window,
    meaning,
    meeting_analysis,
    meeting_words,
    menu_rows,
    mic,
    model_turns,
    modes,
    name_cues,
    nano,
    notefile,
    other_languages,
    outbound,
    own_words,
    passage_edit,
    pauses,
    place,
    questions,
    readback,
    redaction,
    remains,
    retention,
    return_key,
    roman,
    second_key,
    settings_file,
    shadow,
    shapes,
    share,
    shell_command,
    shortfall,
    speech_model,
    stepback,
    stopping,
    systap,
    terminals,
    turns,
    typed,
    unheard,
    update_flow,
    wayland,
    whereto,
    while_talking,
    whole,
    window_home,
)
from . import brief as briefs
from . import chat as meeting_chat
from . import ocr as screen_ocr
from .audio import (
    AUTOMATIC_MICROPHONE,
    DEFAULT_MICROPHONE,
    ONE_APP_ON_A_MAC,
    AudioError,
    NothingRecorded,
    automatic_microphone,
    input_devices,
    make_recorder,
    recorder_choices,
    tail_level,
)
from .call_signs import CallSigns, side_quiet
from .callwatch import CallWatch, Retries
from .cleanup import CleanupProfile
from .coding_choice import CodingChoice
from .companion import (
    ASSISTANTS,
    DEFAULT_PRESET,
    MeetingContext,
    assistant_target,
    build_context,
    combine_prompt,
    open_target,
    part_prompts,
)
from .config import (
    CHOICES,
    NUMBERS,
    SHADOW_PROVIDERS,
    SWITCHES,
    TEXTS,
    Config,
    dashboard_port_path,
    dashboard_token_path,
    data_dir,
    ensure_user_dirs,
    load_config,
    runtime_dir,
    save_hold_key,
    save_named_transforms,
    save_replacements,
    save_setting,
    save_snippets,
    save_styles,
    save_transforms,
    section_of,
    secure_user_dirs,
    state_dir,
    write_dashboard_port,
    write_dashboard_token,
)
from .dashboard import DashboardHandle, start_dashboard
from .dictionary_offers import DictionaryOffers
from .edit_contract import Contract, contract_for
from .edit_guard import KEPT, UNCHECKED, Verdict, judge
from .engine_process import make_transcriber
from .finishing import app_label, words_label
from .first_run import FirstRun
from .hotkeys import HotkeyListener, XInputHotkeyListener
from .ics import Event
from .injector import (
    NOT_IN_FRONT,
    EditRefused,
    FocusChanged,
    InjectionError,
    NotWhereStarted,
    TextInjector,
    UndoByHand,
    window_app_name,
)
from .key_watch import KeyWatch
from .live import (
    POLL_SECONDS,
    PREVIEW_POLL_SECONDS,
    LiveTranscript,
    LiveWords,
    copy_text,
    format_segments,
    speaker_label,
    speech_finder,
    wav_data_offset,
)
from .llm import (
    CLI_PROVIDERS,
    PROVIDERS,
    LocalProvider,
    Provider,
    ProviderError,
    SendingOff,
    SessionMissing,
    cli_provider,
)
from .llm.cli import find_cli
from .llm.gguf import file_provider
from .look_over import LookOver, used
from .media import Speakers, can_play
from .meeting_time import meeting_start, started, valid_zone
from .meetings import (
    ASK_FIRST,
    NAMED,
    MeetingEvent,
    MeetingSignal,
    MeetingWatcher,
    app_called,
    left_out,
)
from .misspelled import Dictated
from .notes_here import NotesHere
from .overlay import (
    LEVEL_KIND,
    PARTIAL_KIND,
    clock_text,
    mic_level,
    overlay_running,
    partial_tail,
    pill_kind,
    publish,
    reset_pill_position,
    start_overlay,
    stop_overlay,
)
from .panel import KEY_NAME, Panel, check_letter
from .platform import IS_MACOS, disk_full, in_words, settings_page
from .project_folder import FrontProject
from .project_terms import WrittenBefore
from .project_words import ProjectWords
from .recording import (
    DISK_FULL,
    FOLDER_GONE,
    MIC_SILENT,
    MIC_STOPPED,
    SILENCE_CHECK_SECONDS,
    ActiveRecording,
    LastPaste,
    Typed,
    folder_gone,
)
from .recording_health import inspect_audio
from .seams import after_pauses, joined
from .second_try import Tries
from .service_modes import KEY_PREFIX, ServiceModes
from .sound_check import SoundCheck
from .store import (
    EMPTY_WAV_BYTES,
    TEXT_COLUMNS,
    _wav_seconds,
    is_private,
    meeting_title,
    recording_sidecar,
    sidecar_made_private,
    write_note,
    write_sidecar,
)
from .takeout import TakeOut
from .taking_back import Replaced
from .templates import all_templates
from .templates import resolve as resolve_template
from .text import (
    CATEGORIES,
    STYLES,
    apply_backtrack,
    apply_snippets,
    apply_style,
    context_terms,
    learn_corrections,
    normalize_text,
    style_for,
    take_submit_command,
    vocabulary_terms,
)
from .transcriber import (
    AUTO_LANGUAGE,
    InLanguage,
    compute_type_choices,
    device_choices,
    in_language,
    resolve_model,
    spoken_language,
)
from .transforms import (
    CANCELLED,
    EDIT_SYSTEM,
    MAX_INSTRUCTION_CHARS,
    MAX_NAME_CHARS,
    MAX_TRANSFORMS,
    NO_CLI,
    TRANSFORM_SYSTEM,
    EditCancelled,
    Rewrite,
    cloud_editor,
    find_transform,
    instruction_for,
    model_here,
    rewrite,
    run_cancellable,
    timeout_seconds,
)
from .wall import Walled
from .writeup import (
    COMMAND_SYSTEM,
    DEFAULT_TEMPLATE,
    SYSTEM_PROMPT,
    chat,
    command_prompt,
    default_heading,
    find_model,
    instructions,
    is_cloud_model,
    is_loopback,
    keep_ticks,
    meeting_name,
    recommended_model,
    server_model,
)

LOG = logging.getLogger(__name__)
VALID_MODES = {"dictation", "note", "meeting", "command"}
# Recordings that can be shown in the window or handed to an assistant while they happen.
SHAREABLE_MODES = {"meeting", "note"}
# Command Mode hands a local model at most this much selected text (a small model's context).
COMMAND_SELECTION_CHARS = 12_000
# Command Mode and a transform the user asked for by its shortcut: how long the edit provider
# may take (a dictation's own rewrite is held to behavior.transform_timeout_seconds, or
# cloud_edit_timeout_seconds for a subscription CLI).
COMMAND_TIMEOUT = 120
# The pill counts the seconds while a model edits, from this many on.
EDIT_PROGRESS_AFTER = 2.0
# "Ask about this meeting" right after it ends still finds it, for this long.
RECENT_MEETING = timedelta(hours=3)
# How much of a meeting a write-up reads at once is the provider's window_chars: a local
# model's context is small, a cloud model's far larger. Each call to it may take this long.
WRITE_UP_TIMEOUT = 600
# Ask about your meetings: how long the model may take to answer.
ASK_TIMEOUT = 300
CHAT_TIMEOUT = meeting_chat.CHAT_TIMEOUT
PARTIAL_WRITE_UP = (
    "_Written from the later part of the meeting only: all of it is more than the local model "
    "can read. Claude or ChatGPT can write up the whole meeting._\n\n"
)
# Metadata the user made, kept when a recording is transcribed again.
KEPT_ON_RETRY = (
    "notes",
    "note_times",  # when each of their lines was typed (typed.py)
    "inputs_ended",  # how it was recorded, which a new transcription doesn't change
    "cut_short",
    "audio_missing",
    "call_ended",  # and how its call ended, and the call it may be the rest of (callwatch.py)
    "follows",
    "title",
    "sends",
    "summary",
    "summary_template",
    "summary_model",
    "summary_partial",
    # The transcript a write-up was made from (its fingerprint): a new transcription that
    # differs marks the write-up as made before the transcript was corrected.
    "summary_basis",
    # By the words of its lines: when a to-do was done, the day set for it, what a line the user
    # corrected first said, and that they did (corrections.py).
    "ticked",
    "ticked_by",  # the assistant that did, and its note (agent_todos.py)
    "due",
    "reworded",
    "corrected",
    "private",
    "dictation_mode",  # what it is cleaned as, this time and the next (modes.of_row)
    "project_words",  # and the names it is spelled with (ProjectWords.written_before)
    "chat_thread",  # the meeting's chat goes on with the new transcript
    "pauses",
    "file",  # the file it was made from (files.py)
    "shapes",  # each knows the text it was written from (shapes.py)
    # A new transcription has no names for the voices: the ones given stay (and go back on
    # the lines, when the new transcript is labelled by speaker too).
    "voices",
    "voices_status",
    "voices_error",
    # The calendar event the meeting was named after.
    "calendar",
    "never_send",  # whether that switch was on as it was recorded, and what was joined to it
    "joined",
    # Where an imported item came from, and its mark (store.as_imported): undoing the import finds
    # it, and sees that it has been worked on since.
    "source",
    "source_id",
    "imported",
    "imported_as",
    "inbox_sha256",  # and the recording's checksum, by which the inbox knows it (recording_inbox)
    # The records of the CRM it belongs to, and the key its receiver knows it by (crm_link).
    "crm",
    "crm_sync_key",
    # What was done with a dictation when it was made.
    "answered_question",
    "submitted",
    "send_held",
)
PRIVATE_SEND_REFUSAL = (
    "This is private, so Talkies doesn't send it anywhere. Turn Private off to send it."
)
NOTES_STAY_HERE = "Not sent: Claude Code and Codex were turned off for meeting notes"
PRIVATE_REFUSAL = (
    "This meeting is private: Talkies doesn't hand it to AI assistants. "
    "Turn Private off to share it."
)
DISCARDED_REFUSAL = (
    "This meeting was discarded: Talkies doesn't hand it to AI assistants. Restore it to share it."
)
DISCARDED_SEND_REFUSAL = "It was discarded meanwhile, so Talkies doesn't send it"
# An AI assistant asked to change something (rename a speaker, add a note or a word) with the
# setting off.
MCP_CHANGES_OFF = (
    "Assistants can only read Talkies: turn on Settings › Connections › "
    "“Lets AI assistants rename speakers, add notes, words and to-dos” first."
)
WRITE_UP_HANDOFF_CHARS = 120_000
# The most a meeting's typed notes may hold (the window's notes box stops there too).
MEETING_NOTES_CHARS = 100_000
# Asked when the model is missing and a recording is wanted: shown on the pill, and the window
# opens to its Download step.
DOWNLOAD_FIRST = "Download the speech model first"
# How long the answer to "is the speech model downloaded?" is trusted before looking again
# (status is polled every second; a `talkies download-model` in a terminal is seen this soon).
MODEL_CHECK_SECONDS = 5.0
# [transcription] settings a transcriber is built with (with the model): Settings changing one
# rebuilds it between recordings. initial_prompt, beam_size and vad_filter are read as it
# decodes, but from its own copy of the settings.
SPEECH_SETTINGS = (
    "language",
    "device",
    "compute_type",
    "cpu_threads",
    "beam_size",
    "vad_filter",
    "initial_prompt",
    "offline",
    "local_model",
    "native_language_beta",
)


def _refuse_a_merge(request: dict[str, Any], voices: Any) -> None:
    """An assistant may not give a voice the name another voice has: Talkies would merge the
    two, which is the user's call (in History)."""

    wanted = " ".join(str(request.get("name") or "").split()).casefold()
    if (
        wanted
        and isinstance(voices, dict)
        and any(
            key != request.get("voice")
            and isinstance(value, dict)
            and str(value.get("name") or "").casefold() == wanted
            for key, value in voices.items()
        )
    ):
        raise ValueError(
            "Another speaker already has that name; naming this one the same would merge "
            "them. Ask the user to do that in History."
        )


def _meeting_id(request: dict[str, Any]) -> int | None:
    return int(request["transcript_id"]) if request.get("transcript_id") else None


def _download_trip(name: str) -> outbound.Trip:
    what = f"the speech model {speech_model.version_label(name)}"
    return outbound.Trip(outbound.FETCHED, "Hugging Face", "model", what)


def _left_item(target: Any) -> tuple[int | None, str]:
    """How the record of what left this computer refers to a meeting (outbound.py): a saved
    one's History row, or the one being recorded, until it is saved."""

    if isinstance(target, ActiveRecording):
        return outbound.recording(target.started_at)
    return outbound.item(target)


def _same_recording(active: Any, request: dict[str, Any]) -> bool:
    """True unless the request names a recording (by its start) other than ``active``.

    The window sends the ``started_at`` it showed, so a page left on one meeting can't change
    the next one; requests without it (the CLI) mean whatever is being recorded.
    """

    wanted = request.get("started_at")
    return not wanted or str(wanted) == active.started_at.isoformat()


def _context_options(
    request: dict[str, Any], *, default_preset: str = DEFAULT_PRESET
) -> dict[str, Any]:
    minutes = request.get("minutes")
    transcript_id = request.get("transcript_id")
    return {
        "minutes": float(minutes) if minutes not in (None, "") else None,
        "preset": str(request.get("preset") or default_preset),
        # The meeting the window shows, so a newer note or meeting is not handed over instead.
        "transcript_id": int(transcript_id) if transcript_id not in (None, "") else None,
    }


TOGGLE_DEBOUNCE_SECONDS = 0.75
MEETING_POLL_SECONDS = 3.0
CALENDAR_POLL_SECONDS = 60.0
# behavior.meeting_detection's values that watch for calls (config.CHOICES; the rest is "off").
DETECTING = frozenset({"notify", "calendar", "auto", "zoom_meet"})
# The pill's offers to record (or join) a meeting stay up this long.
OFFER_HIDE_MS = 20000
# A meeting recorded within this long of an offer that named a calendar event is named after
# that event (the offer's Record, or the menu's), and Join opens that event's link.
OFFER_SECONDS = 180.0
# With the calendar on (behavior.meeting_reminder): Join and record is offered from a minute
# before an event with a call link until a minute after it starts, and recording a meeting in
# person (invitees, no call link) in its first two minutes. Once per event each.
JOIN_LEAD = timedelta(minutes=1)
JOIN_LATE = timedelta(minutes=1)
IN_PERSON_WINDOW = timedelta(minutes=2)
# The brief is offered this long before a meeting starts (and up to 5 minutes after).
BRIEF_LEAD = timedelta(minutes=5)
# The overlay offers Undo for this long after a paste (it hides after 1.5 s).
UNDO_PASTE_SECONDS = 10.0
START_WAIT_SECONDS = 2.0  # at most, before a paste: for a recording that is just starting
PILL_BACK_SECONDS = 1.5  # after this, a recording's pill comes back from under an error
FAILED_AGAIN_SECONDS = 60.0  # a job of the loop that goes on failing is logged this often
SEARCH_REST_SECONDS = 60.0  # before titles and notes are read on, where that stopped half way
_NOTIFICATION_ID: str | None = None
_NOTIFICATION_LOCK = threading.Lock()


def socket_path() -> Path:
    return runtime_dir() / "talkies.sock"


# macOS <sys/un.h>: getsockopt(SOL_LOCAL, LOCAL_PEERCRED) answers a struct xucred, whose
# cr_uid follows its 32-bit cr_version.
_SOL_LOCAL, _LOCAL_PEERCRED, _XUCRED_SIZE = 0, 0x001, 76


def peer_uid(connection: socket.socket) -> int | None:
    """The user id of the process at the other end of a Unix socket, None when unknown."""

    try:
        if sys.platform.startswith("linux"):
            raw = connection.getsockopt(
                socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")
            )
            return struct.unpack("3i", raw)[1]  # pid, uid, gid
        if sys.platform == "darwin":
            raw = connection.getsockopt(_SOL_LOCAL, _LOCAL_PEERCRED, _XUCRED_SIZE)
            return struct.unpack_from("=II", raw)[1]
    except (OSError, struct.error):
        return None
    return None


def notify(summary: str, body: str = "", *, urgency: str = "normal") -> None:
    global _NOTIFICATION_ID
    if IS_MACOS:
        # Routine progress is left to the overlay: it would only crowd Notification Centre.
        # The rest are posted by Talkies' own notification bundle (macos_notify.py).
        if urgency != "low":
            from .macos_notify import notify as mac_notify

            mac_notify(summary, body)
        return
    # notify-send can take tens of milliseconds, and "Transcribing…" is sent between the key
    # release and the transcription: one worker sends them in order, off the critical path.
    _NOTIFIER.submit(_notify_linux, summary, body, urgency)


_NOTIFIER = ThreadPoolExecutor(max_workers=1, thread_name_prefix="talkies-notify")


def _notify_linux(summary: str, body: str, urgency: str) -> None:
    global _NOTIFICATION_ID
    with _NOTIFICATION_LOCK:
        command = [
            "notify-send",
            "--app-name=Talkies",
            f"--urgency={urgency}",
            "--transient",
            f"--expire-time={5000 if urgency == 'critical' else 2200}",
            "--print-id",
        ]
        if _NOTIFICATION_ID:
            command.append(f"--replace-id={_NOTIFICATION_ID}")
        # "--" ends the options: a summary or body starting with "-" (an error's text) is
        # shown, not read as one of notify-send's options.
        command += ["--", summary]
        if body:
            command.append(body)
        try:
            result = subprocess.run(command, check=False, capture_output=True, text=True)
            notification_id = result.stdout.strip()
            if result.returncode == 0 and notification_id.isdigit():
                _NOTIFICATION_ID = notification_id
        except FileNotFoundError:
            LOG.info("%s: %s", summary, body)


def _clock(stamp: Any) -> str:
    """ "12:04" for an ISO time, in local time; "–" when it can't be read."""

    try:
        return datetime.fromisoformat(str(stamp)).astimezone().strftime("%H:%M")
    except ValueError:
        return "–"


def _failure_site(exc: Exception) -> str:
    """Keep useful stack locations without exception messages, locals or full paths."""
    return " > ".join(
        f"{Path(frame.f_code.co_filename).name}:{frame.f_code.co_name}:{line}"
        for frame, line in traceback.walk_tb((exc.__cause__ or exc).__traceback__)
    )


class RecordingSavedError(RuntimeError):
    """The failure has already been logged and its audio is in History."""


class StartFailedError(RuntimeError):
    """A recording ended as it began, and had words in it already."""

    pill = "Sound kept"  # beside "Can’t record"


class NoTranscriptError(RuntimeError):
    """Recognition or cleanup returned no text during a retry."""


_MOVED = object()  # Command Mode: the keyboard moved while the selection was read
_UNREAD = object()  # Command Mode: text was selected, and copying it gave nothing


def _has_selection(destination: Any) -> bool:
    """Whether the platform shows text selected where an edit starts (not a bare cursor)."""

    span = getattr(destination, "span", None)
    return span is not None and int(span[1]) > 0


def _at_bare_cursor(destination: Any) -> bool:
    """Whether an edit starts with only the cursor placed, nothing selected (as far as the
    platform shows it)."""

    return bool(getattr(destination, "bare_cursor", False))


@dataclass(frozen=True, slots=True)
class CalendarOffer:
    """An offer that named a calendar event: the meeting recorded from it is named after the
    event, and Join opens the event's call link. Kept in memory only, never saved."""

    event: Event
    action: str  # the pill's: record_meeting or join_meeting
    reason: str  # how the event was found (calendars.Match.reason), or "offer"
    at: float  # time.monotonic() when it was offered


def _channel_details(live: LiveTranscript) -> dict[str, object]:
    """Record the policy used at capture time and how often it split the tracks."""

    if live.adaptive_channels:
        return {
            "channels": "adaptive",
            "adaptive_chunks": live.adaptive_chunks,
            "adaptive_echo": live.adaptive_echo,
        }
    return {"channels": "separate" if live.by_channel else "mixed"}


def _transcribe_again(
    transcriber: Any, path: Path, item: dict[str, Any], *, channel_mode: str = "mixed"
) -> tuple[str, dict[str, Any]]:
    """A saved recording through ``transcriber`` again.

    A meeting whose lines were labelled by speaker is labelled again, the way a meeting is while
    it records (with the selected channel policy), so the voices named on
    its lines can go back on them. Anything else, or audio that can't be read that way, is
    transcribed as one text.
    """

    previous = json.loads(str(item.get("metadata_json") or "{}"))
    words = getattr(transcriber, "transcribe_words", None)
    samples = getattr(transcriber, "transcribe_samples", None)
    if item.get("mode") == "meeting" and previous.get("segments") and (words or samples):
        try:
            with path.open("rb") as handle:
                found = wav_data_offset(handle.read(4096))
            if found is not None and found[2] == 16000:  # what transcribe_samples takes
                live = LiveTranscript(
                    path,
                    words or samples,
                    fill_holes=_careful(transcriber),
                    speech=speech_finder(transcriber),
                    by_channel=channel_mode == "separate",
                    adaptive_channels=channel_mode == "adaptive",
                    meeting=True,
                    parts=[float(gap["at"]) for gap in previous.get("pauses") or []],
                )
                segments = live.finish()  # read the saved file with the same meeting cuts
                if live.healthy and segments:
                    offset, channels, rate = found
                    frames = (path.stat().st_size - offset) / (2 * channels)
                    config = getattr(transcriber, "config", None)
                    return " ".join(segment.text for segment in segments).strip(), {
                        "language": getattr(config, "language", None),
                        "duration": round(frames / rate, 2),
                        "model": getattr(config, "model", None),
                        "backend": transcriber.backend,
                        **_channel_details(live),
                        "segments": [segment.as_dict() for segment in segments],
                    }
        except Exception as exc:  # noqa: BLE001 - the whole file as one text still works
            LOG.warning("Couldn't transcribe the meeting by speaker again: %s", exc)
    return transcriber.transcribe(path)


def _model_label(model: object) -> str | None:
    """How a meeting's or voice note's Markdown note names the model that transcribed it
    ("Parakeet v3", "Whisper small.en"); None when it isn't known."""

    return speech_model.version_label(speech_model.disk_name(str(model))) if model else None


def _heard_by(item: dict[str, Any], metadata: dict[str, Any]) -> dict[str, Any]:
    """``item`` for cleaning what was just heard of it (``metadata``): the model that heard it now
    may have been asked for the names on the call where the one before was not, or the reverse
    (TalkiesService._heard_names)."""

    kept = {**earlier_text.metadata_of(item), "backend": metadata.get("backend")}
    return {**item, "metadata_json": json.dumps(kept)}


def _changed_since(item: dict[str, Any], now: dict[str, Any] | None) -> str:
    """Why the new transcription of ``item``, the row as it was when it began, isn't saved over
    the row as it is ``now``: what the user did meanwhile stays. "" when nothing was done."""

    if now is None:
        return "Transcript not found"
    if now["status"] == "cancelled" and item["status"] != "cancelled":
        return "It was discarded meanwhile, so it was left as it is"
    if item["audio_path"] and not now["audio_path"]:
        return "Its recording was deleted meanwhile, so its text was left as it is"
    if any(now[key] != item[key] for key in TEXT_COLUMNS):
        return "Its text was changed meanwhile, so it was left as it is"
    return ""


def _careful(transcriber: Any) -> Any:
    """The transcriber's slower, careful pass (Parakeet's beam search), for the stretches of a
    meeting its first pass left without words; None when it has none."""

    words = getattr(transcriber, "transcribe_words", None)
    return functools.partial(words, careful=True) if words else None


def _without_voiceprints(voices: dict[str, Any]) -> dict[str, Any]:
    """Keep speaker labels and names without storing or exposing their voiceprints."""

    return {
        key: {name: value for name, value in voice.items() if name != "embedding"}
        for key, voice in voices.items()
    }


def _carry_voices(
    segments: list[dict[str, Any]], previous: list[dict[str, Any]] | None
) -> list[dict[str, Any]]:
    """The voices on an earlier transcript's lines, on a new transcript's lines of the same
    recording: each line takes the voice heard longest while it was said, on its own side. One
    earlier line that is most of it also hands on that the user chose its speaker, or that nobody
    could tell who it was.

    A line heard on the microphone alone takes the side found for it as well, the user's own too:
    the new transcript says only "mic", or "you" where nothing showed that a call was on."""

    out = []
    for segment in segments:
        item = {key: value for key, value in segment.items() if key != "voice"}
        heard: dict[tuple[str, str], float] = {}  # (voice, side found for the microphone's)
        only_mic = 0.0
        longest, most = 0.0, None  # the earlier line that is most of this one
        for old in previous or []:
            from_mic = "mic" in (old.get("speaker"), old.get("heard"))
            if (
                item.get("speaker") not in ("mic", "you")
                if from_mic
                else not item.get("speaker") or old.get("speaker") != item["speaker"]
            ):
                continue
            overlap = min(float(item["end"]), float(old["end"])) - max(
                float(item["start"]), float(old["start"])
            )
            if overlap > longest:
                longest, most = overlap, old
            if overlap > 0 and (from_mic or old.get("voice")):
                who = (str(old.get("voice") or ""), str(old["speaker"]) if from_mic else "")
                heard[who] = heard.get(who, 0.0) + overlap
                only_mic += overlap if from_mic else 0.0
        if only_mic >= live_speakers.NAME_COVERAGE * (float(item["end"]) - float(item["start"])):
            item["speaker"] = "mic"  # until one of them is clear, below
        if heard:
            # Retry can change the line boundaries. A sliver of the previous
            # speaker or an ambiguous overlap cannot identify the new line.
            ranked = sorted(heard.items(), key=lambda pair: pair[1], reverse=True)
            (voice, side), overlap = ranked[0]
            duration = float(item["end"]) - float(item["start"])
            if overlap >= live_speakers.NAME_COVERAGE * duration and (
                len(ranked) == 1 or overlap >= live_speakers.NAME_MARGIN * ranked[1][1]
            ):
                if side in ("you", "them"):
                    item = diarize.from_microphone(item, voice or None)
                elif voice:
                    item["voice"] = voice
        if (
            most is not None
            and longest >= live_speakers.NAME_COVERAGE * (float(item["end"]) - float(item["start"]))
            and all(item.get(key) == most.get(key) for key in ("speaker", "voice"))
        ):
            if most.get(passage_edit.VOICE_FIXED):
                item[passage_edit.VOICE_FIXED] = True
            elif most.get("attribution") and not item.get("voice"):
                item["attribution"] = most["attribution"]
        out.append(item)
    return out


def _strip_fences(text: str) -> str:
    """A model that wrapped its answer in a Markdown code fence anyway: just the answer."""

    match = re.fullmatch(r"\s*```[\w-]*\n(.*?)\n?```\s*", text, flags=re.DOTALL)
    return match.group(1) if match else text.strip()


# The requests that start a recording or end one.
CAPTURE_COMMANDS = frozenset(
    {
        "start",
        "stop",
        "cancel",
        "toggle",
        "hands_free",
        "record_note",
        "stop_note",
        "record_meeting",
        "use_builtin_mic",
    }
)
# What the one thread that takes requests from the socket sees to itself, in the order they come:
# what begins, ends or pauses a recording, and the end of Talkies. None of them waits for a model.
# Anything else may (a chat's answer, a recording transcribed again), and is answered from a thread
# of its own: `talkies toggle`, the menu's Stop and the look at how long a recording runs all wait
# for this one.
ANSWERED_IN_TURN = (
    CAPTURE_COMMANDS | {"pause", "resume", "toggle_pause", "shutdown"} | cues.ACTIONS.keys()
)
# How long that thread waits for a client to send its request, or to take an answer from it: they
# send it as they connect. One that is slower is read, and answered, on a thread.
AT_ONCE_SECONDS = 0.25
REQUEST_SECONDS = 10.0  # for the rest of a request, there
ANSWER_SECONDS = 60.0  # for an answer to be taken, there
# How many are answered at once, and how many read: a script gone wild is told that Talkies is busy.
# What is ANSWERED_IN_TURN never counts, nor does the wait for the text of a recording.
ANSWERS_AT_ONCE = 32
LAST_ANSWERS_SECONDS = 2.0  # what Talkies gives the answers under way as it ends
BUSY = "Talkies is busy"
# Asked to end, or pause, a recording that is over: nothing is done, and nothing went wrong.
RECORDING_ENDED = {"ok": False, "error": "That recording has ended", "ended": True}
WORD_SECONDS = 0.5  # a start that failed sooner has no word in it: the key's click and the room
UPDATE_HOLD_SECONDS = 60.0  # how long an installer's hold refuses new recordings, at most
# The pill's level meter: the peak of the last tenth of a second, sent about 12 times a second.
LEVEL_WINDOW_SECONDS = 0.1
LEVEL_INTERVAL_SECONDS = 0.08
# About -72 dBFS: a muted or dead microphone gives (near) zeros. The quietest real pauses measured
# on a MacBook microphone peaked at -50 to -60 dBFS, so a quiet room never counts as silent.
SILENT_PEAK = 0.00025
LIMIT_WARNING_SECONDS = 30
# How often Automatic looks again at the microphones connected, between recordings.
MICROPHONE_RANK_SECONDS = 20.0
# Suggestions from fixes made in other apps, kept until answered (the newest this many).
LEARNED_KEPT = 20


def watch_field(
    target: str | None, pasted: str, on_region: Callable[[str], None], stop: threading.Event
) -> str:
    """Watch the field a dictation was pasted into (field_watch.watch): through Accessibility on a
    Mac, through AT-SPI in the Linux helper (linux_context.watch_edits). Says how it ended."""

    if IS_MACOS:
        field = context.field(target)
        return (
            field_watch.UNREADABLE
            if field is None
            else field_watch.watch(field, pasted, on_region, stop)
        )
    from .linux_context import watch_edits

    return watch_edits(pasted, on_region, stop, window=target)


CALL_LOST = "Not hearing the call"
ONLY_MIC = "Only mic audio"
# A call that works is seldom exactly silent this long: there is some noise on the line.
CALL_SILENT_SECONDS = 30.0
_MIC_HINT = (
    "Talkies hears nothing. Check the input device in System Settings › Sound, and that the "
    "microphone isn’t muted."
    if IS_MACOS
    else "Talkies hears nothing. Check the input device in Sound settings, and that the "
    "microphone isn’t muted."
)


class _Edit:
    """One edit by a model, for Cancel: its event, and the CLI processes it started.

    A CLI passes the gate (llm.cli.run_cli) just before it sends the text. Registering there
    and stopping here happen under one lock, so a process is either seen by Cancel or refused
    before it sends anything; once the edit is over (closed), nothing more is sent for it.
    """

    def __init__(self) -> None:
        self.cancel = threading.Event()
        # An edit in the cloud: whether the user still has edits made there.
        self.allowed: Callable[[], bool] | None = None
        self._lock = threading.Lock()
        self._kills: list[Callable[[], None]] = []
        self._closed = False

    def gate(self, kill: Callable[[], None]) -> Callable[[], None]:
        with self._lock:
            if self._closed or self.cancel.is_set():
                raise ProviderError("Cancelled before anything was sent")
            if self.allowed is not None and not self.allowed():
                raise ProviderError("Not sent: editing in the cloud was turned off")
            self._kills.append(kill)

        def release() -> None:
            with self._lock:
                if kill in self._kills:
                    self._kills.remove(kill)

        return release

    def stop(self) -> None:
        with self._lock:
            self.cancel.set()
            kills, self._kills = self._kills, []
        for kill in kills:
            kill()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            kills, self._kills = self._kills, []
        for kill in kills:
            kill()


class MeetingModelUnavailableError(RuntimeError):
    """A meeting model failed, independently of the model used for dictation."""


class MeetingEngine:
    """The chosen meeting engine, with an optional safe stand-in if it cannot load.

    Ordinary dictation models can stand in for meetings. Cohere is dictation-only, so its
    meeting engines use their own local fallback and retain failures for retry in History.
    """

    def __init__(self, engine: Any, dictation: Callable[[], Any] | None) -> None:
        self._engine = engine
        self._original = str(getattr(getattr(engine, "config", None), "model", "") or "")
        self._dictation = dictation  # dictation's transcriber as it is now
        self._lock = threading.Lock()
        self.failure: str | None = None  # "Parakeet v3 couldn't load", once it failed

    @property
    def current(self) -> Any:
        return self._dictation() if self.failure and self._dictation is not None else self._engine

    @property
    def config(self) -> Any:
        return getattr(self.current, "config", None)

    @property
    def loaded(self) -> bool:
        return bool(getattr(self.current, "loaded", False))

    @property
    def backend(self) -> str:
        return str(getattr(self.current, "backend", ""))

    @property
    def notice(self) -> str | None:
        """Why a meeting uses a stand-in or waits for a supported local model."""

        current = str(getattr(self.config, "model", "") or "")
        failure = self.failure
        if not failure and self.loaded and current != self._original:
            failure = f"{speech_model.version_label(self._original)} couldn’t load"
        if not failure:
            return None
        if self.failure and self._dictation is None:
            return f"{failure}. Download a meeting model in {settings_page()} to retry."
        return f"{failure}, so meetings use {speech_model.version_label(current)}"

    def load(self) -> None:
        if not self.failure:
            engine = self._engine
            try:
                engine.load()
                return
            except Exception:  # noqa: BLE001 - use only the permitted stand-in
                name = str(getattr(getattr(engine, "config", None), "model", "") or "")
                with self._lock:
                    if self.failure is None:
                        LOG.exception("%s couldn't load for meetings", name)
                        self.failure = f"{speech_model.version_label(name)} couldn’t load"
                        with contextlib.suppress(Exception):
                            engine.close()
        if self._dictation is None:
            raise MeetingModelUnavailableError(self.notice)
        self._dictation().load()

    def transcribe(self, audio_path: Path) -> tuple[str, dict[str, Any]]:
        self.load()
        return self.current.transcribe(audio_path)

    def transcribe_samples(self, samples: Any) -> list[tuple[float, float, str]]:
        self.load()
        return self.current.transcribe_samples(samples)

    def transcribe_words(self, samples: Any, *, careful: bool = False) -> list[tuple[Any, ...]]:
        """Parakeet's segments with word times; a Whisper's, without, when it transcribes."""

        self.load()
        current = self.current
        words = getattr(current, "transcribe_words", None)
        return words(samples, careful=careful) if words else current.transcribe_samples(samples)

    def spoken_language(self, samples: Any) -> tuple[str, float] | None:
        self.load()
        return spoken_language(self.current, samples)

    def in_language(self, language: str) -> Any:
        def run(call: Callable[[Any], Any]) -> Any:
            self.load()
            return call(self.current)

        return InLanguage(self, language, run)

    def speech(self, samples: Any, rate: int) -> list[tuple[float, float]]:
        """Where there is speech, from the process of whichever model has the meeting now."""

        self.load()
        return speech_finder(self.current)(samples, rate)

    def speech_chances(self, samples: Any) -> Any:
        self.load()
        return (getattr(self.current, "speech_chances", None) or chunks.speech_chances)(samples)

    def close(self) -> threading.Thread | None:
        """Lets go of the model made for meetings, never dictation's. As the engine's own close:
        a thread to wait for, when it ends on one."""

        return None if self.failure else self._engine.close()


class TalkiesService:
    def __init__(self, config: Config | None = None) -> None:
        ensure_user_dirs()
        self.config = config or load_config()
        from .recording_inbox import RecordingInbox
        from .shared_words import SharedWords

        self.shared_words = SharedWords(self)
        self.recording_inbox = RecordingInbox(self)
        self.recorder = make_recorder(self.config.audio)
        self._recorder_for = self.config.audio.recorder  # Settings' choice it was made for
        self.shortfall_told = False  # said once until Talkies restarts (finishing.stop_capture)
        self.gating_microphones: set[str] = set()  # that make zeros of silence (shortfall.py)
        nano.keep_parakeet(self.config.transcription)
        # The model "auto" resolved to when the transcriber was made (before any fallback to
        # Whisper on loading), so a better one arriving on disk is noticed once.
        self._resolved_model = resolve_model(self.config.transcription)
        self.transcriber = make_transcriber(self.config.transcription, fallback=True)
        self._pace = whole.Pace()  # how long dictations have taken to transcribe lately
        # What the transcriber was built for (the model resolved, the language), and whether
        # Settings changed either since: applied between recordings, never during one.
        self._built_for = self._speech_key()
        self._speech_pending = False
        # The models a language put out of use, each with the one it put there (_set_speech).
        self._put_aside: dict[str, tuple[str, str]] = {}
        # The model chosen for meetings (transcription.meeting_model) when it isn't dictation's:
        # (what it was built for, the transcriber). Made when a meeting first needs it.
        self._meeting: tuple[tuple[Any, ...], MeetingEngine] | None = None
        self._meeting_lock = threading.RLock()  # the download's thread may let it go too
        self.injector = TextInjector(
            restore_clipboard=self.config.behavior.restore_clipboard,
            restore_delay_ms=self.config.behavior.clipboard_restore_delay_ms,
            readable_terminals=self.config.behavior.readable_terminals,
            restores_later=True,
            marks_passing=True,
            on_unasked=self._paste_unasked,
        )
        self.store = history_rescue.opened()
        self._unread: dict[str, Any] | None = history_rescue.trouble(self.store)
        self._seen: set[str] = set()  # of the settings file's troubles, until the next start
        self._separating: set[int] = set()  # meetings whose voices are being told apart now
        self._retrying: set[int] = set()  # recordings being transcribed again
        self._clock = retention.Clock(state_dir() / "last-seen.json")
        # First: what is too old is deleted where it is now, and what is known isn't recovered.
        self._at_start("Finding recordings that were moved", self._find_moved)
        self._at_start("Deleting old audio", self._prune_audio)
        self._at_start("Recovering recordings", self._recover_audio)
        self._last_audio_prune = time.monotonic()
        self._last_left_prune = float("-inf")
        self._last_words_prune = float("-inf")
        self._words_pruning = threading.Lock()  # one clean-up of old dictations at a time
        self._search_thread: threading.Thread | None = None  # ready_search_if_idle
        self._search_again = float("-inf")
        self.active: ActiveRecording | None = None
        # Held by whatever must have Talkies to itself: a recording being finished, a retry, a
        # setting being changed. Most requests are refused while it is held ("Talkies is busy").
        self._operation_lock = threading.Lock()
        self._operator: int | None = None  # the thread that holds it for a request or a finish
        # Held for as long as it takes to start the recorder or to stop it, and to change
        # ``active``. Those don't need the operation lock: a key pressed while the last words are
        # transcribed records at once. With both, the operation lock is taken first; the locks
        # about the models are taken after this one, and never held while waiting for it.
        self._capture_lock = threading.RLock()
        self._starting = False  # a recording is being started, and isn't ``active`` yet
        self._ending = False  # a recording is being ended, and isn't in _finishing yet
        self._pill_lock = threading.Lock()  # between looking at ``active`` and the pill
        self.stepback = stepback.StepBack(
            self.store.recent_dictations, self._show_said, is_private=is_private
        )
        self.menu_rows = menu_rows.Rows(
            self.store.database,
            # Asked twice a second: it never waits for whoever is writing.
            functools.partial(self.store.recent_dictations, waits=0),
            is_private=is_private,
        )
        # The coding agents that wait for the user, and the way to them and back.
        self.agents = agents.Agents(
            self,
            shown=terminals.Terminals(
                lambda: self.injector.capture_target(),
                asked=state_dir() / "terminals-asked.json",
                asking=self._ask_for_tabs,
            ),
            say=self._say_now,
            app_name=lambda target: finishing.app_label(window_app_name(target)),
        )
        self._turns = turns.Turns(self._operating)
        self._last_toggle_request = float("-inf")
        self._last_model_activity = time.monotonic()
        self._warming_thread: threading.Thread | None = None
        self._warm_lock = threading.Lock()
        self._warm_again = False  # asked to warm while a warm-up ran: once more when it ends
        self.dashboard_url: str | None = None
        self.hotkeys: HotkeyListener | None = None
        # A coding agent's question, answered by the next dictation (behavior.mcp_ask_by_voice).
        self.questions = questions.Questions(
            self,
            publish=lambda state: publish(state),
            notify=lambda *text, **how: notify(*text, **how),
            on_pill=pill_kind,
            pill_running=overlay_running,
        )
        self._last_paste: LastPaste | None = None
        self._typed: Typed | None = None  # what a spoken edit would change
        self._held: landing.Held | None = None  # a dictation the pill asks where to paste
        self.modes = ServiceModes(self)
        self.coding = CodingChoice(self)
        self.panel = Panel(self)
        self.look = LookOver(self)
        # A call the calendar confirms counts sooner (meetings.MeetingWatcher.confirm).
        self.meeting_watcher = MeetingWatcher.with_signs(
            CallSigns(quiet=self._call_is_quiet),
            confirm=lambda signal: self._calendar_match(signal) is not None,
        )
        # What became of each call: offers, "Always record", a dropped call's two parts.
        self.calls = CallWatch(
            self,
            state_dir() / "calls.json",
            publish=self._say,
            notify=lambda *words, **how: notify(*words, **how),
        )
        self._at_start("Finding the calls to join", self.calls.recover)
        # The user's calendar (off until Settings turns it on): meeting names and briefs.
        self.calendar = calendars.CalendarReader(lambda: self.config.behavior)
        # The calendar event the last offer named, for the meeting recorded from it.
        self._offer: CalendarOffer | None = None
        self._offered: set[tuple[str, str, str]] = set()  # (kind, uid, start) offered already
        self._upcoming: dict[str, Any] | None = None  # the next meeting and its brief
        self._briefed: set[tuple[str, str]] = set()  # (uid, start) already announced
        self.speakers = Speakers(state_dir() / "muted.json", data_dir() / "sounds")
        self._detected_recording = False  # the current meeting recording was started by detection
        self._writing_up: set[int] = set()  # meetings being written up now
        self._writing_lock = threading.Lock()
        self.analysis = meeting_analysis.Analysis(self)
        # Making a saved meeting private and handing it to a cloud CLI take turns: a send checks
        # privacy and registers how to cancel itself under this lock (_send_gate), and
        # set_private marks the meeting and cancels its sends under it before it answers.
        self._privacy_lock = threading.Lock()
        # Private and the place in History of a recording that is being saved. A send holds the
        # lock above while its request goes out, up to 20 s on a stalled network; saving, which
        # the talk key and the paste wait for, takes only this one. Taken inside the other.
        self._saving_lock = threading.Lock()
        # A model editing text now (Command Mode, a transform, a dictation's rewrite): Cancel on
        # the pill (or `talkies cancel`) sets the event and kills a CLI's run. Read outside the
        # operation lock, which the edit holds.
        self._edit_lock = threading.Lock()
        self._edits: set[_Edit] = set()  # the edits a model is doing now (Cancel stops them)
        self._sending: dict[int, set[Callable[[], None]]] = {}
        # The same for the meeting being recorded: its chat's CLI runs, stopped when it is made
        # private.
        self._live_sending: set[Callable[[], None]] = set()
        # Chats about meetings (chat.py): one turn at a time per thread, which Cancel stops.
        self.chats = meeting_chat.ThreadStore(state_dir() / "chats", state_dir() / "chat-sessions")
        self._chat_locks: dict[str, threading.Lock] = {}
        self._chat_runs: dict[str, Callable[[], None]] = {}  # thread -> kill its CLI's run
        self._chat_stopped: set[str] = set()  # threads whose turn Cancel stopped
        self._chat_create = threading.Lock()  # one thread per meeting, made once
        # Threads whose meeting was made private while a turn might be under way: the gate is
        # checked by thread too, as a live meeting's turn outlives the recording (it is saved).
        self._private_chats: set[str] = set()
        # The meeting or note stop() is transcribing: notes typed meanwhile still reach it.
        # Recorded, and not yet pasted and in History: the one being finished, and those whose
        # turn comes after it (turns.py).
        self._finishing: list[ActiveRecording] = []
        self._held_until = 0.0  # monotonic: no new recording before this (an update's quit)
        # The recording whose call ended while Talkies was too busy to stop it.
        self._auto_stop_pending: ActiveRecording | None = None
        self._auto_start_pending = False  # a call started but Talkies couldn't record it yet
        self._limit_stops = Retries(time.monotonic)  # of a dictation at its time limit
        self._alternate: tuple[tuple[Any, ...], Any] | None = None  # speech settings and engine
        self._alternate_used = 0.0
        self._compare_lock = threading.Lock()
        self._notes_lock = threading.Lock()  # two assistants may add to the same notes at once
        self._sidecar_lock = threading.Lock()  # nothing else is waited for with it
        self._compared: dict[tuple[int, str], tuple[str, dict[str, Any]]] = {}
        self.replaced = Replaced()  # texts replaced in the window, for ⌘Z there
        self.rewritten: dict[int, str] = {}  # the key there to a meeting's notes before the last
        # A meeting's voices are read, changed and saved whole by naming one and by telling
        # them apart: one at a time, or the later would save the voices the earlier replaced.
        self._voices_lock = threading.RLock()
        # Recordings being deleted permanently, and ones being transcribed again (_retrying),
        # under _writing_lock: one never runs while the other does.
        self._retry_lock = threading.Lock()  # one recording is transcribed again at a time
        self._deleting: set[int] = set()
        # The speech model: downloaded or not (looked up now and then), and its download.
        self.download = speech_model.Download()
        self._download_for = "dictation"  # or "meetings": which model the download is for
        # Ask finds lines by meaning too, once Settings has turned it on (meaning.py).
        self.meaning = meaning.Meaning(
            self.store,
            wanted=lambda: self.config.behavior.search_by_meaning,
            older=lambda: self.config.behavior.search_by_meaning_older,
            busy=lambda: bool(self._separating or self.files.busy) or not self._model_idle(),
        )
        # What earlier versions deleted from History is cleared from its file, once (remains.py).
        self.remains = remains.Remains(self.store, idle=self._nothing_under_way)
        self._model_ready: bool | None = None
        self._model_load_failed_for: tuple[Any, ...] | None = None
        self._model_upgrade: str | None = None  # the default, offered while another stands in
        self._model_checked = float("-inf")
        self._model_lock = threading.Lock()  # the window and the menu ask at once
        self._switch_checked = float("-inf")
        # Transcribers replaced by a newly downloaded model, closed once nothing uses them.
        self._retired: list[Any] = []
        # Automatic's microphone: {"device": the one chosen or None, "reason", "at": monotonic},
        # looked up again now and then in the background (listing them takes ~0.1-0.2 s).
        self._automatic: dict[str, Any] | None = None
        self._ranking = threading.Lock()
        # The daemon's: turns the hold-key listener on or off (Settings, behavior.hold_hotkey).
        self.hold_hotkey_changed: Callable[[bool], None] | None = None
        # The daemon's too: listen for the talk key afresh, once what it needs is allowed.
        self.listen_again: Callable[[], None] | None = None
        # The setup page and Home (first_run.py, window_home.py). The daemon ends when the page
        # asks for a restart (a permission macOS gives only to a new process), and the app that
        # looks after it starts another.
        self.first_run = FirstRun(self)
        self.sound_check = SoundCheck(self)
        self.notes_here = NotesHere(self)  # a model fetched to write notes with (notes_here.py)
        self.restart_requested = False
        self.starting_again = 0.0  # when the window was told that Talkies restarts by itself
        # Audio and video files added in the window.
        self.model_turns = model_turns.ModelTurns(self)  # a file's pieces, a retry's
        self.files = files.FileJobs(self, data_dir() / "added-files")
        self.takeout = TakeOut(self)  # everything out as a folder (Your things)
        self.last_clip: Path | None = None  # what "Show in Finder" shows (clips.py)
        # Dictionary entries suggested by fixes made where a dictation was pasted (field_watch.py),
        # waiting for the user: {"heard", "written", "transcript_id", "app"}. Memory only.
        self.second = second_key.SecondKey(self)  # corrections of the last dictation
        self.reader = readback.Reader(self)
        self.shapes = shapes.Shapes(self)
        self._learned: list[dict[str, Any]] = []
        self._learned_lock = threading.Lock()
        self._learning_sources: dict[int, dict[threading.Event, threading.Event | None]] = {}
        self._edit_watch = threading.Event()  # set: the current watch looks once more and ends
        self._watch_token = 0  # changed when learning is turned off: watches running are void
        self._learned_revision = 0  # changes with every change to the suggestions
        # The names of the project in front, for the folders the user allows (project_words.py).
        self.project_words = ProjectWords(lambda: self.config, self._ask_about_projects)
        # Names that History shows in several spellings, to add to the dictionary in one go.
        self.dictionary_offers = DictionaryOffers(
            lambda: [Dictated(**row) for row in self.store.own_words()],
            lambda: self.store.words_mark(),
            lambda: self.config,
            self.add_replacements,
            self._tell_of_misspelled,
            lambda: not self.idle,
        )
        # Shadow cleanup (shadow.py): a second editor's version of each pasted dictation, written
        # in the background and kept beside it. Off unless behavior.shadow_provider is set.
        self.shadow = shadow.ShadowCleanup(self.store, lambda: self.config.behavior)
        # Checking for updates (update_flow.py): when the user asks, or once a day with
        # behavior.check_for_updates on. ``notify`` is looked up at each call, for the tests.
        self.updates = update_flow.Updates(
            lambda: self.config.behavior.check_for_updates,
            lambda *said: notify(*said),
            copy=lambda text: self.injector.inject(text, paste=False),
        )

    @property
    def _model_name(self) -> str:
        """The model actually in use: "auto" resolved, or Whisper standing in for Parakeet."""

        return self._name_of(self.transcriber)

    def _name_of(self, transcriber: Any) -> str:
        """The model ``transcriber`` runs (Whisper once it stands in for a Parakeet)."""

        config = getattr(transcriber, "config", None)
        return str(getattr(config, "model", None) or self.config.transcription.model)

    # ---- the model meetings are transcribed with ------------------------------------------------

    def _meeting_problem(self, chosen: str) -> str | None:
        """Why the model chosen for meetings can't transcribe one now; None when it can."""

        name = speech_model.disk_name(chosen)
        label = speech_model.version_label(name)
        language = self.config.transcription.language
        if not speech_model.runs_here(chosen):
            return f"{label} can’t run on this computer"
        if not speech_model.model_speaks(chosen, language):
            spoken = languages.name(language or "") if language != AUTO_LANGUAGE else ""
            if spoken:
                return f"{label} doesn’t know {spoken}"
            return f"{label} can’t hear which language is spoken"
        if not speech_model.on_disk(name):
            return f"{label} isn’t downloaded"
        return None

    def _meeting_engine(self) -> tuple[Any, str | None]:
        """The transcriber a meeting uses (one starting now, or one transcribed again), and why
        it isn't the model chosen for meetings when it can't be (dictation's is used instead).
        Called under the capture lock.

        Empty (Same as dictation), or a choice that comes to the model dictation has loaded with
        the same settings, is dictation's own transcriber: one model in memory, not two. Another
        is made the first time a meeting needs it, and loads as that meeting transcribes; it is
        let go once the choice changes, or with dictation's when both have been idle.

        With the experimental Nano for dictation, "Same as dictation" is Parakeet v3
        (nano.meetings_model): meetings, and voice notes too, never go to Nano."""

        chosen = nano.meetings_model(self.config.transcription)
        problem = self._meeting_problem(chosen) if chosen else None
        if self._nano_dictation():
            return self._cohere_meeting_engine(chosen, problem)
        dictating = speech_model.version_label(self._model_name)
        with self._meeting_lock:
            if not chosen or problem:
                self._drop_meeting()
                return (
                    self.transcriber,
                    f"{problem}, so meetings use {dictating}" if problem else None,
                )
            config = replace(self.config.transcription, model=chosen)
            key = (resolve_model(config), *self._speech_settings())
            if key == self._built_for:
                self._drop_meeting()
                # Dictation's model was this one, but it couldn't load and another stands in.
                if self.transcriber.loaded and self._model_name != key[0]:
                    label = speech_model.version_label(key[0])
                    return self.transcriber, f"{label} couldn’t load, so meetings use {dictating}"
                return self.transcriber, None
            if self._meeting is None or self._meeting[0] != key:
                self._drop_meeting()
                # Without a stand-in of its own: dictation's model takes over if it can't load.
                engine = make_transcriber(config)
                self._meeting = (key, MeetingEngine(engine, lambda: self.transcriber))
                LOG.info("Meetings: transcribing with %s", key[0])
            return self._meeting[1], self._meeting[1].notice

    def _cohere_meeting_engine(self, chosen: str, problem: str | None) -> tuple[Any, str | None]:
        """Meetings stay on supported local models when dictation uses Cohere.

        A missing or broken meeting model must never hand meeting audio to the dictation-only
        engine. Automatic resolves only among local Parakeet/Whisper models. With none, the
        recording is still kept for a retry after the user downloads its meeting model.
        """

        config = replace(
            self.config.transcription,
            model="auto" if problem else chosen,
            auto_nano=False,
            offline=True,
            local_model="",
        )
        if problem:
            available = next(
                (name for name in speech_model.runnable(config) if speech_model.on_disk(name)),
                None,
            )
            if available is not None:
                config = replace(config, model=available)
        key = (resolve_model(config), *self._speech_settings(), chosen, problem)
        with self._meeting_lock:
            if self._meeting is None or self._meeting[0] != key:
                self._drop_meeting()
                engine = make_transcriber(config, fallback=True)
                self._meeting = (key, MeetingEngine(engine, None))
            engine = self._meeting[1]
            if engine.notice:
                return engine, engine.notice
            if not problem:
                return engine, None
            if speech_model.ready(config):
                label = speech_model.version_label(key[0])
                return engine, f"{problem}, so meetings use {label}"
            return engine, (f"{problem}. Download a meeting model in {settings_page()} to retry.")

    def _drop_meeting(self, *, now: bool = True) -> None:
        """Let go of the transcriber made for meetings. ``now``: it is closed at once (_close_apart)
        unless the meeting recording or being saved uses it, or a recording being transcribed again
        or a request on another thread may; else once nothing transcribes."""

        with self._meeting_lock:
            meeting, self._meeting = self._meeting, None
        if meeting is None:
            return
        engine = meeting[1]
        pinned = {
            id(recording.transcriber)
            for recording in (self.active, *self._finishing)
            if recording is not None
        }
        elsewhere = self._operation_lock.locked() and self._operator != threading.get_ident()
        if now and id(engine) not in pinned and not elsewhere and not self._retrying:
            self._close_apart([engine], "replaced")
            return
        self._retired.append(engine)
        self._close_retired()

    def _meeting_loaded(self) -> bool:
        with self._meeting_lock:
            meeting = self._meeting
        return meeting is not None and meeting[1].loaded

    def _meeting_notice(self) -> str | None:
        """Settings' word on the model chosen for meetings when the next meeting can't use it
        (not downloaded, or it couldn't load); None when it can, or none is chosen."""

        chosen = nano.meetings_model(self.config.transcription)
        problem = self._meeting_problem(chosen) if chosen else None
        with self._meeting_lock:
            meeting = self._meeting
        if meeting is not None:
            if self._nano_dictation() and meeting[1].notice:
                return meeting[1].notice
            if not problem and meeting[1].failure:
                return meeting[1].failure
        return problem

    def _meeting_load_failed(self) -> bool:
        with self._meeting_lock:
            meeting = self._meeting
        return bool(meeting is not None and meeting[1].notice)

    def _engine_for(self, item: dict[str, Any]) -> tuple[Any, str | None]:
        """What transcribes a saved recording again: a meeting's model for a meeting, else
        dictation's (voice notes too, unless dictation's is the experimental Nano)."""

        if item.get("mode") == "meeting" or (item.get("mode") == "note" and self._nano_dictation()):
            with self._capture_lock:  # it may let go of one that a meeting is starting with
                return self._meeting_engine()
        return self.transcriber, None

    def _nano_dictation(self) -> bool:
        """Dictation is set to Nano, by name or by Automatic, which is for dictation only: voice
        notes then go with meetings (Parakeet v3 unless meetings have a model of their own)."""

        return nano.dictates(self.config.transcription)

    def model_ready(self, now: float | None = None) -> bool:
        """Whether the speech model is downloaded, so dictation can transcribe.

        A model that appeared since the last look (the window's download, or one in a terminal)
        is put to use at once, without a restart.
        """

        current = time.monotonic() if now is None else now
        with self._model_lock:
            if self._model_ready is None or current - self._model_checked >= MODEL_CHECK_SECONDS:
                failed = (
                    self._model_load_failed_for is not None
                    and self._model_load_failed_for == self._speech_key()
                )
                loading = self.download.running and self.download.model == speech_model.wanted(
                    self.config.transcription
                )
                ready = self.transcriber.loaded or (
                    not failed and not loading and speech_model.ready(self.config.transcription)
                )
                # Dictation works with v2 (or Whisper) while the default isn't here: offer it.
                upgrade = speech_model.upgrade(self.config.transcription) if ready else None
                if failed and self.transcriber.loaded:
                    upgrade = speech_model.wanted(self.config.transcription)
                self._model_checked = current
                if ready and self._model_ready is False and not self.download.running:
                    self._use_new_model()
                self._model_ready, self._model_upgrade = ready, upgrade
            return bool(self._model_ready)

    def _speech_key(self) -> tuple[Any, ...]:
        """What a transcriber built now would be for: the model resolved, the language, and
        how it runs (Settings, Advanced)."""

        return (resolve_model(self.config.transcription), *self._speech_settings())

    def _speech_settings(self) -> tuple[Any, ...]:
        config = self.config.transcription
        return tuple(getattr(config, key) for key in SPEECH_SETTINGS)

    def _use_new_model(self, *, load: bool = False) -> bool:
        """Build the transcriber again for the model just downloaded: the one built at start
        stood in for it (Parakeet v2 or Whisper for a missing Parakeet v3) or can't load at all.
        Also for a language or model chosen in Settings."""

        old = self._replace_transcriber(load=load)
        if old is None:
            return False  # Settings changed while the candidate loaded.
        LOG.info("Speech model: using %s", self._model_name)
        with self._meeting_lock:
            same = self._meeting is not None and self._meeting[0] == self._built_for
        if same:
            self._drop_meeting(now=False)  # meetings share dictation's from now on
        self._retired.append(old)
        self._close_retired()
        return True

    def _replace_transcriber(self, *, load: bool = False) -> Any:
        """Replace the transcriber for the current settings; return the old one to close.
        With ``load``, keep the working transcriber until its replacement can run; return
        None if Settings changed while it loaded."""

        resolved = resolve_model(self.config.transcription)
        built_for = (resolved, *self._speech_settings())
        new = make_transcriber(self.config.transcription, fallback=True)
        if load:
            try:
                new.load()
            except Exception:
                self._close_apart([new], "failed")
                if built_for != self._speech_key():
                    return None  # This choice's failure no longer applies.
                raise
            if built_for != self._speech_key():
                self._close_apart([new], "outdated")
                return None
        old = self.transcriber
        self._resolved_model, self.transcriber, self._built_for = resolved, new, built_for
        return old

    def _model_idle(self) -> bool:
        """Nothing is transcribing, or about to: a recording's live transcription holds on to
        the transcriber it started with, as a recording transcribed again does, and a stop holds
        the operation lock."""

        warming = self._warming_thread is not None and self._warming_thread.is_alive()
        busy = self.active or self._finishing or self._operation_lock.locked() or self._retrying
        return not busy and not warming

    def _nothing_under_way(self) -> bool:
        """Nothing is being recorded, or about to be, transcribed, saved, pasted, edited, written
        up or told apart, and no call is on, recorded or not."""

        others = self._starting or self._writing_up or self._separating or self.files.busy
        return self.idle and self._model_idle() and not (others or self.meeting_watcher.sensing)

    def _close_retired(self) -> None:
        """Let go of replaced transcribers (v2 holds about 2 GB on the GPU) once they are idle:
        now, or when the service's loop asks again."""

        if not self._retired or not self._model_idle():
            return
        # Under the capture lock, so that no recording begins with one of them. Never waited for:
        # model_ready() gets here with _model_lock held, which a start waits for.
        if not self._capture_lock.acquire(blocking=False):
            return
        try:
            if not self._model_idle():
                return
            retired, self._retired = self._retired, []
        finally:
            self._capture_lock.release()
        self._close_apart(retired, "replaced")

    def switch_to_downloaded_model(self, now: float | None = None) -> None:
        """Move to the default model once it is on disk (from ``talkies download-model`` in a
        terminal, say) while another stood in for it and was loaded: between dictations, and
        warm again at once if the old one was."""

        self._close_retired()
        if self._speech_pending and self._model_idle():
            # Chosen in Settings during the recording just ended. Under the capture lock, as
            # start() is: a recording can't begin with the old one while this builds the new.
            with self._between_recordings() as between:
                if between:
                    self._apply_speech_change()
        current = time.monotonic() if now is None else now
        if current - self._switch_checked < MODEL_CHECK_SECONDS:
            return
        self._switch_checked = current
        if self.download.running or not self._model_idle():
            return  # a download in the window switches when it finishes
        if self._model_load_failed_for == self._speech_key():
            return  # keep the working fallback until the user retries loading
        resolved = resolve_model(self.config.transcription)
        if resolved == self._resolved_model or not speech_model.on_disk(resolved):
            return
        was_loaded = self.transcriber.loaded
        self._use_new_model()
        with self._model_lock:
            self._model_ready = None  # look again: the offer to download it is over
        if was_loaded:
            self.warm_model_in_background()

    def _speech_changed(self) -> None:
        """Settings changed the language, the model or how it runs (device, compute type,
        threads, beam size, ...): rebuild the transcriber now, between recordings, or once the
        recording under way ends (its live transcription keeps the one it started with). No
        restart."""

        with self._model_lock:
            self._model_ready = None  # the window's Download step follows the new choice
        self._speech_pending = True
        with self._between_recordings() as between:
            if between:  # else the service's loop does it, or the next recording's start
                self._apply_speech_change()

    def _apply_speech_change(self) -> None:
        self._speech_pending = False
        key = self._speech_key()
        failed_for = self._model_load_failed_for
        recovering = failed_for is not None and failed_for != key
        if recovering:
            self.download.clear_load_failure(failed_for[0])
            self._model_load_failed_for = None
        if key == self._built_for:
            if recovering and self.model_ready():
                self.warm_model_in_background()
            return  # the same model in the same language: nothing to load again
        was_loaded = self.transcriber.loaded
        self._use_new_model()
        with self._model_lock:
            self._model_ready = None
        # Warm again at once if the old one was, so the next dictation doesn't wait; a model
        # that isn't downloaded yet is offered instead (model_ready says so).
        if (was_loaded or recovering) and self.model_ready():
            self.warm_model_in_background()

    def download_model(self, *, meetings: bool = False) -> dict[str, Any]:
        """Download the speech model in the background (the one network use Talkies makes for
        transcription, and only when asked), then load it. With ``meetings``, the model chosen
        for meetings, which loads when the next meeting starts."""

        chosen = nano.meetings_model(self.config.transcription)
        if meetings:
            if not chosen:
                return {"ok": False, "error": "Meetings use the dictation model"}
            name = speech_model.disk_name(chosen)
            if not speech_model.runs_here(chosen):
                label = speech_model.version_label(name)
                return {"ok": False, "error": f"{label} can’t run on this computer"}
            # Cohere keeps a separate meeting engine even when dictation falls back to
            # the same Parakeet weights. Retry the engine that failed.
            if self._nano_dictation() or name != speech_model.wanted(self.config.transcription):
                if speech_model.on_disk(name):
                    if self._meeting_load_failed():
                        self._drop_meeting(now=False)
                    return {**self.status(), "started": False}
                if refused := outbound.refused(_download_trip(name)):
                    return {"ok": False, "error": refused}
                started = self.download.start(name, self._meeting_model_downloaded)
                if started:
                    self._download_for = "meetings"
                    LOG.info("Downloading %s for meetings, as asked", name)
                return {**self.status(), "started": started}
        name = speech_model.wanted(self.config.transcription)
        expected = (name, *self._speech_settings())
        if speech_model.on_disk(name):
            if self._model_load_failed_for == self._speech_key():
                started = self.download.start(
                    name, lambda: self._model_downloaded(expected), load_only=True
                )
                if started:
                    self._download_for = "dictation"
                return {**self.status(), "started": started}
            self._model_ready = None  # look again now: it may have just arrived
            self.model_ready()
            return {**self.status(), "started": False}
        if refused := outbound.refused(_download_trip(name)):
            return {"ok": False, "error": refused}
        started = self.download.start(
            name, lambda: self._model_downloaded(expected), after=self._download_the_other
        )
        if started:
            self._download_for = "dictation"
            LOG.info("Downloading %s, as asked", name)
        return {**self.status(), "started": started}

    def _model_downloaded(self, expected: tuple[Any, ...]) -> None:
        """On the download's thread: load the files for the settings that requested them."""

        if expected != (speech_model.wanted(self.config.transcription), *self._speech_settings()):
            self._model_ready = None
            return  # The files remain available, but another choice is now in use.
        # Files alone do not prove the runtime works. Remember this choice until loading
        # succeeds so a failed load can be retried, without hiding another working model.
        self._model_load_failed_for = self._speech_key()
        self._model_ready = None
        replaced = self._use_new_model(load=True)
        self._model_load_failed_for = None
        if not replaced:
            self._model_ready = None
            return
        self._model_ready, self._model_checked = True, time.monotonic()
        self._model_upgrade = None  # it is here now: the window stops offering it
        self._last_model_activity = time.monotonic()
        LOG.info("Loaded %s on %s", self._model_name, self.transcriber.backend)
        self._say({"kind": "done", "message": "Speech model ready"})

    def _download_the_other(self) -> None:
        """Dictation works now. The rest of what was asked for with it: the model for meetings and
        voice notes, where dictation's does neither. If it fails, Settings › Meetings offers it."""

        name = speech_model.also_wanted(self.config.transcription)
        if name is None or outbound.refused(_download_trip(name)):
            return
        if self.download.start(name, self._meeting_model_downloaded):
            self._download_for = "meetings"
            LOG.info("Downloading %s for meetings, with dictation's", name)

    def _meeting_model_downloaded(self) -> None:
        """On the download's thread: the model for meetings is in. Nothing loads it until a
        meeting starts."""

        self._say({"kind": "done", "message": "Speech model ready", "detail": "For meetings"})

    def _model_missing(self, exc: Exception) -> Exception:
        """A transcription failure, in words that name the missing model when that is why."""

        if isinstance(exc, MeetingModelUnavailableError):
            return exc
        self._model_ready = None
        if self.model_ready() or self._model_load_failed_for == self._speech_key():
            return exc
        return RuntimeError(speech_model.missing_message(self.config.transcription))

    def _ask_for_model(self) -> dict[str, Any]:
        """A recording wanted before the model is here: say so on the pill and open the window
        to its Download step, instead of an error."""

        downloading = self.download.running
        snapshot = self.download.snapshot() or {}
        publish(
            {
                "kind": "info",
                # "the model", not "the speech model": with the percentage it fits the pill.
                "message": "Downloading the model" if downloading else DOWNLOAD_FIRST,
                "detail": f"{snapshot.get('percent') or 0}%" if downloading else "",
            }
        )
        show_window("home", self.dashboard_url)
        return {"ok": False, "error": DOWNLOAD_FIRST, "model_ready": False}

    def warm_model(self) -> None:
        if not self.model_ready():
            # Nothing to load yet: the window and the menu offer the download.
            LOG.info("No speech model downloaded yet (%s)", self.config.transcription.model)
            return
        try:
            while True:
                transcriber = self.transcriber
                try:
                    transcriber.load()
                except Exception:
                    if transcriber is not self.transcriber:
                        continue  # replaced meanwhile: its failure no longer matters
                    raise
                # Settings replaced it while it loaded (two changes in a row): load the new one
                # too, or the next dictation would wait for it.
                if transcriber is self.transcriber:
                    break
            self._last_model_activity = time.monotonic()
            LOG.info("Loaded %s on %s", self._model_name, transcriber.backend)
        except Exception as exc:
            LOG.exception("Model warm-up failed")
            if transcriber is self.transcriber and not transcriber.loaded:
                self._model_load_failed_for = self._built_for
                self._model_ready = None
                if self.download.report_load_failure(self._built_for[0], exc):
                    self._download_for = "dictation"
            notify("Couldn’t load the speech model", str(exc), urgency="critical")

    def warm_model_in_background(self) -> None:
        if self.transcriber.loaded:
            self._last_model_activity = time.monotonic()
            return
        with self._warm_lock:
            if self._warming_thread is not None and self._warming_thread.is_alive():
                # Loading one that Settings may have replaced since: it loads this one next.
                self._warm_again = True
                return
            self._warm_again = False
            self._warming_thread = threading.Thread(target=self._warm, daemon=True)
            self._warming_thread.start()

    def _warm(self) -> None:
        """The warm-up thread: load the model, and again while a newer one was asked for."""

        while True:
            self.warm_model()
            with self._warm_lock:
                if not self._warm_again:
                    self._warming_thread = None  # the next ask starts a thread of its own
                    break
                self._warm_again = False
        # For a short, quiet dictation (heard.nothing_said). Not while one records: loading it
        # holds up the other threads for moments, and a key could come late.
        if (
            self.transcriber.loaded
            and getattr(self.transcriber, "speech", None) is None  # else its process is asked
            and self.active is None
            and self.config.audio.sample_rate == heard.DETECTOR_RATE
        ):
            heard.get_ready()

    def should_release_model(self, now: float | None = None) -> bool:
        """Whether the speech model has been idle for as long as Settings keeps it, with nothing
        under way that uses it or is about to."""

        timeout = self.config.transcription.model_idle_timeout_seconds
        if timeout == 0 or not (self.transcriber.loaded or self._meeting_loaded()):
            return False
        if not self._model_idle():
            return False
        if self._writing_up or self._separating or self.files.busy:
            return False
        if self.questions.waiting:
            return False  # a coding agent's question: its answer is about to need the model
        if self.download.running:
            return False  # its thread puts the new model in place itself
        from .memory_pressure import idle_seconds

        timeout = idle_seconds(timeout)
        current_time = now if now is not None else time.monotonic()
        return current_time - self._last_model_activity >= timeout

    def release_idle_model(self, now: float | None = None) -> bool:
        """Free the memory of a speech model nothing has used for a while; whether it did.

        New, unloaded transcribers take the place of the loaded ones, under the operation lock
        and the capture lock, so no recording can be holding one that is let go. The old ones are
        closed after it (_close_apart)."""

        if not self.should_release_model(now):
            return False
        with self._between_recordings() as between:
            if not between:  # one began since
                return False
            with self._writing_lock:  # a retry says it began under this, then takes its model
                if self._retrying:
                    return False
                old = [self._replace_transcriber()]
                with self._meeting_lock:
                    if self._meeting is not None:
                        old.append(self._meeting[1])
                        self._meeting = None
        self._close_apart(old, "idle")
        return True

    def _close_apart(self, engines: list[Any], why: str) -> None:
        """Close speech models that nothing uses any more, on a thread of their own, as one may
        take seconds: a key pressed meanwhile starts recording at once, and loads the new one as
        it speaks, whatever locks the caller holds, and the thread that answers commands goes on
        doing so."""

        closing = threading.Thread(
            target=self._close_engines, args=(engines, why), name="talkies-release", daemon=True
        )
        try:
            closing.start()
        except RuntimeError:  # no thread to be had: later is better than a meeting not started
            self._close_engines(engines, why)

    @staticmethod
    def _close_engines(engines: list[Any], why: str) -> None:
        started = time.perf_counter()
        while engines:
            try:
                ending = engines.pop().close()
                if ending is not None:  # a model in a process of its own: until that has ended
                    ending.join()
            except Exception:  # noqa: BLE001 - only letting go of it
                LOG.debug("Closing the %s speech model", why, exc_info=True)
        gc.collect()
        LOG.info(
            "Released the %s speech model's memory in %.1f s", why, time.perf_counter() - started
        )

    def prune_audio_if_due(self, now: float | None = None) -> None:
        current_time = now if now is not None else time.monotonic()
        if current_time - self._last_audio_prune >= 3600:
            # Before it, not after: one that fails waits for the next hour as well, and days
            # changed while it runs aren't forgotten.
            self._last_audio_prune = current_time
            self._prune_audio()

    @staticmethod
    def _at_start(what: str, step: Callable[[], None]) -> None:
        """Something left from before, seen to as Talkies starts: which it does all the same when
        that can't be done now, as on a full disk."""

        try:
            step()
        except Exception:
            LOG.exception("%s failed as Talkies started", what)

    def _find_moved(self) -> None:
        if moved := self.store.find_moved(data_dir()):
            LOG.info("Found the files of %d item(s) of a history moved here", moved)

    def _recover_audio(self) -> None:
        recovered = self.store.recover_orphaned_audio(data_dir() / "recordings")
        if recovered:
            LOG.warning("Recovered %d untranscribed recording(s) into history", len(recovered))
        for row in filter(None, map(self.store.get, recovered)):
            outbound.saved(row["id"], started_at=row["created_at"], get=self.store.get, found=True)

    def _prune_audio(self) -> None:
        """Delete the audio kept longer than Settings says, for each kind of recording. One kind
        that fails doesn't keep the others: the first error is raised once all were tried."""

        if not self._clock_agrees():
            return
        failed: Exception | None = None
        for mode, key in retention.DAYS.items():
            try:
                days = getattr(self.config.behavior, key)
                self.store.prune_audio(days, mode, busy=self._separating | self._retrying)
            except Exception as exc:  # noqa: BLE001 - raised below
                failed = failed or exc
        if failed is not None:
            raise failed

    def _clock_agrees(self) -> bool:
        """Whether the computer's clock can be gone by to delete what is old (retention.Clock)."""

        try:
            agrees = self._clock.agrees(self.store.newest)
        except Exception:  # noqa: BLE001 - nothing is deleted on a guess
            LOG.exception("Checking the computer's clock failed: nothing old is deleted now")
            return False
        if not agrees:
            LOG.warning("The computer's clock has jumped far ahead: nothing old is deleted today")
        return agrees

    def prune_words_if_due(self, now: float | None = None) -> None:
        """Old dictations go, words and all, if the user chose to keep them for a time only. On a
        thread of its own: the first time there may be thousands, one by one."""

        current_time = now if now is not None else time.monotonic()
        if current_time - self._last_words_prune < 3600:
            return
        self._last_words_prune = current_time
        if self.config.behavior.dictation_text_retention_days:
            threading.Thread(
                target=self.prune_words, name="talkies-words-prune", daemon=True
            ).start()

    def prune_words(self) -> int:
        """Delete the dictations older than chosen; how many. The number is read again for each, so
        that a longer time chosen meanwhile stops it at once."""

        if not self._words_pruning.acquire(blocking=False):
            return 0
        gone = 0
        try:
            if not self._clock_agrees():
                return 0

            def chosen() -> int:
                return self.config.behavior.dictation_text_retention_days

            for transcript_id in self.store.old_dictations(chosen()):
                with self._writing_lock:
                    if transcript_id in self._retrying or transcript_id in self._writing_up:
                        continue  # the next time
                    if self.takeout.running:
                        break  # it would stay in the folder being written: once that is done
                    self._deleting.add(transcript_id)
                try:
                    with self._privacy_lock:
                        for cancel in self._sending.pop(transcript_id, set()):
                            cancel()
                        with self._learned_lock:
                            deleted = self.store.delete_old_dictation(transcript_id, chosen())
                            if deleted is not None:
                                self._forget_learning_locked(transcript_id)
                finally:
                    with self._writing_lock:
                        self._deleting.discard(transcript_id)
                if deleted is not None:
                    left = self._after_deleting(deleted)
                    if left:
                        LOG.warning("Couldn't delete %d file(s) of an old dictation", len(left))
                    gone += 1
                    # The first time there may be thousands, and each holds History for a moment:
                    # a dictation being saved, which waits before it is pasted, comes in between.
                    time.sleep(0.02)
        except Exception:
            LOG.exception("Deleting old dictations failed")
        finally:
            self._words_pruning.release()
        if gone:
            LOG.info("Deleted %d dictations older than Settings keeps them", gone)
        return gone

    def _after_deleting(self, deleted: dict[str, Any]) -> list[Path]:
        """What is held of an item whose row is gone, and its files; those that couldn't be."""

        transcript_id = int(deleted["id"])
        with self._learned_lock:
            self._forget_learning_locked(transcript_id)
        self.drop_held(transcript_id)
        self.replaced.forget(transcript_id)
        for key in [key for key in self._compared if key[0] == transcript_id]:
            self._compared.pop(key, None)  # its id may be given to the next recording
        # Whose files are whose is only worth asking about one that has some: of thousands of old
        # dictations hardly any still has.
        files = (
            deleted.get("audio_path")
            or deleted.get("note_path")
            or deleted.get("mode") != "dictation"
        )
        in_use = self.store.files_in_use() if files else set()
        return notefile.delete_meeting_assets(deleted, in_use=in_use)

    def prune_left_if_due(self, now: float | None = None) -> None:
        """Old lines of the record of what left go, if the user chose to keep them for a time. On
        a thread of its own: a lock on the record must not hold up a dictation."""

        current_time = now if now is not None else time.monotonic()
        if current_time - self._last_left_prune < 3600:
            return
        self._last_left_prune = current_time
        if (days := self.config.behavior.left_retention_days) and self._clock_agrees():
            threading.Thread(
                target=outbound.prune, args=(days,), name="talkies-left-prune", daemon=True
            ).start()

    def ready_search_if_idle(self) -> None:
        """Titles, names and notes made ready for History's search, those of a whole history
        after an update. On a thread of its own, as the loop also takes the shortcuts' requests."""

        thread = self._search_thread
        if not self.store.about_left or (thread and thread.is_alive()):
            return
        if time.monotonic() < self._search_again or not self._model_idle():
            return
        self._search_thread = threading.Thread(
            target=self._ready_search, name="talkies-search", daemon=True
        )
        self._search_thread.start()

    def _ready_search(self) -> None:
        try:
            while self._model_idle() and self.store.fill_about():
                time.sleep(0.05)  # whoever else has something to save goes first
            if self.store.about_left:  # a recording began, or none could be kept
                self._search_again = time.monotonic() + SEARCH_REST_SECONDS
        except Exception as exc:  # noqa: BLE001 - History is still searched by its words
            LOG.warning("Reading titles and notes for History's search stopped: %s", exc)
            self.store.about_left = False  # until a search finds some left

    @property
    def idle(self) -> bool:
        """Nothing is being recorded, transcribed, pasted or edited: the pill is free."""

        busy = self.active or self._finishing or self._edits
        return not busy and not self._operation_lock.locked()

    def status(self) -> dict[str, Any]:
        active = self.active
        return {
            "ok": True,
            "state": "recording" if active else "idle",
            # A recording being finished holds the operation lock, or waits for it. Not a recording
            # transcribed again: that is only in the way of an update (hold_for_update).
            "busy": self._operation_lock.locked() or bool(self._finishing),
            "mode": active.mode if active else None,
            "hands_free": bool(active and active.hands_free),
            "started_at": active.started_at.isoformat() if active else None,
            # Its name, for who asks to stop, cancel or pause this one and no other.
            "recording_id": active.capture_id if active else None,
            # A meeting or note can be paused. Its clock shows the time since it started less the
            # seconds away, and stands at the seconds recorded while it is paused.
            "paused": bool(active and active.pauses.since),
            "can_pause": pauses.can_pause(active),
            "away": round(active.pauses.away(), 1) if active else 0.0,
            "recorded": round(active.pauses.recorded(active.started_at), 1) if active else None,
            "model": self._model_name,
            "model_loaded": self.transcriber.loaded,
            # The speech model: downloaded or not, what the download would fetch and weigh,
            # and the download's progress once asked for.
            "model_ready": self.model_ready(),
            "model_needed": speech_model.wanted(self.config.transcription),
            "model_size": speech_model.download_size(self.config.transcription),
            # What of that is fetched second, for meetings and voice notes.
            "model_also": {
                "label": speech_model.version_label(other),
                "size": speech_model.approximate_size(other),
            }
            if (other := speech_model.also_wanted(self.config.transcription))
            else None,
            # The default model while another stands in for it (dictation works meanwhile).
            "model_upgrade": self._model_upgrade,
            "model_download": self.download.snapshot(),
            "model_download_for": self._download_for,
            "meaning": self.meaning.snapshot(),
            "backend": self.transcriber.backend if self.transcriber.loaded else None,
            "dashboard_url": self.dashboard_url,
            "hold_key": self.config.behavior.hold_key,
            # Transforms by name, for the menu (and their shortcuts, for its key hints).
            "transforms": [
                {"name": name, "key": self.config.transform_keys.get(name, "")}
                for name in self.config.named_transforms
            ],
            # The dictation's mode, and the one picked for the next ("" for neither).
            "dictation_mode": active.chosen.mode.name if active and active.chosen else "",
            "next_mode": self.modes.picked,
            # A model is editing text: the menu and pill offer Cancel.
            "editing": bool(self._edits),
            # With the hold key held, records a voice note (Fn+N); Linux has a shortcut instead.
            "note_key": self.config.behavior.note_key if IS_MACOS else None,
            "pause_key": self.pause_letter() if IS_MACOS else None,
            # With Control and Command, opens the panel over any app (panel.py), on a Mac alone.
            "panel_key": self.panel.key if IS_MACOS else None,
            "agent_key": self.agent_letter() if IS_MACOS else None,
            # The dictation the pill offers to look over: its card is made ready (macos_look.py).
            "look": self.look.near,
            "meeting_detected": (
                self.meeting_watcher.current.app if self.meeting_watcher.current else None
            ),
            # The same while nobody records it: the offer stays in reach as long as the call does.
            "call_unrecorded": self.calls.unrecorded(),
            # The menu bar app (and the Linux tray) opens the live panel when a meeting starts.
            "open_live_panel": self.config.behavior.open_live_panel,
            "writing_up": sorted(self._writing_up),
            "meeting_analysis": self.analysis.status(),
            # Dictionary entries suggested by fixes made in other apps, waiting for an answer.
            "learned": len(self._learned),
            "learned_revision": self._learned_revision,
            # The same for the folders to ask about, and those answered (project_words.py).
            "projects_revision": self.project_words.revision,
            "misspelled_revision": self.dictionary_offers.revision,
            # Telling voices apart after a meeting: a quit now would lose it (an update waits).
            "separating": sorted(self._separating),
            # Shadow cleanup's worker: dictations waiting, and how many were dropped unasked.
            "shadow": self.shadow.snapshot(),
            # Whether there is a newer Talkies, once asked (update_flow.py), for the menu.
            "update": self.updates.summary(),
            # A settings file or a history that couldn't be read, in sentences.
            "troubles": self.troubles(),
            # Whether `talkies` can be typed in a terminal: the window names it only then.
            "command": shell_command.here(),
            **({"permissions": self._permissions()} if IS_MACOS else {}),
            # A restart for a permission macOS tells only a new process: about to come by itself, or
            # left to the user (window_home.start_again).
            **(
                {"starting_again" if self.starting_again else "needs_restart": True}
                if self.first_run.recovery.allowed_since or self.first_run.recovery.listening_since
                else {}
            ),
            # Screen reading when an app shows no text (macOS): whether Talkies may record the
            # screen, asked only once it is turned on.
            **(
                {"screen_recording": _screen_recording()}
                if IS_MACOS and self.config.behavior.screen_ocr
                else {}
            ),
        }

    def troubles(self) -> list[dict[str, Any]]:
        """What of the person's files couldn't be read at the start, for the window, the menu and
        the terminal to say: settings_file.trouble."""

        settings = settings_file.as_told(self.config.troubles)
        unseen = [one for one in settings if one["short"] not in self._seen]
        return [*([self._unread] if self._unread else []), *unseen]

    def trouble_seen(self, short: str) -> dict[str, Any]:
        """That one was read in the window. The history's is not said again; one of the settings
        file is at the next start, if it still can't be read then."""

        if self._unread and self._unread["short"] == short:
            history_rescue.seen(self.store)
            self._unread = None
        else:
            self._seen.add(short)
        return {"ok": True, "troubles": self.troubles()}

    def _menu_rows(self) -> dict[str, Any]:
        """The live rows of the menu bar's menu: only for the menu, as they hold words."""

        active, behavior = self.active, self.config.behavior
        coming = self._upcoming if behavior.calendar_names else None
        rows = self.menu_rows.now(
            datetime.now().astimezone(),
            hidden=behavior.hide_words_in_menu,
            recording=active.calendar if active else None,
            private=bool(active and active.private),
            upcoming=coming["event"] if coming else None,
        )
        return {**rows, "agents": self.agents.rows()}

    def _ask_for_tabs(self, app: str) -> None:
        """macOS is about to ask whether Talkies may control ``app``: what for."""

        self._say_now(
            {
                "kind": agents.KIND,
                "message": f"macOS may ask about {app}",
                "detail": "That lets Talkies pick the agent’s tab",
                "auto_hide_ms": int(terminals.ASKED_SECONDS * 1000),
            }
        )

    def start(
        self,
        mode: str,
        *,
        hands_free: bool = False,
        transform: str | None = None,
        dictation_mode: str | None = None,
        event: calendars.Match | None = None,
        asked: float | None = None,
        correct: bool = False,
    ) -> dict[str, Any]:
        """Start recording. ``event``: the calendar event a meeting is (Join's), named at once.
        ``correct``: what is said corrects the last dictation (second_key.py).
        ``dictation_mode``: the mode whose shortcut is held, or that a client asks for.
        ``asked``: when the key was pressed (time.monotonic()), for the log.

        A recording before it may still be waiting for its turn to be finished, or be under way."""

        with self._capture_lock:
            if self.first_run.previewing:
                raise RuntimeError("Wait until the recording prompts have finished playing.")
            self._starting = True
            try:
                return self._start(
                    mode,
                    hands_free=hands_free,
                    transform=transform,
                    dictation_mode=dictation_mode,
                    event=event,
                    asked=asked,
                    correct=correct,
                )
            finally:
                self._starting = False

    def _start(
        self,
        mode: str,
        *,
        hands_free: bool,
        transform: str | None,
        dictation_mode: str | None,
        event: calendars.Match | None,
        asked: float | None,
        correct: bool = False,
    ) -> dict[str, Any]:
        if mode not in VALID_MODES:
            raise ValueError(f"Unknown mode: {mode}")
        held = None
        if transform is not None:
            # A transform's shortcut held: this dictation is rewritten by it before it's pasted.
            held = find_transform(transform, self.config.named_transforms)
            if mode != "dictation" or held is None:
                raise ValueError(f"No transform called {transform}")
        if dictation_mode is not None:
            dictation_mode = self.modes.find(dictation_mode).name
            if mode != "dictation":
                raise ValueError("Only a dictation has a mode")
        if self.active:
            raise RuntimeError(f"Already recording a {self.active.mode}")
        self.reader.for_recording()  # silence, before the microphone is on
        self.sound_check.stop()
        self.first_run.meter.stop()  # setup's level bar lets go of the microphone
        if self._speech_pending:
            with self._between_recordings() as between:
                if between:  # else it waits: the last recording is being transcribed with it
                    self._apply_speech_change()  # chosen while the last one was under way
        if self.config.audio.recorder != self._recorder_for:
            # Settings chose another recorder since: this recording is the first with it.
            self.recorder = make_recorder(self.config.audio)
            self._recorder_for = self.config.audio.recorder
        if mode in {"dictation", "command"} and not self.model_ready():
            # Typed modes need the text now. A note or meeting still records: its audio is
            # kept, to transcribe once the model is here.
            return self._ask_for_model()
        spoken_prompt = self.config.behavior.spoken_cues and (
            mode == "note" or (mode == "dictation" and hands_free)
        )
        if spoken_prompt or (mode == "meeting" and self.config.behavior.meeting_prompts):
            self.speakers.meeting_prompt("starting")
        started_at = datetime.now().astimezone()
        stamp = started_at.strftime("%Y-%m-%d_%H-%M-%S-%f")
        destination = data_dir() / "recordings" / f"{stamp}-{mode}.wav"
        began = time.monotonic()
        microphone = self._recording_microphone()
        recording = ActiveRecording(
            mode=mode,
            started_at=started_at,
            path=destination,
            # Notes and meetings keep going until stopped, like hands-free dictation.
            hands_free=hands_free or mode not in {"dictation", "command"},
            spoken_prompt=spoken_prompt,
            transform=held,
            correct=correct,
            sample_rate=self.config.audio.sample_rate,
            channels=self.config.audio.channels,
            never_send=outbound.never() if mode == "meeting" else None,
        )
        # From here the microphone may be on: it is seen to be recording, or it is let go.
        try:
            try:
                self._start_recorder(destination, mode, microphone)
            except mic.MicrophoneRefused:
                raise  # no other microphone would be allowed either
            except AudioError:
                if not self._microphone_gone(microphone):
                    raise
                self._record_with_default_microphone(destination, mode, microphone)
                microphone = DEFAULT_MICROPHONE
            return self._go_on(
                recording,
                microphone,
                dictation_mode=dictation_mode,
                event=event,
                began=began,
                asked=asked,
            )
        except BaseException as exc:
            if self._undo_start(recording, exc):
                why = str(exc).rstrip(".")
                raise StartFailedError(f"{why}. What was recorded is in History.") from exc
            raise

    def _go_on(
        self,
        recording: ActiveRecording,
        microphone: str,
        *,
        dictation_mode: str | None,
        event: calendars.Match | None,
        began: float,
        asked: float | None,
    ) -> dict[str, Any]:
        """The recorder has just started: all else a recording has. What it can do without is
        left out if it fails (_or_without). Anything else raises, and the recording ends: which
        app its words go to, its mode (which may keep them from a model on the internet), and
        the pill, without which the microphone would be on with nothing to show it."""

        mode, destination, held = recording.mode, recording.path, recording.transform
        recording.clock = shortfall.CaptureClock(
            destination,
            sample_rate=recording.sample_rate,
            channels=2 if mode == "meeting" else recording.channels,
        )
        _or_without("the clock its length is compared with", recording.clock.start)
        if mode == "meeting" and getattr(self.recorder, "system_source", None) == "tap":
            _or_without("a look at the permission", self._check_system_audio_permission)
        self._edit_watch.set()  # the last dictation's field: one last look, then no more
        # A plain dictation while a coding agent's question is up answers it, and goes to no app.
        plain = mode == "dictation" and held is None and dictation_mode is None
        plain = plain and not recording.correct  # nor does a correction answer it
        question = recording.question = self.questions.take() if plain else None
        # Otherwise the result goes into the app in front.
        typed = mode in {"dictation", "command"} and question is None
        target_window_id = self.injector.capture_target() if typed else None
        app_name = window_app_name(target_window_id) if typed else None
        # Settled here, as the key goes down, whatever is in front when it is let go.
        chosen = None
        if mode == "dictation":
            chosen = self.modes.choose(
                app_name,
                dictation_mode,
                answering=question is not None or recording.correct,
                target=target_window_id,
            )
        recording.chosen = chosen
        # A voice note goes with meetings while dictation is on the experimental Nano.
        pinned = (
            mode == "meeting"
            or (mode == "note" and self._nano_dictation())
            or (chosen is not None and chosen.mode.speech_source == "meeting")
        )
        engine, notice = self.transcriber, None
        if pinned:
            if self._nano_dictation():
                engine, notice = self._meeting_engine()
            else:
                engine, notice = _or_without(
                    "the model for meetings", self._meeting_engine, (engine, notice)
                )
        if mode == "dictation":
            # What the dictation's model does from here (Nano counts; others don't) is kept
            # with it at the stop, beside its timing.
            reset = getattr(engine, "reset_stats", None)
            if reset is not None and not self._finishing:
                # With one before it still being transcribed, they are counted together.
                _or_without("a count of its own", reset)
        if notice:
            LOG.warning("Meeting model: %s", notice)
            said = (
                "Meeting speech model"
                if self._nano_dictation()
                else "Transcribing this meeting with dictation’s model"
                if mode == "meeting"
                else "Transcribing with dictation’s model"
            )
            _or_without("saying so", lambda: notify(said, notice, urgency="normal"))
        if chosen is not None and chosen.mode.language:
            told = _or_without(
                "its mode's language", lambda: in_language(engine, chosen.mode.language), engine
            )
            pinned, engine = pinned or told is not engine, told
        _or_without("its cues", lambda: cues.begin(self, recording))
        recording.live = _or_without(
            "transcribing as it records",
            lambda: self._transcribe_live(
                mode, destination, engine, timed=recording.cues is not None, recording=recording
            ),
        )
        if mode == "meeting" and recording.live is not None:
            _or_without("telling voices apart live", lambda: self._tell_apart_live(recording))
        if (
            chosen is not None
            and typed
            and self.config.behavior.context_awareness
            and chosen.mode.profile(self.config).context_awareness  # Exact never looks
        ):
            screen = IS_MACOS and self.config.behavior.screen_ocr
            recording.context = _or_without(
                "what the window shows", lambda: context.capture(target_window_id, ocr=screen)
            )
        # The field it starts in, for "Only paste where I started" and for a bare "press enter".
        # On Linux reading it starts a process, so only when it decides where the text goes.
        checked = self.config.behavior.paste_where != landing.FOLLOW or (
            IS_MACOS
            and (self.config.behavior.press_enter_command or self.config.behavior.return_finishes)
        )
        if mode == "dictation" and checked and question is None:
            recording.place = _or_without(
                "the field it starts in",
                lambda: landing.note_start(self.injector, target_window_id),
                landing.unread(target_window_id),
            )
        call = self.meeting_watcher.current  # read once: the watcher thread may clear it
        self._detected_recording = False  # record_meeting sets it for the detector's recordings
        recording.target_window_id = target_window_id
        recording.app_name = app_name if typed else call.app if mode == "meeting" and call else None
        # A meeting keeps the model it started with, dictation's too (a download may replace that
        # one meanwhile), as does a dictation whose mode told the model its language; any other
        # dictation or a note reads dictation's again at the stop.
        recording.transcriber = engine if pinned else None
        recording.model_notice = notice
        recording.overlapped = bool(self._finishing)
        for before in list(self._finishing):  # one may end meanwhile
            before.overlapped = True
        self._limit_stops.afresh()
        with self._pill_lock:  # from here on the pill is this recording's (_say)
            self.active = recording
        self.modes.used(chosen)
        if mode == "dictation":  # found while the user speaks
            recording.project = _or_without(
                "its project's names",
                lambda: self.project_words.capture(recording.app_name, target_window_id),
            )
        LOG.info(
            "Capture started id=%s mode=%s hands_free=%s recorder=%s",
            self.active.capture_id,
            mode,
            self.active.hands_free,
            type(self.recorder).__name__,
        )
        if mode == "meeting":
            _or_without("the call before it", lambda: self.calls.began(recording, call))
        _or_without("a note beside its file", lambda: self._write_sidecar(recording))
        if mode == "meeting" and self.config.behavior.calendar_names:
            # Reading the calendar can take a moment (an address fetched): the recording
            # doesn't wait for it, and takes the event's name once it is found. Join's event, or
            # an offer to record that named an event a moment ago, names it at once.
            find_name = threading.Thread(
                target=self._name_from_calendar,
                args=(recording, call, event or self._take_offer()),
                name="talkies-calendar-match",
                daemon=True,
            )
            _or_without("its name in the calendar", find_name.start)
        _or_without("its level on the pill", lambda: self._start_level_meter(recording))
        _or_without("its words on the pill", lambda: self._start_words(recording))
        _or_without(
            "what is copied meanwhile", lambda: while_talking.start(self, recording, publish)
        )
        _or_without("hearing the next cue said", lambda: cues.listen(self, recording, publish))
        if mode == "command":
            # Copied while the app still has focus; the recording is already running.
            self.active.destination = self._edit_destination(target_window_id)
            if _at_bare_cursor(self.active.destination):
                # Nothing selected (VS Code would copy the whole line): typed at the cursor.
                self.active.selection = None
            else:
                try:
                    self.active.selection = self._copy_where(self.active.destination)
                except FocusChanged:
                    # Moved as the selection was read: the words may be another field's. They
                    # are dropped here and never sent to a model; the command stops at the end.
                    self.active.selection = None
                    self.active.destination = _MOVED
                except InjectionError as exc:
                    LOG.warning("Could not read the selection: %s", exc)
                if not self.active.selection and _has_selection(self.active.destination):
                    # Text is selected and the copy didn't give it: the answer would replace
                    # words the model never saw. Stopped at the end, nothing sent.
                    self.active.destination = _UNREAD
        self._last_paste = None
        self._held = None  # the pill now shows this recording; that one stays in History
        self._last_model_activity = time.monotonic()
        _or_without("loading the model already", self.warm_model_in_background)
        labels = {
            "dictation": (
                f"Listening for {held[0]}…"
                if held
                else "Say the right word…"
                if recording.correct
                else "Listening…",
                "Release the hold key, or use the toggle shortcut again",
            ),
            "note": ("Recording voice note…", "Press Ctrl+Super+N again to save"),
            "meeting": ("Recording meeting…", "Microphone and speaker audio are being captured"),
            "command": (
                "Say what to do…",
                "With the selected text" if self.active.selection else "Nothing selected",
            ),
        }
        # "Listening", its sound and the muted speakers come with the microphone's first sound.
        self.active.hearing = hearing.Hearing(
            self,
            self.active,
            microphone,
            labels[mode],
            began=began,
            asked=asked,
            publish=lambda state: publish(state),
            notify=lambda *said, **how: notify(*said, **how),
        )
        self._stop_when_quiet(self.active)
        if overlay_running():
            _or_without(
                "where its words will go",
                lambda: whereto.begin(self, recording, lambda state: publish(state)),
            )
        self.active.hearing.begin()
        # It records, and the pill says so: an answer that can't be put together changes nothing.
        going = {"ok": True, "state": "recording", "mode": mode}
        return _or_without("how Talkies is", self.status, going)

    def _transcribe_live(
        self,
        mode: str,
        path: Path,
        engine: Any,
        *,
        timed: bool = False,
        recording: ActiveRecording | None = None,
    ) -> LiveTranscript | None:
        """What transcribes a recording while it is made, started; None when nothing does.
        ``timed``: a dictation with when each word was said (cues.py). ``recording``: whose words
        and names to listen for."""

        transcribe_samples = getattr(engine, "transcribe_samples", None)
        # transcribe_samples takes 16 kHz audio; at other rates the file is transcribed at stop.
        # Dictations too: a long one is mostly transcribed by the time the key is released, so
        # only its last few seconds are left to wait for (a minute took 38 s, now about 1 s).
        if not (
            self.config.behavior.live_transcription
            and transcribe_samples
            and self.config.audio.sample_rate == 16000
        ):
            return None
        # A meeting's words keep their times, so lines can be split where the speaker changes.
        words = getattr(engine, "transcribe_words", None)
        meeting = mode == "meeting" and words is not None
        if mode == "dictation":
            live = self._live_dictation(path, engine, timed=timed, recording=recording)
        else:
            listed = functools.partial(self._words_to_hear, recording)
            transcribe_samples = own_words.checked(transcribe_samples, listed)
            channel_mode = self._channel_mode() if mode == "meeting" else "mixed"
            live = LiveTranscript(
                path,
                own_words.checked(words, listed) if meeting else transcribe_samples,
                fill_holes=own_words.checked(_careful(engine), listed) if meeting else None,
                speech=speech_finder(engine),
                by_channel=channel_mode == "separate",
                adaptive_channels=channel_mode == "adaptive",
                meeting=mode == "meeting",
                preview=transcribe_samples if mode in {"meeting", "note"} else None,
                poll_seconds=PREVIEW_POLL_SECONDS if mode == "meeting" else POLL_SECONDS,
            )
        live.start()
        return live

    def _tell_apart_live(self, recording: ActiveRecording) -> None:
        """Tell the people on the call apart while the meeting records, when Settings asks."""

        if not self._live_speakers_on():
            return
        speakers = live_speakers.LiveSpeakers(recording.path)
        try:
            # Only as remembered: learning it from dictations takes a while (_your_voice).
            if self.config.behavior.remember_voices and (
                samples := self.store.voice_samples("you")
            ):
                speakers.you = next(iter(diarize.profiles(samples).values()))["embedding"]
        except Exception:  # noqa: BLE001 - the user's lines are a voice like the others
            LOG.exception("Couldn't read the user's voice")
        try:
            speakers.start()
        except Exception as exc:  # noqa: BLE001 - its voices are told apart after the meeting
            LOG.warning("Couldn't tell the call's voices apart live: %s", exc)
            speakers.stop(wait=0)  # its process may have started
            return
        with self._voices_lock:
            if self.config.behavior.remember_voices:
                try:
                    recording.known_voices = self._known_voices()
                except Exception:  # noqa: BLE001 - the voices are still told apart, unnamed
                    LOG.exception("Couldn't read the voices remembered")
            else:
                recording.known_voices = None
                speakers.you = None
            recording.speakers = speakers

    def _undo_start(self, recording: ActiveRecording, exc: BaseException) -> bool:
        """A recording that can't go on, a moment after the recorder was started or as it was:
        nothing of it is left running, and the next can start. The microphone comes first, and
        no step that fails keeps the others from being done. Whether what was recorded is kept."""

        _or_without("its first words", lambda: self._stop_words(recording))
        if recording.hearing is not None:
            _or_without("its first sound", recording.hearing.stop)
        self._close_microphone()
        with self._pill_lock:
            if self.active is recording:
                self.active = None
                publish({"status": "hidden"})  # "Listening": the error is said next (_failed)
        if recording.clock is not None:
            _or_without("its clock", recording.clock.stop)
        if recording.live is not None:
            # Not waited for: the next press would wait too (_capture_lock).
            _or_without("its live transcript", lambda: recording.live.cancel(wait=0))
        _or_without("its voices", lambda: self._stop_speakers(recording))
        if recording.hearing is not None:
            _or_without("other sound as it was", self.speakers.restore)
        # The agent goes on waiting for an answer, and the mode picked is for the next one.
        _or_without("the question", lambda: self.questions.release(recording.question))
        _or_without("the mode picked", lambda: self.modes.give_back(recording.chosen))
        return _or_without("its file", lambda: self._keep_start(recording, exc), False)

    def _close_microphone(self) -> None:
        """End what the recorder does, whatever state it is in."""

        if getattr(self.recorder, "process", True) is None:
            return  # it didn't start
        try:
            self.recorder.stop()
        except Exception as exc:  # noqa: BLE001 - it hadn't started, or has nothing yet
            LOG.info("Stopping a recorder that had just begun: %s", _in_short(exc))
        if getattr(self.recorder, "process", None) is not None:
            LOG.warning("The recorder didn't stop; ending it")
            _or_without("a clean end", lambda: self.recorder.abandon())

    def _keep_start(self, recording: ActiveRecording, exc: BaseException) -> bool:
        """What was recorded before the start failed: in History if a word fits in it."""

        path = recording.path
        if not path.is_file():
            return False
        seconds = _wav_seconds(path)
        size = path.stat().st_size
        if size <= EMPTY_WAV_BYTES or (seconds is not None and seconds < WORD_SECONDS):
            path.unlink()
            recording_sidecar(path).unlink(missing_ok=True)
            return False
        recording.let_go = True
        kept = self._save_failed_recording(
            recording,
            str(exc) or type(exc).__name__,
            error_type=type(exc).__name__,
            quietly="Can’t record",
        )
        return kept["transcript_id"] is not None

    def use_builtin_microphone(self) -> dict[str, Any]:
        """The pill's button while the microphone chosen is slow to open (hearing.py)."""

        active = self.active
        if active is None or active.hearing is None:
            return {"ok": False, "error": "Nothing is being recorded"}
        if active.hearing.opened:
            return {"ok": False, "error": "The microphone has opened"}
        if active.pauses.since is not None:
            return {"ok": False, "error": "The recording is paused"}
        return active.hearing.use_builtin()

    def _recording_microphone(self) -> str:
        """The device a recording opens: the one chosen in Settings, or Automatic's pick."""

        chosen = self.config.audio.microphone or DEFAULT_MICROPHONE
        if chosen != AUTOMATIC_MICROPHONE:
            return chosen
        snapshot = self._automatic
        if snapshot is None:
            snapshot = self.rank_microphones()  # once, before the first recording knows
        else:
            self.rank_microphones_if_due()
        device = snapshot.get("device")
        if device is None and snapshot.get("listed"):
            # A list with only loopback or phone inputs: the system default may be one of them.
            raise AudioError(
                "No microphone to record with: only virtual or iPhone microphones are "
                f"connected. Choose one in {settings_page()} › Microphone to use it."
            )
        return str(device["value"]) if device else DEFAULT_MICROPHONE

    def rank_microphones(self, devices: list[dict] | None = None) -> dict[str, Any]:
        """Look at the microphones connected and pick Automatic's (audio.automatic_microphone)."""

        if devices is None:
            try:
                devices = input_devices()
            except Exception:  # noqa: BLE001 - no list: the system default
                LOG.debug("Listing the microphones failed", exc_info=True)
                devices = []
        device, reason = automatic_microphone(devices)
        listed = bool(devices)  # a list came back: nothing in it qualified means none does
        snapshot = {"device": device, "reason": reason, "listed": listed, "at": time.monotonic()}
        previous = self._automatic
        self._automatic = snapshot
        before = (previous or {}).get("device") or {}
        if (device or {}).get("value") != before.get("value"):
            LOG.info(
                "Automatic microphone: %s (%s)",
                (device or {}).get("label", "system default"),
                reason,
            )
        return snapshot

    def rank_microphones_if_due(self, now: float | None = None) -> None:
        """With Automatic chosen, look at the microphones again in the background now and then
        (a headset plugged in is used from the next recording), never during a recording."""

        if (self.config.audio.microphone or DEFAULT_MICROPHONE) != AUTOMATIC_MICROPHONE:
            return
        current = time.monotonic() if now is None else now
        snapshot = self._automatic
        if snapshot is not None and current - snapshot["at"] < MICROPHONE_RANK_SECONDS:
            return
        if self.active is not None or not self._ranking.acquire(blocking=False):
            return

        def work() -> None:
            try:
                self.rank_microphones()
            finally:
                self._ranking.release()

        threading.Thread(target=work, name="talkies-microphones", daemon=True).start()

    def _start_recorder(self, destination: Path, mode: str, microphone: str) -> None:
        """Start the recorder on ``microphone``; the [audio] settings stay as they are."""

        saved = getattr(self.recorder, "config", None)
        if saved is None or microphone == getattr(saved, "microphone", None):
            self.recorder.start(destination, include_system_audio=mode == "meeting")
            return
        self.recorder.config = replace(self.config.audio, microphone=microphone)
        try:
            self.recorder.start(destination, include_system_audio=mode == "meeting")
        finally:
            self.recorder.config = saved

    def _microphone_gone(self, microphone: str | None = None) -> bool:
        """The microphone a recording tried isn't connected now (asked only once opening it
        failed, so a recording doesn't wait for the device list)."""

        chosen = microphone or self.config.audio.microphone
        if not chosen or chosen in {DEFAULT_MICROPHONE, AUTOMATIC_MICROPHONE}:
            return False
        try:
            devices = input_devices()
        except Exception:  # noqa: BLE001 - no list: the error stands as it is
            LOG.debug("Listing the microphones failed", exc_info=True)
            return False
        if self.config.audio.microphone == AUTOMATIC_MICROPHONE:
            self.rank_microphones(devices)  # it was unplugged: the next recording picks anew
        return chosen not in {device["value"] for device in devices}

    def _record_with_default_microphone(
        self, destination: Path, mode: str, microphone: str | None = None
    ) -> None:
        """Record with the system's microphone instead of the missing one, and say so; the
        setting stays, so the chosen one is used again once it is back."""

        chosen = microphone or self.config.audio.microphone
        self._start_recorder(destination, mode, DEFAULT_MICROPHONE)
        LOG.warning("%s isn't connected; recording with the system default microphone", chosen)
        notify("Using the system default microphone", f"{chosen} isn’t connected", urgency="low")

    def _channel_mode(self) -> str:
        behavior = self.config.behavior
        if not behavior.separate_channels:
            return "mixed"
        return "adaptive" if behavior.adaptive_channels else "separate"

    def _live_dictation(
        self,
        path: Path,
        engine: Any,
        *,
        timed: bool = False,
        recording: ActiveRecording | None = None,
    ) -> LiveTranscript:
        """What transcribes a dictation as it is spoken, and how its text is made up at the end."""

        hear, tries = self._pace.timed(engine, words=timed), Tries(engine)
        hear = own_words.checked(hear, functools.partial(self._words_to_hear, recording))
        if self.config.behavior.dictation_text == "pieces" or not whole.suits(engine):
            return LiveTranscript(path, hear, tries=tries)
        expected = functools.partial(self._pace.expected, engine)
        way = self.config.behavior.dictation_text
        if way == "whole" or way not in whole.choices():  # "pauses" on a Mac, set by hand
            return whole.WholeTranscript(path, hear, expected, tries=tries)
        return whole.ReadyAtPauses(
            path, hear, expected, ready=lambda: bool(engine.loaded), tries=tries
        )

    def _finish_live(self, active: ActiveRecording) -> tuple[str, dict[str, Any]] | None:
        """The live transcript, finished; None when there was none or it failed."""

        live = active.live
        if live is None:
            return None
        segments = live.finish()
        if active.mode == "meeting" and hasattr(live, "preview_status"):
            LOG.info("Meeting draft caption timing: %s", live.preview_status())
        if not live.healthy:
            LOG.warning("Live transcription failed (%s); transcribing the whole file", live.error)
            return None
        engine = active.transcriber or self.transcriber
        way = getattr(live, "way", "pieces")
        # The speech that has no words in the text: a hole in it (or all of it).
        tries = getattr(live, "tries", None) if way != "whole" else None
        metadata = {
            "language": self.config.transcription.language,
            "duration": active.pauses.recorded(active.started_at),
            "model": self._name_of(engine),
            "backend": engine.backend,
            "live": True,
            **({"way": way} if isinstance(live, whole.WholeTranscript) else {}),
            **(tries.noted() if tries is not None else {}),
            **(_channel_details(live) if active.mode == "meeting" else {}),
            "segments": [segment.as_dict() for segment in segments],
        }
        # A meeting is read line by line; a dictation or note is one text.
        texts = [segment.text for segment in segments]
        names = self._words_for(active)
        if active.mode == "dictation":  # one text, however often it was paused
            texts = after_pauses(segments, active.pauses.gaps, names)
        return joined(texts, live.seams if active.mode != "meeting" else (), names), metadata

    def _live_speakers_on(self) -> bool:
        """Whether a meeting's call is told apart while it records: with voices told apart
        after meetings (``separate_speakers``) and Nemotron downloaded."""

        behavior = self.config.behavior
        return bool(
            behavior.separate_speakers
            and behavior.live_speakers
            and live_speakers.available(behavior.speaker_separation)
        )

    @staticmethod
    def _stop_speakers(active: ActiveRecording) -> None:
        if active.speakers is not None:
            active.speakers.stop(wait=0)

    def _live_voices(self, active: ActiveRecording, metadata: dict[str, Any]) -> dict[str, Any]:
        """The meeting's lines from the call labelled by the voices told apart live, and those
        voices with the names typed during the call, until the separation after replaces them."""

        speakers = active.speakers
        assert speakers is not None
        speakers.stop()
        speakers.seal()  # names typed from now on would miss the save: History takes them
        segments = metadata.get("segments")
        if not segments or not speakers.steps:
            if speakers.error:
                LOG.warning("Live speakers: %s", speakers.error)
            return metadata
        known = active.known_voices if self.config.behavior.remember_voices else None
        labelled, voices = speakers.label(segments, known, final=True)
        LOG.info(
            "Live speakers: %d voices, %d steps, %.2f s a step",
            len(voices),
            speakers.steps,
            speakers.step_seconds / max(speakers.steps, 1),
        )
        if not voices:
            return metadata
        if not self.config.behavior.remember_voices:
            voices = _without_voiceprints(voices)
        return {**metadata, "segments": labelled, "voices": voices}

    def draft_snapshot(self, started_at: str | None = None) -> dict[str, Any]:
        """An explicitly viewed voice note's text, bound to the note first opened.

        Only the display leases speculative work. It never pastes, changes saved words or
        makes the hypotheses available through an assistant's stable transcript accessors.
        """
        active = self.active
        if (
            active is None
            or active.mode != "note"
            or (started_at and active.started_at.isoformat() != started_at)
        ):
            return {"ok": True, "active": False}
        if active.live is None:
            return {
                "ok": False,
                "error": "This voice note has no live transcription. "
                "Enable live transcription and start a new voice note.",
            }
        final, partial = active.live.display_segments()
        stable = self._clean_segments(final, active)
        if self.active is not active:
            return {"ok": True, "active": False}
        return {
            "ok": True,
            "active": True,
            "started_at": active.started_at.isoformat(),
            "committed": " ".join(str(s.get("text") or "") for s in stable),
            "provisional": " ".join(str(s.text) for s in partial),
            "paused": bool(active.pauses.since),
        }

    def live_transcript(
        self,
        since_seconds: float | None = None,
        after_segment: int | None = None,
        *,
        include_partial: bool = False,
    ) -> dict[str, Any]:
        """What has been said so far in the meeting or note being recorded: all of it, its
        last ``since_seconds``, or the lines heard after the first ``after_segment`` (an
        assistant's "what's new since I looked"; ``segment_count`` is where the next look
        starts)."""

        active = self.active
        live = active.live if active else None
        detected = self.meeting_watcher.current.app if self.meeting_watcher.current else None
        display_request = include_partial and since_seconds is None and after_segment is None
        if active is None and display_request:
            # Finishing can dispose the live worker and speaker tracker. Keep the last stable
            # UI view, without touching either of them or sharing an ended meeting through MCP.
            with self._capture_lock:
                if self.active is None:
                    for ended in reversed(self._finishing):
                        if ended.mode != "meeting" or ended.live_display is None:
                            continue
                        return {
                            **ended.live_display,
                            "active": False,
                            "finishing": True,
                            "elapsed": ended.recorded or ended.live_display["elapsed"],
                            "detected": detected,
                        }
        # Only a meeting or voice note is shown or handed over: a dictation or a spoken
        # Command Mode instruction is the user's own input, not something to share.
        if active is None or live is None or active.mode not in SHAREABLE_MODES:
            upcoming = self._upcoming if self.config.behavior.calendar_names else None
            if upcoming and upcoming.get("brief"):
                upcoming = {**upcoming, "brief": self._shown_brief(upcoming["brief"])}
            return {
                "ok": True,
                "active": False,
                "detected": detected,
                "mode": active.mode if active else None,
                "started_at": None,
                "elapsed": 0.0,
                "segments": [],
                "pending_seconds": 0.0,
                **({"upcoming": upcoming} if upcoming else {}),
            }
        # As the saved transcript will read: dictionary applied, fillers dropped. Word times
        # are of no use to the window or an assistant, and are left out as when saved.
        # Only an open meeting display leases speculative work. Incremental readers,
        # copying, chat and storage use the same stable timeline as before.
        display = display_request and active.mode == "meeting"
        everything, drafts = live.display_segments() if display else (live.segments(), [])
        if after_segment is not None:
            chosen = everything[max(0, after_segment) :]
        else:
            chosen = live.segments(since_seconds) if since_seconds is not None else everything
        cleaned = self._clean_segments(chosen, active)
        voices = None
        hints: dict[str, Any] | None = None
        if active.speakers is not None:
            known = active.known_voices if self.config.behavior.remember_voices else None
            whole: list[dict[str, Any]] | None = None
            if len(chosen) < len(everything):
                # Voices are numbered by their first line in the whole meeting, whatever part
                # of it is asked for first.
                whole, _ = active.speakers.label(self._clean_segments(everything, active), known)
            cleaned, voices = active.speakers.label(cleaned, known)
            if voices:  # from the names said so far in the whole call, not the part asked for
                hints = self._voice_hints(
                    {"segments": whole or cleaned, "voices": voices, "calendar": active.calendar},
                    known=known or {},
                )
        segments = [{key: value for key, value in s.items() if key != "words"} for s in cleaned]
        segments = pauses.marked(segments, active.pauses.gaps, whole=everything)
        shown_voices = _without_voiceprints(voices or {})
        response = {
            "ok": True,
            "active": True,
            "mode": active.mode,
            "started_at": active.started_at.isoformat(),
            "elapsed": active.pauses.recorded(active.started_at),
            **({"paused": active.pauses.since.isoformat()} if active.pauses.since else {}),
            "segments": segments,
            **(
                {
                    "partial_segments": [
                        {"start": d.start, "end": d.end, "speaker": d.speaker, "text": d.text}
                        for d in drafts
                    ]
                }
                if display
                else {}
            ),
            # Lines heard so far, before any are cleaned away: a later after_segment.
            "segment_count": len(everything),
            "text": format_segments(segments, voices),
            "pending_seconds": round(live.pending_seconds(), 1),
            **({"remote_silent": True} if active.remote_silent else {}),
            **({"call_lost": True} if active.warning == CALL_LOST else {}),
            **({"voices": shown_voices} if active.speakers is not None else {}),
            # Names to offer the voices, and why (none is an answer too: the window's own
            # guess is only for a service too old to send these).
            **({"voice_hints": hints} if hints is not None else {}),
            **(
                {"speakers_error": active.speakers.error}
                if active.speakers is not None and active.speakers.error
                else {}
            ),
            "error": live.error,
            "notes": active.notes,
            **(
                {typed.KEPT: active.note_times}  # which of their lines aren't the user's
                if typed.ASSISTANT in (active.note_times or [])
                else {}
            ),
            "private": active.private,
            "app": active.app_name,
            "detected": detected,
            **({"calendar": active.calendar} if active.calendar else {}),
            **({"brief": self._shown_brief(active.brief)} if active.brief else {}),
        }
        if display:
            if hasattr(live, "preview_status"):
                response["draft_captions"] = bool(live.preview_status()["enabled"])
            engine = active.transcriber or self.transcriber
            model = _model_label(getattr(getattr(engine, "config", None), "model", None))
            if model:
                response["speech_model"] = model
                if hasattr(engine, "loaded"):
                    response["speech_model_ready"] = bool(engine.loaded)
            # Assignment shares stop's capture lock: a cancelled recording cannot acquire a
            # new retained view after _end_active clears it. Drafts never survive the stop.
            with self._capture_lock:
                if self.active is active:
                    active.live_display = {
                        key: response[key]
                        for key in (
                            "ok",
                            "mode",
                            "started_at",
                            "elapsed",
                            "segments",
                            "text",
                            "voices",
                            "private",
                            "app",
                            "speech_model",
                            "speech_model_ready",
                        )
                        if key in response
                    }
                    if active.calendar and active.calendar.get("title"):
                        active.live_display["calendar"] = {"title": active.calendar["title"]}
        return response

    def _check_system_audio_permission(self) -> None:
        """Say so when only the microphone side of a meeting can be recorded."""

        answer = systap.permission()
        if answer == "denied":
            notify(
                "Only your side is being recorded",
                "Allow Talkies under System Settings → Privacy & Security → "
                "Screen & System Audio Recording, then record again.",
                urgency="critical",
            )
        elif answer == "undetermined":
            notify(
                "Allow System Audio Recording",
                "macOS asks once so Talkies can hear the other side of the call.",
            )

    def check_meetings(self) -> MeetingEvent | None:
        """Look for a call using the microphone; offer to record it, or record it (auto)."""

        mode = self.config.behavior.meeting_detection
        # A recording detection started is stopped by detection when its call ends, whatever
        # the setting says since: it was started without the user, so it ends without them.
        recording = bool(self.active and self.active.mode == "meeting")
        detected = recording and (self._detected_recording or self._ends_with_call())
        if mode not in DETECTING and not detected and self._auto_stop_pending is None:
            return None
        if self._auto_stop_pending is not None:
            self._auto_stop()
        if self._auto_start_pending:
            self._auto_start()
        tied = self._ends_with_call()  # before poll(), which forgets a call that ended
        waiting = self.meeting_watcher.waiting
        event = self.meeting_watcher.poll()
        self.calls.looked(waiting)
        if event is None:
            self.calls.tick()
            return None
        app = event.signal.app
        LOG.info("Meeting %s: %s", event.kind, app)
        active = self.active  # read once: requests change it from other threads
        if mode not in DETECTING and event.kind == "started":
            return None  # off: only the end of the call detection recorded matters
        if event.kind == "started":
            self.calls.on_during(active, event.signal)
            if event.evidence == NAMED and self.calls.got_a_name(app):
                return event
            self.calls.started()
            # The calendar event this call is, when the calendar confirms it: the recording
            # (offered, or started below) is named after it.
            match = self._calendar_match(event.signal)
            self._offer = (
                CalendarOffer(match.event, "record_meeting", match.reason, time.monotonic())
                if match
                else None
            )
            if self._records_app(mode, event.signal) or (mode == "calendar" and match is not None):
                # Busy, or a dictation is running: try again on each poll while the call lasts.
                # After an error too, but further apart (callwatch.Retries).
                self._auto_start_pending = True
                self._auto_start()
                if self._auto_start_pending and not self.calls.starts.failures:
                    self.calls.log.decided(app, "waiting", "Talkies was busy")
                return event
            if active is None:
                self._offer_call(app, match)
            elif active.mode == "meeting":
                self.calls.recording(app, by_user=True)
            else:
                self.calls.owe(app, match)
            return event
        self.calls.ended(event, active)
        if active is not None and active.mode == "meeting":
            if self._detected_recording or tied:
                LOG.info("Stopping the meeting recording: the %s call ended", app)
                self._auto_stop_pending = active
                self.calls.stops.afresh()
                self._auto_stop()
            else:
                notify(f"{app} call ended", "Stop the meeting recording to save it.")
        if self._offer and self._offer.action == "record_meeting":
            self._offer = None  # that call's event: the next recording isn't that meeting
        return event

    def _offer_call(self, app: str, match: calendars.Match | None, *, again: bool = False) -> None:
        """Offer to record the call that started: named after its calendar event, if any.
        ``again``: a while into a call whose first offer wasn't taken."""

        if again:
            self._offer = (
                CalendarOffer(match.event, "record_meeting", match.reason, time.monotonic())
                if match
                else None
            )
        else:
            self.calls.offered(app, match)

        call, only = self.meeting_watcher.current, self.config.audio.system_audio_app
        unheard = call is not None and left_out(call, only)
        how = (
            f"Only your side would be recorded: “Record audio from one app” is set to "
            f"{app_called(only)}. Change that in {settings_page()}, under Meetings, first."
            if unheard
            else "Record it from the pill or the menu bar."
        )
        title = match.event.title.strip() if match else ""
        if title:
            notify(
                f"Record “{title}”?",
                f"The {app} call in your calendar. {how}",
            )
            # The name beside Record says it all: "Record “Weekly sync”?" left the pill no room.
            message, detail = title, f"{app} call"
        else:
            notify(
                f"{app} call isn’t being recorded" if again else f"{app} call",
                how,
            )
            message, detail = (
                f"{app} call",
                "Still not recorded" if again else "Record this meeting?",
            )
        self._say(
            {
                "kind": "info",
                "message": message,
                "detail": "Would record only you" if unheard else detail,
                "action": "record_meeting",
                "auto_hide_ms": OFFER_HIDE_MS,
            }
        )

    def _calendar_match(self, signal: MeetingSignal) -> calendars.Match | None:
        """The calendar event a call is, when the calendar confirms it: an event under way whose
        call link is for the call's app (or has the Meet code its tab shows), or whose name the
        call's window shows. A match by time alone doesn't count: a personal call during an
        in-person meeting is not that meeting.

        Only from the events read already (check_calendar reads them once a minute): detection
        never waits for the calendar. None when it is off or couldn't be read lately.
        """

        if not self.config.behavior.calendar_names:
            return None
        events = self.calendar.cached_events()
        if not events:
            return None
        return calendars.confirmed_event(
            events, datetime.now().astimezone(), app=signal.app, window_title=signal.title
        )

    def _take_offer(self) -> calendars.Match | None:
        """The event of an offer to record made a moment ago, for the meeting starting now;
        taken once. A Join offer names only what Join records: a meeting recorded from the menu
        meanwhile may be the one still under way, not the one about to start."""

        offer, self._offer = self._offer, None
        if (
            offer is None
            or offer.action != "record_meeting"
            or time.monotonic() - offer.at > OFFER_SECONDS
        ):
            return None
        return calendars.Match(offer.event, offer.reason)

    def _ends_with_call(self) -> bool:
        """Whether the meeting being recorded stops when the call detection is watching ends:
        behavior.stop_with_call, for a recording that ran while that call did."""

        active = self.active
        return bool(
            self.config.behavior.stop_with_call
            and active is not None
            and active.mode == "meeting"
            and self.meeting_watcher.current is not None
        )

    def _call_is_quiet(self) -> bool | None:
        """Whether the call's side of the recording is digitally silent; None: not recording,
        or that side isn't. From the recording itself: ``remote_silent`` is for the window, and
        is False too with the live transcript off or while nobody speaks into the microphone."""

        active = self.active
        if active is None or active.mode != "meeting" or active.call_lost_noticed:
            return None
        return side_quiet(active.path)

    def _records_app(self, mode: str, call: MeetingSignal) -> bool:
        if call.guess or mode not in DETECTING:
            return False  # a browser that may be in a call: only ever offered
        if self.calls.always(call.app):
            return True
        if mode == "auto":
            return call.app not in ASK_FIRST
        return mode == "zoom_meet" and call.app in {"Zoom", "Google Meet"}

    def _auto_start(self) -> None:
        """Record the call detection found, unless something is already recording."""

        call = self.meeting_watcher.current
        if call is None:
            self._auto_start_pending = False  # the call ended before Talkies was free
            return
        mode = self.config.behavior.meeting_detection
        if not self._records_app(mode, call) and not (
            mode == "calendar" and self._calendar_match(call)
        ):
            # Waiting for a dictation to end, the setting changed, or the calendar was turned
            # off or no longer has the meeting: it isn't to be recorded by itself any more.
            self._auto_start_pending = False
            return
        if self.active is not None:
            if self.active.mode == "meeting":
                self._auto_start_pending = False  # the user is already recording it
            return
        if not self.calls.starts.due():
            return
        response = self.handle({"command": "record_meeting", "source": "detector"})
        if response.get("ok"):
            self._auto_start_pending = False
        else:
            LOG.info("Auto-record deferred: %s", _in_short(response.get("error")))

    def _auto_stop(self) -> None:
        """Stop the recording whose call ended; if that fails, try again at a later poll."""

        active = self._auto_stop_pending
        if active is None or self.active is not active:  # stopped meanwhile
            self._auto_stop_pending = None
            return
        if not self.calls.stops.due():
            return
        response = self.begin(
            {"command": "stop", "source": "detector", "recording": active.capture_id}
        )
        if callable(response) or response.get("ok") or self.active is not active:
            self._auto_stop_pending = None
        else:
            LOG.info("Auto-stop deferred: %s", _in_short(response.get("error")))

    # ---- the calendar: meeting names and briefs (off by default; see calendars.py) ----------

    def _name_from_calendar(
        self, active: ActiveRecording, call: Any = None, offered: calendars.Match | None = None
    ) -> None:
        """Name the meeting ``active`` records after the calendar event it is, if one is: the
        one an offer named (``offered``), else the one the calendar finds."""

        now = active.started_at
        try:
            match = offered or self.calendar.find(
                now,
                app=getattr(call, "app", None),
                window_title=getattr(call, "title", None),
            )
        except calendars.CalendarError as exc:
            LOG.info("No calendar for this meeting: %s", exc)
            return
        except Exception:  # noqa: BLE001 - the meeting records on, unnamed
            LOG.exception("Reading the calendar failed")
            return
        if match is None:
            return
        meta = calendars.as_meta(
            match.event, source=self.calendar.source_name(), matched_by=match.reason
        )
        brief = self._brief_for(meta, now) if self.config.behavior.meeting_brief else None
        # Saving reads active.calendar once, for the history row and the note alike, so a
        # match that lands as the meeting stops names both or neither.
        active.calendar, active.brief = meta, brief
        if self.active is not active:
            return  # stopped meanwhile: nothing to announce
        LOG.info("Meeting named from the calendar (by %s)", match.reason)
        publish(self._recording_state())
        if brief and brief["meetings"] and self._first_brief(meta):
            notify(meta["title"], brief["headline"])

    def _brief_for(self, event: dict[str, Any], now: datetime) -> dict[str, Any] | None:
        try:
            rows = self.store.search(limit=400, mode="meeting")
            return briefs.build(event, rows, now=now)
        except Exception:  # noqa: BLE001 - a brief is a nicety; the meeting goes on
            LOG.exception("Building the meeting brief failed")
            return None

    def _shown_brief(self, brief: dict[str, Any]) -> dict[str, Any]:
        """The brief as it may be shown now: a meeting made private (or deleted) since it was
        built is left out, with its decisions and action items."""

        gone = []
        for meeting in brief.get("meetings") or []:
            row = self.store.get(int(meeting["id"]))
            if row is None or is_private(row):
                gone.append(meeting["id"])
        return briefs.without(brief, gone) if gone else brief

    def drop_from_briefs(self, transcript_id: int) -> None:
        """Take a meeting just redacted out of the briefs held since before: they have its words.
        One built from now on has what is left of it."""

        upcoming, active = self._upcoming, self.active
        if upcoming and upcoming.get("brief"):
            kept = briefs.without(upcoming["brief"], [transcript_id])
            self._upcoming = {**upcoming, "brief": kept}
        if active is not None and active.brief:
            active.brief = briefs.without(active.brief, [transcript_id])

    def _first_brief(self, event: dict[str, Any]) -> bool:
        """Whether the brief for this event (this occurrence) is announced for the first time."""

        key = (str(event.get("uid") or event.get("title") or ""), str(event.get("start") or ""))
        if key in self._briefed:
            return False
        self._briefed.add(key)
        return True

    def check_calendar(
        self, now: datetime | None = None, *, announce: bool = True
    ) -> dict[str, Any] | None:
        """The next meeting and its brief, for the Meetings page; announced shortly before.

        Runs about once a minute. The brief is announced (a notification, and the pill when
        nothing is recording) once per meeting, from 5 minutes before it starts.
        """

        behavior = self.config.behavior
        if not behavior.calendar_names:
            self._upcoming = None
            return None
        now = now or datetime.now().astimezone()
        try:
            coming = self.calendar.next_meetings(now, timedelta(minutes=60))
        except calendars.CalendarError as exc:
            LOG.debug("Calendar not read: %s", exc)
            self._upcoming = None
            return None
        if not coming:
            self._upcoming = None
            return None
        event = coming[0]
        meta = calendars.as_meta(event, source=self.calendar.source_name())
        brief = self._brief_for(meta, now) if behavior.meeting_brief else None
        self._upcoming = {"event": meta, **({"brief": brief} if brief else {})}
        soon = event.start - BRIEF_LEAD <= now
        if announce and brief and brief["meetings"] and soon and self._first_brief(meta):
            notify(f"Up next: {meta['title']}", brief["headline"])
            if self.active is None:
                self._say(
                    {
                        "kind": "info",
                        # The pill drops its detail first when out of room: the label says it all.
                        "message": f"Up next: {meta['title']}",
                        "detail": brief["headline"],
                        "auto_hide_ms": 8000,
                    }
                )
        return self._upcoming

    def check_calendar_offers(self, now: datetime | None = None) -> str | None:
        """Offer to join a calendar meeting a minute before it starts, or to record a meeting in
        person as it starts: once per event each, never while something records or a call is
        on the microphone (the call's own offer names it), and never over another offer still
        on the pill (its button would then do this one's). Runs with call detection, every few
        seconds, on the events check_calendar read: it never reads the calendar itself.

        Returns what was offered ("join" or "record"), or None.
        """

        behavior = self.config.behavior
        if not (behavior.calendar_names and behavior.meeting_reminder):
            return None
        if self.active is not None:
            # A meeting records already, or a dictation or note is under way: nothing is
            # offered over it. A dictation ends in moments, and the offer comes then.
            return None
        offer = self._offer
        if offer is not None and time.monotonic() - offer.at < OFFER_HIDE_MS / 1000:
            return None  # its pill is still up: the next one waits until it has gone
        events = self.calendar.cached_events()
        if not events:
            return None
        now = now or datetime.now().astimezone()
        found = self._next_offer(events, now)
        if found is None:
            return None
        kind, event = found
        if self._on_a_call():
            return None  # a call on the microphone: its own offer, or recording, says what
        offered = self._offer_join(event, now) if kind == "join" else self._offer_in_person(event)
        if not offered:
            return None  # something started recording meanwhile: offered once it's done
        self._offered.add(self._offer_key(kind, event))
        return kind

    def _next_offer(self, events: list[Event], now: datetime) -> tuple[str, Event] | None:
        """The calendar offer due now that wasn't made yet, if any: ("join" or "record", event)."""

        for event in sorted(events, key=lambda found: found.start):
            if event.all_day or event.declined or event.status == "cancelled":
                continue
            if calendars.call_links(event):
                joining = event.start - JOIN_LEAD <= now < event.start + JOIN_LATE
                due = joining and calendars.join_link(event)
                if due and self._offer_key("join", event) not in self._offered:
                    return "join", event
            elif (
                calendars.people(event)
                and event.start <= now < event.start + IN_PERSON_WINDOW
                and self._offer_key("record", event) not in self._offered
            ):
                return "record", event
        return None

    @staticmethod
    def _offer_key(kind: str, event: Event) -> tuple[str, str, str]:
        """Which offer of which event (this occurrence of it)."""

        return (kind, event.uid or event.title, event.start.isoformat(timespec="seconds"))

    def _on_a_call(self) -> bool:
        """Whether a call app holds the microphone: from the watcher while it watches, else
        asked once (call detection may be off)."""

        if self.config.behavior.meeting_detection in DETECTING:
            return self.meeting_watcher.sensing
        try:
            return self.meeting_watcher.sense() is not None
        except Exception:  # noqa: BLE001 - not knowing doesn't hold an offer back
            LOG.debug("Could not tell whether a call is on", exc_info=True)
            return False

    def _show_offer(self, offer: CalendarOffer, state: dict[str, Any]) -> bool:
        """Put an offer on the pill, unless a recording started a moment ago: the pill is then
        the recording's (put back if the offer got there first). Whether it was shown."""

        if self.active is not None:
            return False
        self._offer = offer
        publish(state)
        if self.active is not None:
            # Started between the look above and the offer: the recording's pill comes back,
            # and the offer is made again once it's done.
            if self._offer is offer:
                self._offer = None
            with contextlib.suppress(AssertionError):  # and already over
                publish(self._recording_state())
            return False
        return True

    def _offer_join(self, event: Event, now: datetime) -> bool:
        """A minute before a meeting with a call link: Join opens the call and records it."""

        title = event.title.strip() or "Your meeting"
        soon = now < event.start
        offer = CalendarOffer(event, "join_meeting", "offer", time.monotonic())
        shown = self._show_offer(
            offer,
            {
                "kind": "info",
                "message": f"In 1 min: {title}" if soon else f"Starting: {title}",
                "detail": "Join and record",
                "action": "join_meeting",
                "auto_hide_ms": OFFER_HIDE_MS,
            },
        )
        if shown:
            notify(
                f"{title} starts in a minute" if soon else f"{title} is starting",
                "Join and record it from the pill.",
            )
        return shown

    def _offer_in_person(self, event: Event) -> bool:
        """As a meeting in person starts (invitees, no call link): offer to record it. Never
        recorded by itself, in any mode: nothing on the computer shows the meeting is really
        happening, and the people in the room see no call app."""

        title = event.title.strip()
        offer = CalendarOffer(event, "record_meeting", "offer", time.monotonic())
        shown = self._show_offer(
            offer,
            {
                "kind": "info",
                # The name beside Record: the pill (200 points) cut "Starting: <name>" short.
                "message": title or "Your meeting",
                "detail": "Starting now",
                "action": "record_meeting",
                "auto_hide_ms": OFFER_HIDE_MS,
            },
        )
        if shown:
            notify(
                f"Your meeting with {calendars.invitees_phrase(event)} is starting",
                f"{title}. Record it from the pill or the menu bar."
                if title
                else "Record it from the pill or the menu bar.",
            )
        return shown

    def join_meeting(self, asked: str = "") -> dict[str, Any]:
        """The pill's Join: open the call link of the meeting offered a minute before (only an
        http(s) link from its event, in the default browser or call app), and record the
        meeting, named after that event. ``asked``: the menu's, any time before it: which event
        (menu_rows.is_event)."""

        offer = self._offer
        if asked:
            if self.active is not None and self.active.mode != "meeting":
                return {"ok": False, "error": f"Already recording a {self.active.mode}"}
            events = self.calendar.cached_events() or []
            event = next((event for event in events if menu_rows.is_event(event, asked)), None)
            if event is None:
                return {"ok": False, "error": "That meeting isn’t in your calendar any more"}
            offer = CalendarOffer(event, "join_meeting", "offer", time.monotonic())
        if (
            offer is None
            or offer.action != "join_meeting"
            or time.monotonic() - offer.at > OFFER_SECONDS
        ):
            return {"ok": False, "error": "No meeting to join now"}
        link = calendars.join_link(offer.event)
        if link is None:
            return {"ok": False, "error": "That meeting has no call link"}
        trip = outbound.Trip(outbound.OPENED, urlsplit(link).hostname or "a call link", "join")
        try:
            with outbound.leave(trip):
                open_target(link)
        except (OSError, RuntimeError) as exc:
            LOG.warning("Couldn't open the call link: %s", exc)
            self._say({"kind": "error", "message": "Couldn’t open the call", "detail": str(exc)})
            return {"ok": False, "error": f"Couldn’t open the call: {exc}"}
        LOG.info("Joining a meeting from the calendar")
        if self.active is not None and self.active.mode == "meeting":
            self._offer = None
            return {"ok": True, "joined": True}  # already recorded
        response = self.start("meeting", event=calendars.Match(offer.event, offer.reason))
        if self._offer is offer:
            self._offer = None  # joined: a second click has nothing more to do
        return {**response, "joined": True}

    def calendar_status(self) -> dict[str, Any]:
        """Settings' Calendar group: the source, and whether it can be read now."""

        behavior = self.config.behavior
        info = calendars.describe(self.calendar)
        if IS_MACOS and info.get("state") == "unavailable" and self.calendar.source() == "system":
            info["message"] = info.get("message") or "Talkies couldn’t read Calendar"
        return {
            "ok": True,
            **info,
            "brief": bool(behavior.meeting_brief),
            "reminder": bool(behavior.meeting_reminder),
            "permission_url": calendars.PERMISSION_URL if IS_MACOS else None,
        }

    def allow_calendar(self) -> dict[str, Any]:
        """Ask macOS for calendar access (its prompt names Talkies). Answers at once; the
        prompt stays up until the user chooses, and Settings asks again for the status."""

        if not IS_MACOS:
            return {"ok": True, "state": "ok"}

        def ask() -> None:
            state = calendars.eventkit_permission(ask=True)
            LOG.info("Calendar access: %s", state)
            self.calendar.forget()

        threading.Thread(target=ask, name="talkies-calendar-allow", daemon=True).start()
        return {"ok": True, "asking": True}

    def _set_calendar(self, key: str, value: object) -> dict[str, Any]:
        behavior = self.config.behavior
        if key in {"calendar_names", "meeting_brief", "meeting_reminder"}:
            if not isinstance(value, bool):
                raise ValueError("A switch is true or false")
            saved: str | bool = value
        elif key == "calendar_source":
            if value not in calendars.SOURCES:
                raise ValueError("The calendar is: " + ", ".join(calendars.SOURCES))
            saved = str(value)
        else:  # calendar_ics
            saved = calendars.normalise_address(str(value or ""))
        save_setting("behavior", key, saved)
        setattr(behavior, key, saved)
        self._offer = None  # an offer made with the settings as they were
        if key != "meeting_reminder":  # the offers' switch changes nothing read
            self.calendar.forget()
            self._upcoming = None
        if key == "calendar_ics" and not saved:
            self.calendar.cache.clear()  # the address is gone: so is its copy
        if key == "calendar_names" and saved and IS_MACOS and self.calendar.source() == "system":
            # Turning it on is the user asking: build the helper if needed, then macOS asks.
            self.allow_calendar()
        return {
            "ok": True,
            "key": key,
            "value": calendars.masked(saved) if key == "calendar_ics" else saved,
        }

    def _recording_state(self) -> dict[str, Any]:
        active = self.active
        assert active is not None
        if active.correct and not (active.hearing is not None and active.hearing.waiting):
            return self.second.recording(active)
        if active.pauses.since is not None:
            clock = clock_text(active.pauses.recorded(active.started_at))
            letter = self.pause_letter() if IS_MACOS and self.hotkeys else ""
            return pauses.pill(active, clock, f"⌃⌘{letter.upper()}" if letter else "")
        if active.hearing is not None and active.hearing.waiting:
            return active.hearing.pill(active.warning)
        kind = "handsfree" if active.hands_free else "live"
        meeting = (active.calendar or {}).get("title") or "Meeting"
        message = (
            active.warning
            or {"note": "Voice note", "meeting": meeting}.get(active.mode)
            or (f"Answering {active.question.agent}" if active.question else None)
            # A transform's shortcut held, or a mode that isn't the default: the pill names it,
            # so the user knows what follows.
            or " · ".join(
                name
                for name in (
                    active.transform[0] if active.transform else "",
                    self.modes.label(active.chosen),
                )
                if name
            )
            or ("Hands-free" if active.hands_free else "Listening")
        )
        # The pill's clock counts from here: the time recorded, without the pauses.
        started_at = active.started_at.timestamp() + active.pauses.away()
        side = "pause" if pauses.can_pause(active) else ""
        state = {"kind": kind, "message": message, "started_at": started_at, "side": side}
        return {
            **{**state, **stopping.shown(active), **whereto.shown(active)},
            **cues.shown(active),
        }

    def _start_level_meter(self, active: ActiveRecording) -> None:
        """Send the pill the microphone's level about 12 times a second while ``active``
        records, so its bars move with the voice. Only while a pill is up to show it."""

        if not overlay_running():
            return
        channels = 2 if active.mode == "meeting" else active.channels
        rate = active.sample_rate

        def run() -> None:
            while self.active is active:
                if active.pauses.since is None:
                    peak, _written = tail_level(
                        active.path, LEVEL_WINDOW_SECONDS, sample_rate=rate, channels=channels
                    )
                    publish({"kind": LEVEL_KIND, "level": round(mic_level(peak), 3)})
                time.sleep(LEVEL_INTERVAL_SECONDS)

        threading.Thread(target=run, name="talkies-level", daemon=True).start()

    def _start_words(self, active: ActiveRecording) -> None:
        """Show a dictation's words so far on the pill, when Settings asks for it.

        Off by default. Only for a dictation, with a pill up to show them, and a transcriber
        that takes samples at the rate recorded (as live transcription). The words go to the
        pill only: never logged, never saved.
        """

        transcriber = active.transcriber or self.transcriber
        transcribe = getattr(transcriber, "transcribe_samples", None)
        if (
            active.mode != "dictation"
            or active.question is not None  # the pill says whom it answers
            or active.correct  # ... or what is being corrected
            or not self.config.behavior.live_words
            or transcribe is None
            or self.config.audio.sample_rate != 16000
            or not overlay_running()
        ):
            return

        def show(text: str) -> None:
            publish({"kind": PARTIAL_KIND, "text": partial_tail(text)})

        # Only the in-process MLX engine owns a streaming cache. Keep the
        # normal transcriber (including its Whisper fallback) for final text.
        preview = (
            getattr(transcriber, "engine", transcriber)
            if self.config.behavior.streaming_dictation
            else None
        )
        if getattr(preview, "streaming_supported", False):
            from .streaming import StreamWords

            active.words = StreamWords(
                active.path,
                preview,
                show,
                stability_seconds=0.4 if self.config.behavior.stable_live_words else 0.0,
            )
        else:
            active.words = LiveWords(
                active.path,
                transcribe,
                show,
                # Never loads the model itself: warm_model_in_background does, and a partial
                # waiting on it would only hold up the final transcription.
                ready=lambda: bool(transcriber.loaded),
            )
        active.words.start()

    @staticmethod
    def _stop_words(active: ActiveRecording, *, wait: bool = False) -> None:
        """No more words so far: none starts or is shown from now on. ``wait`` also waits for
        one under way, so the final transcription doesn't queue behind it."""

        words = active.words
        if words is None:
            return
        if wait:
            words.join()
        else:
            words.stop()

    def check_recording(self, now: float | None = None) -> None:
        """Warn about a silent microphone, and stop a dictation at its time limit.

        Called about once a second by the service loop. Silence means the microphone delivers
        (near) digital zeros, or ffmpeg writes far less audio than time has passed: a muted
        or wrong input device, or one that disconnected. A quiet room is far louder than that.
        """

        active = self.active
        if active is None:
            return
        current = now if now is not None else time.time()
        if active.pauses.since is not None:  # nothing is captured, so there is nothing to check
            pauses.remind(active, current, notify, lambda: publish(self._recording_state()))
            return
        elapsed = (
            active.pauses.recorded(active.started_at)
            if now is None
            else current - active.started_at.timestamp() - active.pauses.away()
        )
        limit = self.config.behavior.max_dictation_minutes * 60
        if active.mode == "dictation" and limit > 0 and elapsed >= limit:
            if not self._limit_stops.due():
                return
            minutes = self.config.behavior.max_dictation_minutes
            if not self._limit_stops.failures:
                LOG.warning("Dictation reached its %d-minute limit; stopping it", minutes)
            stop = {"command": "stop", "source": "limit", "recording": active.capture_id}
            ended = self.begin(stop)
            if callable(ended):
                notify(
                    "Dictation stopped",
                    f"Dictations stop after {minutes} minutes. What you said is being transcribed.",
                )
            else:
                LOG.info("Not stopped at its limit: %s", _in_short(ended.get("error")))
            return
        if getattr(self.recorder, "disk_full", False):
            # Neither the microphone nor the call is at fault, whatever the file looks like.
            if self._tell_disk_full(active):
                publish(self._recording_state())
            return
        if gone := folder_gone(active.path):  # nor here
            if active.warning != FOLDER_GONE:
                active.warning = FOLDER_GONE
                notify(*gone, urgency="critical")
                publish(self._recording_state())
            return
        warning = None
        # Before it opened, hearing.py says so and looks for another.
        opened = active.hearing is None or active.hearing.opened
        refusal = getattr(self.recorder, "refusal", None)
        if active.mode != "meeting" and opened and not refusal and self._microphone_stopped():
            warning = MIC_STOPPED
        # A meeting writes nothing until the speaker capture runs too, so it gets longer.
        grace = SILENCE_CHECK_SECONDS * (2.4 if active.mode == "meeting" else 1.0)
        if elapsed >= grace:
            channels = 2 if active.mode == "meeting" else active.channels
            peak, written = tail_level(
                active.path,
                SILENCE_CHECK_SECONDS,
                sample_rate=active.sample_rate,
                channels=channels,
            )
            stalled = active.growth.stalled(
                written, elapsed, part=len(active.pauses.gaps), grace=grace
            )
            if warning is None and (peak < SILENT_PEAK or stalled):
                warning = MIC_SILENT
            minute = int(elapsed // 60)
            if minute > active.progress_minute or (warning == MIC_SILENT) != (
                active.warning == MIC_SILENT
            ):
                active.progress_minute = minute
                LOG.info(
                    "Capture progress id=%s wall_s=%.1f written_s=%.1f mic_peak=%.6f stalled=%s",
                    active.capture_id,
                    elapsed,
                    written,
                    peak,
                    stalled,
                )
        endings = self._input_endings()
        for ending in endings[active.endings_noticed :]:
            # An input that ended by itself (unplugged, failed); the recording goes on.
            active.endings_noticed += 1
            if ending.get("input") != "microphone":
                continue
            call_gone = any(other.get("input") == "call" for other in endings)
            if refusal:
                # macOS asked as this recording began, and the answer was no.
                active.silent_noticed = True
                going_on = active.mode == "meeting" and not call_gone
                notify(
                    mic.MicrophoneRefused.title,
                    refusal + (" The call is still being recorded." if going_on else ""),
                    urgency="critical",
                )
            elif active.mode == "meeting":
                active.silent_noticed = True  # this says more than "the microphone is silent"
                notify(
                    "Your microphone stopped",
                    f"Your microphone stopped at {_clock(ending.get('at'))}"
                    + ("." if call_gone else "; the call kept recording."),
                    urgency="critical",
                )
            elif opened:
                notify(
                    "Your microphone stopped",
                    "Talkies has what you said until then. Say the rest again.",
                    urgency="critical",
                )
        if active.mode == "meeting":
            silent = bool(active.live and active.live.remote_silent())
            if silent != active.remote_silent:
                active.remote_silent = silent
                LOG.log(
                    logging.WARNING if silent else logging.INFO,
                    "Meeting audio id=%s wall_s=%.1f remote_silent=%s",
                    active.capture_id,
                    elapsed,
                    silent,
                )
            # The microphone check above can't see the other side of the call stop.
            speaker_problem = getattr(self.recorder, "speaker_problem", None)
            problem = speaker_problem() if speaker_problem else None
            if problem is not None:
                warning = CALL_LOST
                if not active.call_lost_noticed:
                    active.call_lost_noticed = True
                    LOG.warning("Meeting speaker side: %s", problem)
                    notify(
                        "Talkies isn’t hearing the call",
                        f"{problem} Stop the meeting and record it again to hear both sides.",
                        urgency="critical",
                    )
            elif silent:
                warning = warning or ONLY_MIC
                quiet = active.live.remote_silent_seconds() if active.live else 0.0
                if quiet >= CALL_SILENT_SECONDS and not active.call_silent_noticed:
                    active.call_silent_noticed = True
                    app = active.app_name or "the call app"
                    only = getattr(self.recorder, "_system_audio_app", "")
                    elsewhere = (
                        f"“Record audio from one app” is set to {app_called(only)}. If the call "
                        f"is in another app, stop, change that in {settings_page()}, under "
                        "Meetings, and record again. "
                        if only
                        else ""
                    )
                    notify(
                        "No sound from the call",
                        f"Talkies hears only your microphone. {elsewhere}If others are talking, "
                        f"check the speaker volume in {app} itself: at zero there, nothing reaches "
                        "Talkies." + (" Your Mac’s own volume doesn’t matter." if IS_MACOS else ""),
                        urgency="critical",
                    )
        if active.mode == "dictation" and limit > 0 and elapsed >= limit - LIMIT_WARNING_SECONDS:
            warning = f"Stopping in {max(1, round(limit - elapsed))} s"
        if warning == MIC_SILENT and not active.silent_noticed:
            active.silent_noticed = True
            notify("The microphone is silent", _MIC_HINT, urgency="critical")
        if warning != active.warning:
            active.warning = warning
            publish(self._recording_state())

    @staticmethod
    def _tell_disk_full(active: ActiveRecording) -> bool:
        """Say that the disk filled up as this was recorded, once. Whether it was said now."""

        if active.warning == DISK_FULL:
            return False
        active.warning = DISK_FULL
        notify(
            "The disk is full",
            "Nothing more is recorded. Talkies has what was said until then.",
            urgency="critical",
        )
        return True

    def _input_endings(self) -> list[dict[str, Any]]:
        """The recorder's inputs that ended before it was stopped (capture.Capture.endings)."""

        endings = getattr(self.recorder, "endings", None)
        if not isinstance(endings, list):
            return []
        return [dict(ending) for ending in list(endings) if isinstance(ending, dict)]

    def _microphone_stopped(self) -> bool:
        """Whether the microphone ended by itself, since the last pause if there was one."""

        before = getattr(self.recorder, "_ended_before", 0)
        endings = self._input_endings()[before:]
        return any(ending.get("input") == "microphone" for ending in endings)

    def set_hands_free(self) -> dict[str, Any]:
        """The hold key was locked mid-recording: keep recording after it is released."""
        if not self.active:
            return {"ok": False, "error": "Nothing is being recorded"}
        self.active.hands_free = True
        LOG.info("Capture locked id=%s hands_free=True", self.active.capture_id)
        self._stop_when_quiet(self.active)
        publish(self._recording_state())
        return self.status()

    def _stop_when_quiet(self, active: ActiveRecording) -> None:
        begin = stopping.begin
        _or_without("ending when quiet", lambda: begin(self, active, lambda state: publish(state)))

    def record_note(self, *, from_keys: bool = False) -> turns.Turn | dict[str, Any]:
        """Start a voice note: the Voice notes page, or the hold key + N (``from_keys``).

        From the keys, a dictation the hold key started a moment before the N becomes the
        note, and a note already recording (started elsewhere) is stopped and saved. From the
        page, a note already recording is left alone: the click came from a stale page.
        """
        active = self.active
        if active is None:
            return self.start("note")
        if active.mode == "note":
            if not from_keys:
                return self.status()
            self._release_hotkey()  # the keys took this for a new note
            return self._end()
        if from_keys and active.mode == "dictation":
            return self._dictation_to_note(active)
        return {"ok": False, "error": f"Already recording a {active.mode}"}

    def _dictation_to_note(self, active: ActiveRecording) -> dict[str, Any]:
        """Carry on recording as a voice note: never pasted, saved as Markdown when stopped.

        The recording keeps its file (named for a dictation, so a crash before it is saved
        recovers it as one, with its audio) and its clock.
        """
        self._stop_words(active)  # a note shows its clock, not words
        active.mode = "note"
        active.hands_free = True
        active.target_window_id = None
        active.app_name = None
        active.context = None
        active.place = None
        self.modes.give_back(active.chosen)
        active.chosen = active.transcriber = None  # a note has no mode, nor a mode's language
        self.questions.release(active.question)  # a note answers nobody: it is asked again
        active.question = None
        active.project = None
        active.warning = None  # "Stopping in 10 s" was the dictation's limit
        self._write_sidecar(active)
        publish(self._recording_state())
        return self.status()

    def undo_paste(self) -> dict[str, Any]:
        """Undo the last paste with the platform undo key, while the overlay still offers it."""
        last = self._last_paste
        if not last or time.monotonic() - last.at > UNDO_PASTE_SECONDS:
            return {"ok": False, "error": "Nothing to undo"}
        current = self.injector.capture_target()
        if last.target and current != last.target:
            # Undo in another app would undo something the person did not dictate.
            return {"ok": False, "error": NOT_IN_FRONT}
        if current and not last.target:  # Wayland doesn't name every app, but this one it does
            error = "Talkies can’t tell which app received the paste. Undo it there yourself"
            return {"ok": False, "error": error}
        try:
            self.injector.undo(last.target)
        except InjectionError as exc:  # nothing was pressed, and the pill's button has gone
            by_hand = f"Press {exc.shortcut}" if isinstance(exc, UndoByHand) else ""
            self._say_now({"kind": "error", "message": "Couldn’t undo", "detail": by_hand})
            return {"ok": False, "error": str(exc)}
        self._last_paste = None
        self._typed = None
        self._say_now({"kind": "quiet", "message": "Paste undone"})
        return {"ok": True, "transcript_id": last.transcript_id}

    def _paste_unasked(self, sent: float, on_clipboard: bool) -> None:
        """No app asked for the text of the paste made at ``sent`` (monotonic): nothing had the
        keyboard that takes text, or something else was copied before the app looked, and was
        pasted instead (the text isn't ``on_clipboard`` then). (X11 can tell.)"""

        last, saved = self._last_paste, "Saved in History. "
        if last is not None and last.at >= sent:
            # Undo now, or a spoken edit, would change something else.
            self._last_paste = self._typed = None
            last.unasked = True
            finishing.note_on_row(self.store.set_delivery, last.transcript_id, "failed")
            if last.transcript_id is None:
                saved = ""
        detail = "The words are on the clipboard"
        if not on_clipboard:
            detail = "Something else was copied just then"
        notify("Couldn’t paste", f"{saved}{detail}", urgency="critical")
        self._say({"kind": "error", "message": "Couldn’t paste", "detail": detail})

    def paste_held(self, *, back: bool = False) -> dict[str, Any]:
        """The held pill's Paste here, or with ``back`` its Go back and paste."""

        held, self._held = self._held, None  # a second click finds nothing to paste again
        if held is None or held.cancelled:
            return {"ok": False, "error": "Nothing is waiting to be pasted"}
        discarded = {"kind": "quiet", "message": "Not pasted", "detail": "It was discarded"}
        if self._thrown_away(held):
            self._say_now(discarded)
            return {"ok": False, "error": "It was discarded"}
        try:
            landing.paste_held(self.injector, held, back=back)
        except NotWhereStarted as exc:
            if self._thrown_away(held):  # meanwhile: nothing left to ask about
                self._say_now(discarded)
                return {"ok": False, "error": "It was discarded"}
            held.verdict = exc.verdict
            with self._pill_lock:
                asking = self.active is None and self._held is None
                if asking:
                    self._held = held
                    # Back in the app, but not seen to be in the field: only the user can say now.
                    publish(landing.held_pill(held, can_return=False if back else None))
            if not asking:  # a dictation begun meanwhile has the pill: this one stays in History
                self._say_now({"kind": "quiet", "message": "Not pasted", "detail": held.is_kept})
            return {"ok": False, "error": str(exc), "status": "held" if asking else "saved"}
        except InjectionError as exc:
            LOG.warning("Injection failed: %s", exc)
            finishing.note_on_row(self.store.set_delivery, held.transcript_id, "failed")
            self._say_now({"kind": "error", "message": "Couldn’t paste", "detail": held.is_kept})
            what = f"Saved in History. {exc}"
            if held.transcript_id is None:  # the error's own words say it is in there
                what = "It isn’t in History either" + (". Left on the clipboard" * held.copied)
            notify("Couldn’t paste", what, urgency="critical")
            return {"ok": False, "error": str(exc), "status": "failed"}
        finishing.note_on_row(self.store.set_delivery, held.transcript_id, "pasted")
        finishing.remember_paste(self, held.text, held.transcript_id)
        into = self._last_paste.target if self._last_paste else None
        app = window_app_name(into)
        if held.transcript_id is not None:
            self._watch_edits(held.text, held.transcript_id, app, into)
        label = app_label(app)
        self._say_now(
            {
                "kind": "done",
                "message": words_label(len(held.text.split())),
                "detail": finishing.WORDS_MISSING
                if held.words_missing
                else f"→ {label}"
                if label
                else "",
                "action": "undo_paste",
            }
        )
        return {"ok": True, "transcript_id": held.transcript_id, "status": "pasted"}

    def bring_back(self) -> dict[str, Any]:
        """The cancelled pill's Undo: the dictation is an ordinary one again, and is pasted in
        the field it was begun in, or copied if that is how dictations end."""

        held, self._held = self._held, None
        if held is None or not held.cancelled or held.transcript_id is None:
            return {"ok": False, "error": "No cancelled dictation to bring back"}
        row = self.store.get(held.transcript_id)
        if row is None or row["status"] != "cancelled":  # deleted or restored in History meanwhile
            self._say_now({"kind": "quiet", "message": "Not pasted", "detail": "It was changed"})
            return {"ok": False, "error": "It was changed in History meanwhile"}
        if not self.config.behavior.paste:
            done = self.undo_cancel(held.transcript_id)
            self._say_now({"kind": "done", "message": "Copied", "detail": "Copied"})
            return done
        self.store.set_status(held.transcript_id, "saved")
        # By default only the app is noted at the start, not its field: back in it is enough.
        follows = self.config.behavior.paste_where == landing.FOLLOW
        self._held = replace(held, cancelled=False, named=held.named or follows)
        # Where the keyboard still is, or can't be told but for the app: pasted as it would have
        # been. Another app, tab or field since: back to where it began.
        here = self.injector.whereabouts(held.start)
        app = held.start.target if held.start else None
        moved = here == place.MOVED or bool(app and self.injector.capture_target() != app)
        return self.paste_held(back=moved)

    def _thrown_away(self, held: landing.Held) -> bool:
        """Whether a held dictation was discarded, or deleted, in History since. Not one that
        never got there, nor one that History can't be asked about now."""

        if held.transcript_id is None:
            return False
        try:
            row = self.store.get(held.transcript_id)
        except finishing.CANT_SAVE as exc:
            LOG.warning("Couldn't look in History before a held paste: %s", exc)
            return False
        return row is None or row.get("status") == "cancelled"

    def drop_held(self, transcript_id: int) -> None:
        """An item was discarded or deleted in History: the pill doesn't ask about it any more."""

        held = self._held
        if held is None or held.transcript_id != transcript_id:
            return
        self._held = None
        if pill_kind() == "held":  # else it shows something else by now
            publish({"status": "hidden"})

    def leave_held(self) -> dict[str, Any]:
        """Esc on the held pill: the words stay in History, and the pill goes."""

        held, self._held = self._held, None
        if held is None:
            return {"ok": False, "error": "Nothing is waiting to be pasted"}
        self._say_now({"kind": "quiet", "message": "Not pasted", "detail": held.is_kept})
        return {"ok": True, "transcript_id": held.transcript_id}

    def _release_hotkey(self) -> None:
        """Keep the hold-key state machine in step when something else ends a recording."""
        reset = getattr(self.hotkeys, "reset_recording", None)
        if reset:
            reset()

    def stop(self, *, cancelled: bool = False, at_once: bool = False) -> dict[str, Any]:
        """End the recording, and wait until everything it was for is done."""

        ended = self._end(cancelled=cancelled, at_once=at_once)
        return ended.result() if isinstance(ended, turns.Turn) else ended

    def _end(
        self, *, cancelled: bool = False, at_once: bool = False
    ) -> turns.Turn | dict[str, Any]:
        """Stop the recorder. What follows is done in its turn, after the recordings before it.
        ``at_once``: a time limit ended it, not the user, so there is no last word to wait for."""

        with self._capture_lock:
            active = self.active
            if not active:
                raise RuntimeError("Nothing is being recorded")
            if IS_MACOS and not cancelled and active.mode in {"dictation", "command"}:
                keylayout.current.prepare()  # for the paste, while the words are transcribed
            self._ending = True
            try:
                return self._end_active(active, cancelled=cancelled, at_once=at_once)
            finally:
                self._ending = False

    def _end_active(
        self, active: ActiveRecording, *, cancelled: bool, at_once: bool
    ) -> turns.Turn | dict[str, Any]:
        """_end(), with the capture lock held."""

        if cancelled:
            active.live_display = None
        if active.mode == "command":
            clock = time.perf_counter()
            path = self._stop_command(active, cancelled=cancelled)

            def command() -> dict[str, Any]:
                try:
                    return self._finish_command(active, path, clock, cancelled=cancelled)
                except Exception as exc:
                    self._say_nothing_done(exc)
                    raise
                finally:
                    self._finishing.remove(active)

            self._finishing.append(active)
            try:
                return self._turns.add(command)
            except BaseException:
                self._finishing.remove(active)  # or Talkies would be busy for good
                raise
        if cancelled:
            self.modes.give_back(active.chosen)
        run = finishing.Finish(self, active, cancelled, self._say, notify)
        try:
            capture = finishing.stop_capture(run, at_once=at_once)
            if isinstance(capture, dict):  # no audio at all, which History says
                self._let_go(active, cancelled=cancelled)
                return capture
            run.queued = self._finishing[0] is not active or self._operation_lock.locked()
            if run.queued:
                self._say({"kind": "work", "message": "Transcribing"})  # once it is its turn
            return self._turns.add(lambda: self._finish_recording(run, capture))
        except Exception as exc:
            if self.active is not active:  # else the recorder goes on, and so does this
                if not active.path.is_file():
                    self.modes.give_back(active.chosen)  # let go at once: nothing recorded
                try:
                    self._keep_failed(active, exc)
                finally:
                    self._let_go(active, cancelled=cancelled)
            raise

    def _finish_recording(
        self, run: finishing.Finish, capture: finishing.Capture
    ) -> dict[str, Any]:
        """Transcribe, clean, save, paste and say so: stage by stage in finishing.py."""

        active = run.active
        try:
            return finishing.finish(run, capture)
        except Exception as exc:
            self._keep_failed(active, exc)
            # Nothing to keep, or it is in History: the pill doesn't go on "Transcribing".
            what = DISK_FULL if disk_full(exc) else "Something went wrong"
            detail = "Saved in history" if active.history_saved else ""
            self._say({"kind": "error", "message": what, "detail": detail})
            raise
        finally:
            self._let_go(active, cancelled=run.cancelled)

    def newer(self, active: ActiveRecording) -> list[ActiveRecording]:
        """The dictations and commands begun after ``active``, which is being finished. One that
        is starting is waited for, a moment: which app it is for is known only then."""

        settled = self._capture_lock.acquire(timeout=START_WAIT_SECONDS)
        try:
            queued = list(self._finishing)
            after = queued[queued.index(active) + 1 :] if active in queued else []
            now = self.active if self.active is not active else None
            return [
                later
                for later in (*after, now)
                if later is not None and later.mode in {"dictation", "command"}
            ]
        finally:
            if settled:
                self._capture_lock.release()

    def _let_go(self, active: ActiveRecording, *, cancelled: bool) -> None:
        """Nothing more is done with a recording, however it ended."""

        with self._capture_lock:
            active.live_display = None
            if active in self._finishing:
                self._finishing.remove(active)
        # Answered by now, or never: the agent isn't left waiting.
        self.questions.settle(active.question, cancelled=cancelled)
        if not active.history_saved:  # not even a row to transcribe it again from
            self._number_trips(active, None)

    def _keep_failed(self, active: ActiveRecording, exc: Exception) -> None:
        """Capture, decoding and post-processing can all fail. Once the writer has stopped, make
        surviving audio visible immediately, without waiting for a daemon restart or scanning
        other (possibly live) recordings. Raises RecordingSavedError when that was done."""

        if self.active is active or active.history_saved or not active.path.is_file():
            return
        if active.path.stat().st_size <= EMPTY_WAV_BYTES:
            return
        active.let_go = True
        with contextlib.suppress(Exception):
            self._stop_speakers(active)
        LOG.warning("Capture failure id=%s at=%s", active.capture_id, _failure_site(exc))
        full = disk_full(exc)
        why = "The disk is full" if full else str(exc) or type(exc).__name__
        cut = full and active.failure_stage == "capture_error"
        cut = cut or (active.disk_filled and active.cut_short)
        kept = self._save_failed_recording(
            active,
            why,
            error_type=type(exc).__name__,
            pill=DISK_FULL if full else None,
            full=cut,
        )
        if cut or kept["transcript_id"] is None:
            raise RecordingSavedError(kept["error"]) from exc
        raise RecordingSavedError(f"{why}. Its sound is kept: try again in History.") from exc

    @contextlib.contextmanager
    def _operating(self) -> Any:
        """Have the operation lock, waiting for it if need be."""

        with self._operation_lock:
            self._operator = threading.get_ident()
            try:
                yield
            finally:
                self._operator = None

    def _take_operation(self, command: Any) -> bool:
        """Have the operation lock for a request, or be too busy for it. Too busy too while a
        recording is being ended or waits for its turn, when nobody has the lock: words already
        spoken are finished with the settings they were spoken under. A model on the internet
        chosen a moment later doesn't get them."""

        if not self._operation_lock.acquire(blocking=False):
            return False
        # In this order: a recording is listed before it is no longer being ended. An installer
        # that asks whether it may quit Talkies is told so by its answer.
        if (self._ending or self._finishing) and command != "hold_for_update":
            self._operation_lock.release()
            return False
        self._operator = threading.get_ident()
        return True

    @contextlib.contextmanager
    def _between_recordings(self) -> Any:
        """Whether nothing is recorded, transcribed or waiting to be, which then stays so until
        the end of the block. Never waits: with a recording just being started or ended, it
        answers no."""

        if not self._capture_lock.acquire(blocking=False):
            yield False
            return
        try:
            mine = self._operator == threading.get_ident()
            taken = mine or self._operation_lock.acquire(blocking=False)
            try:
                yield taken and self.active is None and not self._finishing
            finally:
                if taken and not mine:
                    self._operation_lock.release()
        finally:
            self._capture_lock.release()

    def _taking_notes(
        self,
        wanted: Callable[[ActiveRecording], bool],
        request: dict[str, Any] | None = None,
        *,
        saving: bool = False,
    ) -> ActiveRecording | None:
        """The recording under way, or one just ended whose place in History isn't written yet,
        that is ``wanted``: the one the request names (_same_recording) if it is among them.
        Another can be under way while a meeting is still being saved."""

        found = [
            recording
            for recording in (self.active, *self._finishing)
            if recording is not None and (saving or not recording.let_go) and wanted(recording)
        ]
        named = (recording for recording in found if _same_recording(recording, request or {}))
        return next(named, found[0] if found else None)

    def _say(self, state: dict[str, Any]) -> None:
        """Show on the pill what isn't about the recording under way: how one before it went, or
        something in the background. While something is recorded the pill says so; only an error
        takes its place, for a moment."""

        with self._pill_lock:
            if self.active is None:
                publish(state)
                return
        if state.get("kind") == "error":
            self._say_now(state)

    def _say_now(self, state: dict[str, Any]) -> None:
        """The same for what the user has just asked for, which is shown for a moment even while
        something is recorded."""

        with self._pill_lock:
            publish(state)
            if self.active is None:
                return

        def back() -> None:
            with self._pill_lock, contextlib.suppress(AssertionError):  # it has ended since
                publish(self._recording_state())

        timer = threading.Timer(PILL_BACK_SECONDS, back)
        timer.daemon = True
        timer.start()

    def _put_in_history(self, active: ActiveRecording, metadata: dict[str, Any], **row: Any) -> int:
        """Write its row in History, and return the row's number. Private pressed at that moment
        (set_private) comes either before the row, which is then private from the start, or after
        it, and finds the row to change: nothing ever reads it as not private in between."""

        with self._saving_lock:
            if active.private:
                metadata = {**metadata, "private": True}
            if active.mode == "meeting":
                # History is ordered by the time it was saved. The title names the start.
                metadata = {**metadata, "meeting_started_at": active.started_at.isoformat()}
                # For its receipt (receipt.py): "Never send anything", as it began and now.
                metadata["never_send"] = [active.never_send, outbound.never()]
            transcript_id = self.store.save(
                mode=active.mode, metadata=metadata, app_name=active.app_name, **row
            )
            active.history_saved, active.transcript_id = True, transcript_id
        self._number_trips(active, transcript_id)
        return transcript_id

    def _number_trips(self, active: ActiveRecording, transcript_id: int | None) -> None:
        """What left this computer about a recording before it was in History (its rewrite, its
        chat) points to its row; None: it couldn't be saved, and the record says so."""

        followed = active.mode != "dictation"  # an assistant may have read it as it went
        if transcript_id is None:
            outbound.lost(active.started_at, followed=followed)
        else:
            outbound.saved(
                transcript_id,
                started_at=active.started_at,
                get=self.store.get,
                followed=followed,
            )

    def _save_failed_recording(
        self,
        active: ActiveRecording,
        message: str,
        *,
        raw_text: str = "",
        error_type: str | None = None,
        quietly: str | None = None,
        pill: str | None = None,
        full: bool = False,
    ) -> dict[str, Any]:
        """A recording without its text, in History to be transcribed again, and the pill's last
        word on it. ``full``: the disk filled up as it was recorded, so it is only the beginning.
        When History can't be written either, the sound stays where the next start finds it."""

        path = active.path
        health = inspect_audio(path)
        empty = active.failure_stage == "empty_capture"
        gone = folder_gone(path) if active.failure_stage == "folder_gone" else None
        if empty:
            health.update(signal="empty", audio_seconds=0.0)
        duration = (
            health["audio_seconds"] if health["audio_seconds"] is not None else active.recorded
        )
        recovery = {
            **health,
            "reason": active.failure_stage,
            "wall_seconds": active.wall_seconds,
            "hands_free": active.hands_free,
            "raw_words": active.raw_words,
            "error_type": error_type,
        }
        metadata = {
            "recovery": recovery,
            "error": message,
            **({"notes": active.notes.strip()} if active.notes.strip() else {}),
            **({typed.KEPT: active.note_times} if typed.known(active.note_times) else {}),
            **({"private": True} if active.private else {}),
            **modes.kept(active.chosen),  # Retry in History cleans it as it would have been
            **({"calendar": active.calendar} if active.calendar else {}),
            **({"chat_thread": active.chat_thread} if active.chat_thread else {}),
            **({"inputs_ended": active.endings} if active.endings else {}),
            **({"pauses": active.pauses.gaps} if active.pauses.gaps else {}),
        }
        # Preserve the WAV and its sidecar until the transaction has committed.
        unsaved = None
        try:
            key = self._put_in_history(
                active,
                metadata,
                text="",
                raw_text=raw_text,
                audio_path=None if empty else path,
                note_path=None,
                status="failed",
                duration_seconds=duration,
            )
        except finishing.CANT_SAVE as exc:
            key = active.transcript_id
            if key is None:
                unsaved = exc
        if unsaved is None:
            with contextlib.suppress(OSError):
                recording_sidecar(path).unlink(missing_ok=True)
        LOG.warning(
            "%s id=%s history=%s mode=%s reason=%s exception=%s "
            "wall_s=%s audio_s=%s bytes=%d signal=%s peak_dbfs=%s rms_dbfs=%s "
            "raw_words=%s hands_free=%s truncated=%s",
            "No audio captured" if empty else "Audio saved for retry",
            active.capture_id,
            key,
            active.mode,
            active.failure_stage,
            error_type,
            active.wall_seconds,
            health["audio_seconds"],
            health["bytes"],
            health["signal"],
            health["peak_dbfs"],
            health["rms_dbfs"],
            active.raw_words,
            active.hands_free,
            health.get("truncated"),
        )
        error = message if empty else f"{message}. Its sound is kept: try again in History."
        if empty and full:
            path.unlink(missing_ok=True)
            self._say({"kind": "error", "message": DISK_FULL, "detail": "Nothing recorded"})
            error = "Nothing was recorded. Make room on it, then try again."
            notify("The disk is full", error, urgency="critical")
        elif not empty and (full or unsaved is not None):
            error = self._say_kept(message, health["audio_seconds"], full, unsaved, quietly)
        elif gone:  # its row has where the sound is, for when the disk is back
            error = message
            self._say({"kind": "error", "message": FOLDER_GONE, "detail": "Connect its disk"})
            if active.warning != FOLDER_GONE:  # else it was said as it happened
                notify(*gone, urgency="critical")
        elif empty:
            path.unlink(missing_ok=True)
            self._say(
                {"kind": "error", "message": "No audio captured", "detail": "Check microphone"}
            )
            notify(
                "No audio captured",
                "Check the microphone before recording again.",
                urgency="critical",
            )
        elif quietly:
            self._say({"kind": "quiet", "message": quietly, "detail": "Sound kept"})
        else:
            what = pill or "Not written"
            self._say({"kind": "error", "message": what, "detail": "Sound kept"})
            notify("Not written", "Its sound is kept: try again in History.", urgency="normal")
        return {
            "ok": False,
            "state": "idle",
            "mode": active.mode,
            "text": "",
            "transcript_id": key,
            "audio_path": None if empty else str(path),
            "note_path": None,
            "metadata": metadata,
            "error": error,
            "status": "failed",
        }

    def _say_kept(
        self,
        message: str,
        seconds: float | None,
        full: bool,
        unsaved: Exception | None,
        quietly: str | None,
    ) -> str:
        """What there is of a recording that the disk had no room for, or History: how much of the
        sound, and where it is. Said on the pill and in a notification, and answered."""

        title, pill, why = "The disk is full", DISK_FULL, ""
        if unsaved is not None and not disk_full(unsaved):
            why = finishing.why_unsaved(unsaved)
            title = pill = "Not in History"
            why = f"{why[:1].upper()}{why[1:]}. "
        if message not in {title, str(unsaved)}:
            why = f"{message}. {why}"
        first = finishing.length_label(seconds) if full and seconds else ""
        kept = "Talkies kept the sound" + (f" of the first {first}" if first else "")
        room = " and has room" if title == "The disk is full" else ""
        if unsaved is None:
            text = f"{why}{kept}. Make room on the disk, then transcribe it in History."
        else:
            text = f"{why}{kept}. It will be in History when Talkies next starts{room}."
        short = f"First {finishing.length_label(seconds, short=True)} kept" if first else ""
        self._say(
            {"kind": "error", "message": quietly or pill, "detail": short or "Audio kept"},
        )
        notify(title, text, urgency="critical")
        return f"{title}. {text}"

    def _spoken_edit(
        self,
        active: ActiveRecording,
        spoken: edits.SpokenEdit,
        path: Path,
        heard: tuple[str, str, dict[str, Any]],
    ) -> dict[str, Any] | str | None:
        """Edit the dictation pasted before, as the one just said asks, when that is safe.

        None when it isn't an edit after all: nothing was pasted into this app in the last
        two minutes, or a change's words aren't in what was. The words are then an ordinary
        dictation. A reason when it is an edit but the text before is not where Talkies pasted
        it while the cursor is a plain one (typed over, sent, moved; a terminal): the words are
        pasted as said, and the pill says why. Otherwise stop()'s response: the edit made (its
        History row updated, the text as first pasted kept), or not made because it wasn't
        safe to touch the app at all (text selected, another field or app), with the words
        kept in History, unpasted. ``heard``: the words as cleaned, as heard, and metadata.
        """

        typed = self._typed
        if (
            typed is None
            or time.monotonic() - typed.at > edits.EDIT_WINDOW_SECONDS
            or active.target_window_id != typed.target
        ):
            return None
        current = typed.versions[-1]
        previous = typed.versions[-2] if len(typed.versions) > 1 else None
        # What was copied while talking follows the words: it goes with them, and isn't changed.
        copied = typed.copied
        before = previous.removesuffix(copied) if previous is not None else None
        result = edits.apply(spoken, current.removesuffix(copied), before)
        if result is None:
            return None
        if copied and result.text:
            result = replace(result, text=result.text + copied)
        unsure = heard[2].get("words_missing") or active.cut_short
        if unsure or unheard.missing(path, heard[1], active.transcriber):
            # Said after speech that gave no words, or not to its end: not known to be about the
            # dictation before.
            active.failure_stage = "no_output"
            why = active.cut_by if active.cut_short else "some speech gave no words"
            what = f"Not edited: {why}"
            return self._save_failed_recording(active, what, raw_text=heard[1], pill="Not edited")
        response: dict[str, Any] = {
            "ok": True,
            "state": "idle",
            "mode": "dictation",
            "text": result.text,
            "transcript_id": typed.transcript_id,
            "audio_path": None,
            "note_path": None,
            "metadata": {"spoken_edit": spoken.said},
            "error": None,
            "status": "edited",
        }
        try:
            if result.text == current:
                # Nothing to change, but only said so where the text still is.
                self.injector.typed_in_place(current, target=typed.target, field=typed.field)
            else:
                self.injector.replace_typed(
                    current, result.text, target=typed.target, field=typed.field
                )
        except EditRefused as exc:
            if exc.paste:
                return str(exc)
            response = self._keep_unedited(active, spoken, str(exc), heard, response)
            result = None
        except InjectionError as exc:
            self._typed = None
            LOG.warning("Spoken edit failed: %s", exc)
            notify("Couldn’t edit", str(exc), urgency="critical")
            self._say({"kind": "error", "message": "Couldn’t edit", "detail": str(exc)})
            response = {**response, "ok": False, "error": str(exc), "status": "failed"}
            result = None
        # The command itself is not a dictation: its audio is not kept.
        active.let_go = True
        recording_sidecar(path).unlink(missing_ok=True)
        path.unlink(missing_ok=True)
        if result is None:
            return response
        if result.text == current:
            self._say({"kind": "quiet", "message": result.message, "detail": result.detail})
            return {**response, "status": "unchanged"}
        original = typed.versions[0]
        if spoken.kind == "undo" and previous is not None:
            typed.versions.pop()
        else:
            typed.versions.append(result.text)
        if not result.text:
            self._typed = None  # gone from the app: nothing left to edit
        try:
            self._record_edit(typed.transcript_id, spoken, result.text, original)
        except sqlite3.Error as exc:
            # The app has the edit; History doesn't. Nothing more is edited on a stale record.
            self._typed = None
            LOG.warning("Spoken edit not saved in History: %s", exc)
            self._say({"kind": "error", "message": result.message, "detail": "Not in History"})
            return {**response, "error": "Not saved in History"}
        notify(result.message, result.detail, urgency="low")
        self._say({"kind": "done", "message": result.message, "detail": result.detail})
        return response

    def _keep_unedited(
        self,
        active: ActiveRecording,
        spoken: edits.SpokenEdit,
        reason: str,
        heard: tuple[str, str, dict[str, Any]],
        response: dict[str, Any],
    ) -> dict[str, Any]:
        """An edit Talkies couldn't make, where pasting the words instead isn't safe either
        (text selected, another field): they are kept in History, and nothing else happens."""

        text, raw_text, metadata = heard
        kept = None
        if text:
            kept = self.store.save(
                mode="dictation",
                text=text,
                audio_path=None,
                note_path=None,
                metadata={**metadata, "spoken_edit_refused": reason},
                status="saved",
                raw_text=raw_text,
                duration_seconds=active.recorded
                or (datetime.now().astimezone() - active.started_at).total_seconds(),
                app_name=active.app_name,
            )
            active.history_saved = True
        notify("Not edited", reason, urgency="low")
        self._say({"kind": "quiet", "message": "Not edited", "detail": reason})
        return {
            **response,
            "text": text,
            "transcript_id": kept,
            "status": "saved" if kept else "empty",
            "error": None,
            "metadata": {**response["metadata"], "spoken_edit_refused": reason},
        }

    def _record_edit(
        self, transcript_id: int, spoken: edits.SpokenEdit, text: str, original: str
    ) -> None:
        """The History row takes the edited text; it keeps the text as first pasted (to put
        back with Use what you said) and the commands said. Deleted, it is kept as cancelled,
        and ``talkies undo`` pastes it again. One transaction, so the original is never lost."""

        row = self.store.get(transcript_id)
        if row is None:
            return
        metadata = json.loads(str(row.get("metadata_json") or "{}"))
        record = dict(metadata.get("spoken_edit") or {"original": original})
        record["edits"] = [*record.get("edits", []), spoken.said]
        record.pop("undone", None)
        if not text:
            record["deleted"] = True
        self.store.record_spoken_edit(transcript_id, text or None, record)

    def _rewrite_for_app(
        self,
        app_name: str | None,
        text: str,
        *,
        instruction: tuple[str, str] | None = None,
        transform: tuple[str, str] | None = None,
        polish: bool = False,
        announce: bool = True,
        profile: CleanupProfile | None = None,
        item: tuple[int | None, str] | None = None,
        told: str | None = None,
        keep: tuple[str, ...] = (),
        contract: Contract | None = None,
        edit: _Edit | None = None,
    ) -> Rewrite | None:
        """The dictation rewritten before it is pasted, by the edit provider; None when nothing
        asks for it (no model is asked anything then). ``item``: the dictation, for the record of
        what left this computer (_left_item). ``told``: the company a page said the words would go
        to ("" for none); it raises if another would get them. Which rewrite: _rewrite_asked.
        ``keep``: numbers in the text that have to come back in it (while_talking.markers).
        ``contract`` and ``edit``: a voice note's shape (shapes.py), and how it is stopped.
        """

        behavior = self.config.behavior
        profile = profile or CleanupProfile.from_config(self.config, "dictation")
        explicit = transform is not None
        asked = self._rewrite_asked(
            app_name, profile, instruction=instruction, transform=transform, polish=polish
        )
        if asked is None:
            return None
        app, saved, extra = asked
        label = str(extra.get("name") or ("Polishing" if extra else "Rewriting"))
        if extra.get("kind") == "mode" and len(saved) > modes.MAX_INSTRUCTION_CHARS:
            # config.toml's: whole, or not at all
            record = {"app": app, "instruction": saved, "original": text, **extra}
            reason = modes.TOO_LONG
            LOG.info("Not rewritten: mode %s has too long an instruction", label)
            return Rewrite(text, {**record, "fallback": reason, "seconds": 0.0}, reason)
        chosen, cloud = self._cloud_choice()
        if told is not None:
            again.check_told(self._rewriter((chosen, cloud)), told)
        if chosen and cloud is None:
            # The CLI chosen in Settings has gone: never another destination in its place.
            program = CLI_PROVIDERS[behavior.edit_provider][1]
            reason = NO_CLI.format(program="Claude Code" if program == "claude" else "Codex")
            record = {"app": app, "instruction": saved, "original": text, **extra}
            return Rewrite(text, {**record, "fallback": reason, "seconds": 0.0}, reason)
        if explicit:
            timeout = float(COMMAND_TIMEOUT)
        elif cloud is not None:
            timeout = timeout_seconds(behavior.cloud_edit_timeout_seconds)
        else:
            timeout = timeout_seconds(behavior.transform_timeout_seconds)
        if cloud is not None and label in {"Rewriting", "Polishing"}:
            label = f"{label} with {cloud.name}"
        with self._editing(
            label,
            detail=app_label(app_name or app),
            announce=announce,
            edit=edit,
            cloud=cloud is not None,
        ) as edit:

            def gate(kill: Callable[[], None]) -> Callable[[], None]:
                # Asked as it leaves: it may have been made private since the button was pressed.
                if item and item[0] is not None and is_private(self.store.get(item[0])):
                    raise ProviderError(f"Not sent: {in_words(shapes.PRIVATE)}")
                return edit.gate(kill)

            result = rewrite(
                text,
                app,
                saved,
                url=behavior.notes_model_url,
                model=profile.local_model
                or server_model(behavior.notes_model_url, behavior.notes_model),
                timeout=timeout,
                find=find_model,
                ask=chat,
                clean=_strip_fences,
                cloud=cloud,
                cancel=edit.cancel,
                gate=outbound.about(
                    gate,
                    "shape" if contract else "rewrite",
                    words=outbound.words(text),
                    items=[item] if item else [],
                ),
                system=EDIT_SYSTEM if explicit else TRANSFORM_SYSTEM,
                record=extra,
                guard=behavior.check_edits,
                writes=str(extra.get("writes") or ""),
                keep=keep,
                contract=contract,
            )
        if result.fallback:
            why = result.metadata.get("error") or result.fallback
            if result.held:
                why = f"held back ({result.metadata['guard']['code']})"  # the reason quotes words
            LOG.info("Not rewritten for %s: %s", app, why)
        return result

    @staticmethod
    def _rewrite_asked(
        app_name: str | None,
        profile: CleanupProfile,
        *,
        instruction: tuple[str, str] | None = None,
        transform: tuple[str, str] | None = None,
        polish: bool = False,
    ) -> tuple[str, str, dict[str, Any]] | None:
        """The rewrite a dictation gets: the app, the instruction, and what History records of
        which it is. None when nothing asks for one.

        One at most, the first of: the transform whose shortcut was held while it was said; its
        mode's own instruction; the instruction saved for its app (Rewrite by app); the Polished
        cleanup level or mode. All but the first are ``profile``'s.
        """

        if transform is not None:
            name, saved = transform
            return app_name or "", saved, {"kind": "transform", "name": name}
        if profile.rewrite is not None:
            name, saved = profile.rewrite
            writes = {"writes": profile.writes} if profile.writes else {}
            return app_name or "", saved, {"kind": "mode", "name": name, **writes}
        if not polish and (match := instruction or instruction_for(app_name, profile.transforms)):
            return match[0], match[1], {}
        if polish or profile.polish:
            return app_name or "", cleanup.POLISH_INSTRUCTION, {"kind": "polish"}
        return None

    # ---- editing text with a model ------------------------------------------------------------

    def _cloud_choice(self) -> tuple[bool, Any]:
        """Whether a subscription CLI is chosen to edit text, and that CLI (None when it is no
        longer installed). The local model is found when it is needed (find_model)."""

        behavior = self.config.behavior
        if behavior.edit_provider in CLI_PROVIDERS:
            return True, cloud_editor(behavior.edit_provider, model=behavior.edit_provider_model)
        return False, None

    @contextlib.contextmanager
    def _editing(
        self,
        label: str,
        *,
        detail: str = "",
        announce: bool = True,
        edit: _Edit | None = None,
        cloud: bool = False,
    ) -> Any:
        """While a model edits: the pill says what is happening, counts the seconds once it
        takes a while, and offers Cancel. Yields the edit: its cancel event, and the gate its
        CLI passes before sending anything."""

        edit = edit or _Edit()
        cancel = edit.cancel
        if cloud:
            edit.allowed = lambda: self.config.behavior.edit_provider in CLI_PROVIDERS
        with self._edit_lock:
            self._edits.add(edit)
        shown = threading.Lock()
        finished = threading.Event()
        started = time.monotonic()

        def show(seconds: int | None = None) -> None:
            with shown:
                if finished.is_set() or cancel.is_set():
                    return
                message = label if seconds is None else f"{label} · {seconds} s"
                state = {"kind": "work", "message": message, "action": "cancel"}
                self._say({**state, "detail": detail} if detail else state)

        def count() -> None:
            while not finished.wait(1.0):
                elapsed = time.monotonic() - started
                if elapsed >= EDIT_PROGRESS_AFTER:
                    show(int(elapsed))

        if announce:
            show()
            threading.Thread(target=count, name="talkies-edit-progress", daemon=True).start()
        try:
            yield edit
        finally:
            with shown:
                finished.set()
            with self._edit_lock:
                self._edits.discard(edit)
            # A CLI still running (the caller gave up waiting) is stopped, and one not yet
            # started never sends.
            edit.close()

    def _has_ended(self, named: object) -> bool:
        """Whether the recording a request names isn't the one under way any more."""

        active = self.active
        return bool(named) and (active is None or active.capture_id != named)

    def cancel_edit(self) -> bool:
        """Stop every edit a model is doing now; whether there was one."""

        with self._edit_lock:
            edits = list(self._edits)
        for edit in edits:
            edit.stop()
        if edits:
            LOG.info("Edit cancelled")
        return bool(edits)

    def _stop_cloud_edits(self) -> None:
        """Editing in the cloud was turned off, and the setting says so: an edit given to a CLI
        is stopped, and one about to be isn't sent (_Edit.gate). What was said is pasted as it
        would be without a model."""

        with self._edit_lock:
            edits = [edit for edit in self._edits if edit.allowed is not None]
        for edit in edits:
            edit.stop()

    def new_edit(self) -> _Edit:
        """An edit whose Stop is asked for before the model begins (shapes.py)."""

        return _Edit()

    def local_editor(self) -> str:
        """The model on this computer that would edit text now, "" when none runs."""

        behavior = self.config.behavior
        url = behavior.notes_model_url
        return model_here(find_model, url, server_model(url, behavior.notes_model))

    def no_such_editor(self, model: str) -> str:
        """Why ``model`` can't edit text on this computer, for a mode that asks for it by name;
        "" when it can, or when no server runs that could say."""

        find = functools.partial(find_model, listed=True)
        url = self.config.behavior.notes_model_url
        if is_cloud_model(model):
            return f"{model} is an Ollama cloud model, which doesn’t run on this computer"
        if model_here(find, url, model) or not model_here(find, url, ""):
            return ""
        return f"No model on this computer is called {model}"

    def _edit_text(
        self,
        system: str,
        prompt: str,
        *,
        label: str,
        started_at: datetime,
        timeout: float = COMMAND_TIMEOUT,
        edit: _Edit | None = None,
    ) -> tuple[str, dict[str, Any]]:
        """One edit asked for by the user (Command Mode, a transform of the selection), begun at
        ``started_at``: the reply and who gave it. Raises ValueError with what the pill and the
        caller should say, or EditCancelled."""

        behavior = self.config.behavior
        chosen, cloud = self._cloud_choice()
        if chosen and cloud is None:
            program = CLI_PROVIDERS[behavior.edit_provider][1]
            name = "Claude Code" if program == "claude" else "Codex"
            raise ValueError(
                f"{name} isn't installed: choose another way to edit text in {settings_page()}"
            )
        if cloud is not None:
            who = {"model": cloud.name, "server": cloud.program, "destination": cloud.company}
            began = [outbound.recording(started_at)]
            work: Callable[[Any], str] = lambda gate: cloud.complete(  # noqa: E731
                system, prompt, timeout=timeout, gate=outbound.about(gate, "edit", items=began)
            )

            label = f"{label} with {cloud.name}"
        else:
            url = behavior.notes_model_url
            local = find_model(url, server_model(url, behavior.notes_model))
            if local is None:
                raise ValueError("No local model is running (Ollama, LM Studio)")
            who = {"model": local.model, "server": local.server}
            work = lambda _gate: chat(local, system, prompt, timeout=timeout)  # noqa: E731
        with self._editing(label, edit=edit, cloud=cloud is not None) as edit:
            cancel = edit.cancel
            try:
                reply = run_cancellable(lambda: work(edit.gate), timeout=timeout + 1, cancel=cancel)
            except TimeoutError as exc:
                raise ValueError("The model took too long") from exc
            except ProviderError as exc:
                if cancel.is_set():
                    raise EditCancelled from None
                raise ValueError(str(exc)) from exc
        reply = _strip_fences(reply)
        if not reply.strip():
            raise ValueError("The model gave no answer")
        return reply, who

    def _judge(self, instruction: str, selection: str, reply: str) -> tuple[str, Verdict]:
        """Whether a model's edit may replace the selection (edit_guard); the check is a
        setting. One that couldn't be checked may not."""

        try:
            reply, verdict = judge(instruction, selection, reply)
        except Exception as exc:  # noqa: BLE001 - whatever it is, the selection is left alone
            LOG.warning("The check on an edit failed: %s", type(exc).__name__)
            verdict = UNCHECKED
        return reply, verdict if self.config.behavior.check_edits else Verdict()

    def _asks_for_an_answer(self, instruction: str) -> bool:
        """Whether an instruction wants something new written, not an edit: what the model is
        told about the selection. Where that can't be read, it is an edit."""

        try:
            return contract_for(instruction).free
        except Exception as exc:  # noqa: BLE001 - _judge says so once there is an answer
            LOG.warning("Reading an instruction failed: %s", type(exc).__name__)
            return False

    def _kept_selection(self, verdict: Verdict, reply: str, transcript_id: int) -> dict[str, Any]:
        """The selection left as it is: the model's version is no edit of it. History has it."""

        LOG.info("The edit was held back (%s)", verdict.code)
        self._say({"kind": "quiet", "message": KEPT, "detail": verdict.reason})
        notify(KEPT, f"{verdict.reason}. The model’s version is in History", urgency="low")
        return {
            "ok": False,
            "error": f"{KEPT}: {verdict.reason}. The model’s version is in History",
            "text": reply,
            "transcript_id": transcript_id,
            "status": "held",
        }

    def transform_transcript(self, transcript_id: int, action: str) -> dict[str, Any]:
        """From History: put a rewritten dictation back as it was said ("undo"), ask the model
        to rewrite it again ("retry"), with the app's instruction as it is now, or use the
        version that was held back when it was said ("use")."""

        row = self.store.get(transcript_id)
        if row is None:
            raise ValueError("That dictation is no longer in History")
        row = {**row, "audio_path": None}  # with or without its recording
        metadata = json.loads(str(row.get("metadata_json") or "{}"))
        if action == "undo_edit":
            # Edited by voice: History takes back the text as first pasted (the app keeps
            # what it has; Copy or paste it from here).
            edited = metadata.get("spoken_edit")
            if not isinstance(edited, dict) or not isinstance(edited.get("original"), str):
                raise ValueError("That dictation wasn’t edited by voice")
            self.store.update_text(transcript_id, edited["original"], by_user=False)
            self.store.update_metadata(transcript_id, {"spoken_edit": {**edited, "undone": True}})
            return {"ok": True, "transcript_id": transcript_id, "text": edited["original"]}
        record = metadata.get("transform")
        if not isinstance(record, dict) or not isinstance(record.get("original"), str):
            raise ValueError("That dictation wasn’t rewritten")
        original = record["original"]
        # The three versions are of the sentence alone: what was copied while it was said stays
        # under whichever is chosen, and no model is given it here either.
        copied = while_talking.split(str(row.get("text") or ""), metadata.get("copied"))[1]
        if action == "undo":
            text, record = original, {**record, "undone": True}
        elif action == "use":
            # The version the check held back, which the user has read and wants.
            if not record.get("guard") or not isinstance(record.get("proposed"), str):
                raise ValueError("There is no other version of that dictation")
            text = record["proposed"]
            record = {key: value for key, value in record.items() if key != "fallback"}
            record = {**record, "used": True, "undone": False}
        elif action == "retry":
            if self._rewriter()["to"] and is_private(row):  # and again as it would leave
                raise ValueError(shapes.PRIVATE)
            kind = record.get("kind")
            held = own = None
            if kind == "mode":
                # The mode's instruction as it is now, or as it was if it has none any more, and
                # what that writes with it, so the answer is checked the same way.
                name = str(record.get("name") or "")
                now = modes.find(name, self.modes.all())
                if now and now.instruction:
                    match, writes = (name, now.instruction), now.writes
                else:
                    match = (name, str(record.get("instruction") or ""))
                    writes = str(record.get("writes") or "")
                own = CleanupProfile(rewrite=match, writes=writes)
            elif kind == "transform":
                # The transform as it is now, or as it was if it has since been removed.
                held = find_transform(str(record.get("name") or ""), self.config.named_transforms)
                held = held or (str(record.get("name") or ""), str(record.get("instruction") or ""))
                match = None
            else:
                match = instruction_for(row.get("app_name"), self.config.transforms) or (
                    str(record.get("app") or ""),
                    str(record.get("instruction") or ""),
                )
            if kind != "polish" and not (held or match or ("", ""))[1]:
                raise ValueError("That app has no rewrite instruction now")
            # Asked in the window, which says how it went: no pill over the user's work.
            result = self._rewrite_for_app(
                row.get("app_name"),
                original,
                instruction=match if kind not in {"transform", "polish", "mode"} else None,
                transform=held,
                polish=kind == "polish",
                announce=False,
                profile=own,
                item=_left_item(row),
                keep=while_talking.numbers(metadata.get("copied")) if copied else (),
            )
            assert result is not None
            if problem := _changed_since(row, self.store.get(transcript_id)):
                return {"ok": False, "error": problem}  # corrected, or transcribed again
            if result.held and (record.get("fallback") or record.get("undone")):
                # Held back again: the text stays as spoken, beside the newest version.
                self.store.update_metadata(transcript_id, {"transform": result.metadata})
                return {"ok": True, "transcript_id": transcript_id, "text": original + copied}
            if result.fallback:
                # The row keeps what it had: a failed retry changes nothing.
                if self._rewriter()["to"] and is_private(self.store.get(transcript_id)):
                    raise ValueError(shapes.PRIVATE)  # made so meanwhile: that is why
                return {"ok": False, "error": f"Not rewritten: {result.fallback}"}
            text, record = result.text, result.metadata
        else:
            raise ValueError(f"Not an action: {action}")
        text = text.rstrip() + copied if copied else text
        # Every other key as the row has it when written (a name given meanwhile stays).
        updated = self.store.update_transcription(
            transcript_id,
            text=text,
            raw_text=str(row.get("raw_text") or ""),
            metadata={"transform": record},
            status=None,  # a discarded one stays so
            note_path=None,
            keep=tuple(key for key in metadata if key != "transform"),
            was=row,
        )
        if updated is None:  # in the moment since it was looked at above
            problem = _changed_since(row, self.store.get(transcript_id))
            return {"ok": False, "error": problem or "It changed meanwhile: left as it is"}
        return {"ok": True, "transcript_id": transcript_id, "text": text}

    def update_transform(self, app: str, instruction: str | None) -> dict[str, Any]:
        """Add, change (same app, any case) or remove an app's rewrite instruction, and save it."""

        app = " ".join(app.split())
        if not app or len(app) > 100:
            raise ValueError("The app's name must be 1–100 characters")
        if instruction is not None:
            instruction = " ".join(instruction.split())
            if not instruction or len(instruction) > MAX_INSTRUCTION_CHARS:
                raise ValueError(f"The instruction must be 1–{MAX_INSTRUCTION_CHARS} characters")
        values = {
            existing: saved
            for existing, saved in self.config.transforms.items()
            if existing.casefold() != app.casefold()
        }
        if instruction is not None:
            values[app] = instruction
        save_transforms(values, was=self.config.transforms)
        self.config.transforms = values
        return {"ok": True, "transforms": values}

    def update_named_transform(
        self,
        name: str,
        instruction: str | None,
        *,
        key: str | None = None,
        previous: str | None = None,
        adding: bool = False,
    ) -> dict[str, Any]:
        """Add (``adding``: never over one of the same name), change or rename (``previous``)
        a transform and its shortcut, or remove it (``instruction`` None), save them, and give
        the hotkey listener the shortcuts."""

        name = " ".join(str(name).split())
        old = "" if adding else " ".join(str(previous or name).split()).casefold()
        values = {k: v for k, v in self.config.named_transforms.items() if k.casefold() != old}
        keys = {k: v for k, v in self.config.transform_keys.items() if k.casefold() != old}
        if instruction is not None:
            if not name or len(name) > MAX_NAME_CHARS:
                raise ValueError(f"The name must be 1–{MAX_NAME_CHARS} characters")
            instruction = " ".join(str(instruction).split())
            if not instruction or len(instruction) > MAX_INSTRUCTION_CHARS:
                raise ValueError(f"The instruction must be 1–{MAX_INSTRUCTION_CHARS} characters")
            if name.startswith(KEY_PREFIX):
                raise ValueError(f"A transform’s name can’t start with {KEY_PREFIX}")
            if any(k.casefold() == name.casefold() for k in values):
                raise ValueError(f"There is already a transform called {name}")
            if len(values) >= MAX_TRANSFORMS:
                raise ValueError(f"Talkies keeps up to {MAX_TRANSFORMS} transforms")
            values[name] = instruction
            if key:
                keys[name] = self._transform_key(key, others=self.modes.keys(keys))
        elif len(values) == len(self.config.named_transforms):
            raise ValueError(f"No transform called {name}")
        were = self.config.named_transforms, self.config.transform_keys
        save_named_transforms(values, keys, was=were)
        self.config.named_transforms, self.config.transform_keys = values, keys
        self._apply_transform_keys()
        return {"ok": True, "named_transforms": values, "transform_keys": keys}

    def _transform_key(self, key: str, *, others: dict[str, str]) -> str:
        """A transform's shortcut, checked: a key Talkies can listen for, with a key besides
        modifiers, and none the talk key, another transform or a Mac shortcut has."""

        from .hotkeys import check_shortcut

        taken = dict(others)
        known = None
        if IS_MACOS:
            from .macos import MAC_RESERVED_SHORTCUTS, mac_knows_key

            reserved = dict(MAC_RESERVED_SHORTCUTS)
            if pause_key := self.pause_letter():
                reserved["Pause or go on"] = f"Control+Super+{pause_key}"
            if self.panel.key:
                reserved[KEY_NAME] = f"Control+Super+{self.panel.key}"
            if agent_key := self.agent_letter():
                reserved["Go to a waiting agent"] = f"Control+Super+{agent_key}"
            for command, binding in reserved.items():
                taken[command if command not in taken else f"{command} (Talkies)"] = binding
            known = mac_knows_key
        return check_shortcut(key, hold_key=self.config.behavior.hold_key, taken=taken, known=known)

    def agent_letter(self) -> str:
        """The letter that with ⌃⌘ goes to the agent that waits. "" for none, and while a
        transform or a mode has that shortcut: one from before Talkies had this key keeps it."""

        return self._letter_left(self.config.behavior.agent_key)

    def pause_letter(self) -> str:
        """The same, for the one that pauses a recording."""

        return self._letter_left(self.config.behavior.pause_key)

    def _letter_left(self, letter: str) -> str:
        return "" if f"control+super+{letter}" in self._own_shortcuts() else letter

    def _own_shortcuts(self) -> set[str]:
        """The shortcuts the user gave transforms and modes."""

        from .hotkeys import normalize_binding, validate_binding

        given = self.modes.keys(self.config.transform_keys).values()
        return {normalize_binding(key).casefold() for key in given if validate_binding(key)}

    def _apply_transform_keys(self) -> None:
        """The shortcuts the hotkey listener reacts to: each transform's that has one, checked
        as Settings checks it (config.toml may have anything), the rest dropped and logged; then
        the modes'."""

        accepted: dict[str, str] = {}
        for name, key in self.config.transform_keys.items():
            if name not in self.config.named_transforms or name.startswith(KEY_PREFIX):
                continue
            try:
                accepted[name] = self._transform_key(key, others=accepted)
            except ValueError as exc:
                LOG.warning("Transform %s: shortcut %s not used: %s", name, key, exc)
        self.config.transform_keys = accepted
        setter = getattr(self.hotkeys, "set_shortcuts", None)
        if setter is not None:
            given = {**accepted, **self.modes.shortcuts(accepted)}
            behavior = self.config.behavior
            for name, what, key in (
                (command_key.KEY_NAME, command_key.NAME, behavior.command_key),
                (readback.KEY_NAME, "Read aloud", behavior.read_key),
            ):
                given |= self._setting_shortcut(name, what, key, given)
            setter(given)
        for name, letter in (("pause", self.pause_letter()), ("agent", self.agent_letter())):
            if (use := getattr(self.hotkeys, f"set_{name}_key", None)) is not None:
                use(letter or None)
        self.panel.apply_key()

    def _setting_shortcut(
        self, name: str, what: str, key: str, others: dict[str, str]
    ) -> dict[str, str]:
        """Command Mode's or Read aloud's for the listener, unless a transform, a mode or the one
        before it has that one already."""

        if not key:
            return {}
        try:
            return {name: self._transform_key(key, others=others)}
        except ValueError as exc:
            LOG.warning("%s: shortcut %s not used: %s", what, key, exc)
            return {}

    def selected_text(self) -> str | None:
        """The text selected in the app in front; None when there is none, or it can't be read."""

        if not self._operation_lock.acquire(timeout=2.0):
            raise RuntimeError(BUSY)  # a paste is under way, and a copy must not cross it
        try:
            destination = self._edit_destination(self.injector.capture_target())
            return None if _at_bare_cursor(destination) else self._copy_where(destination)
        except InjectionError as exc:
            LOG.info("Could not read the selection: %s", exc)
            return None
        finally:
            self._operation_lock.release()

    def _say_reading(self, word: dict[str, Any]) -> None:
        """Which word is being read, for the pill while it is the player's."""

        if self.active is None:
            publish(word)

    def _transform_later(self, name: str, edit: _Edit) -> None:
        """transform_selection on its own thread, once the request that asked for it (which
        holds the operation lock) has been answered. ``edit`` is already listed, so Cancel
        reaches it from the start."""

        try:
            if not self._operation_lock.acquire(timeout=5):
                self._say({"kind": "error", "message": "Talkies is busy", "detail": name})
                return
            try:
                done = self.transform_selection(name, edit=edit)
                if not done.get("ok") and done.get("status") not in {"cancelled", "held"}:
                    notify(f"{name} didn’t run", str(done.get("error") or ""), urgency="normal")
            except Exception:
                LOG.exception("Transform %s failed", name)
                self._say({"kind": "error", "message": "Not changed", "detail": name})
            finally:
                self._operation_lock.release()
        finally:
            with self._edit_lock:
                self._edits.discard(edit)
            edit.close()

    def transform_selection(self, name: str, *, edit: _Edit | None = None) -> dict[str, Any]:
        """A transform applied to the text selected in the app in front: the selection is
        replaced by the edit provider's rewrite (Wispr Flow's transforms). Pressing a
        transform's shortcut does this; so do the menu, `talkies transform` and MCP."""

        found = find_transform(name, self.config.named_transforms)
        if found is None:
            raise ValueError(f"No transform called {name}")
        name, instruction = found
        if self.active:
            return {"ok": False, "error": f"Already recording a {self.active.mode}"}
        if edit is not None and edit.cancel.is_set():
            self._say({"kind": "quiet", "message": "Cancelled", "detail": "Nothing changed"})
            return {"ok": False, "error": "Cancelled", "status": "cancelled"}
        started_at = datetime.now().astimezone()
        clock = time.perf_counter()
        target = self.injector.capture_target()
        app = window_app_name(target)
        destination = self._edit_destination(target)
        try:
            # At a bare cursor some apps (VS Code) copy the whole line: not a selection.
            selection = None if _at_bare_cursor(destination) else self._copy_where(destination)
        except FocusChanged:
            # Moved as it was read: which text was copied is not known, and none of it is sent.
            message = "The keyboard moved as the selection was read. Select the text again"
            self._say({"kind": "error", "message": "Not changed", "detail": "Focus moved"})
            return {"ok": False, "error": message, "status": "moved"}
        except InjectionError as exc:
            LOG.warning("Could not read the selection: %s", exc)
            selection = None
        if not selection or not selection.strip():
            self._say({"kind": "error", "message": "Select text first", "detail": name})
            return {
                "ok": False,
                "error": f"Select some text first, then run {name} (or hold its shortcut and "
                "speak)",
            }
        if len(selection) > COMMAND_SELECTION_CHARS:
            message = (
                f"The selection is {len(selection):,} characters; a transform takes up to "
                f"{COMMAND_SELECTION_CHARS:,}. Select less and try again"
            )
            self._say({"kind": "error", "message": "Selection too long", "detail": "Select less"})
            return {"ok": False, "error": message}
        answers = self._asks_for_an_answer(instruction)
        try:
            result, who = self._edit_text(
                EDIT_SYSTEM,
                command_prompt(instruction, selection, answers=answers),
                label=name,
                started_at=started_at,
                edit=edit,
            )
        except EditCancelled:
            self._say({"kind": "quiet", "message": "Cancelled", "detail": "Nothing changed"})
            return {"ok": False, "error": "Cancelled", "status": "cancelled"}
        except (OSError, ValueError) as exc:
            message = str(exc) or type(exc).__name__
            notify(f"{name} didn’t run", message, urgency="critical")
            self._say({"kind": "error", "message": "Not changed", "detail": message[:60]})
            return {"ok": False, "error": message}
        result, verdict = self._judge(instruction, selection, result)
        timing = {"total": round(time.perf_counter() - clock, 3)}
        metadata = {
            "transform_name": name,
            "instruction": instruction,
            "selection_chars": len(selection),
            # Not compared with the selection, by a reading of the instruction: History says so.
            **({"guessed": "new"} if answers and self.config.behavior.check_edits else {}),
            **who,
            "timing": timing,
            **({} if verdict.ok else {"guard": verdict.record()}),
        }
        transcript_id = self.store.save(
            mode="command",
            text=result,
            audio_path=None,
            note_path=None,
            metadata=metadata,
            status="saved",
            duration_seconds=(datetime.now().astimezone() - started_at).total_seconds(),
            app_name=app,
        )
        outbound.saved(transcript_id, started_at=started_at, get=self.store.get)
        if not verdict.ok:
            return self._kept_selection(verdict, result, transcript_id)
        error = None
        self._typed = None  # the app's text changed: no spoken edit of the dictation before
        paste = self.config.behavior.paste
        if paste and not self._still_selected(selection, target, destination):
            # Another selection since (the model took seconds): never pasted over it.
            paste = False
        try:
            # As in Command Mode: only into the app it was selected in, or onto the clipboard.
            self.injector.inject(
                result,
                paste=paste,
                target_window_id=target,
                same_target=True,
                **({"destination": destination} if destination is not None else {}),
            )
            if paste:
                self.store.set_delivery(transcript_id, "pasted")
            if paste or not self.config.behavior.paste:
                self._say({"kind": "done", "message": "Done", "detail": name})
            else:
                self._say(
                    {"kind": "done", "message": "Copied", "detail": "Paste it where you want"}
                )
                notify(
                    f"{name} is on the clipboard",
                    "The selection changed while the model worked, so nothing was replaced",
                )
        except InjectionError as exc:
            error = str(exc)
            notify("Couldn’t paste the result", error, urgency="critical")
        LOG.info("Transform ready in %.2f s (%s)", timing["total"], who["model"])
        return {
            "ok": error is None,
            "text": result,
            "transform": name,
            "transcript_id": transcript_id,
            "error": error,
            "status": "pasted" if error is None and paste else "saved",
        }

    def _copy_where(self, destination: Any) -> str | None:
        """The selection, copied with the keyboard checked to be at ``destination`` right
        before the copy key and right after the copy (FocusChanged when it isn't); without a
        destination (none could be read, or an injector without it), copied as it is."""

        if destination is None:
            return self.injector.copy_selection()
        return self.injector.copy_selection(destination)

    def _edit_destination(self, target: str | None) -> Any:
        """Where an edit of the selection starts (injector.Destination): the window, field and
        selected range, as far as the platform shows them; None from an injector without it."""

        capture = getattr(self.injector, "capture_destination", None)
        return capture(target) if capture is not None and target else None

    def _still_selected(self, selection: str, target: str | None, destination: Any = None) -> bool:
        """Whether the text the model was given (empty: none, a bare cursor) is still what is
        selected in the window it came from, read again (the clipboard is left as it was),
        and in the same field and place (``destination``): the same words selected in another
        document, field or paragraph are not it. Another window in front is not sent the copy
        keystroke: the answer is no. Where the field can't be told (no Accessibility or
        AT-SPI there), the app and the words are all that is checked, and the log says so."""

        if destination is _MOVED:
            return False
        try:
            if target and self.injector.capture_target() != target:
                return False
        except InjectionError as exc:
            LOG.warning("Could not read the selection again: %s", exc)
            return False
        confirm = getattr(self.injector, "confirm_destination", None)
        same: bool | None = True
        if confirm is not None and destination is not None:
            same = confirm(destination)
            if same is False:
                LOG.info("The selection moved to another window, field or place: not replaced")
                return False
        # The words last, right before the paste (the injector checks the field once more as
        # it pastes). Still a gap: the same words selected at the same place in a field the
        # platform can't tell apart from the first would be replaced.
        if not selection and same is True and _at_bare_cursor(destination):
            pass  # still the bare cursor it started at: copying would give VS Code's line
        else:
            try:
                if (self._copy_where(destination) or "") != selection:
                    return False
            except FocusChanged:
                LOG.info("The selection moved to another window, field or place: not replaced")
                return False
            except InjectionError as exc:
                LOG.warning("Could not read the selection again: %s", exc)
                return False
        if confirm is None:
            return True
        if destination is None:
            LOG.info(
                "Replacing the selection: the window, field and selection were not verified "
                "(no app could be named); only the selected words were checked"
            )
            return True
        if same is None:
            LOG.info(
                "Replacing the selection in %s: the field and selection were not verified "
                "(the app shows them only in part); the app, what it shows and the selected "
                "words were checked",
                window_app_name(target) or "the app in front",
            )
            return True
        return True

    def retry_transcript(
        self,
        transcript_id: int,
        model: str | None = None,
        *,
        mode: str | None = None,
        as_spoken: bool = False,
        sends_to: str = "",
        replace_corrected: bool = False,
        shown: str = "",
    ) -> dict[str, Any]:
        """Transcribe a saved recording again, with the configured model or ``model``.

        With ``model``, a comparison already made with it is used as it is (no second wait).
        With ``mode``, a dictation is cleaned in that mode and rewritten as dictating in it would
        be, unless ``as_spoken``; ``sends_to`` is the company the page said its words would go to
        (again.py). Without, it is cleaned in its own and never rewritten: a failed recording's
        Retry, a voice note, another model's words.
        ``replace_corrected``: the user has said that the text they corrected may be replaced.
        ``shown``: the text the page showed as the button was pressed (earlier_text.shown).
        Outside the operation lock, so that dictation goes on: it asks the model for one piece at
        a time, and for none while a dictation is under way (model_turns.py). The window that
        asked says how it went, not the pill, which may be showing a dictation.
        """

        with self._writing_lock:
            if transcript_id in self._deleting:
                raise RuntimeError("It is being deleted")
            if transcript_id in self._retrying | self._separating:
                raise RuntimeError("Talkies is still working on it: try again when that's done")
            self._retrying.add(transcript_id)
        try:
            with self._retry_lock:
                LOG.info("Retry started history=%d", transcript_id)
                result = self._retry_transcript(
                    transcript_id, model, mode, as_spoken, sends_to, replace_corrected, shown
                )
            LOG.info("Retry saved history=%d", transcript_id)
            return result
        except Exception as exc:
            # Never replace an earlier usable transcript on a failed retry.
            current = self.store.get(transcript_id)
            if current and current["status"] == "failed" and not current["text"]:
                change: dict[str, Any] = {"error": str(exc) or type(exc).__name__}
                previous = json.loads(str(current.get("metadata_json") or "{}"))
                if isinstance(exc, NoTranscriptError) and current.get("audio_path"):
                    health = previous.get("recovery") or inspect_audio(
                        Path(str(current["audio_path"]))
                    )
                    change["recovery"] = {**health, "reason": "no_output"}
                self.store.update_metadata(transcript_id, change)
            LOG.warning(
                "Retry failed history=%d exception=%s at=%s",
                transcript_id,
                type(exc).__name__,
                _failure_site(exc),
            )
            raise
        finally:
            with self._writing_lock:
                self._retrying.discard(transcript_id)

    def _retry_transcript(
        self,
        transcript_id: int,
        model: str | None,
        mode: str | None,
        as_spoken: bool,
        sends_to: str,
        replace_corrected: bool,
        shown: str,
    ) -> dict[str, Any]:
        item = self.store.get(transcript_id)
        if not item:
            raise RuntimeError("Transcript not found")
        path = Path(str(item["audio_path"])) if item.get("audio_path") else None
        if path is None or not path.is_file():
            raise RuntimeError("The audio for this transcript is no longer available")
        if item["status"] == "cancelled":
            raise RuntimeError("It was discarded: restore it to transcribe it again")
        earlier_text.check_shown(item, shown)
        failed = item["status"] == "failed"
        if not failed and model is None and item["mode"] != "meeting" and is_private(item):
            raise ValueError(again.PRIVATE)
        if (
            not replace_corrected
            and (not failed or earlier_text.delivery_failed(item))
            and earlier_text.corrected(item)
        ):
            raise ValueError(earlier_text.CORRECTED)
        previous = earlier_text.metadata_of(item)
        source, profile, transform, same_mode = item, None, None, True
        if mode is not None:
            source = again.in_mode(item, mode, self.config)
            same_mode = again.mode_of(previous) == again.mode_of(earlier_text.metadata_of(source))
            transform = again.transform_held(previous, self.config)
            profile = again.profile_of(source, self.config)
            if as_spoken or not self._rewrite_asked(
                item.get("app_name"), profile, transform=transform
            ):
                profile = None  # no model rewrites it
        if profile is not None:
            again.check_told(self._rewriter(), sends_to)
        # The words of another model, compared, or those a rewrite just failed for.
        ready = model or (f"as spoken in {mode}" if as_spoken else "")
        compared = self._compared.pop((transcript_id, ready), None) if ready else None
        # A meeting goes through the model chosen for meetings, as when it was recorded.
        chosen = modes.of_row(earlier_text.metadata_of(source), self.config)
        if chosen and chosen.mode.speech_source == "meeting" and item.get("mode") == "dictation":
            with self._capture_lock:
                engine, notice = self._meeting_engine()
        else:
            engine, notice = self._engine_for(item)
        if chosen:
            engine = in_language(engine, chosen.mode.language)
        if compared is not None:
            raw_text, metadata = compared
        elif model and model != self._name_of(engine):
            raw_text, metadata = self._transcribe_with(model, path, source)
        else:
            if notice:
                LOG.warning("Meeting model: %s", notice)
                notify("Transcribing with dictation’s model", notice, urgency="normal")
            try:
                with own_words.listening_for(self._words_to_hear(source)):
                    raw_text, metadata = _transcribe_again(
                        model_turns.InTurns(engine, self.model_turns.turn),
                        path,
                        item,
                        channel_mode=self._channel_mode(),
                    )
                notice = notice or getattr(engine, "notice", None)
                if notice:
                    metadata = {**metadata, "model_notice": notice}
            except Exception as exc:
                missing = self._model_missing(exc)
                if missing is not exc:
                    raise missing from exc
                raise
            finally:
                self._last_model_activity = time.monotonic()
        metadata = {key: value for key, value in metadata.items() if key != "_loaded_now"}
        same_model = model is None and self._name_of(engine) == previous.get("model")
        if same_model and not failed and previous.get("words_missing"):
            # Asked for the words that were missing: a text with no more of them isn't better.
            # Another model, chosen since, is asked for its own text.
            said = str(item.get("raw_text") or "")
            if len(raw_text.split()) <= len(said.split()):
                if same_mode:
                    return self._unchanged(item, again.NO_MORE_WORDS)
                raw_text, metadata = said, again.heard_before(previous, KEPT_ON_RETRY)
        heard = _heard_by(source, metadata)
        turned = model_turns.InTurns(engine, self.model_turns.turn)
        cued = None
        if model is None:  # another model's words, compared before they are chosen, have no times
            cued = cues.again(
                *(raw_text, previous, path, turned),
                lambda said: self._clean_retranscription(heard, said),
                item.get("app_name"),
            )
        if cued is not None:
            raw_text, text, metadata = cued[0], cued[1], {**metadata, "cues": cued[2]}
        else:
            if previous.get("cues"):  # for the next time, should this one be without
                metadata = {**metadata, "cues": previous["cues"]}
            text = self._clean_retranscription(heard, raw_text)
        if not text.strip():
            had = str(item["text"] or "").strip()
            kept = "recording and its text are" if had else "recording is"
            raise NoTranscriptError(f"No words were heard in it. The {kept} as before.")
        copies = while_talking.restored(str(item["text"] or ""), previous.get("copied"))
        text, copies = while_talking.again(text, copies, path, turned, raw_text, chosen)
        if profile is not None:
            self.model_turns.wait()  # a dictation under way may want its own rewrite
            # The words go to a model now: not if the item was corrected, discarded or made
            # private meanwhile, nor to anyone chosen since the button was pressed.
            current = self.store.get(transcript_id)
            if problem := _changed_since(item, current):
                raise RuntimeError(problem)
            if is_private(current):
                raise ValueError(again.PRIVATE)
            ask = functools.partial(
                self._rewrite_for_app,
                item.get("app_name"),
                transform=transform,
                profile=profile,
                announce=False,  # the window that asked says how it went
                item=_left_item(item),
                told=sends_to,
            )
            if cued is not None:
                asked = self._rewrite_asked(item.get("app_name"), profile, transform=transform)
                rewrite = cues.rewrite_again(text, cued[2], asked, ask, copies)
            else:
                rewrite = ask(text, keep=while_talking.markers(copies))
            assert rewrite is not None
            if rewrite.fallback == CANCELLED:  # by the user: then nothing at all changes
                return self._unchanged(item, again.CANCELLED)
            metadata = {**metadata, "transform": rewrite.metadata}
            if rewrite.fallback is None and rewrite.text.strip():
                text = rewrite.text
            elif again.rewritten(previous):
                self._keep_compared(transcript_id, f"as spoken in {mode}", (raw_text, metadata))
                why = again.not_rewritten(rewrite.metadata)
                return {**self._unchanged(item, why), "as_spoken": True}
        if copies:
            text = text.rstrip() + while_talking.written(copies)
            metadata = {**metadata, "copied": while_talking.record(copies)}
        same = same_mode and (text, raw_text) == (item["text"], item["raw_text"])
        if same and item["mode"] == "dictation":
            record = metadata.get("transform") or {}
            why = again.not_rewritten(record) if record.get("fallback") else again.SAME_WORDS
            return self._unchanged(item, why)
        return self._save_retranscription(item, path, raw_text, text, metadata, source)

    @staticmethod
    def _unchanged(item: dict[str, Any], why: str) -> dict[str, Any]:
        """The answer to a retry that leaves the item as it is, and what the window says of it."""

        return {
            "ok": True,
            "transcript_id": int(item["id"]),
            "text": item["text"],
            "item": item,
            "unchanged": why,
        }

    def _keep_compared(self, transcript_id: int, name: str, heard: tuple[str, Any]) -> None:
        """Words heard and not saved, to use without transcribing again if the user wants them."""

        self._compared[(transcript_id, name)] = heard
        while len(self._compared) > 8:
            self._compared.pop(next(iter(self._compared)))

    def _rewriter(self, choice: tuple[bool, Any] | None = None) -> dict[str, str]:
        """Who rewrites text now, as the window says it; or ``choice``, made just before."""

        program = CLI_PROVIDERS.get(self.config.behavior.edit_provider, ("", ""))[1]
        return again.who(choice or self._cloud_choice(), program)

    def again_choices(self, transcript_id: int) -> dict[str, Any]:
        """What the window shows beside Transcribe again: whether it is offered, the modes, and
        who would get the words in each."""

        row = self.store.get(transcript_id)
        if row is None:
            raise RuntimeError("Transcript not found")

        def asked(profile: CleanupProfile, transform: tuple[str, str] | None) -> Any:
            found = self._rewrite_asked(row.get("app_name"), profile, transform=transform)
            if found is None:
                return None
            app, _instruction, which = found
            return {"kind": which.get("kind", "app"), "name": which.get("name", app)}

        return {
            "ok": True,
            "offered": again.offered(row),
            "modes": again.choices(row, self.config, asked, self._rewriter()),
        }

    def _clean_retranscription(self, item: dict[str, Any], raw_text: str) -> str:
        """As it was cleaned the first time: in its mode, with the settings of now, and with the
        names of the project it was dictated into, which isn't read again."""

        metadata = earlier_text.metadata_of(item)
        profile = again.profile_of(item, self.config)
        before = None
        if profile.project_names:
            before = self.project_words.written_before(
                metadata.get("project_words"), str(item.get("text") or "")
            )
        return self._cleaned(
            raw_text, profile, app_name=item.get("app_name"), before=before, meeting=item
        )

    def _cleaned(
        self,
        raw_text: str,
        profile: CleanupProfile,
        *,
        app_name: str | None,
        before: WrittenBefore | None = None,
        meeting: dict[str, Any] | None = None,
    ) -> str:
        """All of ``profile``'s cleanup but the model's, for text that isn't being dictated."""

        text = self._normalised(
            raw_text, profile, app_name=app_name, before=before, meeting=meeting
        )
        if profile.press_enter_command:
            text, _submit = take_submit_command(text)  # never presses keys
        if profile.snippets:
            # After the command, as in a dictation: a snippet's own words stay as saved.
            text = apply_snippets(text, profile.snippets)
        return text

    def _normalised(
        self,
        raw_text: str,
        profile: CleanupProfile,
        *,
        app_name: str | None,
        context: list[str] | None = None,
        front: FrontProject | None = None,
        before: WrittenBefore | None = None,
        changed: list[tuple[str, str]] | None = None,
        meeting: ActiveRecording | dict[str, Any] | None = None,
    ) -> str:
        """What was recognised, cleaned as ``profile`` says; its snippets come later, once a
        closing "press enter" is off. The names written as the project in ``front`` spells them
        are added to ``changed``; without one, those written ``before`` are written again.
        ``meeting``: the recording it is from, for the names of the people on it."""

        latin = profile.latin_hindi and roman.has_devanagari(raw_text)
        heard = self._heard_names(meeting)
        words = self._words_for(None if heard else meeting, profile.replacements, said=raw_text)
        style = style_for(app_name, profile.styles) if profile.styles is not None else None
        text = normalize_text(
            raw_text,
            replacements=profile.replacements,
            spoken_commands=profile.spoken_commands,
            fillers=profile.remove_fillers,
            hesitations=profile.hesitations,
            language=profile.language,
            backtrack=profile.backtrack,
            lists=profile.spoken_lists,
            tics=profile.remove_verbal_tics,
            code=profile.spoken_code,
            numbers=profile.spoken_numbers,
            # The user's words, spelled their way (Parakeet takes no vocabulary prompt).
            vocabulary=words if profile.spell_vocabulary else None,
            context=context,
            style=None if latin else style,
            project=front.project if front else None,
            directory=front.directory if front else None,
            mentions=profile.file_mentions,
            leave=self.config.project_words_off,
            changed=changed,
            before=before,
        )
        if not latin:
            return text
        # After the rest, which knows Hindi by its script; the app's style last, as ever.
        text = roman.romanized(text, names=(*words, *(context or ())))
        return apply_style(text, style) if style else text

    def _write_transcript_note(
        self,
        mode: str,
        text: str,
        metadata: dict[str, Any],
        audio: Path | None,
        started_at: datetime,
        *,
        voices: dict[str, Any] | None,
        notes: str,
        calendar: dict[str, Any] | None,
    ) -> Path:
        """The Markdown file of a note or meeting: its lines by speaker where it has them."""

        lines = pauses.marked(metadata.get("segments") or [], metadata.get("pauses"))
        labelled = format_segments(lines, voices)
        return write_note(
            mode,
            labelled or text,
            audio,
            started_at,
            notes=notes,
            calendar=calendar,
            model=_model_label(metadata.get("model")),
            meeting_timezone=self.config.behavior.meeting_timezone,
        )

    def _save_retranscription(
        self,
        item: dict[str, Any],
        path: Path,
        raw_text: str,
        text: str,
        metadata: dict[str, Any],
        source: dict[str, Any],
    ) -> dict[str, Any]:
        """``source``: the item as it was cleaned, which may be in another mode than its own."""

        transcript_id = int(item["id"])
        mode = str(item["mode"])
        # What the user added survives a new transcription: their notes, any write-up, Private,
        # the names of the voices. Read again now: they may have changed while this ran (the
        # store keeps them from the row as it is when saving, too).
        current = self.store.get(transcript_id)
        if problem := _changed_since(item, current):  # nothing to save, and no note to write
            raise RuntimeError(problem)
        assert current is not None
        previous = json.loads(str(current.get("metadata_json") or "{}"))
        stays = tuple(key for key in KEPT_ON_RETRY if key not in earlier_text.WITH_THE_MODE)
        kept = {key: previous[key] for key in stays if key in previous}
        cleaned_as = earlier_text.metadata_of(source)
        kept |= {key: cleaned_as[key] for key in earlier_text.WITH_THE_MODE if key in cleaned_as}
        before = earlier_text.replaced(current, KEPT_ON_RETRY)
        if metadata.get("segments"):
            heard = _heard_by(current, metadata)
            segments, text = self._kept(mode, raw_text, metadata["segments"], heard, text)
            lines = files.with_side({**previous, "segments": segments})
            lines = _carry_voices(lines, files.with_side(previous))
            metadata = {**metadata, "segments": files.without_side(previous, lines)}
            if not segments:
                del metadata["segments"]
        if kept.get("summary") and not kept.get("summary_basis"):
            # A write-up from before Talkies kept track: made from the text being replaced.
            # Saved now: the new transcription keeps what the row has (KEPT_ON_RETRY).
            kept["summary_basis"] = notefile.fingerprint(current.get("text"))
            self.store.update_metadata(transcript_id, {"summary_basis": kept["summary_basis"]})
        note_path = None
        existing = Path(str(current["note_path"])) if current.get("note_path") else None
        if mode in {"note", "meeting"} and text:
            if existing is not None and existing.exists():
                # Only its transcript (and write-up) change below: the user's own sections stay.
                note_path = existing
            else:
                started_at = datetime.fromisoformat(str(item["created_at"]))
                note_path = self._write_transcript_note(
                    mode,
                    text,
                    {**metadata, "pauses": kept.get("pauses")},
                    path,
                    started_at,
                    voices=kept.get("voices"),
                    notes=str(kept.get("notes") or ""),
                    calendar=kept.get("calendar"),
                )
        updated = self.store.update_transcription(
            transcript_id,
            text=text,
            raw_text=raw_text,
            metadata={
                **metadata,
                **kept,
                "retried": True,
                **({"before": before} if before else {}),
            },
            # Else as it is: one that was pasted was still pasted.
            status="saved" if current["status"] == "failed" else None,
            note_path=note_path,
            keep=stays,
            was=item,
        )
        if updated is None:  # in the moment since it was looked at above
            if note_path is not None and note_path != existing:
                note_path.unlink(missing_ok=True)
            problem = _changed_since(item, self.store.get(transcript_id))
            raise RuntimeError(problem or "It changed meanwhile, so its text was left as it is")
        note_error = self._sync_note(transcript_id) if note_path else ""
        if note_error:
            updated = self.store.get(transcript_id) or updated
        if current["status"] == "failed" and mode == "meeting":
            try:
                # Saved for the first time, as after a restart during it. It waits for this retry.
                self._auto_analyze_meeting(transcript_id)
            except Exception:  # the transcript is saved either way
                LOG.exception("Could not queue automatic meeting analysis")
        return {
            "ok": True,
            "transcript_id": transcript_id,
            "text": text,
            "item": updated,
            **({"note_error": note_error} if note_error else {}),
        }

    def put_back_transcript(
        self,
        transcript_id: int,
        *,
        replace_corrected: bool = False,
        shown: str = "",
        version: str = "",
    ) -> dict[str, Any]:
        """The text from before a recording was transcribed again, in History and in a voice note's
        file; the one it has now is kept in its place (earlier_text.py)."""

        with self._writing_lock, self._voices_lock:
            if transcript_id in self._retrying | self._deleting | self._separating:
                raise RuntimeError("Talkies is still working on it: try again when that's done")
            row = self.store.get(transcript_id)
            if row is None:
                raise RuntimeError("Transcript not found")
            if row["status"] == "cancelled":
                raise RuntimeError("It was discarded: restore it first")
            earlier_text.check_shown(row, shown)
            back = earlier_text.put_back(row, KEPT_ON_RETRY, version)
            if not replace_corrected and earlier_text.corrected(row):
                raise ValueError(earlier_text.CORRECTED)
            updated = self.store.update_transcription(
                transcript_id,
                text=back.text,
                raw_text=back.raw_text,
                metadata=back.metadata,
                status=None,
                note_path=None,
                keep=tuple(
                    key
                    for key in KEPT_ON_RETRY
                    if key not in earlier_text.WITH_THE_MODE
                    and (row["mode"] != "meeting" or key not in earlier_text.MEETING_REVISION)
                ),
                was={**row, "audio_path": None},  # with or without its recording
                edited_at=back.edited_at,
            )
            if updated is None:
                problem = _changed_since(row, self.store.get(transcript_id))
                raise RuntimeError(problem or "It changed meanwhile, so its text was left as it is")
        note_error = self._sync_note(transcript_id) if row["mode"] in {"note", "meeting"} else ""
        return {
            "ok": True,
            "transcript_id": transcript_id,
            "text": back.text,
            **({"note_error": note_error} if note_error else {}),
        }

    # ---- Command Mode ----------------------------------------------------------------------

    def recover_interrupted_voices(self) -> int:
        """Meetings left "telling voices apart" by a quit or a crash: failed, so they can be
        told apart again. Audio kept only for that (the user keeps no meeting audio) goes;
        audio the meeting kept stays, whatever the setting is now."""

        count = 0
        for row in self.store.search(limit=500, mode="meeting"):
            metadata = json.loads(str(row.get("metadata_json") or "{}"))
            temporary = metadata.get("voices_audio")
            if metadata.get("voices_status") != "working" and not temporary:
                continue
            count += 1
            if temporary:
                Path(str(temporary)).unlink(missing_ok=True)
            self.store.update_metadata(
                int(row["id"]),
                {"voices_status": "failed", "voices_error": "Talkies quit before it finished"},
                drop=("voices_audio",),
            )
        return count

    def _typed_at(self, recording: ActiveRecording, ago: Any) -> float | None:
        """How far into ``recording`` a line begun ``ago`` seconds since was begun, as a place in
        its file. None once it has been stopped: nothing was being said then."""

        if recording is not self.active:
            return None
        since = float(ago) if isinstance(ago, int | float) and 0 <= ago <= 3600 else 0.0
        at = recording.pauses.recorded(recording.started_at) + recording.pauses.joins
        return round(max(0.0, at - (0.0 if recording.pauses.since else since)), 1)

    def _write_sidecar(self, recording: ActiveRecording) -> None:
        """Private and the typed notes beside a meeting or note being recorded, and the mode of a
        dictation that has one, so a quit or a crash before it is saved doesn't recover it without
        them. One at a time, each reading what the recording is set to as its turn comes: the last
        to write has all of it."""

        made_in = modes.kept(recording.chosen).get("dictation_mode")
        if recording.mode not in {"note", "meeting"} and not made_in:
            return
        try:
            with self._sidecar_lock:
                write_sidecar(
                    recording.path,
                    private=recording.private,
                    notes=recording.notes,
                    chat_thread=recording.chat_thread,
                    pauses=recording.pauses.gaps,
                    note_times=recording.note_times if typed.known(recording.note_times) else None,
                    dictation_mode=made_in,
                )
        except OSError as exc:  # recovered without one, it is kept private
            LOG.warning("Couldn't note what the recording was set to: %s", exc)
            if recording.private:  # and not as the one from before has it
                with self._sidecar_lock, contextlib.suppress(OSError):
                    sidecar_made_private(recording.path)

    def _can_separate_voices(self, segments: list[dict[str, Any]]) -> bool:
        sides = {segment.get(key) for segment in segments for key in ("speaker", "heard")}
        return (
            self.config.behavior.separate_speakers
            # The call's voices; or, with nobody on the call, people sharing the microphone,
            # told apart once the user's own voice is known; or whoever was heard on the
            # microphone alone while the call was silent.
            and (sides & {"them", "mic"} or ("you" in sides and self._your_voice_known()))
            and diarize.available(method=self.config.behavior.speaker_separation)
        )

    def _your_voice_known(self) -> bool:
        """Whether the user's voice is learned, or can be from kept dictation audio."""

        if not self.config.behavior.remember_voices:
            return False
        if self.store.voice_samples("you"):
            return True
        return any(
            row.get("audio_path") and Path(str(row["audio_path"])).exists()
            for row in self.store.search(limit=60, mode="dictation")
        )

    @staticmethod
    def _context_terms(active: ActiveRecording) -> list[str]:
        """Names and terms the window showed when the dictation started, if read in time."""

        if active.context is None:
            return []
        if not active.context.done():
            LOG.info("Context: not read in time")  # no context rather than a slower dictation
            return []
        parts = active.context.result()
        terms = context_terms(parts)
        # Counts only: what the window showed is never logged.
        LOG.info(
            "Context: %d parts, %d characters, %d terms",
            len(parts),
            sum(map(len, parts)),
            len(terms),
        )
        return terms

    def probe_context(self, pid: str | None = None) -> dict[str, Any]:
        """What a dictation would read from the app in front (or ``pid``), as counts only."""

        clock = time.perf_counter()
        parts = context.read(
            pid or self.injector.capture_target(),
            ocr=IS_MACOS and self.config.behavior.screen_ocr,
        )
        return {
            "ok": True,
            "parts": len(parts),
            "characters": sum(map(len, parts)),
            "terms": len(context_terms(parts)),
            "ms": round((time.perf_counter() - clock) * 1000, 1),
        }

    def _separate_voices_later(self, transcript_id: int, path: Path, *, delete_audio: bool) -> None:
        self._separating.add(transcript_id)  # before the thread starts: no release between

        def work() -> None:
            try:
                self._separate_voices(transcript_id, path)
            finally:
                try:
                    if delete_audio:
                        path.unlink(missing_ok=True)
                        self.store.update_metadata(transcript_id, {}, drop=("voices_audio",))
                finally:
                    self._separating.discard(transcript_id)

        threading.Thread(target=work, name="talkies-voices", daemon=True).start()

    def _voiced_meeting(self, transcript_id: int | None) -> dict[str, Any]:
        if transcript_id is None:
            for row in self.store.search(limit=50, mode="meeting"):
                if str(row["text"] or "").strip():
                    return row
            raise ValueError("No meeting yet: record one, and its speakers are told apart after")
        row = self._saved_meeting(transcript_id)
        if row["mode"] != "meeting":
            raise ValueError("Only meetings have voices to tell apart")
        return row

    def voices(self, transcript_id: int | None = None) -> dict[str, Any]:
        """The voices in a meeting (the latest if none is given): label, talk time, lines."""

        row = self._voiced_meeting(transcript_id)
        metadata = json.loads(str(row.get("metadata_json") or "{}"))
        voices = metadata.get("voices") or {}
        segments = metadata.get("segments") or []
        lines: dict[str, int] = {}
        for segment in segments:
            key = segment.get("voice") or segment.get("speaker")
            if key:
                lines[key] = lines.get(key, 0) + 1
        listing = [
            {
                "voice": key,
                "label": speaker_label({"speaker": key.rsplit("-", 1)[0], "voice": key}, voices),
                "name": value.get("name"),
                "seconds": value.get("seconds"),
                "lines": lines.get(key, 0),
                **({"named_by": "voice"} if value.get("named_by") == "voice" else {}),
                **({"suggestion": value["suggestion"]} if value.get("suggestion") else {}),
            }
            for key, value in voices.items()
        ]
        if not voices and lines.get("them"):  # not told apart: the other side as one
            listing.append(
                {
                    "voice": "them",
                    "label": "Them",
                    "name": None,
                    "seconds": None,
                    "lines": lines["them"],
                }
            )
        invited = calendars.attendee_suggestions(metadata.get("calendar"), voices)
        hints = self._voice_hints(metadata, exclude=int(row["id"]))
        for entry in listing:
            hint = hints.get(entry["voice"]) or {}
            if hint.get("offer") and not entry["name"]:
                # A name to accept, and why: said in the meeting, a remembered voice, or the
                # one person invited left ("invited", as before).
                entry["hint"] = hint["offer"]
                if hint["offer"]["why"] == name_cues.ELIMINATED:
                    entry["invited"] = hint["offer"]["name"]
            if hint.get("names") and not entry["name"]:
                entry["names"] = hint["names"]
        return {
            "ok": True,
            "transcript_id": int(row["id"]),
            "status": metadata.get("voices_status"),
            **(
                {"progress": metadata["voices_progress"]}
                if metadata.get("voices_status") == "working" and metadata.get("voices_progress")
                else {}
            ),
            "voices": listing,
            # Who the calendar says was invited and no voice is named after yet.
            "invited": invited["invited"],
        }

    def name_voice(self, voice: str, name: str, transcript_id: int | None = None) -> dict[str, Any]:
        """Give a voice in a meeting a name; a name another voice has merges the two."""

        with self._voices_lock:
            return self._name_voice(voice, name, transcript_id)

    def _assistant_refusal(
        self, request: dict[str, Any], target: ActiveRecording | dict[str, Any] | None = None
    ) -> str | None:
        """Why a change asked for by an AI assistant (through ``talkies mcp``, ``via: mcp``) is
        refused, or None. The user turns such changes on in Settings; a private or discarded
        meeting (``target``) is never changed by one, whatever the setting."""

        if request.get("via") != "mcp":
            return None
        if self.config.behavior.mcp_allow_changes is not True:  # a quoted "false" is not true
            return MCP_CHANGES_OFF
        if target is None:  # no meeting's: words for the dictionary (words.py)
            return None
        if isinstance(target, ActiveRecording):
            private = target.private
        else:
            current = self.store.get(int(target["id"]))
            if current is None:
                return "That recording no longer exists"
            if current.get("status") == "cancelled":
                return "This meeting was discarded: assistants can't change it"
            private = is_private(current)
        return PRIVATE_REFUSAL if private else None

    def add_meeting_note(
        self, transcript_id: int, text: str, request: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Add to a saved meeting's or voice note's typed notes: in History and at the end of
        "## My notes" in its Markdown note (notefile), whatever else the user wrote there."""

        added = notefile.without_pictures(str(text or "").strip())  # it is an assistant's
        if not added:
            raise ValueError("There is no note to add")
        row = self.store.get(transcript_id) if transcript_id > 0 else None
        if row is None or row.get("mode") not in SHAREABLE_MODES:
            raise ValueError("That isn't a meeting or voice note")
        if refused := self._assistant_refusal(request or {}, row):
            raise ValueError(refused)
        path = Path(str(row["note_path"])) if row.get("note_path") else None
        with notefile.lock(path) if path else self._notes_lock:
            row = self.store.get(transcript_id)
            if row is None:
                raise ValueError("That recording no longer exists")
            # Again now it is this writer's turn: made private or discarded while it waited.
            if refused := self._assistant_refusal(request or {}, row):
                raise ValueError(refused)
            metadata = json.loads(str(row.get("metadata_json") or "{}"))
            notes = str(metadata.get("notes") or "")
            combined = notes.rstrip() + ("\n\n" if notes.strip() else "") + added
            if len(combined) > MEETING_NOTES_CHARS:
                raise ValueError(
                    f"Notes are limited to {MEETING_NOTES_CHARS:,} characters; this was not added"
                )
            # Not a line of the user's: the write-up doesn't show it as one.
            times = typed.timed(notes, metadata.get(typed.KEPT), combined, typed.ASSISTANT)
            self.store.update_metadata(
                transcript_id,
                {
                    **notefile.summary_before_change(row, metadata),
                    "notes": combined,
                    typed.KEPT: times,
                },
            )
            note_error = ""
            if path is not None:
                row = self.store.get(transcript_id) or {}
                metadata = earlier_text.metadata_of(row)
                try:
                    if not notefile.update(
                        path,
                        add_notes=added,
                        stale=notefile.summary_is_stale(row, metadata),
                    ):
                        note_error = (
                            f"Saved in History; its Markdown note {path.name} wasn’t there "
                            "(moved or deleted), so it doesn’t have it."
                        )
                except notefile.NoteWriteError as exc:
                    LOG.warning("Adding to the note of #%s failed: %s", transcript_id, exc.reason)
                    note_error = (
                        f"Saved in History, but its Markdown note couldn’t be updated "
                        f"({exc.reason}): {path.name} doesn’t have it."
                    )
        return {
            "ok": True,
            "transcript_id": transcript_id,
            "chars": len(combined),
            **({"note_error": note_error} if note_error else {}),
        }

    def _name_voice(self, voice: str, name: str, transcript_id: int | None) -> dict[str, Any]:
        row = self._voiced_meeting(transcript_id)
        transcript_id = int(row["id"])
        metadata = json.loads(str(row.get("metadata_json") or "{}"))
        voices = {key: dict(value) for key, value in (metadata.get("voices") or {}).items()}
        segments = [dict(segment) for segment in metadata.get("segments") or []]
        name = " ".join(str(name or "").split())[:60]
        if voice == "them" and not voices:
            # The other side was never told apart (one voice, or separation off): name it whole.
            voice = "them-1"
            voices = {voice: {"name": None, "seconds": None, "embedding": None}}
            for segment in segments:
                if (
                    segment.get("speaker") == "them"
                    and not segment.get("voice")
                    and not segment.get("attribution")
                ):
                    segment["voice"] = voice
        if voice not in voices:
            raise ValueError(f"No speaker {voice} in this meeting")
        same = next(
            (
                key
                for key, value in voices.items()
                if key != voice
                and name
                and str(value.get("name") or "").casefold() == name.casefold()
            ),
            None,
        )
        if same:
            # Named like another voice: one person the clustering split in two.
            voices[same] = diarize.combined(voices[same], voices.pop(voice))
            for segment in segments:
                if segment.get("voice") == voice:
                    segment["voice"] = same
        else:
            voices[voice]["name"] = name or None
        # The user's word settles it: no longer "recognised by voice" or a suggestion.
        for key in (same or voice,):
            for guess in ("named_by", "match", "suggestion", "forgotten"):
                voices[key].pop(guess, None)
        # A name given changes what is left to suggest for the others.
        hints = self._voice_hints(
            {**metadata, "voices": voices, "segments": segments}, exclude=transcript_id
        )
        basis = notefile.summary_before_change(row, metadata)
        self.store.update_metadata(
            transcript_id, {**basis, "voices": voices, "segments": segments, "voice_hints": hints}
        )
        if self.config.behavior.remember_voices:
            self._learn_voices(transcript_id, voices, named={same or voice})
        note_error = self._sync_note(transcript_id)
        return {
            **self.voices(transcript_id),
            "merged_into": same,
            **({"note_error": note_error} if note_error else {}),
        }

    def _your_voice(self) -> list[float] | None:
        """The user's voice: learned once from their kept dictation audio, then remembered."""

        if not self.config.behavior.remember_voices:
            return None
        samples = self.store.voice_samples("you")
        if samples:
            return next(iter(diarize.profiles(samples).values()))["embedding"]
        rows = [
            row
            for row in self.store.search(limit=60, mode="dictation")
            if row.get("audio_path") and Path(str(row["audio_path"])).exists()
        ]
        if not rows:
            return None
        try:
            learned = diarize.run_enroll([Path(str(row["audio_path"])) for row in rows])
        except Exception as exc:  # noqa: BLE001 - without it, the microphone stays "You"
            LOG.warning("Couldn't learn your voice: %s", exc)
            return None
        with self._voices_lock:
            if not learned or not self.config.behavior.remember_voices:
                return None
            self.store.remember_voice(
                name="You",
                transcript_id=int(rows[0]["id"]),
                voice="you-self",
                seconds=float(learned["seconds"]),
                embedding=list(learned["embedding"]),
                source="dictation",
            )
        LOG.info("Learned your voice from %.0f s of dictation", learned["seconds"])
        return list(learned["embedding"])

    def _voice_hints(
        self,
        metadata: dict[str, Any],
        *,
        exclude: int | None = None,
        known: dict[str, dict[str, Any]] | None = None,
    ) -> dict[str, dict[str, Any]]:
        """Names to suggest for a meeting's unnamed voices, and why (name_cues.suggest): from
        what was said, who was invited, and (when voices are remembered) who they sound like.
        ``known``: the people remembered by voice, if already read; else read here."""

        if not self.config.behavior.remember_voices:
            known = None
        elif known is None:
            known = self._known_voices(exclude=exclude)
        return name_cues.suggest(
            metadata.get("segments") or [],
            metadata.get("voices") or {},
            calendar=metadata.get("calendar"),
            known=known,
        )

    def _known_voices(self, *, exclude: int | None = None) -> dict[str, dict[str, Any]]:
        if not self.config.behavior.remember_voices:
            return {}
        samples = [
            sample
            for sample in self.store.voice_samples("them")
            if sample["transcript_id"] != exclude
        ]
        return diarize.profiles(samples)

    def _learn_voices(
        self,
        transcript_id: int,
        voices: dict[str, Any],
        *,
        named: set[str] | frozenset = frozenset(),
    ) -> None:
        """This meeting's named voices, as samples for recognising those people later.

        Kept in step with the meeting: a voice renamed, unnamed or merged changes its sample,
        so a wrong name the user corrected doesn't stay in that person's voice. Only names
        this meeting already taught, the voices in ``named`` (the user just named them, or they
        were just recognised), are learned: a person the user told Talkies to forget keeps
        their name in old meetings, and must not come back from there when another voice in
        one of them is renamed.
        """

        if not self.config.behavior.remember_voices:
            return
        before: set[str] = set()
        for sample in [*self.store.voice_samples("them"), *self.store.voice_samples("room")]:
            if sample["transcript_id"] == transcript_id:
                before.add(str(sample["name"]).casefold())
                self.store.forget_voice(transcript_id, str(sample["voice"]))
        for key, value in voices.items():
            if (
                value.get("name")
                and value.get("embedding")
                and float(value.get("seconds") or 0) >= diarize.LEARN_SECONDS
                and (key in named or str(value["name"]).casefold() in before)
            ):
                self.store.remember_voice(
                    name=str(value["name"]),
                    transcript_id=transcript_id,
                    voice=key,
                    seconds=float(value["seconds"]),
                    embedding=list(value["embedding"]),
                    source="matched" if value.get("named_by") == "voice" else "named",
                )

    def people(self) -> dict[str, Any]:
        """The people Talkies knows by voice: name, meetings, talk time heard."""

        samples = [*self.store.voice_samples("them"), *self.store.voice_samples("room")]
        known = diarize.profiles(samples)
        return {
            "ok": True,
            "remember": self.config.behavior.remember_voices,
            "your_voice": {
                "samples": len(own := self.store.voice_samples("you")),
                "seconds": sum(float(sample["seconds"]) for sample in own),
            },
            "people": sorted(
                (
                    {
                        "name": person["name"],
                        "meetings": person["meetings"],
                        "seconds": person["seconds"],
                    }
                    for person in known.values()
                ),
                key=lambda person: person["name"].casefold(),
            ),
        }

    def forget_own_voice(self) -> dict[str, Any]:
        """Remove owner enrollments and stop relearning from kept dictations."""

        with self._voices_lock:
            self.set_option("remember_voices", False)
            forgotten = self.store.forget_own_voice()
        return {**self.people(), "forgotten": forgotten}

    def forget_person(self, name: str) -> dict[str, Any]:
        """Forget a person's voice. Meetings keep the names already given, and none of them
        teaches it again: also not one whose voices are still to be told apart."""

        if not name.strip():
            raise ValueError("Say whose voice to forget")
        # A match already in progress must finish learning before its samples are removed.
        with self._voices_lock:
            forgotten = self.store.forget_person(name)
            waiting = 0  # names typed during a call, to be learned once it is told apart
            for recording in (self.active, *self._finishing):  # not recognised later in this call
                if recording is not None and recording.speakers is not None:
                    recording.known_voices = self._known_voices()
                    before = len(recording.speakers.forgotten)
                    recording.speakers.forget(name)
                    waiting += len(recording.speakers.forgotten) - before
            waiting += self.store.forget_typed_name(name)
            if not forgotten and not waiting:
                raise ValueError(f"Talkies doesn't know {name.strip()}'s voice")
            return {**self.people(), "forgotten": forgotten}

    def separate_voices(self, transcript_id: int | None = None) -> dict[str, Any]:
        """Tell apart the voices on the call in a saved meeting, and label its lines by them."""

        row = self._voiced_meeting(transcript_id)
        transcript_id = int(row["id"])
        path = Path(str(row["audio_path"])) if row.get("audio_path") else None
        if path is None or not path.exists():
            raise ValueError("This meeting's audio was not kept")
        if not diarize.available(method=self.config.behavior.speaker_separation):
            raise ValueError("The voice models are missing: run talkies download-model voices")
        metadata = json.loads(str(row.get("metadata_json") or "{}"))
        if metadata.get("voices_status") == "working":
            raise ValueError("Already telling the voices in this meeting apart")
        if not metadata.get("segments"):
            # Transcribed as a whole (live transcription off): no timed lines to label, and
            # labelling none would leave the note's transcript empty.
            raise ValueError("This meeting has no timed lines to label by voice")
        # A long meeting takes minutes: done in the background, as after a meeting.
        with self._writing_lock:
            if transcript_id in self._deleting:
                raise RuntimeError("It is being deleted or redacted")
            if problem := _changed_since(row, self.store.get(transcript_id)):
                raise RuntimeError(problem)
            if transcript_id in self._retrying:
                raise ValueError("This meeting is being transcribed again. Wait for it to finish.")
            if transcript_id in self._separating:
                raise ValueError("Already telling the voices in this meeting apart")
            self.store.update_metadata(transcript_id, {"voices_status": "working"})
            self._separate_voices_later(transcript_id, path, delete_audio=False)
        return {"ok": True, "transcript_id": transcript_id, "working": True}

    def _separate_voices(self, transcript_id: int, path: Path) -> dict[str, Any]:
        self.store.update_metadata(
            transcript_id, {"voices_status": "working"}, drop=("voices_progress",)
        )
        clock = time.perf_counter()
        room = None
        try:
            # People in the room share the microphone: told apart only once the user's own
            # voice is known (from dictations), so the user is never mistaken for one of them.
            you = None if self._from_file(transcript_id) else self._your_voice()
            # One process, the call first: two at once each loaded the models and fought
            # over the cores (see diarize.run_channels).
            # Not so for what was heard on the microphone alone, the call silent: there it can be
            # anybody, and nobody is called "You" without the user's voice (label_only_mic).
            row = self.store.get(transcript_id) or {}
            lines = json.loads(str(row.get("metadata_json") or "{}")).get("segments") or []
            only_mic = any("mic" in (s.get("speaker"), s.get("heard")) for s in lines)
            channels = (1, 0) if you is not None or only_mic else (1,)
            shown = [0.0]

            def progress(channel: int, done: float) -> None:
                if channel not in channels:
                    return
                share = (channels.index(channel) + done) / len(channels)
                if share - shown[0] >= 0.05:
                    shown[0] = share
                    self.store.update_metadata(
                        transcript_id, {"voices_progress": round(min(share, 0.99), 2)}
                    )

            found = diarize.run_channels(path, channels, progress=progress)
            result = found[1]
            if isinstance(result, Exception):
                raise result
            heard = found.get(0)
            if isinstance(heard, Exception) and any(
                s.get("heard") == "mic" and s.get("voice") for s in lines
            ):
                raise heard  # who spoke while the call was silent is known, and stays so
            if isinstance(heard, Exception):  # the call's voices still count
                LOG.warning("Voices in the room for %s: %s", transcript_id, heard)
            else:
                room = heard
        except Exception as exc:
            LOG.warning("Telling voices apart failed for %s: %s", transcript_id, exc)
            self.store.update_metadata(
                transcript_id,
                {"voices_status": "failed", "voices_error": str(exc)},
                drop=("voices_progress",),
            )
            return {"ok": False, "error": str(exc)}
        try:
            return self._label_voices(transcript_id, result, room, you, clock)
        except Exception as exc:  # the meeting is kept; it says the voices failed
            LOG.exception("Labelling the voices failed for %s", transcript_id)
            self.store.update_metadata(
                transcript_id,
                {"voices_status": "failed", "voices_error": str(exc) or type(exc).__name__},
                drop=("voices_progress",),
            )
            return {"ok": False, "error": str(exc)}

    def _from_file(self, transcript_id: int) -> bool:
        """Whether a transcript is of a file the user added: one track, nobody's side of it."""

        row = self.store.get(transcript_id) or {}
        return bool(json.loads(str(row.get("metadata_json") or "{}")).get("file"))

    def _label_voices(
        self,
        transcript_id: int,
        result: dict[str, Any],
        room: dict[str, Any] | None,
        you: Any,
        clock: float,
    ) -> dict[str, Any]:
        """The meeting's lines labelled by the voices told apart, names carried and learned."""

        with self._voices_lock:  # a name given meanwhile is read, and kept
            return self._label_voices_now(transcript_id, result, room, you, clock)

    def _label_voices_now(
        self,
        transcript_id: int,
        result: dict[str, Any],
        room: dict[str, Any] | None,
        you: Any,
        clock: float,
    ) -> dict[str, Any]:
        # Read again: the meeting may have been edited or renamed while this ran.
        row = self.store.get(transcript_id)
        if row is None:
            return {"ok": False, "error": "The meeting was deleted"}
        metadata = json.loads(str(row.get("metadata_json") or "{}"))
        previous = metadata.get("voices") or {}
        if not self.config.behavior.remember_voices:
            # The switch may have changed during separation. Carry names by timing only.
            you = None
            previous = _without_voiceprints(previous)
        before = files.with_side(metadata)
        protected = passage_edit.for_analysis(before)
        # Without the microphone's pass, a caller's lines from there would be looked for on the
        # silent call: nobody's until it works. The others keep who they were given to (below).
        heard = diarize.as_heard(protected, side="them" if room is None else "")
        segments, voices = diarize.label(heard, result)
        kept_room: dict[str, Any] = {}
        if room is None or not you:
            # People in the room can't be told apart this time (the microphone's pass failed, or
            # the user's voice is unknown): the voices found before stay on their lines, and so
            # do their names.
            used = {segment.get("voice") for segment in segments}
            kept_room = {
                key: value
                for key, value in previous.items()
                if key.startswith("room-") and key in used
            }
        if room is not None:
            # First those heard while the call was silent: the same person is one of them, not
            # somebody in the room, where the microphone heard them beside the call.
            segments, mic_voices = diarize.label_only_mic(segments, room, you, voices | kept_room)
            voices.update(mic_voices)
            if you:
                segments, room_voices = diarize.label_room(segments, room, you, voices)
                voices.update(room_voices)
        # Names typed during the call go to the voices whose lines they were typed for.
        voices, carried = live_speakers.carry_live_names(segments, voices, before, previous)
        others = {
            key: value
            for key, value in previous.items()
            if key not in kept_room and not value.get("live")
        }
        voices = diarize.carry_names(voices, others)  # named before: keep it
        voices.update(kept_room)
        segments, voices, carried = passage_edit.keep_voices(
            before, segments, voices, previous, named=carried
        )
        known: dict[str, dict[str, Any]] = {}
        if self.config.behavior.remember_voices:
            known = self._known_voices(exclude=transcript_id)
            unnamed = {key for key, value in voices.items() if not value.get("name")}
            voices = diarize.recognise(voices, known)
            recognised = {key for key in unnamed if voices[key].get("named_by") == "voice"}
            self._learn_voices(transcript_id, voices, named=recognised | carried)
        segments = files.without_side(metadata, segments)
        hints = self._voice_hints({**metadata, "segments": segments, "voices": voices}, known=known)
        if not self.config.behavior.remember_voices:
            voices = _without_voiceprints(voices)
        seconds = round(time.perf_counter() - clock, 2)
        basis = notefile.summary_before_change(row, metadata)
        self.store.update_metadata(
            transcript_id,
            {
                **basis,
                "segments": segments,
                "voices": voices,
                "voices_status": "done",
                "voice_hints": hints,
                "timing": {**(metadata.get("timing") or {}), "voices": seconds},
            },
            drop=("voices_progress",),
        )
        if segments:
            note_error = self._sync_note(transcript_id)
            if note_error:
                self._say(
                    {"kind": "error", "message": "Couldn’t update the note", "detail": note_error}
                )
        LOG.info(
            "Meeting %s: %d voices on the call, in %.1f s", transcript_id, len(voices), seconds
        )
        return {"ok": True, "transcript_id": transcript_id, "voices": len(voices)}

    def _stop_command(self, active: ActiveRecording, *, cancelled: bool) -> Path:
        """The end of Command Mode's recording; what was said, still to be recognised."""

        if not cancelled:
            hearing.last_word(self, active)
        if active.hearing is not None:
            active.hearing.stop()
        with contextlib.suppress(RuntimeError):  # no thread to be had: see stop_capture
            self.speakers.restore()
        if active.clock is not None:
            active.clock.stop()
        try:
            try:
                path = self.recorder.stop()
            except Exception as exc:
                nothing = isinstance(exc, AudioError) and not _wav_seconds(active.path)
                active.path.unlink(missing_ok=True)  # as ever: an instruction isn't kept
                self.active = None  # before the pill's last word, which would wait for it
                if nothing and not disk_full(exc):  # tapped, or before the microphone opened
                    finishing.say_nothing_came(self, active, self._say)
                else:
                    self._say_nothing_done(exc)
                raise
            if self.config.behavior.sound_cues or self.config.behavior.spoken_cues:
                with contextlib.suppress(RuntimeError):
                    self.speakers.play("stop")
            endings = self._input_endings()
            told = None if cancelled else notify
            shortfall.check(self, active, _wav_seconds(path), endings, told)
            active.transcriber = self.transcriber
            return path
        finally:
            self.active = None  # first: whatever fails below, nothing is recorded any more
            if active.live is not None:
                active.live.cancel()
            self._stop_speakers(active)

    def _say_nothing_done(self, exc: Exception) -> None:
        """The pill's end for a command that went wrong. A notification says more (_failed)."""

        what = DISK_FULL if disk_full(exc) else "Something went wrong"
        self._say({"kind": "error", "message": what, "detail": "Nothing changed"})

    def _finish_command(
        self, active: ActiveRecording, path: Path, clock: float, *, cancelled: bool
    ) -> dict[str, Any]:
        """Command Mode: the spoken instruction, applied by a local model to the selection.

        Wispr Flow's Command Mode and Aqua's Edit rewrite selected text from a spoken
        instruction ("make this friendlier", "turn this into bullet points"); with nothing
        selected the answer is typed where the cursor is. The model is the edit provider chosen
        in Settings: the local one that writes meeting notes (Ollama, LM Studio, llama.cpp; the
        default, and the text never leaves the computer), or Claude Code or Codex when the user
        chose one. The recording is not kept; history keeps the instruction and the result.
        """

        self._say({"kind": "work", "message": "Listening to the instruction"})
        try:
            with own_words.listening_for(self._words_to_hear()):
                raw_text, _metadata = active.transcriber.transcribe(path)
        finally:
            self._last_model_activity = time.monotonic()
            path.unlink(missing_ok=True)
        instruction = normalize_text(
            raw_text,
            replacements=self.config.replacements,
            spoken_commands=False,
            fillers=self.config.behavior.remove_fillers,
            tics=self.config.behavior.remove_verbal_tics,
            vocabulary=self._vocabulary(),
        )
        empty = {"ok": True, "state": "idle", "mode": "command", "text": "", "status": "empty"}
        if not instruction or cancelled:
            self._say(
                {
                    "kind": "quiet",
                    "message": "Didn’t catch that" if not instruction else "Cancelled",
                }
            )
            return empty
        if active.destination is _MOVED:
            # The keyboard moved while the selection was read: which text was copied is not
            # known, so none of it goes to a model and nothing is pasted.
            message = (
                "The keyboard moved to another window or field as the selection was read, so "
                "nothing was sent. Select the text again and retry"
            )
            notify("Command Mode stopped", message, urgency="critical")
            self._say({"kind": "error", "message": "Not changed", "detail": "Focus moved"})
            return {**empty, "ok": False, "error": message, "status": "moved"}
        if active.destination is _UNREAD:
            message = (
                "Text is selected, and copying it gave nothing, so nothing was sent. Select it "
                "again and retry"
            )
            notify("Command Mode stopped", message, urgency="critical")
            self._say({"kind": "error", "message": "Not changed", "detail": "Couldn’t copy"})
            return {**empty, "ok": False, "error": message, "status": "unread"}
        selection = active.selection or ""
        if len(selection) > COMMAND_SELECTION_CHARS:
            # Cutting it would let the reply replace text the model never saw: refuse instead.
            message = (
                f"The selection is {len(selection):,} characters; Command Mode takes up to "
                f"{COMMAND_SELECTION_CHARS:,}. Select less and try again"
            )
            notify("Selection too long", message, urgency="critical")
            self._say({"kind": "error", "message": "Selection too long", "detail": "Select less"})
            return {**empty, "ok": False, "error": message}
        heard = time.perf_counter() - clock
        try:
            result, who = self._edit_text(
                COMMAND_SYSTEM,
                command_prompt(
                    instruction, selection, answers=self._asks_for_an_answer(instruction)
                ),
                label="Working on it",
                started_at=active.started_at,
            )
        except EditCancelled:
            self._say({"kind": "quiet", "message": "Cancelled", "detail": "Nothing changed"})
            return {**empty, "ok": False, "error": "Cancelled", "status": "cancelled"}
        except (OSError, ValueError) as exc:
            message = str(exc) or type(exc).__name__
            if "local model" in message or "cloud model" in message:
                # None running, or one that would not run on this computer (an Ollama cloud
                # model, say).
                pill, detail = "Not a local model", message[:60]
                if "running" in message:
                    pill, detail = "No local model", "Start Ollama or LM Studio"
                    message = (
                        f"No local model is running. {detail}, or choose another way to edit "
                        f"text in {settings_page()}"
                    )
                notify("Command Mode needs a local model", message, urgency="critical")
                self._say({"kind": "error", "message": pill, "detail": detail})
            else:
                self._say(
                    {"kind": "error", "message": "The model didn’t answer", "detail": message[:60]}
                )
            return {**empty, "ok": False, "error": message}
        result, verdict = self._judge(instruction, selection, result)
        timing = {"instruction": round(heard, 3), "total": round(time.perf_counter() - clock, 3)}
        metadata = {
            "instruction": instruction,
            "selection_chars": len(selection),
            **who,
            "timing": timing,
            **({} if verdict.ok else {"guard": verdict.record()}),
        }
        transcript_id = unsaved = None
        try:
            transcript_id = self.store.save(
                mode="command",
                text=result,
                audio_path=None,
                note_path=None,
                metadata=metadata,
                status="saved",
                duration_seconds=(datetime.now().astimezone() - active.started_at).total_seconds(),
                app_name=active.app_name,
            )
        except finishing.CANT_SAVE as exc:
            if not verdict.ok:
                raise  # held back, to be found in History: there is nothing to paste
            LOG.warning("Not in History id=%s: %s", active.capture_id, exc)
            unsaved = finishing.why_unsaved(exc)
        self._number_trips(active, transcript_id)
        if not verdict.ok:
            return {**empty, **self._kept_selection(verdict, result, transcript_id)}
        error = None
        self._typed = None  # the app's text changed: no spoken edit of the dictation before
        paste = self.config.behavior.paste
        if paste and not self._still_selected(
            selection, active.target_window_id, active.destination
        ):
            # Another selection since (the model took seconds): never pasted over it.
            paste = False
        try:
            # With the selection still selected, pasting replaces it. The model may take a
            # while: if another app came to the front meanwhile, the paste would replace
            # whatever is selected there, so the injector stops and leaves the result on the
            # clipboard (and it is in History).
            destination = None if active.destination is _MOVED else active.destination
            self.injector.inject(
                result,
                paste=paste,
                target_window_id=active.target_window_id,
                same_target=True,
                **({"destination": destination} if destination is not None else {}),
            )
            if paste:
                finishing.note_on_row(self.store.set_delivery, transcript_id, "pasted")
            did, detail = "Done", "Replaced" if selection else "Typed"
            if not paste and self.config.behavior.paste:
                did, detail = "Copied", "Paste it where you want"
                notify(
                    "The result is on the clipboard",
                    "The selection changed while the model worked, so nothing was replaced",
                )
            if active.cut_short:  # the instruction, before its end
                did, detail = finishing.WORDS_MISSING, detail if paste else "Copied"
            self._say({"kind": "done", "message": did, "detail": detail})
            if unsaved is not None:
                done = detail if paste else "Copied"
                self._say({"kind": "error", "message": "Not in History", "detail": done})
                why = f"{unsaved[:1].upper()}{unsaved[1:]}"
                notify(f"{done}, but not in History", why, urgency="critical")
        except InjectionError as exc:
            LOG.warning("The result wasn't pasted: %s", exc)
            error = finishing.command_not_pasted(self, exc, result, unsaved, self._say, notify)
        LOG.info("Command ready in %.2f s (%s)", timing["total"], who["model"])
        return {
            "ok": error is None,
            "state": "idle",
            "mode": "command",
            "text": result,
            "instruction": instruction,
            "transcript_id": transcript_id,
            "error": error,
            "status": "failed"
            if error and unsaved
            else "pasted"
            if error is None and paste
            else "saved",
        }

    # ---- comparing models ---------------------------------------------------------------------

    ALTERNATE_IDLE_SECONDS = 90.0  # a second model costs 0.7-2 GB: let it go soon after use

    def compare_transcript(self, transcript_id: int, model: str) -> dict[str, Any]:
        """Transcribe a saved recording with another installed model, without saving it.

        VoiceInk and Superwhisper let you run a recording through another model. Talkies
        loads the other model beside the configured one, on its own thread (dictation keeps
        working), and lets it go when it has been idle for a minute and a half.
        """

        item = self.store.get(transcript_id)
        if not item:
            raise RuntimeError("Transcript not found")
        path = Path(str(item["audio_path"])) if item.get("audio_path") else None
        if path is None or not path.is_file():
            raise RuntimeError("The audio for this transcript is no longer available")
        saved = json.loads(str(item.get("metadata_json") or "{}")).get("model")
        if speech_model.disk_name(model) == speech_model.disk_name(str(saved or "")):
            raise ValueError(f"{model} transcribed this recording already")
        started = time.perf_counter()
        raw_text, metadata = self._transcribe_with(model, path, item)
        seconds = time.perf_counter() - started
        # A comparison can outlive the audio it read. Never return or cache a
        # second transcript after the recording was removed or redacted.
        with self._writing_lock:
            if transcript_id in self._deleting:
                raise RuntimeError("It is being deleted or redacted")
            if problem := _changed_since(item, self.store.get(transcript_id)):
                raise RuntimeError(problem)
            self._keep_compared(transcript_id, model, (raw_text, metadata))
        return {
            "ok": True,
            "transcript_id": transcript_id,
            "model": model,
            "text": self._clean_retranscription(_heard_by(item, metadata), raw_text),
            "seconds": round(seconds, 2),
            "loaded": bool(metadata.pop("_loaded_now", False)),
        }

    def _transcribe_with(
        self, model: str, path: Path, item: dict[str, Any]
    ) -> tuple[str, dict[str, Any]]:
        from .transcriber import installed_models

        if model not in installed_models():
            raise ValueError(f"{model} is not installed; run talkies download-model {model}")
        with self._compare_lock:
            loaded_now = False
            # Native workers hold their language for the entire process lifetime.
            config = replace(self.config.transcription, model=model)
            key = (model, *(getattr(config, name) for name in SPEECH_SETTINGS))
            if self._alternate is None or self._alternate[0] != key:
                self._release_alternate()
                # Strict: the comparison is labelled with this model, so nothing stands in.
                self._alternate = (key, make_transcriber(config, strict=True))
                loaded_now = True
            self._alternate_used = time.monotonic()
            try:
                with own_words.listening_for(self._words_to_hear(item)):
                    raw_text, metadata = _transcribe_again(
                        self._alternate[1], path, item, channel_mode=self._channel_mode()
                    )
            finally:
                self._alternate_used = time.monotonic()
        return raw_text, {**metadata, "model": model, "_loaded_now": loaded_now}

    def _release_alternate(self) -> None:
        alternate, self._alternate = self._alternate, None
        if alternate is not None:
            try:
                alternate[1].close()
            except Exception:
                LOG.warning("Could not release %s", alternate[0], exc_info=True)
            LOG.info("Released %s", alternate[0])

    def release_alternate_if_idle(self, now: float | None = None) -> None:
        if self._alternate is None or not self._compare_lock.acquire(blocking=False):
            return  # never waits: the service's loop asks, and a comparison may take minutes
        try:
            current = now if now is not None else time.monotonic()
            if current - self._alternate_used >= self.ALTERNATE_IDLE_SECONDS:
                self._release_alternate()
        finally:
            self._compare_lock.release()

    def models(self) -> dict[str, Any]:
        from .transcriber import installed_models

        return {"ok": True, "current": self._model_name, "installed": installed_models()}

    def undo_cancel(self, transcript_id: int | None = None) -> dict[str, Any]:
        if transcript_id is None:
            cancelled = self.store.search(limit=100, status="cancelled")
            item = next(
                (row for row in cancelled if row["mode"] == "dictation" and row["text"]),
                None,
            )
        else:
            item = self.store.get(transcript_id)
        if not item or item["status"] != "cancelled" or item["mode"] != "dictation":
            raise ValueError("No cancelled dictation to restore")
        text = str(item["text"])
        if not text:
            raise ValueError("Cancelled dictation has no transcript")
        self._typed = None  # spoken edits act on a fresh dictation only
        self.injector.inject(text, paste=self.config.behavior.paste)
        self.store.set_status(int(item["id"]), "pasted" if self.config.behavior.paste else "saved")
        return {"ok": True, "transcript_id": item["id"], "text": text}

    def _last_dictation(self) -> dict[str, Any]:
        item = self.store.last_dictation()
        if item is None:
            raise ValueError("No dictation to paste yet")
        return item

    def _show_said(self, state: dict[str, Any] | None) -> None:
        """An earlier dictation on its card (stepback.py), over whatever the pill said; None: the
        card goes, and the pill says again what is under way."""

        with self._pill_lock:
            if state is None and self.active is not None:
                state = self._recording_state()
            elif state is None and self._finishing:
                state = {"kind": "work", "message": "Transcribing"}
            publish(state or {"status": "hidden"})

    def paste_said(self, transcript_id: int, *, or_copy: bool = False) -> dict[str, Any]:
        """Paste one earlier dictation into the app in front. ``or_copy``: put it on the clipboard
        instead where the keyboard is in nothing that takes text, and say so."""

        item = self.store.get(transcript_id)
        text = str((item or {}).get("text") or "")
        if item is None or item["mode"] != "dictation" or not text.strip():
            raise ValueError("That dictation isn’t in History any more")
        paste = True
        if or_copy:
            found = self.injector.capture_place(self.injector.capture_target())
            shown = found.field is not None and not (found.writable or found.terminal)
            # Off a Mac nothing in front may only mean that it can't be told (Wayland).
            paste = bool(found.target or not IS_MACOS) and not shown
        self._typed = None  # spoken edits act on a fresh dictation only
        if paste:
            self.injector.inject(text, paste=True)
        else:
            self._copy(item, text)
            self._say_now({"kind": "done", "message": "Copied", "detail": "Copied"})
        return {
            "ok": True,
            "transcript_id": item["id"],
            "delivery": "paste" if paste else "clipboard",
        }

    def paste_last(self, *, paste: bool = True) -> dict[str, Any]:
        """Deliver the most recent non-empty dictation, cancelled or not, to the focused app."""
        item = self._last_dictation()
        self._typed = None  # spoken edits act on a fresh dictation only
        if paste:
            self.injector.inject(str(item["text"]), paste=True)
        else:
            self._copy(item, str(item["text"]))
        return {
            "ok": True,
            "transcript_id": item["id"],
            "delivery": "paste" if paste else "clipboard",
        }

    def _saved_meeting(self, transcript_id: int | None = None) -> dict[str, Any]:
        """A saved meeting or voice note with text: this one, or the latest."""

        if transcript_id is not None:
            row = self.store.get(transcript_id)
            if not row or row["mode"] not in {"meeting", "note"} or not str(row["text"] or ""):
                raise ValueError("That isn't a meeting or voice note with a transcript")
            return row
        for row in self.store.search(limit=50, include_discarded=False):
            if row["mode"] in {"meeting", "note"} and str(row["text"] or "").strip():
                return row
        raise ValueError("No meeting to write up yet: record a meeting or a voice note first")

    def _clean_segments(
        self,
        segments: list[Any],
        meeting: ActiveRecording | dict[str, Any] | None = None,
        *,
        whole: bool = False,
    ) -> list[dict[str, Any]]:
        """Segments with the user's dictionary applied, and the names of the people on the
        ``meeting`` they are from (_words_for), as their transcript has it. ``whole``: with the
        names said over the end of one too, which takes as long again."""

        items = [asdict(one) if not isinstance(one, dict) else dict(one) for one in segments]
        said = " ".join(str(item.get("text") or "") for item in items) if meeting else ""
        vocabulary = self._vocabulary(meeting, said)
        clean = functools.partial(
            normalize_text,
            replacements=self.config.replacements,
            spoken_commands=False,
            fillers=self.config.behavior.remove_fillers,
            vocabulary=vocabulary,
        )
        heard = " ".join(str(item.get("text") or "") for item in items) if whole else ""
        cleaned = []
        for item in items:
            text = clean(str(item.get("text") or ""))
            if text:  # a segment that was only "Um." is gone
                cleaned.append(fixed_lines.cleaned(item, text))
        return fixed_lines.agreed(cleaned, clean(heard))[0] if whole else cleaned

    def _kept_segments(
        self,
        mode: str,
        raw_text: str,
        segments: list[Any],
        meeting: ActiveRecording | dict[str, Any],
    ) -> list[dict[str, Any]]:
        """The timed lines to keep with a transcript, cleaned; none for a voice note in which
        the speaker took words back ("scratch that"), as only its cleaned text leaves them out.
        (A meeting's words are never taken back: there they are what someone said.)"""

        if mode == "note" and segments:
            heard = normalize_text(
                raw_text,
                spoken_commands=False,
                fillers=self.config.behavior.remove_fillers,
                tics=self.config.behavior.remove_verbal_tics,
            )
            if apply_backtrack(heard) != heard:
                return []
        # A meeting's are given the words of its text, which is saved with them (_kept).
        return self._clean_segments(segments, meeting, whole=mode != "meeting")

    def _kept(
        self,
        mode: str,
        raw_text: str,
        segments: list[Any],
        meeting: ActiveRecording | dict[str, Any],
        text: str,
    ) -> tuple[list[dict[str, Any]], str]:
        """The timed lines to keep with a transcript (_kept_segments), and its ``text``: a
        meeting's have the same words, whichever of the two is read."""

        lines = self._kept_segments(mode, raw_text, segments, meeting)
        return fixed_lines.agreed(lines, text) if mode == "meeting" else (lines, text)

    def _shown_segments(
        self, row: dict[str, Any], metadata: dict[str, Any]
    ) -> list[dict[str, Any]]:
        """A saved transcript's timed lines as they are read or handed over, with where the
        recording was paused. None once the user has edited the text in a way its lines don't
        have (fixed_lines.py): then it is as they left it, not as first heard."""

        if fixed_lines.text_only(row.get("edited_at"), row.get("text"), metadata):
            return []
        segments = metadata.get("segments") or []
        if row["mode"] != "meeting":
            segments = self._kept_segments(
                str(row["mode"]), str(row.get("raw_text") or ""), segments, row
            )
        # A meeting's as they were saved, the dictionary applied then: as the page and an
        # assistant have them, whatever was added to it since.
        return pauses.marked(segments, metadata.get("pauses"))

    def _meeting_started(self, row: dict[str, Any], metadata: dict[str, Any]) -> datetime | None:
        return started(row, metadata, self.config.behavior.meeting_timezone)

    def _row_began(self, row: dict[str, Any], metadata: dict[str, Any]) -> datetime:
        """When it began, for a model told its date: a row's own time is when it was saved."""

        began = started(row, metadata) if row["mode"] == "meeting" else None
        return began or datetime.fromisoformat(str(row["created_at"])).astimezone()

    def _row_context(self, row: dict[str, Any], **options: Any) -> MeetingContext:
        metadata = json.loads(str(row.get("metadata_json") or "{}"))
        segments = self._shown_segments(row, metadata)
        context = build_context(
            segments,
            started_at=self._row_began(row, metadata),
            mode=str(row["mode"]),
            live=False,
            plain_text=str(row["text"]),
            notes=typed.for_prompt(str(metadata.get("notes") or ""), metadata.get(typed.KEPT)),
            voices=metadata.get("voices"),
            **options,
        )
        return replace(context, item=_left_item(row))

    def _row_parts(self, row: dict[str, Any], *, max_chars: int) -> list[str]:
        """Prompts for notes on each part of a saved meeting too long for ``max_chars``."""

        metadata = json.loads(str(row.get("metadata_json") or "{}"))
        segments = self._shown_segments(row, metadata)
        return part_prompts(
            segments,
            started_at=self._row_began(row, metadata),
            plain_text=str(row["text"]),
            max_chars=max_chars,
            voices=metadata.get("voices"),
        )

    def _meeting_context(
        self,
        *,
        minutes: float | None = None,
        preset: str = DEFAULT_PRESET,
        question: str | None = None,
        transcript_id: int | None = None,
        max_chars: int | None = None,
    ) -> MeetingContext:
        """Context from the meeting or note being recorded, else one that ended recently."""

        sizing = {"max_chars": max_chars} if max_chars else {}
        if transcript_id is not None:
            row = self._saved_meeting(transcript_id)
            if is_private(row):
                raise ValueError(PRIVATE_REFUSAL)
            if row.get("status") == "cancelled":
                raise ValueError(DISCARDED_REFUSAL)
            return self._row_context(
                row,
                minutes=minutes,
                preset=preset,
                question=question,
                **sizing,
            )
        # The meeting or note being recorded (or just stopped and still being saved) is the
        # one meant, even with nothing transcribed yet: never an earlier one in its place.
        recording = self._taking_notes(lambda one: one.mode in SHAREABLE_MODES)
        if recording is not None:
            if recording.private:
                raise ValueError(PRIVATE_REFUSAL)
            context = build_context(
                pauses.marked(
                    self._clean_segments(recording.live.segments(), recording)
                    if recording.live
                    else [],
                    recording.pauses.gaps,
                ),
                started_at=recording.started_at,
                mode=recording.mode,
                live=recording is self.active,
                minutes=minutes,
                preset=preset,
                question=question,
                notes=typed.for_prompt(recording.notes, recording.note_times),
                **sizing,
            )
            return replace(context, item=_left_item(recording))
        horizon = datetime.now().astimezone() - RECENT_MEETING

        def when(row: dict[str, Any]) -> datetime:
            return datetime.fromisoformat(str(row["created_at"])).astimezone()

        # Each kind by itself: many dictations since the call would hide it.
        rows = [
            row
            for mode in ("meeting", "note")
            for row in self.store.search(limit=10, mode=mode, include_discarded=False)
        ]
        for row in sorted(rows, key=when, reverse=True):
            if not str(row["text"] or "").strip():
                continue
            if when(row) < horizon:
                break
            if is_private(row):
                raise ValueError(PRIVATE_REFUSAL)
            return self._row_context(
                row, minutes=minutes, preset=preset, question=question, **sizing
            )
        hours = round(RECENT_MEETING.total_seconds() / 3600)
        raise ValueError(
            f"No meeting or voice note from the last {hours} hours to share. An earlier one can be "
            "shared from its own page in Talkies"
        )

    def meeting_context(
        self,
        *,
        minutes: float | None = None,
        preset: str = DEFAULT_PRESET,
        template: str | None = None,
        transcript_id: int | None = None,
    ) -> dict[str, Any]:
        """The meeting as a prompt; with a write-up template, asking for the write-up."""

        context = self._meeting_context(
            minutes=minutes,
            preset=preset,
            transcript_id=transcript_id,
            question=instructions(template) if template else None,
            max_chars=WRITE_UP_HANDOFF_CHARS if template else None,
        )
        return {"ok": True, **asdict(context), "chars": len(context.text)}

    def paste_meeting_context(
        self,
        *,
        minutes: float | None = None,
        preset: str = DEFAULT_PRESET,
        paste: bool = True,
        transcript_id: int | None = None,
    ) -> dict[str, Any]:
        """Paste the meeting so far into the focused app (an assistant's chat box, say)."""

        try:
            context = self._meeting_context(
                minutes=minutes, preset=preset, transcript_id=transcript_id
            )
        except ValueError as exc:
            kept = {PRIVATE_REFUSAL: "Private meeting", DISCARDED_REFUSAL: "Discarded meeting"}
            why = kept.get(str(exc))
            self._say_now(
                {
                    "kind": "quiet",
                    "message": why or "No meeting yet",
                    "detail": "Not shared with assistants" if why else "Nothing to paste",
                }
            )
            raise
        self._typed = None  # spoken edits act on a fresh dictation only
        with contextlib.ExitStack() as stack:
            if paste:  # into an assistant, say; copied, it is still the user's to paste
                app = window_app_name(self.injector.capture_target()) or "The app in front"
                stack.enter_context(outbound.leave(context.handed_to(app)))
            self.injector.inject(context.text, paste=paste)
        detail = f"{context.segments} lines" if context.segments else "Nothing transcribed yet"
        self._say_now(
            {
                "kind": "done",
                "message": "Meeting pasted" if paste else "Meeting copied",
                "detail": detail,
            }
        )
        return {"ok": True, "delivery": "paste" if paste else "clipboard", **asdict(context)}

    def ask_assistant(
        self,
        assistant: str,
        *,
        minutes: float | None = None,
        preset: str = "catch_up",
        question: str | None = None,
        transcript_id: int | None = None,
        max_chars: int | None = None,
    ) -> dict[str, Any]:
        """Open Claude or ChatGPT with the meeting context: prefilled, or on the clipboard."""

        context = self._meeting_context(
            minutes=minutes,
            preset=preset,
            question=question,
            transcript_id=transcript_id,
            max_chars=max_chars,
        )
        target, prefilled = assistant_target(assistant, context.text)
        name = ASSISTANTS[assistant]["name"]
        with outbound.leave(context.handed_to(name)):
            # Always on the clipboard too, in case the prefill is cut short or the app was closed.
            self.injector.inject(context.text, paste=False)
            open_target(target)
        self._say_now(
            {
                "kind": "info",
                "message": f"Opened in {name}" if prefilled else f"Copied for {name}",
                # Short enough to fit beside the label: the pill drops a longer detail.
                "detail": "Press Return"
                if prefilled
                else "Press ⌘V"
                if IS_MACOS
                else "Press Ctrl+V",
                "auto_hide_ms": 5000,
            }
        )
        return {"ok": True, "assistant": assistant, "prefilled": prefilled, **asdict(context)}

    def set_private(
        self, private: bool, *, transcript_id: int | None = None, started_at: str | None = None
    ) -> dict[str, Any]:
        """Mark the meeting being recorded (``started_at``: when it is that one), or a saved one,
        private (or not)."""

        if transcript_id is None:
            named = {"started_at": started_at}
            target = self._taking_notes(
                # Private to the last: also as it is being saved, too late for its notes.
                lambda one: one.mode in {"meeting", "note"},
                named,
                saving=private and bool(started_at),
            )
            if started_at and (target is None or not _same_recording(target, named)):
                raise ValueError("That meeting has ended: open it from Meetings to change it")
            if target is None:
                raise ValueError("Nothing is being recorded: name the meeting to mark")
            if target.private and not private and target is not self.active:
                raise ValueError("Talkies is busy")  # it lets more leave: once it is saved
            with self._privacy_lock:
                with self._saving_lock:
                    target.private = private
                    if target.transcript_id is not None:
                        self.store.update_metadata(target.transcript_id, {"private": private})
                    else:
                        self._write_sidecar(target)
                self._mark_chat_private(target.chat_thread, private)
                # What is already handed to a CLI is stopped before this answers: a chat's turn,
                # or a write-up begun from its row in History, if it has just been given one.
                if private:
                    saved = self._sending.pop(target.transcript_id or 0, set())
                    for cancel in {*self._live_sending, *saved}:
                        cancel()
            return {"ok": True, "private": private}
        row = self.store.get(transcript_id)
        if not row:
            raise ValueError("That recording no longer exists")
        with self._privacy_lock:
            self.store.update_metadata(transcript_id, {"private": private})
            metadata = json.loads(str(row.get("metadata_json") or "{}"))
            self._mark_chat_private(metadata.get("chat_thread"), private)
            # A send already handed to a CLI is stopped before the change is acknowledged.
            for cancel in self._sending.pop(transcript_id, set()) if private else ():
                cancel()
        pages = collections.showing(transcript_id) if private else {}
        return {
            "ok": True,
            "private": private,
            "transcript_id": transcript_id,
            **({"pages": pages} if pages else {}),
        }

    def _mark_chat_private(self, thread_id: object, private: bool) -> None:
        """Under the privacy lock: a meeting's chat follows it to private, and its turn handed
        to a CLI is stopped, whichever way the turn reached the meeting (live, then saved)."""

        if not isinstance(thread_id, str) or not thread_id:
            return
        if not private:
            self._private_chats.discard(thread_id)
            return
        self._private_chats.add(thread_id)
        kill = self._chat_runs.get(thread_id)
        if kill is not None:
            kill()

    def delete_permanently(self, transcript_id: int) -> dict[str, Any]:
        """Delete a discarded item for good: its History row and voice samples, its recording
        and the sidecar beside it, its Markdown note and anything kept beside the note under
        its name (notefile.delete_meeting_assets). Only a discarded item: Discard is the step
        that can be undone (Restore), this is the one that can't."""

        row = self.store.get(transcript_id)
        if row is None:
            raise ValueError("That recording no longer exists")
        if row.get("status") != "cancelled":
            raise ValueError("Discard it first: only a discarded item can be deleted permanently")
        with self._writing_lock:
            busy = (
                transcript_id in self._writing_up
                or transcript_id in self._separating
                or transcript_id in self._retrying
            )
            if busy:
                raise ValueError("Talkies is still working on it: try again when that's done")
            self._not_while_taken_out()
            self._deleting.add(transcript_id)
        pending_kept = []
        try:
            for previous in earlier_text.metadata_of(row).get("redaction_chats", []):
                pending_kept.extend(self._drop_chat(previous))
            with self._privacy_lock:
                # A send under way stops before its next request, as when it is made private.
                for cancel in self._sending.pop(transcript_id, set()):
                    cancel()
                with self._learned_lock:
                    deleted = self.store.delete_discarded(transcript_id)
                    if deleted is not None:
                        self._forget_learning_locked(transcript_id)
        finally:
            with self._writing_lock:
                self._deleting.discard(transcript_id)
        if deleted is None:
            raise ValueError("It was restored meanwhile, so it wasn't deleted")
        left = self._after_deleting(deleted)
        # Its chat goes too, as Clear chat deletes it: the thread, and the copy Claude Code or
        # Codex kept (a copy that can't be deleted now is tried again at the next clear).
        kept = sorted(set([*pending_kept, *self._drop_meeting_chat(deleted)]))
        LOG.info("Deleted #%s permanently", transcript_id)
        chat = f" {' and '.join(kept)} still has a copy of its chat." if kept else ""
        pages = collections.showing(transcript_id)
        chat += "".join(f" {part}" for part in pages.values() if part)
        if left:
            names = ", ".join(str(path) for path in left)
            return {
                "ok": True,
                "deleted": True,
                "left": [str(path) for path in left],
                **({"kept": kept} if kept else {}),
                **({"pages": pages} if pages else {}),
                "message": f"Deleted from History, but couldn’t remove {names}: delete it "
                f"yourself.{chat}",
            }
        return {
            "ok": True,
            "deleted": True,
            **({"kept": kept} if kept else {}),
            **({"pages": pages} if pages else {}),
            "message": f"Deleted permanently.{chat}" if chat else "Deleted permanently",
        }

    def _not_while_taken_out(self) -> None:
        """Under the writing lock: what is deleted now could be in the folder already."""

        if self.takeout.running:
            raise ValueError(
                "Talkies is taking everything out. Finish or stop that export before deleting"
            )

    def _remove_imported(self, source: str, worked_on: bool = False) -> int:
        """Delete what an import from ``source`` added to History (importers.undo), as
        delete_permanently deletes one item: not while Talkies is working on any of it. What the
        user has worked on since stays, unless ``worked_on``."""

        rows = self.store.imported_rows(source)
        ids = {row.id for row in rows if worked_on or not row.worked_on}
        with self._writing_lock:
            if ids & (self._writing_up | self._separating | self._retrying):
                raise ValueError(
                    "Talkies is still working on one of them: try again when that's done"
                )
            self._not_while_taken_out()
            self._deleting |= ids
        try:
            with self._privacy_lock:
                for transcript_id in ids & set(self._sending):
                    for cancel in self._sending.pop(transcript_id, set()):
                        cancel()
                with self._learned_lock:
                    deleted = self.store.delete_imported(source, ids, worked_on=worked_on)
                    for removed in deleted:
                        self._forget_learning_locked(int(removed["id"]))
        finally:
            with self._writing_lock:
                self._deleting -= ids
        for key in [key for key in self._compared if key[0] in ids]:
            self._compared.pop(key, None)
        for transcript_id in ids:
            self.replaced.forget(transcript_id)
        importers.remove_files(deleted, self.store)
        for row in deleted:
            self._drop_meeting_chat(row)
        LOG.info("Removed %d items imported from %s", len(deleted), source)
        return len(deleted)

    def _drop_meeting_chat(self, row: dict[str, Any]) -> list[str]:
        """Delete a deleted meeting's chat; the CLIs that still have a copy of it."""

        try:
            metadata = json.loads(str(row.get("metadata_json") or "{}"))
        except ValueError:
            return []
        pending = list(metadata.get("redaction_chats") or []) if isinstance(metadata, dict) else []
        left = []
        for previous in pending:
            try:
                left.extend(self._drop_chat(previous))
            except (RuntimeError, ValueError, OSError):
                left.append("Local chat")
        thread_id = metadata.get("chat_thread") if isinstance(metadata, dict) else None
        if not isinstance(thread_id, str) or not thread_id:
            return sorted(set(left))
        try:
            return sorted(set([*left, *self._drop_chat(thread_id)]))
        except (RuntimeError, ValueError, OSError) as exc:
            LOG.warning("Couldn't delete the chat of a deleted meeting: %s", exc)
            thread = self.chats.load(thread_id)
            programs = {
                CLI_PROVIDERS[s["provider"]][0].program
                for s in (thread.sessions if thread else [])
                if s.get("provider") in CLI_PROVIDERS
            }
            return sorted(set([*left, *programs]))

    def _notes_may_leave(self) -> Callable[[], None]:
        """To be called as a model is chosen for a write-up, an answer or a chat. What it returns
        raises once the user has chosen one on this computer in place of a cloud one: asked under
        the privacy lock just before anything is sent (the gates), as _set_notes_provider stops
        what is being sent under it."""

        cloud = self.config.behavior.notes_provider in CLI_PROVIDERS

        def check() -> None:
            if cloud and self.config.behavior.notes_provider not in CLI_PROVIDERS:
                raise ValueError(NOTES_STAY_HERE)

        return check

    def _send_gate(
        self,
        meeting_ids: Collection[int],
        may_leave: Callable[[], None],
        refusal: str = "",
        *,
        revisions: dict[int, Any] | None = None,
    ) -> Callable[[Callable[[], None]], Callable[[], None]]:
        """The gate a cloud CLI passes just before the prompt is written to it (run_cli): the
        meetings are checked under the privacy lock (not private, not discarded), and the run's
        ``cancel`` kept until it ends (the callable returned), so making one private stops it.
        So does no longer using a cloud model for notes (``may_leave``: _notes_may_leave).
        ``refusal``: what to say in place of which of the two it was."""

        ids = list(meeting_ids)

        def gate(cancel: Callable[[], None]) -> Callable[[], None]:
            with self._privacy_lock:
                may_leave()
                for meeting_id in ids:
                    current = self.store.get(meeting_id)
                    if current is None:
                        raise ValueError("The meeting was deleted")
                    if meeting_id in self._deleting or (
                        revisions is not None
                        and earlier_text.metadata_of(current).get("redacted")
                        != revisions[meeting_id]
                    ):
                        raise ValueError(refusal or "The meeting is being deleted or redacted")
                    if is_private(current):
                        raise ValueError(refusal or PRIVATE_REFUSAL)
                    if current.get("status") == "cancelled":
                        raise ValueError(refusal or DISCARDED_REFUSAL)
                for meeting_id in ids:
                    self._sending.setdefault(meeting_id, set()).add(cancel)

            def release() -> None:
                with self._privacy_lock:
                    for meeting_id in ids:
                        sends = self._sending.get(meeting_id)
                        if sends is not None:
                            sends.discard(cancel)
                            if not sends:
                                del self._sending[meeting_id]

            return release

        return gate

    def _notes_provider(self) -> Provider | None:
        """Who writes up meetings now: the local model (None if none is running), or the CLI
        chosen in Settings (None if it is no longer installed)."""

        behavior = self.config.behavior
        if behavior.notes_provider in CLI_PROVIDERS:
            return cli_provider(behavior.notes_provider, model=behavior.notes_provider_model)
        # Anything else (an unknown value in config.toml, say) stays on this computer.
        if file := file_provider(behavior.notes_model_url, behavior.notes_model):
            return file
        local = find_model(behavior.notes_model_url, behavior.notes_model)
        return LocalProvider(local) if local else None

    def notes_model(self) -> dict[str, Any]:
        """The model that would write up meetings: the local one if it is running, or a CLI."""

        provider = self._notes_provider()
        return {
            "ok": True,
            "model": provider.describe() if provider else None,
            # Built-in and the user's own, read afresh: one made in Settings is offered at once.
            "templates": [template.as_dict() for template in all_templates()],
        }

    def _auto_analyze_meeting(self, transcript_id: int) -> None:
        self.analysis.automatic(transcript_id)

    def write_up_meeting(
        self,
        *,
        transcript_id: int | None = None,
        template: str = DEFAULT_TEMPLATE,
        assistant: str | None = None,
        replace_corrected: bool = False,
        analysis: meeting_analysis.Job | None = None,
    ) -> dict[str, Any]:
        """Notes for a meeting: handed to Claude or ChatGPT, or written by a local model or a
        subscription CLI (Claude Code, Codex). ``replace_corrected``: the user has said that
        notes they corrected by hand may be replaced."""

        chosen = resolve_template(template)
        template = chosen.id
        question = chosen.prompt()
        if assistant:
            # The whole meeting: past the prefill limit it goes by clipboard, which has none.
            return self.ask_assistant(
                assistant,
                preset=DEFAULT_PRESET,
                question=question,
                transcript_id=transcript_id,
                max_chars=WRITE_UP_HANDOFF_CHARS,
            )
        # A background check for a local server can take seconds. A manual request should
        # still be able to reserve the meeting first, especially when no model is running.
        background = None
        if analysis:
            analysis.check_settings(self)
            background = self._notes_provider()
            if background is None:
                raise meeting_analysis.Skip(
                    "Set up a meeting notes model, then analyze past meetings."
                )
            if (analysis.model is None and background.cloud) or (
                analysis.model is not None and analysis.model != background.describe()
            ):
                raise ValueError(meeting_analysis.CHANGED)
            if (
                analysis.model is None
                and not self.config.behavior.notes_model
                and not recommended_model(background.name)
            ):
                # The first one a server lists may be for code or for spotting unsafe text. By
                # hand its name is seen before the press; here nobody would see it.
                raise meeting_analysis.Skip(
                    f"Notes weren’t written by themselves with {background.name}. To use it, "
                    f"name it under Model for meeting notes in {settings_page()}."
                )
            analysis.check_settings(self)
        with self._writing_lock:
            # Read the transcript and reserve it together. Redaction cannot
            # finish between reading the old words and starting the write-up.
            if analysis:
                row: dict[str, Any] | None = self.store.get(analysis.number)
                if (
                    not row
                    or not analysis.eligible(row)
                    or analysis.number in self._writing_up
                    or analysis.number in self._deleting
                    or analysis.number in self._retrying
                    or analysis.number in self._separating
                ):
                    raise meeting_analysis.Skip
            else:
                row = self._saved_meeting(transcript_id)
            meeting_id = int(row["id"])
            if meeting_id in self._deleting:
                raise RuntimeError("It is being deleted or redacted")
            if meeting_id in self._writing_up:
                raise RuntimeError("Already writing up this meeting")
            now = earlier_text.metadata_of(row)
            if now.get("corrected") and not replace_corrected:
                raise ValueError(
                    "You have corrected these notes by hand, and new ones would replace that. "
                    "Write them up again on the meeting’s page: it asks first"
                )
            self._writing_up.add(meeting_id)
        try:
            check_cloud = self._notes_may_leave()
            provider = background or self._notes_provider()
            if provider is None:
                if self.config.behavior.notes_provider in CLI_PROVIDERS:
                    raise ValueError(
                        "The CLI chosen to write up notes isn't installed. Choose another "
                        f"in {settings_page()}, or write up the notes with Claude or ChatGPT"
                    )
                raise ValueError(
                    "No local model is running. Start Ollama or LM Studio, "
                    "or write up the notes with Claude or ChatGPT"
                )
            if analysis:
                analysis.check_settings(self)
                if not analysis.again:
                    notefile.check_for_summary(row.get("note_path"))
            # A private meeting never leaves the computer, whoever is asked to write it up.
            if provider.cloud and is_private(row):
                raise ValueError(PRIVATE_REFUSAL)
            if provider.cloud and row.get("status") == "cancelled":
                raise ValueError(DISCARDED_REFUSAL)
            if provider.cloud:  # before the pill says it was sent
                outbound.check(
                    outbound.Trip(
                        outbound.SENT, provider.company, "write_up", items=(outbound.item(row),)
                    )
                )
            parts = self._row_parts(row, max_chars=provider.window_chars)
            context = self._row_context(
                row, preset=DEFAULT_PRESET, question=question, max_chars=provider.window_chars
            )
            basis = notefile.summary_fingerprint(row)
        except Exception:
            self._writing_up.discard(meeting_id)
            raise

        # A pill is at most 200 points wide and drops its detail first, so what matters goes in
        # the label: for a cloud model, where the transcript went. The pills after it only say
        # what is going on, short enough that "part 2 of 3" still shows.
        def say(message: dict[str, Any]) -> None:
            # Background runs have their own progress on Meetings. Do not replace a live pill.
            if not analysis or message["kind"] == "error":
                self._say(message)

        def may_leave() -> None:
            check_cloud()
            if analysis:
                analysis.check_settings(self)

        doing = "Writing up notes"
        say(
            {
                "kind": "info",
                "message": f"Transcript sent to {provider.company}" if provider.cloud else doing,
                "detail": (
                    f"Notes by {provider.name}"
                    if provider.cloud
                    else f"{provider.name} on this computer"
                ),
                "auto_hide_ms": 4000,
            }
        )

        reserved = True

        def pause() -> None:
            # Notes nobody is waiting for give way to a dictation or a recording, before every
            # part. Meanwhile the meeting can be corrected, deleted or written up by hand.
            nonlocal reserved
            if not analysis or provider.cloud or self.analysis.clear(meeting_id):
                return
            with self._writing_lock:
                self._writing_up.discard(meeting_id)
                reserved = False
            go_on = self.analysis.rest(analysis)
            with self._writing_lock:
                at_work = self._writing_up | self._deleting | self._retrying | self._separating
                if meeting_id in at_work or not analysis.eligible(
                    self.store.get(meeting_id), basis
                ):
                    raise meeting_analysis.Skip
                self._writing_up.add(meeting_id)
                reserved = True
            if not go_on:
                raise meeting_analysis.Skip

        def write(prompt: str) -> str:
            pause()
            # Made private or discarded while it was being written up (in parts, it takes a
            # while, and a CLI takes a moment to start): stop before the next part is sent, or,
            # made private, the one being sent (_send_gate).
            if analysis:
                analysis.check_settings(self)
                if not analysis.eligible(self.store.get(meeting_id)):
                    raise meeting_analysis.Skip
            if not provider.cloud:
                return provider.complete(SYSTEM_PROMPT, prompt, timeout=WRITE_UP_TIMEOUT)
            gate = outbound.about(
                self._send_gate([meeting_id], may_leave), "write_up", items=[outbound.item(row)]
            )
            try:
                return provider.complete(SYSTEM_PROMPT, prompt, timeout=WRITE_UP_TIMEOUT, gate=gate)
            except ProviderError:
                current = self.store.get(meeting_id)
                if current is not None and is_private(current):
                    raise ValueError(PRIVATE_REFUSAL) from None  # cancelled: made private
                may_leave()  # or stopped by that change
                raise

        def run() -> None:
            try:
                partial = False
                if parts:
                    # Too long to read at once: notes on each part, then the write-up from them.
                    notes_on_parts = []
                    for number, prompt in enumerate(parts, start=1):
                        say(
                            {
                                "kind": "work",
                                "message": f"{doing}, part {number} of {len(parts)}",
                            }
                        )
                        notes_on_parts.append(write(prompt))
                    say({"kind": "work", "message": doing})
                    metadata = json.loads(str(row.get("metadata_json") or "{}"))
                    summary = write(
                        combine_prompt(
                            notes_on_parts,
                            notes=str(metadata.get("notes") or ""),
                            question=question,
                        )
                    )
                else:
                    summary = write(context.text)
                    partial = context.truncated
                    if partial:
                        summary = PARTIAL_WRITE_UP + summary
                # Name only complete General write-ups, never a calendar event or a user title.
                # A local provider may need a second, short request for a specific heading.
                generated = meeting_analysis.given_title(now) if analysis and analysis.again else ""
                old_heading = default_heading({**now, "title": ""} if generated else now)
                title = ""
                if (
                    old_heading
                    and row["mode"] == "meeting"
                    and row["status"] == "saved"
                    and template == DEFAULT_TEMPLATE
                    and not partial
                    and not now.get("private")
                ):
                    if analysis:
                        analysis.check_settings(self)
                    title = meeting_name(summary, provider, before=pause)
                    if not reserved:
                        raise meeting_analysis.Skip
                # Read now: a tick can come between ``row`` and the lock above, not since.
                replaced = self.store.get(meeting_id) or {}
                earlier = earlier_text.metadata_of(replaced)
                earlier |= notefile.summary_before_change(replaced, earlier)  # put back, it knows
                summary = keep_ticks(summary, str(earlier.get("summary") or ""))
                if analysis:
                    analysis.check_settings(self)
                    if not analysis.again:
                        notefile.check_for_summary(row.get("note_path"))
                rename = None

                def changes(current: dict[str, Any]) -> dict[str, object]:
                    nonlocal rename
                    result: dict[str, object] = {
                        "summary": summary,
                        "summary_template": template,
                        "summary_model": provider.summary_label,
                        "summary_partial": partial,
                        **({"summary_parts": len(parts)} if parts else {}),
                        # What it was made from: a correction meanwhile marks it (notefile).
                        "summary_basis": basis,
                    }
                    # Check the current row inside the write transaction. A concurrent rename
                    # wins without preventing the rest of the notes from being saved.
                    meta = earlier_text.metadata_of(current)
                    if generated and generated == meta.get("title"):
                        meta["title"] = ""
                    if (
                        title
                        and current["mode"] == "meeting"
                        and current["status"] == "saved"
                        and not meta.get("private")
                        and current["created_at"] == row["created_at"]
                        and default_heading(meta) == old_heading
                        and notefile.summary_fingerprint(current, meta) == basis
                    ):
                        result["title"] = title
                        rename = (generated or old_heading, title)
                    if analysis and analysis.model is None:
                        result |= meeting_analysis.mark(summary, title if rename else generated)
                    return result

                updated = self.store.update_metadata(
                    meeting_id,
                    changes,
                    drop=("reworded", "corrected"),  # those of the one it replaces
                    only_if=(lambda current: analysis.eligible(current, basis))
                    if analysis
                    else None,
                )
                if analysis and not updated:
                    raise meeting_analysis.Skip
                if earlier.get("summary"):  # for ⌘Z: the page asks for it once this is done
                    after = earlier_text.metadata_of(self.store.get(meeting_id) or {})
                    key = self.replaced.keep_notes(meeting_id, earlier, after)
                    self.rewritten[meeting_id] = key
                # Not filed by this title: a model's words must not put a meeting in a client's
                # folder, which that client's assistant reads. The user's own rename does.
                note_error = self._sync_note(
                    meeting_id,
                    adding_only=analysis is not None and not analysis.again,
                    generated_title=rename,
                )
                if note_error:
                    if analysis:
                        raise meeting_analysis.SyncWarning(note_error)
                    say(
                        {
                            "kind": "error",
                            "message": "Couldn’t update the note",
                            "detail": note_error,
                        }
                    )
                else:
                    say({"kind": "done", "message": "Notes written", "detail": provider.name})
                if not analysis:
                    self._auto_send(meeting_id)
            except Exception as exc:
                if analysis:
                    raise
                LOG.exception("Write-up failed")
                say({"kind": "error", "message": "Couldn't write up notes", "detail": str(exc)})
            finally:
                if reserved:
                    self._writing_up.discard(meeting_id)

        if analysis:
            run()  # Already on the analysis worker. Finish one before reserving the next.
            return {"ok": True, "transcript_id": meeting_id}
        threading.Thread(target=run, name="talkies-write-up", daemon=True).start()
        return {
            "ok": True,
            "transcript_id": meeting_id,
            "writing": True,
            "model": provider.describe(),
            "truncated": context.truncated,
        }

    def _file_meeting(self, transcript_id: int) -> None:
        """Put a meeting in the folder its title's rule names (Settings, Folders)."""

        try:
            folder = self.store.apply_folder_rules(transcript_id)
        except Exception:  # filing is a nicety: never lose the meeting over it
            LOG.exception("Filing a meeting by the folder rules failed")
            return
        if folder:
            LOG.info("Meeting %s filed in folder %s by its rule", transcript_id, folder["id"])

    # Send to other tools ------------------------------------------------------------------------

    def crm_link(self, transcript_id: int, links: Any, request: dict[str, Any]) -> dict[str, Any]:
        """Attach these IDs in place of those attached, or with None say which are. None of it
        sends anything, so a private meeting's can be looked at and taken off."""

        row = self.store.get(transcript_id)
        if row is None:
            raise ValueError("That recording no longer exists")
        if row.get("mode") != "meeting":
            raise ValueError("CRM links belong to a meeting")
        if refused := self._assistant_refusal(request, row):
            raise ValueError(refused)
        if links is None:
            kept = json.loads(str(row.get("metadata_json") or "{}"))
            attached = crm.clean_ids(kept.get("crm") or {})
            return {"ok": True, "crm": attached, "sync_key": kept.get("crm_sync_key")}
        links = crm.clean_ids(links)

        def change(metadata: dict[str, Any]) -> dict[str, Any]:
            if links and metadata.get("private"):
                raise ValueError(PRIVATE_SEND_REFUSAL)
            return {
                "crm": links or None,
                "crm_sync_key": metadata.get("crm_sync_key") or f"talkies-{secrets.token_hex(16)}",
            }

        result = self.store.rework_metadata(transcript_id, change)
        if result is None:
            raise ValueError("That recording no longer exists")
        return {"ok": True, "crm": links, "sync_key": result[1]["crm_sync_key"]}

    def _send_item(
        self, row: dict[str, Any], paper: dict[str, Any] | None = None
    ) -> destinations.Item:
        """``paper``: what of it, as others read it, when Share showed it so (share.py)."""

        metadata = json.loads(str(row.get("metadata_json") or "{}"))
        meeting = row.get("mode") == "meeting"
        item = destinations.Item(
            id=int(row["id"]),
            kind="meeting" if meeting else "note",
            title=meeting_title(row),
            created_at=str(row.get("created_at") or ""),
            duration_seconds=row.get("duration_seconds"),
            folder=str(row["folder_name"]) if row.get("folder_name") else None,
            notes=self._summary_as_kept(row),
            my_notes=str(metadata.get("notes") or ""),
            transcript=self._labelled_transcript(row) if meeting else str(row.get("text") or ""),
            crm=crm.clean_ids(metadata.get("crm") or {}) if meeting else {},
            sync_key=str(metadata.get("crm_sync_key") or "") if meeting else "",
            started_at=self._meeting_started(row, metadata) if meeting else None,
        )
        if paper is None:
            return item
        return replace(item, notes=share.to_send(self, row, paper), my_notes="", transcript="")

    def _sendable(self, transcript_id: int) -> dict[str, Any]:
        row = self.store.get(transcript_id)
        if row is None:
            raise ValueError("That recording no longer exists")
        if row.get("mode") not in SHAREABLE_MODES:
            raise ValueError("Only meetings and voice notes can be sent")
        if is_private(row):
            raise ValueError(PRIVATE_SEND_REFUSAL)
        return row

    def send_preview(
        self,
        transcript_id: int,
        destination_id: str,
        parts: list[str],
        *,
        paper: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Exactly what Send would send, its secrets masked: nothing leaves the computer."""

        row = self._sendable(transcript_id)
        destination = destinations.get(destination_id)
        try:
            outgoing = destinations.build(destination, self._send_item(row, paper), parts)
        except destinations.SendError as exc:
            raise ValueError(str(exc)) from None
        return {"ok": True, "preview": outgoing.preview()}

    def send_to(
        self,
        transcript_id: int,
        destination_id: str,
        parts: list[str],
        *,
        fingerprint: str = "",
        auto: bool = False,
        paper: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Send a meeting's or note's notes and/or transcript to a destination the user set
        up: only when they press Send, or after a write-up if they turned that on. The result,
        sent or why not, is kept with the meeting so its pane can say so and offer Retry.

        Pressing Send carries the ``fingerprint`` of the preview the user saw: if the meeting
        or the destination changed since, nothing is sent and the window shows it again.
        Before every request (each Notion batch too) the item is read again, and the send
        stops if it was made private, discarded or deleted meanwhile. One discarded before is
        sent only when the user presses Send on it."""

        row = self._sendable(transcript_id)
        discarded = row.get("status") == "cancelled"
        if auto and discarded:
            raise ValueError(DISCARDED_SEND_REFUSAL)
        destination = destinations.get(destination_id)
        record: dict[str, Any] = {
            "name": destination.name,
            "at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "parts": [part for part in destinations.PARTS if part in parts],
            "auto": auto,
            **({"paper": dict(paper)} if paper else {}),  # for Retry
        }

        def proceed() -> str:
            current = self.store.get(transcript_id)
            # Deleted, its id may already name the next recording: same id, another item.
            if current is None or current.get("created_at") != row.get("created_at"):
                return "It was deleted, so the rest wasn't sent"
            if is_private(current):
                return PRIVATE_SEND_REFUSAL
            if current.get("status") == "cancelled" and not discarded:
                return DISCARDED_SEND_REFUSAL
            return ""

        try:
            outgoing = destinations.build(destination, self._send_item(row, paper), parts)
        except destinations.SendError as exc:
            raise ValueError(str(exc)) from None
        if not auto and fingerprint != outgoing.fingerprint():
            return {
                "ok": False,
                "changed": True,
                "error": "What would be sent has changed since it was shown. Check it again",
            }
        try:
            # The last check and the start of each request under the lock Make Private takes.
            message = destinations.deliver(
                outgoing, proceed=proceed, guard=lambda: self._privacy_lock
            )
        except destinations.SendError as exc:
            # Said without secrets (deliver takes them out); the cause is not logged with it.
            LOG.warning(
                "Sending #%s to a %s destination failed: %s", transcript_id, destination.kind, exc
            )
            self._record_send(
                transcript_id, destination.id, {**record, "ok": False, "error": str(exc)}
            )
            return {"ok": False, "error": str(exc), "retry": True}
        LOG.info("Sent #%s to a %s destination", transcript_id, destination.kind)
        # What the user wrote for this one time was for whoever has it now, and isn't kept here.
        for once in ("top", "words"):
            (record.get("paper") or {}).pop(once, None)
        self._record_send(transcript_id, destination.id, {**record, "ok": True})
        return {"ok": True, "sent": True, "message": message}

    def _record_send(self, transcript_id: int, destination_id: str, record: dict[str, Any]) -> None:
        # One destination's entry, set in one write transaction: sends to two destinations at
        # once each keep their result.
        self.store.update_metadata_entry(transcript_id, "sends", destination_id, record)

    def _auto_send(self, transcript_id: int) -> None:
        """After a write-up: send to each destination the user turned auto-send on for. Each
        is read again just before its turn, so turning it off (or changing what it gets) while
        an earlier one is sending counts."""

        try:
            queued = [d.id for d in destinations.load() if d.auto_send]
        except Exception:
            LOG.exception("Reading the send-to destinations failed")
            return
        for destination_id in queued:
            try:
                destination = destinations.get(destination_id)
                if not destination.auto_send:
                    continue
                result = self.send_to(
                    transcript_id, destination.id, list(destination.auto_parts), auto=True
                )
            except ValueError as exc:  # private, discarded, gone, or nothing to send
                LOG.info("Not sent to a destination: %s", exc)
                continue
            if result.get("ok"):
                self._say(
                    {"kind": "done", "message": f"Sent to {destination.name}", "auto_hide_ms": 4000}
                )
            else:
                self._say(
                    {
                        "kind": "error",
                        "message": f"Couldn't send to {destination.name}",
                        "detail": "Open the meeting to see why, and retry",
                    }
                )

    def _summary_as_kept(self, row: dict[str, Any]) -> str:
        """A meeting's write-up as its note shows it: said to be from an earlier transcript
        when it is one (a correction or a new transcription since)."""

        metadata = json.loads(str(row.get("metadata_json") or "{}"))
        summary = str(metadata.get("summary") or "")
        if summary and notefile.summary_is_stale(row):
            return f"{notefile.STALE_LINE}\n\n{summary}"
        return summary

    def _sync_note(
        self,
        transcript_id: int,
        *,
        adding_only: bool = False,
        generated_title: tuple[str, str] | None = None,
    ) -> str:
        """Bring a meeting's or voice note's Markdown file in line with its History row: its
        transcript as History shows it and its write-up, the rest of the file as it is.

        Every writer of a note calls this after changing the row. It holds the note's lock
        (notefile.lock) and reads the row again inside it, so whichever writer is last writes
        the newest of everything: a write-up that finishes after a speaker was named keeps the
        name. "" when done (or there is no note); otherwise a sentence for the user saying that
        History has the change and the Markdown file still has the earlier version."""

        row = self.store.get(transcript_id)
        if row is None or not row.get("note_path") or row.get("mode") not in SHAREABLE_MODES:
            return ""
        path = Path(str(row["note_path"]))
        with notefile.lock(path):
            row = self.store.get(transcript_id)
            if row is None:
                return ""
            metadata = json.loads(str(row.get("metadata_json") or "{}"))
            try:
                notefile.update(
                    path,
                    generated_title=generated_title
                    if generated_title and metadata.get("title") == generated_title[1]
                    else None,
                    meeting_heading=(
                        default_heading(metadata) or meeting_title(row),
                        meeting_start(row, metadata),
                        self.config.behavior.meeting_timezone,
                    )
                    if row.get("mode") == "meeting"
                    else None,
                    transcript=None if adding_only else self._labelled_transcript(row),
                    adding_only=adding_only,
                    summary=str(metadata.get("summary") or "") or None,
                    stale=notefile.summary_is_stale(row),
                    model=None if adding_only else _model_label(metadata.get("model")),
                )
            except notefile.ExistingSummary:
                return "Saved in History. Kept the existing summary in your Markdown file."
            except notefile.NoteWriteError as exc:
                LOG.warning("Updating the note of #%s failed: %s", transcript_id, exc.reason)
                return (
                    f"Saved in History, but its Markdown note couldn’t be updated "
                    f"({exc.reason}): {path.name} still has the earlier version."
                )
        return ""

    def sync_note(self, transcript_id: int) -> str:
        """For the dashboard, once it has put a text back (taking_back.py)."""

        return self._sync_note(transcript_id)

    def sync_my_notes(self, transcript_id: int, before: str) -> str:
        """Bring the "## My notes" of a recording's Markdown file in line with its History row,
        which had ``before``. "" when done, else a sentence for the user (_sync_note)."""

        row = self.store.get(transcript_id)
        if row is None or not row.get("note_path"):
            return ""
        path = Path(str(row["note_path"]))
        with notefile.lock(path):
            row = self.store.get(transcript_id) or {}
            metadata = earlier_text.metadata_of(row)
            after = str(metadata.get("notes") or "")
            try:
                notefile.update(
                    path,
                    my_notes=(before, after),
                    stale=notefile.summary_is_stale(row, metadata),
                )
            except notefile.NoteWriteError as exc:
                LOG.warning("Updating the note of #%s failed: %s", transcript_id, exc.reason)
                return (
                    f"Saved in Talkies, but its Markdown note couldn’t be updated "
                    f"({exc.reason}): {path.name} still has the earlier version."
                )
        return ""

    def correct_text(
        self, transcript_id: int, text: str, *, shown: str = ""
    ) -> dict[str, Any] | None:
        """The user's correction in History, kept in History and in the meeting's or voice
        note's Markdown file alike. None if there is no such transcript."""

        with self._voices_lock:  # also held when a meeting is redacted
            row = self.store.get(transcript_id)
            if row is None:
                return None
            metadata = json.loads(str(row.get("metadata_json") or "{}"))
            # Older windows have no revision. They can never overwrite a redaction.
            if metadata.get("redacted") and not shown:
                raise ValueError(earlier_text.CHANGED)
            earlier_text.check_shown(row, shown)
            if basis := notefile.summary_before_change(row, metadata):
                self.store.update_metadata(transcript_id, basis)
            updated = self.store.update_text(transcript_id, text)
        if updated is None:
            return None
        note_error = self._sync_note(transcript_id)
        return {"item": updated, **({"note_error": note_error} if note_error else {})}

    def _labelled_transcript(self, row: dict[str, Any]) -> str:
        """A saved meeting's transcript as its write-up reads it: one line per turn, with who
        spoke and when; as the user left it if they edited it."""

        metadata = json.loads(str(row.get("metadata_json") or "{}"))
        segments = self._shown_segments(row, metadata)
        return format_segments(segments, metadata.get("voices")) if segments else str(row["text"])

    def ask_meetings(
        self, question: str, *, preview: bool = False, folder: Any = None
    ) -> dict[str, Any]:
        """Answer a question from the lines of past meetings that bear on it (see ask.py), with
        the model that writes up notes. Private meetings are never searched. ``preview`` stops
        before the model: which lines were found, and to whom they would be sent. What the user
        promised or has to do is answered from the to-dos of the write-ups first, with no model
        (ask_todos.py). ``folder``: its number, for what is in it and nothing else (wall.py)."""

        store, near, where = self.store, self.meaning.near, {}
        if folder:
            chosen_folder = self.store.folder(str(folder))
            if chosen_folder is None:
                raise ValueError("That folder no longer exists")
            number = int(str(chosen_folder["id"]))
            store = Walled(self.store.database, number=number)
            near = functools.partial(near, among=self.store.in_folder(number))
            where = {"folder": chosen_folder["name"]}
        if own := ask_todos.answer(store, question):
            return {**own, **where}
        chosen = self.config.behavior.notes_provider in CLI_PROVIDERS
        may_leave = self._notes_may_leave()
        answer = ask.ask_meetings(
            store,
            question,
            self._notes_provider(),
            preview=preview,
            missing=(
                "The CLI chosen to write up notes isn't installed. Choose another in "
                f"{settings_page()} to ask about your meetings"
                if chosen
                else "No local model is running. Start Ollama or LM Studio to ask about your "
                f"meetings, or choose Claude Code or Codex in {settings_page()}"
            ),
            timeout=ASK_TIMEOUT,
            gate=lambda rows, refusal: self._ask_gate(rows, may_leave, refusal),
            meaning=near,
            within=str(where.get("folder") or ""),
        )
        return {**answer, **where}

    def _ask_gate(
        self, rows: list[dict[str, Any]], may_leave: Callable[[], None], refusal: str
    ) -> outbound.About:
        """_send_gate, with what is sent and of which meetings for the record of what left."""

        # Bind the check to the actual excerpts, even if removal happens before the CLI starts.
        revisions = {int(row["id"]): earlier_text.metadata_of(row).get("redacted") for row in rows}
        return outbound.about(
            self._send_gate(revisions.keys(), may_leave, refusal, revisions=revisions),
            "ask",
            items=[outbound.item(row) for row in rows],
        )

    # Chat about a meeting (chat.py) -------------------------------------------------------------

    def _chat_target(
        self, transcript_id: int | None, started_at: str | None, *, discarded: bool = False
    ) -> ActiveRecording | dict[str, Any]:
        """The meeting a chat is about: a saved one, or the one being recorded (or saved now);
        with neither named, the one being recorded, else the latest. A discarded meeting has
        no chat (``discarded``: but its chat can be cleared)."""

        if transcript_id is not None:
            if transcript_id <= 0:
                raise ValueError("Not a meeting: give a meeting's number from History")
            row = self.store.get(transcript_id)
            if not row or row["mode"] not in {"meeting", "note"}:
                raise ValueError("That isn't a meeting or voice note")
            if row.get("status") == "cancelled" and not discarded:
                raise ValueError("This meeting was discarded: restore it to chat about it")
            return row  # with or without text: its chat can still be read and cleared
        named = {"started_at": started_at}
        recording = self._taking_notes(lambda one: one.mode in SHAREABLE_MODES, named)
        if recording is not None and _same_recording(recording, named):
            return recording
        if started_at:
            raise ValueError("That meeting has ended: open it from Meetings to chat about it")
        return self._saved_meeting(None)

    def _chat_private(
        self, target: ActiveRecording | dict[str, Any], thread_id: str | None = None
    ) -> bool:
        if thread_id and thread_id in self._private_chats:
            return True
        if isinstance(target, ActiveRecording):
            return target.private
        current = self.store.get(int(target["id"]))
        return current is None or is_private(current)

    def _chat_view(self, target: ActiveRecording | dict[str, Any]) -> meeting_chat.MeetingView:
        def plain(segments: list[dict[str, Any]]) -> list[dict[str, Any]]:
            return [{k: v for k, v in s.items() if k != "words"} for s in segments]

        if isinstance(target, ActiveRecording):
            segments = self._clean_segments(target.live.segments(), target) if target.live else []
            segments = pauses.marked(segments, target.pauses.gaps)
            voices = None
            if target.speakers is not None:
                known = target.known_voices if self.config.behavior.remember_voices else None
                segments, voices = target.speakers.label(segments, known)
            metadata = {"calendar": target.calendar} if target.calendar else {}
            row = {
                "mode": target.mode,
                "app_name": target.app_name,
                "metadata_json": json.dumps(metadata),
            }
            return meeting_chat.MeetingView(
                title=meeting_title(row),
                started_at=target.started_at,
                live=target is self.active,
                segments=plain(segments),
                voices=voices,
                notes=target.notes,
                mode=target.mode,
            )
        row = self.store.get(int(target["id"])) or target
        metadata = json.loads(str(row.get("metadata_json") or "{}"))
        segments = self._shown_segments(row, metadata)
        return meeting_chat.MeetingView(
            title=meeting_title(row),
            started_at=self._row_began(row, metadata),
            live=False,
            segments=plain(segments),
            voices=metadata.get("voices"),
            plain_text=str(row.get("text") or ""),
            notes=str(metadata.get("notes") or ""),
            mode=str(row["mode"]),
        )

    def _chat_thread_id(
        self, target: ActiveRecording | dict[str, Any], *, create: bool = False
    ) -> str | None:
        def current() -> str | None:
            if isinstance(target, ActiveRecording):
                return target.chat_thread
            row = self.store.get(int(target["id"])) or target
            found = json.loads(str(row.get("metadata_json") or "{}")).get("chat_thread")
            return str(found) if found else None

        if not create:
            return current()
        # A new saved chat must be visible to a redaction before it starts
        # clearing sessions. A live chat still only needs the creation lock.
        saved = isinstance(target, dict)
        with self._chat_create, self._writing_lock if saved else contextlib.nullcontext():
            if saved:
                key = int(target["id"])
                if key in self._deleting:
                    raise RuntimeError("It is being deleted or redacted")
                if problem := _changed_since(target, self.store.get(key)):
                    raise RuntimeError(problem)
            found = current()
            if found:
                return found
            thread = meeting_chat.Thread.new()
            self.chats.save(thread)
            if isinstance(target, ActiveRecording):
                target.chat_thread = thread.id
                self._write_sidecar(target)  # recovered after a crash, it keeps its chat
            else:
                self.store.update_metadata(int(target["id"]), {"chat_thread": thread.id})
            return thread.id

    def _chat_provider(self, private: bool) -> tuple[Provider | None, str]:
        """Who answers a meeting's chat, or None and why nobody can: the model that writes up
        notes, or for a private meeting the model on this computer alone."""

        behavior = self.config.behavior
        if private:
            try:
                if file := file_provider(behavior.notes_model_url, behavior.notes_model):
                    return file, ""
            except ProviderError as exc:
                return None, in_words(exc)
            local = find_model(behavior.notes_model_url, behavior.notes_model)
            if local:
                return LocalProvider(local), ""
            return None, (
                "This meeting is private, so Talkies won't send it to Claude Code or Codex. "
                "Run Ollama or LM Studio to chat about it on this computer"
            )
        provider = self._notes_provider()
        if provider is not None:
            return provider, ""
        if behavior.notes_provider in CLI_PROVIDERS:
            return None, (
                "The CLI chosen for meeting notes isn't installed. Choose another in "
                f"{settings_page()} to chat about meetings"
            )
        return None, (
            "To chat about a meeting, run Ollama or LM Studio, or choose Claude Code or Codex "
            f"for meeting notes in {settings_page()}"
        )

    def chat_thread(
        self, *, transcript_id: int | None = None, started_at: str | None = None
    ) -> dict[str, Any]:
        """A meeting's chat as the window shows it, and who would answer the next question."""

        target = self._chat_target(transcript_id, started_at)
        private = self._chat_private(target)
        provider, why = self._chat_provider(private)
        thread_id = self._chat_thread_id(target)
        thread = self.chats.load(thread_id) if thread_id else None
        lock = self._chat_locks.get(thread_id or "")
        cloud = bool(provider and provider.cloud)
        return {
            "ok": True,
            "thread": thread.public() if thread else None,
            "busy": bool(lock and lock.locked()),
            "private": private,
            "model": provider.describe() if provider else None,
            "unavailable": why,
            "consent": (
                provider.chat_consent  # type: ignore[union-attr]
                if cloud and provider and not self.chats.consented(provider.id)
                else ""
            ),
            "provider": provider.id if provider else "",
            "history_note": provider.history_note if cloud else "",  # type: ignore[union-attr]
            **(
                {"transcript_id": int(target["id"])}
                if isinstance(target, dict)
                else {"started_at": target.started_at.isoformat()}
            ),
        }

    def chat_turn(
        self,
        question: str = "",
        *,
        preset: str | None = None,
        transcript_id: int | None = None,
        started_at: str | None = None,
        consent: str = "",
    ) -> dict[str, Any]:
        """Ask the meeting's chat a question (typed, or a starter such as Catch me up) and wait
        for the answer. A CLI's first use for chat asks for consent first (``needs_consent``);
        ``consent`` is the provider the user agreed to, which must be the one that answers."""

        shown, asked = meeting_chat.question_text(str(question or ""), preset or None)
        target = self._chat_target(transcript_id, started_at)
        private = self._chat_private(target)
        may_leave = self._notes_may_leave()
        provider, why = self._chat_provider(private)
        if provider is None:
            raise ValueError(why)
        if provider.cloud and not self.chats.consented(provider.id):
            if consent != provider.id:  # none, or agreed to another CLI than answers now
                return {
                    "ok": True,
                    "needs_consent": True,
                    "consent": provider.chat_consent,  # type: ignore[attr-defined]
                    "provider": provider.id,
                    "model": provider.describe(),
                    **(
                        {"transcript_id": int(target["id"])}
                        if isinstance(target, dict)
                        else {"started_at": target.started_at.isoformat()}
                    ),
                }
            self.chats.consent(provider.id)
        thread_id = self._chat_thread_id(target, create=True)
        assert thread_id is not None
        lock = self._chat_locks.setdefault(thread_id, threading.Lock())
        if not lock.acquire(blocking=False):
            raise RuntimeError("Still answering the last question: wait, or press Cancel")
        try:
            thread = self.chats.load(thread_id)
            if thread is None:  # cleared while this question waited for the last one
                raise ValueError("This chat was just cleared: ask again")
            self._chat_stopped.discard(thread_id)
            asking = thread.add("you", shown, pending=True, **({"asked": asked} if preset else {}))
            self.chats.save(thread)
            clock = time.monotonic()
            try:
                reply = self._chat_reply(thread, target, provider, asked, may_leave)
                if thread_id in self._chat_stopped:
                    raise ProviderError("Stopped")
            except Exception as exc:
                stopped = thread_id in self._chat_stopped
                asking.pop("pending", None)
                asking["failed"] = True
                # A resumed session may have seen the question: the next turn says to drop it.
                thread.abandoned = bool(thread.session_id) or thread.abandoned
                if stopped:
                    thread.add("event", "Stopped.")
                else:
                    thread.add("event", f"Couldn't answer: {exc}", error=True)
                self.chats.save(thread)
                if stopped:
                    return {"ok": True, "stopped": True, "thread": thread.public()}
                if isinstance(exc, (ValueError, RuntimeError, OSError)):
                    raise
                raise RuntimeError(str(exc)) from exc
            seconds = round(time.monotonic() - clock, 1)
            asking.pop("pending", None)
            thread.abandoned = False
            by = provider.name if not provider.cloud else getattr(provider, "program", "")
            thread.add("assistant", reply, by=by, seconds=seconds)
            self.chats.save(thread)
            return {"ok": True, "thread": thread.public(), "answer": reply, "seconds": seconds}
        finally:
            self._chat_stopped.discard(thread_id)
            lock.release()

    def _chat_reply(
        self,
        thread: meeting_chat.Thread,
        target: ActiveRecording | dict[str, Any],
        provider: Provider,
        asked: str,
        may_leave: Callable[[], None],
    ) -> str:
        """The answer to ``asked``, from the session ``thread`` holds with ``provider`` (resumed
        with what is new), or a new one. Updates what the thread says was sent."""

        view = self._chat_view(target)
        answered = any(m["role"] == "assistant" for m in thread.messages)
        switched = answered and thread.provider and thread.provider != provider.id
        if not provider.cloud:
            if switched:
                thread.add("event", f"Now answered by {provider.name} on this computer.")
            prompt, history = meeting_chat.local_turn(
                thread, view, asked, window_chars=provider.window_chars
            )
            reply = self._chat_local(
                thread.id,
                lambda: provider.converse(  # type: ignore[attr-defined]
                    meeting_chat.SYSTEM_PROMPT, prompt, history=history, timeout=CHAT_TIMEOUT
                ),
            )
            thread.provider, thread.session_id, thread.abandoned = provider.id, "", False
            return str(reply).strip()
        program = getattr(provider, "program", provider.name)
        if switched:
            thread.add(
                "event",
                f"Now answered by {program}, which was sent the whole transcript and this chat.",
            )
        folder = self.chats.folder(thread.id)

        def started(session: str) -> None:
            if not any(kept["id"] == session for kept in thread.sessions):
                thread.sessions.append({"provider": provider.id, "id": session})
                self.chats.save(thread)

        def ask(resume: bool) -> tuple[str, str, meeting_chat.Turn]:
            turn = meeting_chat.build_turn(
                thread,
                view,
                asked,
                resume=resume,
                max_chars=provider.window_chars,
                recap="" if resume else meeting_chat.recap(thread),
            )
            reply, session = provider.converse(  # type: ignore[attr-defined]
                meeting_chat.SYSTEM_PROMPT,
                turn.prompt,
                session_id=thread.session_id if resume else None,
                folder=folder,
                timeout=CHAT_TIMEOUT,
                gate=outbound.about(
                    self._chat_gate(target, thread.id, may_leave),
                    "chat",
                    items=[_left_item(target)],
                ),
                started=started,
            )
            return reply, session, turn

        resume = thread.provider == provider.id and bool(thread.session_id)
        try:
            try:
                reply, session, turn = ask(resume)
            except SessionMissing:
                thread.add(
                    "event",
                    f"{program} no longer had this chat's session, so Talkies started a new one "
                    "and sent it the whole transcript again.",
                )
                thread.session_id = ""
                reply, session, turn = ask(False)
        except ProviderError:
            if self._chat_private(target, thread.id):
                raise ValueError(PRIVATE_REFUSAL) from None  # stopped: made private
            may_leave()  # or stopped by that change
            raise
        started(session)
        thread.provider, thread.session_id = provider.id, session
        thread.sent_until, thread.sent_text = turn.sent_until, turn.sent_text
        thread.sent_lines = turn.sent_lines
        thread.sent_notes, thread.names = turn.sent_notes, turn.names
        return reply

    def _chat_local(self, thread_id: str, work: Callable[[], str]) -> str:
        """A local model's answer, which Cancel can stop: its request has no process to kill,
        so the turn stops waiting for it (and what it writes is dropped)."""

        done = threading.Event()
        stop = threading.Event()
        box: dict[str, Any] = {}

        def run() -> None:
            try:
                box["reply"] = work()
            except BaseException as exc:  # noqa: BLE001 - handed to the turn
                box["error"] = exc
            finally:
                done.set()

        with self._privacy_lock:
            if thread_id in self._chat_stopped:
                raise ProviderError("Stopped")
            self._chat_runs[thread_id] = stop.set
        try:
            threading.Thread(target=run, name="talkies-chat-local", daemon=True).start()
            while not done.wait(0.1):
                if stop.is_set():
                    raise ProviderError("Stopped")
        finally:
            with self._privacy_lock:
                if self._chat_runs.get(thread_id) == stop.set:
                    del self._chat_runs[thread_id]
        if "error" in box:
            raise box["error"]
        return str(box.get("reply") or "")

    def _chat_gate(
        self,
        target: ActiveRecording | dict[str, Any],
        thread_id: str,
        may_leave: Callable[[], None],
    ) -> Callable[[Callable[[], None]], Callable[[], None]]:
        """As _send_gate, for a chat: the meeting is checked (still not private or discarded) as
        the CLI is handed the prompt, and the run's kill kept, for Private and for Cancel, until
        it ends."""

        def gate(kill: Callable[[], None]) -> Callable[[], None]:
            meeting_id = None if isinstance(target, ActiveRecording) else int(target["id"])
            with self._privacy_lock:
                may_leave()
                if thread_id in self._chat_stopped:
                    raise ValueError("Stopped")
                if thread_id in self._private_chats:  # made private (live, or once saved)
                    raise ValueError(PRIVATE_REFUSAL)
                if isinstance(target, ActiveRecording) and target.private:
                    raise ValueError(PRIVATE_REFUSAL)
                # Asked while it was recorded, the meeting may be in History by now.
                saved = target.transcript_id if meeting_id is None else meeting_id
                if saved is not None:
                    if saved in self._deleting:
                        raise ValueError("The meeting is being deleted or redacted")
                    current = self.store.get(saved)
                    if current is None or current.get("status") == "cancelled":
                        raise ValueError("The meeting was discarded meanwhile")
                    source_revision = (
                        earlier_text.metadata_of(target).get("redacted")
                        if isinstance(target, dict)
                        else None
                    )
                    if source_revision != earlier_text.metadata_of(current).get("redacted"):
                        raise ValueError(
                            "Words were removed from this meeting. "
                            "Ask again from its current transcript"
                        )
                    if is_private(current):
                        raise ValueError(PRIVATE_REFUSAL)
                if meeting_id is None:
                    self._live_sending.add(kill)
                else:
                    self._sending.setdefault(meeting_id, set()).add(kill)
                self._chat_runs[thread_id] = kill

            def release() -> None:
                with self._privacy_lock:
                    self._live_sending.discard(kill)
                    if meeting_id is not None and meeting_id in self._sending:
                        self._sending[meeting_id].discard(kill)
                        if not self._sending[meeting_id]:
                            del self._sending[meeting_id]
                    if self._chat_runs.get(thread_id) is kill:
                        del self._chat_runs[thread_id]

            return release

        return gate

    def chat_cancel(
        self, *, transcript_id: int | None = None, started_at: str | None = None
    ) -> dict[str, Any]:
        """Stop the answer being written in a meeting's chat."""

        target = self._chat_target(transcript_id, started_at, discarded=True)
        thread_id = self._chat_thread_id(target)
        if not thread_id:
            return {"ok": True, "stopped": False}
        lock = self._chat_locks.get(thread_id)
        if lock is None or not lock.locked():
            return {"ok": True, "stopped": False}
        with self._privacy_lock:
            self._chat_stopped.add(thread_id)
            kill = self._chat_runs.get(thread_id)
        if kill is not None:
            kill()
        return {"ok": True, "stopped": True}

    def chat_clear(
        self,
        *,
        transcript_id: int | None = None,
        started_at: str | None = None,
        previous_only: bool = False,
    ) -> dict[str, Any]:
        """Delete a meeting's chat: its messages, and the session the CLI kept of it."""

        target = self._chat_target(transcript_id, started_at, discarded=True)
        thread_id = self._chat_thread_id(target)
        pending = (
            []
            if isinstance(target, ActiveRecording)
            else list(earlier_text.metadata_of(target).get("redaction_chats") or [])
        )
        left, cleared = [], False
        for previous in pending:
            try:
                providers = self._drop_chat(previous)
                left.extend(providers)
                cleared = True
                if providers:
                    continue
                self.store.rework_metadata(
                    int(target["id"]),
                    lambda about, previous=previous: {
                        "redaction_chats": [
                            one for one in about.get("redaction_chats", []) if one != previous
                        ]
                    },
                )
            except (RuntimeError, OSError, ValueError):
                left.append("Local chat")
        if previous_only or not thread_id:
            return {"ok": True, "cleared": cleared, **({"kept": sorted(set(left))} if left else {})}

        def unlink() -> None:
            if isinstance(target, ActiveRecording):
                target.chat_thread = None
                self._write_sidecar(target)
            else:
                self.store.update_metadata(int(target["id"]), {}, drop=("chat_thread",))

        kept = sorted(set([*left, *self._drop_chat(thread_id, unlink)]))
        return {"ok": True, "cleared": True, **({"kept": kept} if kept else {})}

    def _drop_chat(self, thread_id: str, unlink: Callable[[], None] | None = None) -> list[str]:
        """Stop a thread's turn, wait for it, then delete the thread and the CLIs' copies of it
        (``unlink`` first takes it off its meeting); the CLIs that still have one."""

        lock = self._chat_locks.setdefault(thread_id, threading.Lock())
        with self._privacy_lock:
            self._chat_stopped.add(thread_id)
            kill = self._chat_runs.get(thread_id)
        if kill is not None:
            kill()
        if not lock.acquire(timeout=15):
            raise RuntimeError("Couldn't stop the answer being written: clear the chat again")
        try:
            if unlink is not None:
                unlink()
            return self._forget_chat(thread_id)
        finally:
            self._chat_stopped.discard(thread_id)
            self._private_chats.discard(thread_id)
            lock.release()
            self._chat_locks.pop(thread_id, None)

    def chat_copy(
        self, index: int, *, transcript_id: int | None = None, started_at: str | None = None
    ) -> dict[str, Any]:
        """Put one answer from a meeting's chat on the clipboard."""

        target = self._chat_target(transcript_id, started_at)
        thread_id = self._chat_thread_id(target)
        thread = self.chats.load(thread_id) if thread_id else None
        messages = thread.messages if thread else []
        if not 0 <= index < len(messages) or messages[index]["role"] != "assistant":
            raise ValueError("That answer is no longer in the chat")
        text = str(messages[index]["text"])
        if IS_MACOS and self._chat_private(target):
            # As a private meeting's transcript: on this Mac alone (copy_transcript).
            if not macos_pasteboard.copy_this_mac_only(text):
                raise ValueError("Couldn't copy this private meeting's answer on this Mac alone")
        else:
            self.injector.inject(text, paste=False)
        return {"ok": True, "delivery": "clipboard"}

    def _forget_chat(self, thread_id: str) -> list[str]:
        """Delete a thread, and each session a CLI kept of it; the CLIs that still have one."""

        thread = self.chats.load(thread_id)
        sessions = [
            {**session, "thread": thread_id} for session in (thread.sessions if thread else [])
        ]
        # Sessions an earlier clear couldn't delete are tried again now.
        sessions += self.chats.leftovers()
        kept: list[str] = []
        left: list[dict[str, str]] = []
        for session in sessions:
            provider_id = session.get("provider", "")
            if provider_id not in CLI_PROVIDERS:
                continue
            cls, command = CLI_PROVIDERS[provider_id]
            provider = cls(find_cli(command) or command)
            try:
                folder = self.chats.sessions / str(session.get("thread") or "")
                gone = provider.forget_session(str(session.get("id") or ""), folder)
            except Exception:
                LOG.exception("Deleting a chat's %s session failed", provider_id)
                gone = False
            if not gone:
                left.append(session)
                if session.get("thread") == thread_id and provider.program not in kept:
                    kept.append(provider.program)
        self.chats.keep_leftovers(left)
        # A folder stays while a CLI still keeps a session by it, to find it again.
        waiting = {str(session.get("thread")) for session in left}
        self.chats.delete(thread_id, keep_folder=thread_id in waiting)
        for earlier in {str(s.get("thread")) for s in sessions} - waiting - {thread_id}:
            self.chats.delete_folder(earlier)
        return kept

    def copy_live(self, request: dict[str, Any]) -> dict[str, Any]:
        """The live panel's Copy: the meeting or note being recorded, as the window shows it,
        on the clipboard as plain text with the speakers' names (live.copy_text). All of it so
        far, its last ``minutes``, or the one line from ``start`` to ``end``."""

        active = self.active
        if active is None or active.mode not in SHAREABLE_MODES:
            raise ValueError("Nothing is being recorded now")
        if not _same_recording(active, request):
            raise ValueError("That meeting has ended: nothing copied")
        shown = self.live_transcript()
        minutes = request.get("minutes")
        span = None
        if request.get("start") is not None and request.get("end") is not None:
            span = (float(request["start"]), float(request["end"]))
        text = copy_text(
            shown.get("segments") or [],
            shown.get("voices"),
            minutes=float(minutes) if minutes not in (None, "") else None,
            span=span,
        )
        if not text.strip():
            raise ValueError("Nothing transcribed yet" if span is None else "That line is gone")
        if IS_MACOS and active.private:
            # As a private meeting's saved transcript (copy_transcript): on this Mac alone.
            if not macos_pasteboard.copy_this_mac_only(text):
                raise ValueError("Couldn't copy this private meeting on this Mac alone")
        else:
            self.injector.inject(text, paste=False)
        return {"ok": True, "delivery": "clipboard", "chars": len(text)}

    def copy_transcript(self, transcript_id: int, what: str = "text") -> dict[str, Any]:
        """Put a transcript, a meeting's written notes (``what="notes"``), what the user noted
        in it (``what="mine"``), a dictation's shadow version (``what="shadow"``), the version left
        after looking it over (``what="looked"``) or a voice note's shape (``what="shape:list"``)
        on the clipboard."""

        item = self.store.get(transcript_id)
        if what in {"notes", "mine"}:
            metadata = json.loads(item["metadata_json"] or "{}") if item else {}
            # The write-up alone: notes copied are notes for other people, and what the user typed
            # for themselves during the call (typed.py) is copied only when that is asked for.
            text = str(metadata.get("summary" if what == "notes" else "notes") or "").strip()
            if not text:
                raise ValueError(
                    "This meeting has no notes written up"
                    if what == "notes"
                    else "You took no notes in this meeting"
                )
        elif what == "shadow":
            metadata = json.loads(item["metadata_json"] or "{}") if item else {}
            record = metadata.get("shadow") if isinstance(metadata.get("shadow"), dict) else {}
            text = record.get("text") if isinstance(record.get("text"), str) else ""
            if not text.strip():
                raise ValueError("This dictation has no shadow version")
        elif what == "looked":
            text = used(item)
        elif what.startswith("shape:"):
            text = shapes.text_of(item, what.removeprefix("shape:"))
        else:
            if not item or not str(item["text"]):
                raise ValueError("Transcript is unavailable or empty")
            text = str(item["text"])
        self._copy(item, text)
        if what == "text" and item and earlier_text.delivery_failed(item):
            finishing.note_on_row(
                self.store.copied_delivery, transcript_id, datetime.now().astimezone().isoformat()
            )
        return {"ok": True, "transcript_id": transcript_id, "delivery": "clipboard"}

    def _copy(self, item: dict[str, Any] | None, text: str) -> None:
        """Put the text of an item of History on the clipboard, a private one's on this Mac alone:
        through pbcopy, Universal Clipboard would offer it to the user's other devices."""

        if not (IS_MACOS and item is not None and is_private(item)):
            self.injector.inject(text, paste=False)
        elif not macos_pasteboard.copy_this_mac_only(text):
            what = {"meeting": "meeting", "note": "voice note"}.get(str(item["mode"]), "dictation")
            raise ValueError(f"Couldn't copy this private {what} on this Mac alone")

    def _watch_edits(
        self,
        pasted: str,
        transcript_id: int,
        app: str | None,
        target: str | None,
        *,
        said: str | None = None,
    ) -> None:
        """Watch the field a dictation went into for fixes (field_watch.py), in the background; the
        previous watch looks once more and ends. ``said``: the words of it that were dictated,
        when the rest was copied: a change to that is no fix."""

        self._edit_watch.set()
        self.dictionary_offers.after_dictation()
        if not self.config.behavior.learn_from_edits or not pasted.strip():
            return
        stop = threading.Event()
        source = self._begin_learning(transcript_id, stop=stop)
        if source is None:
            return
        self._edit_watch = stop
        token = self._watch_token

        def found(region: str) -> None:
            # Turned off since: what the field holds now is not looked at, let alone kept.
            if token == self._watch_token and self.config.behavior.learn_from_edits:
                self._learn_from_edit(pasted, region, transcript_id, app, said=said, _source=source)

        def work() -> None:
            try:
                ended = watch_field(target, pasted, found, stop)
                # So that learning nothing can be told from seeing nothing. Never the words.
                LOG.info("Watched for a fix: %s", ended)
            except Exception as exc:  # noqa: BLE001 - learning is optional
                # Said in the log (the kind of failure, never the field's text): a watch that
                # fails every time otherwise looks like one that found nothing.
                LOG.warning("Watching for fixes failed: %s", type(exc).__name__)
            finally:
                self._end_learning(transcript_id, source[0])

        threading.Thread(target=work, name="talkies-edits", daemon=True).start()

    def _begin_learning(
        self, transcript_id: int, *, stop: threading.Event | None = None
    ) -> tuple[threading.Event, str] | None:
        """Register a source before reading a field or parsing a correction."""

        with self._learned_lock:
            row = self.store.get(transcript_id)
            if row is None or row.get("status") == "cancelled" or transcript_id in self._deleting:
                return None
            cancelled = threading.Event()
            self._learning_sources.setdefault(transcript_id, {})[cancelled] = stop
            return cancelled, str(row.get("created_at", ""))

    def _learning_valid_locked(
        self, transcript_id: int, source: tuple[threading.Event, str]
    ) -> bool:
        row = self.store.get(transcript_id)
        return bool(
            not source[0].is_set()
            and row is not None
            and row.get("status") != "cancelled"
            and str(row.get("created_at", "")) == source[1]
            and transcript_id not in self._deleting
        )

    def _end_learning(self, transcript_id: int, cancelled: threading.Event) -> None:
        with self._learned_lock:
            sources = self._learning_sources.get(transcript_id)
            if sources is not None:
                sources.pop(cancelled, None)
                if not sources:
                    self._learning_sources.pop(transcript_id, None)

    def _forget_learning_locked(self, transcript_id: int) -> None:
        """Under the suggestions lock, revoke callbacks and drop pending offers of a source."""

        if self._typed is not None and self._typed.transcript_id == transcript_id:
            self._typed = None
        if self.second.fix is not None and self.second.fix.transcript_id == transcript_id:
            self.second.fix = None
        if (
            self.second.choice is not None
            and self.second.choice.last.transcript_id == transcript_id
        ):
            self.second.choice = None
        for cancelled, stop in self._learning_sources.pop(transcript_id, {}).items():
            cancelled.set()
            if stop is not None:
                stop.set()
        kept = [item for item in self._learned if item["transcript_id"] != transcript_id]
        if len(kept) != len(self._learned):
            self._learned = kept
            self._learned_revision += 1

    def _learn_from_edit(
        self,
        pasted: str,
        region: str,
        transcript_id: int,
        app: str | None,
        *,
        said: str | None = None,
        _source: tuple[threading.Event, str] | None = None,
    ) -> list[dict[str, Any]]:
        source = _source if _source is not None else self._begin_learning(transcript_id)
        if source is None or source[0].is_set():
            return []
        try:
            return self._offer_edited_words(
                pasted, region, transcript_id, app, said=said, source=source
            )
        finally:
            if _source is None:
                self._end_learning(transcript_id, source[0])

    def _offer_edited_words(
        self,
        pasted: str,
        region: str,
        transcript_id: int,
        app: str | None,
        *,
        said: str | None = None,
        source: tuple[threading.Event, str],
    ) -> list[dict[str, Any]]:
        """Suggestions from a dictation as the user left it in the app; new ones are kept for
        Settings' Dictionary and History, and said in a notification."""

        replacements, lists = self.learns(transcript_id)
        skipped: Counter[str] = Counter()
        pairs = learn_corrections(
            pasted,
            region,
            replacements,
            vocabulary_terms(self.config.transcription.initial_prompt, replacements),
            skipped=skipped,
        )
        if said is not None:
            pairs = [pair for pair in pairs if pair["heard"] in said]
        pairs = modes.offered(pairs, lists)
        wanted = [pair for pair in pairs if not self.unwanted(pair)]
        skipped["not wanted again"] += len(pairs) - len(wanted)
        skipped += Counter()  # without those that are none
        pairs = wanted
        added = []
        with self._learned_lock:
            if not self._learning_valid_locked(transcript_id, source):
                return []
            # A fix changed again meanwhile: only how it is now is offered.
            fixes = {(pair["heard"], pair["written"]) for pair in pairs}
            self._learned = [
                item
                for item in self._learned
                if item["transcript_id"] != transcript_id
                or (item["heard"], item["written"]) in fixes
            ]
            for pair in pairs:
                if not self._offers(pair):
                    item = {**pair, "transcript_id": transcript_id, "app": app}
                    self._learned.append(item)
                    added.append(item)
            del self._learned[:-LEARNED_KEPT]
            if added:
                self._learned_revision += 1
        # Counts and reasons only: what was written in the app is never logged.
        LOG.info(
            "Fixed in the app: %d new suggestion(s)%s",
            len(added),
            "".join(f"; not offered: {why} ({n})" for why, n in sorted(skipped.items())),
        )
        if added:
            # Never the words themselves: a notification can be logged, and is seen by others.
            # Nor the client's list it is for.
            where = f" in {app}" if app else ""
            notify(
                "Add a word to your dictionary?" if lists == ("",) else "Add a word you fixed?",
                f"You fixed a dictation{where}. Talkies › Dictionary can add it, so it’s right "
                "next time.",
            )
        return added

    @staticmethod
    def _ask_about_projects() -> None:
        """Once for each folder with projects dictated about, which only its path is known of."""

        # Not which folder: a notification can be logged, and is seen by others.
        notify(
            "Spell names as your project does?",
            "Talkies can write AuthProvider.tsx when you say it. Talkies › Dictionary asks which "
            "folder’s file names it may use.",
        )

    @staticmethod
    def _tell_of_misspelled() -> None:
        notify(
            "Talkies keeps misspelling some words",
            "Talkies › Dictionary lists them, to add the right spelling in one go.",
        )

    def learns(self, transcript_id: int) -> tuple[dict[str, str], tuple[str, ...]]:
        """The replacements an item is cleaned with, and the dictionaries a word corrected in it
        may be added to (modes.learns)."""

        row = self.store.get(transcript_id) or {}
        kind = str(row.get("mode") or "dictation")
        return modes.learns(earlier_text.metadata_of(row), self.config, kind)

    def learned(self) -> dict[str, Any]:
        with self._learned_lock:
            return {
                "ok": True,
                "suggestions": [dict(item) for item in self._learned],
                "refused": len(self.dictionary_offers.refused_fixes()),
            }

    def unwanted(self, pair: Mapping[str, Any]) -> bool:
        """Whether the user said not to suggest this fix again, for the same dictionaries."""

        fix = [str(pair["heard"]).casefold(), pair["written"], *pair.get("lists", [""])]
        return fix in self.dictionary_offers.refused_fixes()

    def offer_learned_again(self) -> dict[str, Any]:
        """Fixes the user didn't want suggested again may be, the next time they make them."""

        self.dictionary_offers.offer_fixes_again()
        return self.learned()

    def dismiss_learned(
        self, heard: str, written: str, lists: list[str] | None = None, *, never: bool = False
    ) -> dict[str, Any]:
        """A suggestion answered: added to a dictionary, or not wanted. ``lists``: those it was
        offered for; the same word fixed for another client is a suggestion of its own.
        ``never``: nor is it when they make the same fix again; else that is asked about anew."""

        if never and heard and written:
            self.dictionary_offers.refuse_fix(heard, written, [""] if lists is None else lists)
        with self._learned_lock:
            self._learned = [
                item
                for item in self._learned
                if (item["heard"].casefold(), item["written"]) != (heard.casefold(), written)
                or (lists is not None and item.get("lists", [""]) != lists)
            ]
            self._learned_revision += 1
        return self.learned()

    def _offers(self, pair: Mapping[str, Any]) -> bool:
        """Whether the word is among the suggestions, for the same dictionaries: what is right for
        one client is no answer for another."""

        wanted = {**pair, "lists": pair.get("lists", [""])}
        return any(wanted.items() <= {"lists": [""], **item}.items() for item in self._learned)

    def _now_known(self, phrases: Iterable[str], name: str = "") -> None:
        """Words added to the dictionary ``name`` ("": the personal one): no longer suggested for
        the modes that use it."""

        added = {phrase.strip().casefold() for phrase in phrases}
        with self._learned_lock:
            self._learned = [
                item
                for item in self._learned
                if item["heard"].casefold() not in added or name not in item.get("lists", [""])
            ]
            self._learned_revision += 1

    def update_replacement(self, phrase: str, replacement: str | None) -> dict[str, Any]:
        phrase = phrase.strip()
        if not phrase or len(phrase) > 100 or "\n" in phrase:
            raise ValueError("Phrase must be 1–100 characters on one line")
        if replacement is not None and (not replacement.strip() or len(replacement) > 200):
            raise ValueError("Replacement must be 1–200 characters")
        values = dict(self.config.replacements)
        for existing in list(values):
            if existing.casefold() == phrase.casefold():
                values.pop(existing)
        if replacement is not None:
            values[phrase] = replacement.strip()
        save_replacements(values, was=self.config.replacements)
        self.config.replacements = values
        if replacement is not None:
            self._now_known([phrase])
        return {"ok": True, "replacements": values}

    def add_replacements(self, entries: Mapping[str, str], remove: Iterable[str] = ()) -> None:
        """Several words added to the dictionary at once, saved once: all of them or none.
        ``remove``: phrases taken out first (a word whose spelling or forms were changed)."""

        gone = {phrase.casefold() for phrase in remove}
        values = {
            phrase: text
            for phrase, text in self.config.replacements.items()
            if phrase.casefold() not in gone
        }
        for phrase, replacement in entries.items():
            phrase, replacement = phrase.strip(), replacement.strip()
            if not phrase or len(phrase) > 100 or "\n" in phrase:
                raise ValueError("Phrase must be 1–100 characters on one line")
            if not replacement or len(replacement) > 200:
                raise ValueError("Replacement must be 1–200 characters")
            for existing in [kept for kept in values if kept.casefold() == phrase.casefold()]:
                values.pop(existing)
            values[phrase] = replacement
        save_replacements(values, was=self.config.replacements)
        self.config.replacements = values
        self._now_known(entries)

    def change_list(
        self, name: str, entries: Mapping[str, str], remove: Iterable[str] = ()
    ) -> dict[str, str]:
        """Words of one client's dictionary added, changed or taken out, the rest of it as it is.
        What was there for them before, for Undo."""

        words = self.config.dictionaries.get(name)
        if words is None:
            raise ValueError(f"There is no dictionary called {name} any more")
        gone = {phrase.strip().casefold() for phrase in (*entries, *remove)}
        kept = {phrase: text for phrase, text in words.items() if phrase.casefold() not in gone}
        self.modes.dictionary(name, {**kept, **entries})
        self._now_known(entries, name)
        return {phrase: text for phrase, text in words.items() if phrase.casefold() in gone}

    def _vocabulary(
        self, meeting: ActiveRecording | dict[str, Any] | None = None, said: str = ""
    ) -> list[str] | None:
        """The words spelled the user's way (_words_for); None where Settings has that off.

        Not the names on a call that was checked for them by its sound: by the letters alone,
        one guest's name could be put in place of somebody else's that is near it."""

        if not self.config.behavior.spell_vocabulary:
            return None
        return self._words_for(None if self._heard_names(meeting) else meeting, said=said)

    def _heard_names(self, meeting: ActiveRecording | dict[str, Any] | None) -> bool:
        """Whether the model was asked about the names as it transcribed (own_words.py)."""

        if isinstance(meeting, ActiveRecording):
            backend = getattr(meeting.transcriber or self.transcriber, "backend", "")
        else:
            backend = earlier_text.metadata_of(meeting).get("backend") if meeting else ""
        return str(backend).startswith("mlx/")

    def _words_to_hear(self, meeting: ActiveRecording | dict[str, Any] | None = None) -> list[str]:
        """The words to listen for as something is transcribed (own_words.py): those spelled the
        user's way afterwards, none where Settings has that off."""

        chosen = (
            meeting.chosen
            if isinstance(meeting, ActiveRecording)
            else (modes.of_row(earlier_text.metadata_of(meeting), self.config) if meeting else None)
        )
        kind = (
            meeting.mode
            if isinstance(meeting, ActiveRecording)
            else (meeting.get("mode", "dictation") if meeting else "dictation")
        )
        profile = modes.of_recording(chosen, self.config, kind)
        return self._words_for(meeting, profile.replacements) if profile.spell_vocabulary else []

    def _words_for(
        self,
        meeting: ActiveRecording | dict[str, Any] | None = None,
        replacements: dict[str, str] | None = None,
        *,
        said: str = "",
    ) -> list[str]:
        """The user's own words and, for a ``meeting`` (the one being recorded, or its row in
        History), the names of the people on it after them (meeting_words.py).

        Worked out anew each time, and nothing is kept or changed: the calendar may answer a
        moment after the meeting began, and a voice can be named at any time. ``replacements``:
        the dictionary to read, where a mode has its own. ``said``: the words to be spelled, if
        there are any yet; in German only full names count, or "Dauer" would become Bauer."""

        if replacements is None:
            if isinstance(meeting, ActiveRecording) and meeting.mode == "dictation":
                replacements = modes.of_recording(
                    meeting.chosen, self.config, "dictation"
                ).replacements
            else:
                replacements = self.config.replacements
        own = vocabulary_terms(self.config.transcription.initial_prompt, replacements)
        if isinstance(meeting, ActiveRecording):
            calendar = meeting.calendar
            named = meeting.speakers.named() if meeting.speakers is not None else []
        elif isinstance(meeting, Mapping):
            metadata = earlier_text.metadata_of(meeting)
            calendar, voices = metadata.get("calendar"), metadata.get("voices")
            voices = voices.values() if isinstance(voices, dict) else ()
            named = [voice.get("name") for voice in voices if isinstance(voice, dict)]
        else:
            return own
        names = meeting_words.names_on(calendar, named)
        if names and other_languages.german(said):
            names = [name for name in names if " " in name]
        return [*own, *meeting_words.beside(own, names)]

    def set_style(self, category: str, style: str) -> dict[str, Any]:
        """How dictations read in one kind of app, now and in config.toml."""

        if category not in CATEGORIES:
            raise ValueError(f"Not a kind of app: {category}")
        if style not in STYLES:
            raise ValueError(f"Not a style: {style}")
        save_setting("styles", category, style)
        self.config.styles = {**self.config.styles, category: style}
        return {"ok": True, "styles": self.config.styles}

    def set_app_style(self, app: str, style: str | None) -> dict[str, Any]:
        """Give one app a style of its own (the same app in any case), or with None take it
        away, so that it reads like its kind again."""

        app = " ".join(app.split())
        if not app or len(app) > 100:
            raise ValueError("The app's name must be 1–100 characters")
        if style is not None and style not in STYLES:
            raise ValueError(f"Not a style: {style}")
        values = {
            name: saved
            for name, saved in self.config.styles.items()
            if name in CATEGORIES or name.casefold() != app.casefold()
        }
        if style is not None:
            # Some Linux apps are called what a kind is: VS Code's window is "code".
            values[app.capitalize() if app in CATEGORIES else app] = style
        save_styles(values, was=self.config.styles)
        self.config.styles = values
        return {"ok": True, "styles": values}

    def set_option(self, key: str, value: object) -> dict[str, Any]:
        """Turn one of the behaviour switches on or off, now and in config.toml."""

        if key == "notes_provider":
            return self._set_notes_provider(value)
        if key == "edit_provider":
            return self._set_edit_provider(value)
        if key == "shadow_provider":
            return self._set_shadow_provider(value)
        if key == "cleanup_level":
            return self._set_cleanup_level(value)
        if key in {
            "calendar_names",
            "calendar_source",
            "calendar_ics",
            "meeting_brief",
            "meeting_reminder",
        }:
            return self._set_calendar(key, value)
        if key == "reuse_model":
            available = {
                item["value"] for item in speech_model.cached_models(self.config.transcription)
            }
            if not isinstance(value, str) or value not in available:
                raise ValueError(
                    "That local model is no longer available. Choose another model or download it."
                )
            return self._set_speech("model", value, local=True)
        if key in {"language", "model"}:
            return self._set_speech(key, value)
        if key == "meeting_model":
            return self._set_meeting_model(value)
        if key == "microphone":
            return self._set_microphone(value)
        if key in CHOICES or key in NUMBERS or key in TEXTS:
            return self._set_value(key, value)
        if key not in SWITCHES:
            raise ValueError(f"Not a switch: {key}")
        if not isinstance(value, bool):
            raise ValueError("A switch is true or false")
        if key in {"sound_cues", "spoken_cues", "meeting_prompts"} and value and not can_play():
            raise ValueError("No audio player found. Install pw-play, paplay or aplay.")
        section = section_of(key)
        if key == "remember_voices":
            # Serialize the switch with committing a learned profile or a labelled meeting.
            with self._voices_lock:
                save_setting(section, key, value)
                self.config.behavior.remember_voices = value
                if not value:
                    for recording in (self.active, *self._finishing):
                        if recording is not None:
                            recording.known_voices = None
                            if recording.speakers is not None:
                                recording.speakers.stop_recognising()
            return {"ok": True, "key": key, "value": value}
        save_setting(section, key, value)
        setattr(getattr(self.config, section), key, value)
        if key in SPEECH_SETTINGS:
            self._speech_changed()
            return {"ok": True, "key": key, "value": value, "pending": self._speech_pending}
        if key in cleanup.CLEANUP_SWITCHES and self.config.behavior.cleanup_level != cleanup.CUSTOM:
            # One switch changed by itself: the cleanup is the user's own now (Custom), with
            # the other five as the level had them.
            self._save_cleanup_switches()
            save_setting("behavior", "cleanup_level", cleanup.CUSTOM)
            self.config.behavior.cleanup_level = cleanup.CUSTOM
        if key == "never_send" and value:
            outbound.stop_all()  # what is being sent now, too
        if key in {"sound_cues", "spoken_cues"} and value:
            self.speakers.prepare()
        if key == "restore_clipboard":
            self.injector.restore_clipboard = value
        if key == "readable_terminals":
            self.injector.readable_terminals = value
        if key == "search_by_meaning":
            self.meaning.switched(value)
        if key == "search_by_meaning_older":
            self.meaning.older_switched(value)
        if key == "learn_from_edits" and not value:
            self._watch_token += 1  # the watch running now reports nothing more
            self._edit_watch.set()
        if key == "hold_hotkey" and self.hold_hotkey_changed is not None:
            self.hold_hotkey_changed(value)
        if key == "screen_ocr" and value and IS_MACOS:
            # Built now, and macOS asked for Screen Recording (its prompt names Talkies).
            threading.Thread(
                target=screen_ocr.request_permission, name="talkies-ocr", daemon=True
            ).start()
        return {"ok": True, "key": key, "value": value}

    def _only_keeps_here(self, key: str, value: object) -> bool:
        """Whether a change in Settings does nothing but stop something from leaving this
        computer. It is made at once, never refused as busy, and holds for words already spoken
        that haven't left. Every other change waits its turn: one that lets more leave would get
        words said before it (_take_operation)."""

        if not isinstance(value, (bool, str)):
            return False  # no such value: refused as any other
        now = getattr(self.config.behavior, key, None)
        if key == "never_send":
            return value is True
        if key in {"mcp_ask_by_voice", "check_for_updates", "calendar_names"}:
            return value is False
        if key == "calendar_ics":
            return value == ""
        if key in {"edit_provider", "notes_provider"}:
            return now in CLI_PROVIDERS and value in set(PROVIDERS) - set(CLI_PROVIDERS)
        if key == "shadow_provider":
            return now in shadow.CLI_IDS and value in set(SHADOW_PROVIDERS) - set(shadow.CLI_IDS)
        return False

    def _new_letter(self, key: str, value: str) -> str:
        """The letter that with ⌃⌘ pauses (``pause_key``) or goes to an agent (``agent_key``),
        checked and in use; "" for none."""

        if value and not (value.isascii() and value.isalnum()):
            name = "pause key" if key == "pause_key" else "key that goes to an agent"
            raise ValueError(f"The {name} is a letter or a digit")
        if value:
            check_letter(self, value, key)
        setter = getattr(self.hotkeys, f"set_{key}", None)
        if setter is not None:
            setter(value or None)
        return value

    def _set_value(self, key: str, value: object) -> dict[str, Any]:
        """A setting with a value (config.CHOICES, NUMBERS, TEXTS): checked, saved, and used
        from now on."""

        section = section_of(key)
        also: dict[str, object] = {}  # another setting this one changes with it
        if key in CHOICES:
            # Not True for 1 channel, nor 16000.0 written as a float into config.toml.
            if isinstance(value, bool) or value not in CHOICES[key]:
                raise ValueError(f"{key}: one of " + ", ".join(map(str, CHOICES[key])))
            value = CHOICES[key][CHOICES[key].index(value)]
            offered = self.option_choices(key)
            if offered is not None and value not in offered:
                raise ValueError(f"{key}: {value} isn’t available on this computer")
            if key == "device":
                # 16-bit arithmetic is for CUDA: back to Automatic for the CPU.
                moved = replace(self.config.transcription, device=str(value))
                if self.config.transcription.compute_type not in compute_type_choices(moved):
                    also["compute_type"] = "auto"
        elif key in NUMBERS:
            _section, kind, low, high = NUMBERS[key]
            if isinstance(value, bool) or not isinstance(value, int | float):
                raise ValueError(f"{key} is a number")
            if not math.isfinite(value) or not low <= value <= high:
                raise ValueError(f"{key}: from {low:g} to {high:g}")
            if kind is int and value != int(value):
                raise ValueError(f"{key} is a whole number")
            if not low <= value <= high:
                raise ValueError(f"{key}: from {low:g} to {high:g}")
            value = kind(value)
        else:
            if (
                not isinstance(value, str)
                or {"\n", "\r"} & set(value)
                or len(value.strip()) > TEXTS[key]
            ):
                raise ValueError(f"{key}: one line, at most {TEXTS[key]} characters")
            value = value.strip()
            if key == "meeting_timezone" and not valid_zone(value):
                raise ValueError(
                    "Choose a valid meeting time zone, such as America/New_York, "
                    "Asia/Kolkata or UTC. Leave it empty for EST."
                )
            if key == "notes_model_url" and value:
                # As writeup's requests allow: plain HTTP on the loopback interface only.
                if not value.startswith("http://") or not is_loopback(value):
                    raise ValueError(
                        "The notes model must run on this computer: http://127.0.0.1:<port>/v1 "
                        "or http://localhost:<port>/v1"
                    )
                value = value.rstrip("/")
            if key == "system_audio_app":
                value = systap.app_bundle(value)
                if value and not IS_MACOS:  # else every meeting after it would be refused
                    raise ValueError(ONE_APP_ON_A_MAC)
            if key == "always_record":
                value = ", ".join(callwatch.named(value))
            if key == "default_mode":
                value = self.modes.find(value or modes.EVERYDAY).name
            if key == "note_key":
                value = value.lower()
                if value and not (value.isascii() and value.isalnum()):
                    raise ValueError("The voice note key is a letter or a digit")
                setter = getattr(self.hotkeys, "set_note_key", None)
                if setter is not None:
                    setter(value or None)  # raises for a key the Mac's tap can't name
            if key in {"pause_key", "agent_key"}:
                value = self._new_letter(key, value.lower())
            if key in {"command_key", "read_key"} and value:
                others = self.modes.keys(self.config.transform_keys, own=key)
                value = self._transform_key(value, others=others)
            if key == "panel_key":
                value = self.panel.checked_key(value)
        for name, setting in {key: value, **also}.items():
            save_setting(section, name, setting)
            setattr(getattr(self.config, section), name, setting)
        if key in SPEECH_SETTINGS:
            self._speech_changed()
            return {"ok": True, "key": key, "value": value, "pending": self._speech_pending}
        if section == "audio":
            # The recording under way keeps its own; the next one starts with these.
            return {"ok": True, "key": key, "value": value, "pending": self.active is not None}
        if key == "clipboard_restore_delay_ms":
            self.injector.restore_delay_ms = value
        if key == "talk_button" and self.hotkeys:
            self.hotkeys.set_talk_button(value)
        if key in {"command_key", "read_key"}:
            self._apply_transform_keys()
        if key == "correct_key" and self.hotkeys:
            self.hotkeys.set_correct_key(value)
        if key == "panel_key":
            self.panel.apply_key()
        if key == "other_sound":
            self.speakers.restore()  # what a dictation under way did; the next does as chosen
        if key in retention.DAYS.values():
            self._last_audio_prune = float("-inf")  # the service's loop prunes in a moment
        if key == retention.WORDS:
            self._last_words_prune = float("-inf")
        if key == "left_retention_days":
            self._last_left_prune = time.monotonic()  # in an hour: a slip can be put right
        if key == "meeting_detection" and value != "auto":
            # A call waiting to be recorded: now it isn't, unless calendar meetings are
            # recorded and the calendar says this call is one.
            call = self.meeting_watcher.current
            if call is None or not (
                self._records_app(value, call)
                or (value == "calendar" and self._calendar_match(call))
            ):
                self._auto_start_pending = False
        return {"ok": True, "key": key, "value": value}

    def option_choices(self, key: str | None = None) -> Any:
        """The recorders, devices, compute types and ways to transcribe a dictation this computer
        has, of config.CHOICES's (the compute types for the device chosen); with ``key``, that
        one's, or None for a setting whose choices are the same everywhere."""

        if key is not None:
            return self.option_choices().get(key)
        return {
            "recorder": recorder_choices(),
            "device": device_choices(),
            "compute_type": compute_type_choices(self.config.transcription),
            "dictation_text": whole.choices(),
        }

    def _set_speech(self, key: str, value: object, *, local: bool = False) -> dict[str, Any]:
        """The language or speech model from Settings: checked against what is offered here,
        saved, and in use from the next recording. A language the chosen model doesn't know
        puts the model back to Automatic, which finds one that does, until a language it knows
        is chosen again: then it is back, unless the user chose another meanwhile."""

        config = self.config.transcription
        if not isinstance(value, str):
            raise ValueError(f"The {key} is a name")
        nano.keep_parakeet(config)  # before the choice may fetch Nano
        changes: dict[str, str] = {key: value}
        if key == "model":
            changes["local_model"] = speech_model.disk_name(value) if local else ""
        if key == "language":
            now = {name: getattr(config, name) for name in ("model", "meeting_model")}
            chosen = {
                name: was
                for name, (was, put) in self._put_aside.items()
                if put == now[name]  # else config.toml or a download changed it since
            }
            chosen = {**now, **chosen}

            def offers(models: dict[str, str]) -> dict[str, dict[str, Any]]:
                choices = speech_model.language_choices(replace(config, **models))
                return {choice["value"]: choice for choice in choices}

            offered = offers(chosen)
            if value not in offered:
                raise ValueError(f"Not a language Talkies offers here: {value}")
            used = dict(chosen)
            if chosen["model"] != now["model"] and not offered[value]["ready"]:
                here = offers(now)
                if here.get(value, {}).get("ready"):
                    offered, used["model"] = here, now["model"]  # rather than a download
            if offered[value].get("model"):
                used["model"] = offered[value]["model"]  # a Whisper for it already here
            elif not speech_model.model_speaks(
                used["model"], value, native_language_beta=config.native_language_beta
            ):
                used["model"] = "auto"
            if used["meeting_model"] and not speech_model.model_speaks(
                used["meeting_model"], value
            ):
                used["meeting_model"] = ""  # meetings go back to dictation's, which knows it
            changes |= {name: model for name, model in used.items() if model != now[name]}
            self._put_aside = {
                name: (was, used[name]) for name, was in chosen.items() if used[name] != was
            }
        else:
            choices = {choice["value"]: choice for choice in speech_model.model_choices(config)}
            if value not in choices:
                raise ValueError(f"Not a speech model that runs here: {value}")
            if not choices[value]["speaks"]:
                spoken = config.language or ""
                raise ValueError(
                    f"{choices[value]['label']} can’t hear which language is spoken: "
                    "choose a language first"
                    if spoken in {"", AUTO_LANGUAGE}
                    else f"{choices[value]['label']} doesn’t know {languages.name(spoken)}: "
                    "choose another language first"
                )
            self._put_aside.pop("model", None)
        for name, setting in changes.items():
            save_setting("transcription", name, setting)
            setattr(config, name, setting)
        self._speech_changed()
        return {
            "ok": True,
            "key": key,
            "value": value,
            "model": config.model,
            "meeting_model": config.meeting_model,
        }

    def _set_meeting_model(self, value: object) -> dict[str, Any]:
        """The model meetings are transcribed with (Settings, Meetings): "" for dictation's, or
        one Settings offers here. Saved now, used from the next meeting: one recording keeps the
        model it started with."""

        config = self.config.transcription
        if not isinstance(value, str):
            raise ValueError("The meeting model is a name")
        choices = {choice["value"]: choice for choice in speech_model.meeting_model_choices(config)}
        if value not in choices:
            raise ValueError(f"Not a speech model that runs here: {value}")
        if not choices[value]["speaks"]:
            spoken = config.language or ""
            raise ValueError(
                f"{choices[value]['label']} can’t hear which language is spoken: "
                "choose a language first"
                if spoken in {"", AUTO_LANGUAGE}
                else f"{choices[value]['label']} doesn’t know {languages.name(spoken)}: "
                "choose another language first"
            )
        save_setting("transcription", "meeting_model", value)
        config.meeting_model = value
        self._put_aside.pop("meeting_model", None)
        meeting = self.active is not None and self.active.mode == "meeting"
        with self._capture_lock:  # one may be starting, with the model it is about to use
            if self.active is None:
                self._drop_meeting()  # the next meeting makes what it needs
        return {"ok": True, "key": "meeting_model", "value": value, "pending": meeting}

    def _set_microphone(self, value: object) -> dict[str, Any]:
        """The microphone from Settings: Automatic, the system default, or one connected now,
        which stays chosen (sticky) until another is. Used from the next recording."""

        if not isinstance(value, str) or not value.strip() or len(value) > 300:
            raise ValueError("Choose a microphone from the list")
        value = value.strip()
        if value not in {DEFAULT_MICROPHONE, AUTOMATIC_MICROPHONE} and value not in {
            device["value"] for device in input_devices()
        }:
            raise ValueError(f"{value} isn’t connected")
        save_setting("audio", "microphone", value)
        self.config.audio.microphone = value
        if value == AUTOMATIC_MICROPHONE:
            self._automatic = None  # looked at afresh for the next recording
        return {"ok": True, "key": "microphone", "value": value}

    def speech_settings(self) -> dict[str, Any]:
        """Settings' Language, Speech model and Microphone pickers: the choices here and now
        (the microphones are listed afresh each time), and what is chosen."""

        config = self.config.transcription
        devices = input_devices()
        chosen = self.config.audio.microphone or DEFAULT_MICROPHONE
        picked = self.rank_microphones(devices)  # what Automatic would use, and why
        device = picked["device"]
        return {
            "ok": True,
            "language": config.language or "",
            "languages": speech_model.language_choices(config),
            "model": config.model,
            "models": speech_model.model_choices(config),
            "cached_models": speech_model.cached_models(config),
            "in_use": self._model_name,
            # Settings, Meetings: "" is the same model as dictation.
            "meeting_model": config.meeting_model,
            "meeting_models": speech_model.meeting_model_choices(config),
            "meeting_notice": self._meeting_notice(),
            "meeting_load_failed": self._meeting_load_failed(),
            # Dictation's is for dictation only (Nano, by name or Automatic's choice).
            "meetings_apart": self._nano_dictation(),
            "meeting_needed": speech_model.disk_name(nano.meetings_model(config))
            if nano.meetings_model(config)
            else None,
            # Chosen during a recording: applied once it ends.
            "pending": self._speech_pending,
            "microphone": chosen,
            # Best for dictation first (audio.rank_microphones), each with its "kind".
            "microphones": [
                {"value": AUTOMATIC_MICROPHONE, "label": "Automatic"},
                {"value": DEFAULT_MICROPHONE, "label": "System default"},
                *devices,
            ],
            "automatic": {
                "value": device["value"] if device else DEFAULT_MICROPHONE,
                "label": device["label"] if device else "System default",
                "reason": picked["reason"],
            },
            # Saved but not connected now: recordings use the system default meanwhile.
            "microphone_missing": chosen not in {DEFAULT_MICROPHONE, AUTOMATIC_MICROPHONE}
            and chosen not in {device["value"] for device in devices},
        }

    def _set_notes_provider(self, value: object) -> dict[str, Any]:
        """Who writes up meetings (Settings, "Write meeting notes with"). The window asks the
        user to confirm a cloud one first: it sends their meetings to Anthropic or OpenAI."""

        if value not in PROVIDERS:
            raise ValueError("Write up notes with: " + ", ".join(PROVIDERS))
        if value in CLI_PROVIDERS and cli_provider(str(value)) is None:
            raise ValueError(f"{CLI_PROVIDERS[str(value)][1]} isn't installed on this computer")
        was = self.config.behavior.notes_provider
        save_setting("behavior", "notes_provider", str(value))
        self.config.behavior.notes_provider = str(value)
        if was in CLI_PROVIDERS and value not in CLI_PROVIDERS:
            # What a CLI is reading is stopped, and what waits for its turn isn't sent (the gates).
            with self._privacy_lock:
                saved = [cancel for sends in self._sending.values() for cancel in sends]
                for cancel in {*self._live_sending, *saved}:
                    cancel()
        return {"ok": True, "key": "notes_provider", "value": value}

    def _set_edit_provider(self, value: object) -> dict[str, Any]:
        """Who edits text (Settings, "Edit text with"). The window asks the user to confirm a
        cloud one first, saying what it sends to Anthropic or OpenAI."""

        if value not in PROVIDERS:
            raise ValueError("Edit text with: " + ", ".join(PROVIDERS))
        if value in CLI_PROVIDERS and cli_provider(str(value)) is None:
            raise ValueError(f"{CLI_PROVIDERS[str(value)][1]} isn't installed on this computer")
        save_setting("behavior", "edit_provider", str(value))
        self.config.behavior.edit_provider = str(value)
        if value not in CLI_PROVIDERS:
            self._stop_cloud_edits()
        return {"ok": True, "key": "edit_provider", "value": value}

    def _set_shadow_provider(self, value: object) -> dict[str, Any]:
        """Who writes the shadow cleanup (Settings), or "" for none. The window asks the user to
        confirm Claude Code or Codex first: every dictation would go to Anthropic or OpenAI."""

        if value not in SHADOW_PROVIDERS:
            raise ValueError("Shadow cleanup: off, " + ", ".join(SHADOW_PROVIDERS[1:]))
        if value in shadow.CLI_IDS and cli_provider(shadow.CLI_IDS[str(value)]) is None:
            raise ValueError(
                f"{CLI_PROVIDERS[shadow.CLI_IDS[str(value)]][1]} isn't installed on this computer"
            )
        if value == "editor" and (
            shadow.find_llama_server(self.config.behavior.shadow_llama_server) is None
        ):
            raise ValueError("llama-server isn't installed: install llama.cpp first")
        save_setting("behavior", "shadow_provider", str(value))
        self.config.behavior.shadow_provider = str(value)
        if value not in shadow.CLI_IDS:
            self.shadow.only_here()
        if value != "editor":
            self.shadow.stop_if_idle(now=float("inf"))  # llama-server's memory back now
        return {"ok": True, "key": "shadow_provider", "value": value}

    def shadow_stats(self) -> dict[str, Any]:
        """Shadow cleanup this week, as Settings says it: counts, and the worker's state."""

        return {
            "ok": True,
            **self.shadow.snapshot(),
            "days": shadow.STATS_DAYS,
            **shadow.stats(self.store),
        }

    def _set_cleanup_level(self, value: object) -> dict[str, Any]:
        """A cleanup level from Settings: its switches, saved one by one, so a dictation is
        cleaned exactly as those switches clean it (cleanup.py); Custom keeps them as they are."""

        if value not in cleanup.CHOICES:
            raise ValueError("Cleanup: " + ", ".join(cleanup.CHOICES))
        behavior = self.config.behavior
        with self._capture_lock:  # a dictation ending now has all of the old level or the new
            for key, on in cleanup.LEVEL_SWITCHES.get(str(value), {}).items():
                setattr(behavior, key, on)
            behavior.cleanup_level = str(value)
        self._save_cleanup_switches()
        save_setting("behavior", "cleanup_level", str(value))
        return {"ok": True, "key": "cleanup_level", "value": value}

    def _save_cleanup_switches(self) -> None:
        """All six cleanup switches as they are now, written out: a level in config.toml sets
        them without saying each, and Custom must keep what they were."""

        for key in cleanup.CLEANUP_SWITCHES:
            save_setting("behavior", key, bool(getattr(self.config.behavior, key)))

    def update_snippet(
        self, trigger: str, expansion: str | None, *, only_new: bool = False
    ) -> dict[str, Any]:
        """Add, change (same trigger, any case) or remove a snippet, and save it."""

        trigger = " ".join(trigger.split())
        if len(trigger) < 2 or len(trigger) > 60:
            raise ValueError("Say-this must be 2–60 characters")
        if expansion is not None and (not expansion.strip() or len(expansion) > 4000):
            raise ValueError("The text must be 1–4,000 characters")
        if only_new and any(
            existing.casefold() == trigger.casefold() for existing in self.config.snippets
        ):
            raise ValueError("That spoken phrase is already a snippet. Choose another phrase.")
        values = {
            existing: text
            for existing, text in self.config.snippets.items()
            if existing.casefold() != trigger.casefold()
        }
        if expansion is not None:
            values[trigger] = expansion.strip("\n")
        save_snippets(values, was=self.config.snippets)
        self.config.snippets = values
        return {"ok": True, "snippets": values}

    def _permissions(self) -> dict[str, bool]:
        """macOS's permissions, for the menu and Settings. A talk key that is heard is proof of
        Input Monitoring; macOS's own answer stays "no" until Talkies restarts."""

        granted = _mac_permissions()
        if (
            "input_monitoring" in granted
            and self.hotkeys
            and self.hotkeys.running
            and getattr(self.hotkeys, "tap_state", "working") in {"working", "partly"}
        ):
            granted["input_monitoring"] = True
        if self.first_run.recovery.allowed_since:  # for a permission this process isn't told of
            granted["accessibility"] = True
        if self.first_run.recovery.listening_since:
            granted["input_monitoring"] = True
        return granted

    def _deaf_reason(self, subject: str) -> str:
        """Why no key is heard. Allowed already, it isn't the permission: asking for it again, for
        a "python3.12" somewhere, sent people to System Settings to find it switched on."""

        if self._permissions().get("input_monitoring"):
            return "Talkies isn’t listening to the keys right now. Restart it from its Help page."
        return f"Allow Input Monitoring for {subject} in System Settings, Privacy & Security."

    def hotkey_info(self) -> dict[str, Any]:
        listener = self.hotkeys
        recommendation = listener.recommendation() if listener else None
        if IS_MACOS:
            from .macos import MAC_KEY_LABELS, _permission_subject

            error = getattr(listener, "tap_error", None)
            running = bool(listener and listener.running)
            return {
                "binding": self.config.behavior.hold_key,
                "note_key": self.config.behavior.note_key,
                "pause_key": self.pause_letter(),
                "agent_key": self.agent_letter(),
                "talk_button_reaches_apps": bool(listener and listener.talk_button_reaches_apps),
                "available": running,
                "presets": [
                    {"binding": binding, "label": label}
                    for binding, label in MAC_KEY_LABELS.items()
                ],
                "recommendation": recommendation or "Fn",
                "recommendation_reason": (
                    _mac_hotkey_reason(self.config.behavior.hold_key)
                    if running
                    else error or self._deaf_reason(_permission_subject())
                ),
            }
        info = {
            "binding": self.config.behavior.hold_key,
            "available": bool(listener and listener.running),
            "session": wayland.session_type(),
            "talk_button_reaches_apps": bool(listener and listener.talk_button_reaches_apps),
            "recommendation": recommendation or "Capture your Copilot key",
            "recommendation_reason": "The X11 key map can’t confirm a physical key.",
        }
        if not info["available"]:
            info["recommendation_reason"] = (
                "The hold key is off. " + wayland.hold_key_advice()
                if info["session"] == wayland.WAYLAND
                else "The hold key is off, so Talkies can’t detect a key."
            )
        return info

    def start_hotkey_capture(self) -> dict[str, Any]:
        with self._operation_lock, self._capture_lock:
            if self.active:
                raise RuntimeError("Finish the current recording before changing the hotkey")
            if not self.hotkeys or not self.hotkeys.running:
                raise RuntimeError(
                    "Key detection requires a running hotkey listener"
                    + (
                        " (check Input Monitoring permission)"
                        if IS_MACOS
                        else f" ({wayland.hold_key_advice()})"
                        if wayland.is_wayland()
                        else " (X11 only)"
                    )
                )
            return self.hotkeys.begin_capture()

    def hotkey_capture_status(self) -> dict[str, Any]:
        if not self.hotkeys:
            return {"state": "idle"}
        return self.hotkeys.capture_status()

    def set_hotkey(self, binding: str) -> dict[str, Any]:
        from .hotkeys import TALK_KEY_TAKEN, check_shortcut, normalize_binding

        binding = normalize_binding(binding)
        with self._operation_lock, self._capture_lock:  # one starting would lose its key
            if self.active:
                raise RuntimeError("Finish the current recording before changing the hotkey")
            for name, key in self.modes.keys(self.config.transform_keys).items():
                try:
                    check_shortcut(key, hold_key=binding)
                except ValueError as exc:
                    if str(exc) == TALK_KEY_TAKEN:
                        message = f"{name} uses that key: change its shortcut first"
                        raise ValueError(message) from None
            previous = self.config.behavior.hold_key
            if self.hotkeys:
                self.hotkeys.set_hold_key(binding)
            try:
                save_hold_key(binding)
            except Exception:
                if self.hotkeys:
                    self.hotkeys.set_hold_key(previous)
                raise
            self.config.behavior.hold_key = binding
        return {"ok": True, "binding": binding}

    def _handle_unlocked(self, command: str, request: dict[str, Any]) -> dict[str, Any]:
        if command == "import":
            return importers.handle(
                request, self.config, self.store, self._remove_imported, self.modes.update
            )
        if command == "models":
            return self.models()
        if command == "speech_settings":
            return self.speech_settings()
        if command == "compare_transcript":
            return self.compare_transcript(
                int(request["transcript_id"]), str(request.get("model") or "")
            )
        if command == "analyze_meetings":
            return self.analysis.command(request)
        if command == "notes_model":
            return self.notes_model()
        if command == "shadow_stats":
            return self.shadow_stats()
        if command == "write_up":
            return self.write_up_meeting(
                transcript_id=int(request["transcript_id"])
                if request.get("transcript_id")
                else None,
                template=str(request.get("template") or DEFAULT_TEMPLATE),
                assistant=str(request["assistant"]) if request.get("assistant") else None,
                replace_corrected=request.get("replace") is True,
            )
        if command == "ask_meetings":
            answer = self.ask_meetings(
                str(request.get("question") or ""),
                preview=bool(request.get("preview")),
                folder=request.get("folder"),
            )
            # Only the panel's own: a question asked in the window doesn't change what it pastes.
            return self.panel.keep_answer(answer) if request.get("panel") else answer
        if command == "redact_retry_chat":
            number = request.get("transcript_id")
            if type(number) is not int or number <= 0:
                raise ValueError("Choose a saved meeting")
            return self.chat_clear(transcript_id=number, previous_only=True)
        if command in {"chat_thread", "chat_turn", "chat_cancel", "chat_clear", "chat_copy"}:
            which = {
                "transcript_id": int(request["transcript_id"])
                if request.get("transcript_id") is not None
                else None,
                "started_at": str(request["started_at"]) if request.get("started_at") else None,
            }
            if command == "chat_turn":
                return self.chat_turn(
                    str(request.get("question") or ""),
                    preset=str(request["preset"]) if request.get("preset") else None,
                    consent=str(request.get("consent") or ""),
                    **which,
                )
            if command == "chat_cancel":
                return self.chat_cancel(**which)
            if command == "chat_clear":
                return self.chat_clear(**which)
            if command == "chat_copy":
                return self.chat_copy(int(request.get("index", -1)), **which)
            return self.chat_thread(**which)
        if command == "voices":
            return self.voices(_meeting_id(request))
        if command == "name_voice":
            if request.get("via") == "mcp":
                # Checked and named under the voices lock, so a rename in History can't come
                # between them.
                with self._voices_lock:
                    row = self._voiced_meeting(_meeting_id(request))
                    if refused := self._assistant_refusal(request, row):
                        raise ValueError(refused)
                    voices = json.loads(str(row.get("metadata_json") or "{}")).get("voices")
                    _refuse_a_merge(request, voices)
                    return self.name_voice(
                        str(request.get("voice") or ""),
                        str(request.get("name") or ""),
                        _meeting_id(request),
                    )
            return self.name_voice(
                str(request.get("voice") or ""),
                str(request.get("name") or ""),
                _meeting_id(request),
            )
        if command == "separate_voices":
            return self.separate_voices(_meeting_id(request))
        if command == "add_meeting_note":
            return self.add_meeting_note(
                int(request.get("transcript_id") or 0), str(request.get("text") or ""), request
            )
        if command == "people":
            return self.people()
        if command == "calendar_status":
            return self.calendar_status()
        if command == "calendar_allow":
            return self.allow_calendar()
        if command == "calendar_next":
            if not self.config.behavior.calendar_names:
                raise ValueError("The calendar is off: turn on Settings › Connections first")
            return {"ok": True, "next": self.check_calendar(announce=False)}
        if command == "forget_person":
            return self.forget_person(str(request.get("name") or ""))
        if command == "forget_own_voice":
            return self.forget_own_voice()
        if command == "crm_link":
            return self.crm_link(
                int(request.get("transcript_id") or 0), request.get("crm"), request
            )
        if command in {"send_preview", "send_to"}:
            transcript_id = int(request.get("transcript_id") or 0)
            destination_id = str(request.get("destination") or "")
            if name := request.get("destination_name"):  # from the terminal
                destination_id = destinations.named(str(name)).id
            parts = request.get("parts")
            parts = [str(part) for part in parts] if isinstance(parts, list) else []
            paper = share.paper_asked(request.get("paper"))
            if paper and name:
                paper["name"] = share.name_for(self, self._sendable(transcript_id))
            if command == "send_preview":
                return self.send_preview(transcript_id, destination_id, parts, paper=paper)
            fingerprint = str(request.get("fingerprint") or "")
            return self.send_to(
                transcript_id, destination_id, parts, fingerprint=fingerprint, paper=paper
            )
        if command in {"redact_preview", "redact_transcript"}:
            return redaction.command(self, request)
        if command == "delete_permanently":
            return self.delete_permanently(int(request.get("transcript_id") or 0))
        if command == "again_choices":
            return self.again_choices(int(request["transcript_id"]))
        if command == "put_back_transcript":
            return self.put_back_transcript(
                int(request["transcript_id"]),
                version=str(request.get("version") or ""),
                replace_corrected=request.get("replace_corrected") is True,
                shown=str(request.get("shown") or ""),
            )
        if command == "transform_transcript":
            # Outside the lock: the model may take seconds, and a dictation needn't wait.
            return self.transform_transcript(
                int(request["transcript_id"]), str(request.get("action") or "")
            )
        if command == "set_private":
            return self.set_private(
                bool(request.get("private", True)),
                started_at=str(request["started_at"]) if request.get("started_at") else None,
                transcript_id=int(request["transcript_id"])
                if request.get("transcript_id")
                else None,
            )
        template = str(request["template"]) if request.get("template") else None
        return self.meeting_context(**_context_options(request), template=template)

    def handle(self, request: dict[str, Any]) -> dict[str, Any]:
        """Do what is asked and answer. The end of a recording is answered when its text is saved
        and pasted."""

        answer = self.begin(request)
        return answer() if callable(answer) else answer

    def begin(self, request: dict[str, Any]) -> dict[str, Any] | Callable[[], dict[str, Any]]:
        """The same without that wait, for the talk key, whose next press may come any moment.
        The answer to the end of a recording is then a function, which waits for it. What goes
        wrong is logged and told either way."""

        turn = self._handle(request)
        if not isinstance(turn, turns.Turn):
            return turn
        answer: Future[dict[str, Any]] = Future()

        def finished(turn: turns.Turn) -> None:
            exc = turn.exception()
            if exc is None:
                answer.set_result(turn.result())
                return
            try:
                self._failed(str(request.get("command")), exc, request)
            finally:
                answer.set_result({"ok": False, "error": in_words(exc)})

        turn.add_done_callback(finished)
        return answer.result

    def _handle(self, request: dict[str, Any]) -> turns.Turn | dict[str, Any]:
        command = request.get("command")
        if command == "context":
            return self.probe_context(str(request["pid"]) if request.get("pid") else None)
        if command == "status":
            rows = {"menu": self._menu_rows()} if request.get("menu") else {}
            return {**self.status(), **rows}
        if command == "open_permissions":
            return open_permissions()
        if command == "cut_short":  # the menu's Quit asks first
            return {"ok": True, "cut_short": window_home.cut_short(self)}
        if command in window_home.COMMANDS:
            return window_home.run(self, request)
        if self.first_run.trying_key(request):
            # Setup's talk key step: the keycap on the page answers the press, nothing records.
            return {"ok": False, "error": "Trying the talk key", "trying": True}
        if command == "permission_state":
            # Asked again and again by a page that watches the user allow things.
            if not IS_MACOS:
                return {"ok": True, "permissions": {}}
            from .macos import permission_state

            return {"ok": True, "permissions": permission_state(self.hotkeys)}
        if command == "reset_pill":
            # Settings' Reset: the pill forgets where it was dragged to (a pill that is up moves).
            reset_pill_position()
            return {"ok": True}
        if command == "modes":
            return self.modes.view()
        if command == "preview_modes":
            example = request.get("example")
            if not isinstance(example, str) or len(example) > 1000:
                return {"ok": False, "error": "Use a text sample of at most 1,000 characters"}
            return self.modes.view(example)
        if command == "pick_mode":
            # Outside the lock: picked for the next while the last is still being transcribed.
            try:
                return self.modes.pick(
                    request.get("name"),
                    publish=self._say,
                    again_clears=request.get("source") == "hotkey",
                )
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}
        if command == "live_panel":
            # Control+Command+L (the Mac's event tap): the menu bar app shows or hides its panel.
            return toggle_live_panel(self.dashboard_url)
        if command == "panel":
            return self.panel.toggle()
        if command == "look_over":  # the pill's Look it over
            return self.look.open()
        if command == "copy_live":
            # Read-only, as live_transcript, and wanted while a long meeting is busy too.
            try:
                return self.copy_live(request)
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}
        if command in stepback.COMMANDS:
            # Outside it too: each answers a key the user has a finger on. The paste itself waits
            # its turn below, as every paste does.
            try:
                if command == stepback.PASTE:
                    said = self.stepback.take()
                    if said is None:
                        return {"ok": False, "error": "No dictation to paste yet"}
                    command = "paste_said"
                    # Who asked goes along: a key is answered on the pill, also with "busy".
                    request = {**request, "command": command, "transcript_id": said.id}
                elif command == stepback.LEAVE:
                    self.stepback.leave()
                    return {"ok": True}
                else:
                    return self.stepback.step(1 if command == stepback.BACK else -1)
            except (ValueError, sqlite3.Error) as exc:
                return {"ok": False, "error": in_words(exc)}
        if command == while_talking.DROP:
            # A click on a copy's chip. Outside the lock: refused as busy while the dictation
            # before is transcribed, what the user took out would be pasted all the same.
            copies = getattr(self.active, "copies", None)
            which = str(request.get("copy", ""))
            return {"ok": copies is not None and which.isdigit() and copies.drop(int(which))}
        if command in cues.ACTIONS:
            # As a pause: the moment counts, and nothing else is waited for.
            return cues.go(self, command, publish)
        if command in {"pause", "resume", "toggle_pause"}:
            # Outside the operation lock too: a pause means now, whatever else is under way.
            try:
                with self._capture_lock:
                    if self._has_ended(request.get("recording")):
                        return dict(RECORDING_ENDED)
                    if command == "pause":
                        return pauses.pause(self, publish)
                    if command == "toggle_pause":
                        return pauses.toggle(self, publish, notify)
                    return pauses.resume(self, publish, notify)
            except (ValueError, RuntimeError, OSError) as exc:
                return {"ok": False, "error": in_words(exc)}
        if command == "download_model":
            # Outside the operation lock: it only starts the download's thread.
            if request.get("for") == "meaning":
                started = self.meaning.fetch()
                self.set_option("search_by_meaning", True)
                return {**self.status(), "started": started}
            return self.download_model(meetings=request.get("for") == "meetings")
        if command in update_flow.COMMANDS:
            # Outside the operation lock too: each only starts the updater's own thread.
            return self.updates.handle(request)
        if command == "draft_snapshot":
            return self.draft_snapshot(request.get("started_at"))
        if command == "live_transcript":
            # Read-only, and wanted most while a long meeting is busy being saved.
            since = request.get("since_seconds")
            after = request.get("after_segment")
            return self.live_transcript(
                float(since) if since is not None else None,
                after_segment=int(after) if after is not None else None,
                include_partial=request.get("include_partial") is True,
            )
        # Without an id, an assistant's note for the meeting being recorded: added to its notes.
        # A command of its own, so a daemon from before it refuses it instead of taking it for
        # meeting_notes and replacing the notes with it.
        appending = command == "add_meeting_note" and not request.get("transcript_id")
        if command == "meeting_notes" or appending:
            # A meeting just stopped is still taking notes while it is transcribed.
            target = self._taking_notes(lambda one: one.mode in {"meeting", "note"}, request)
            if target is None:
                return {"ok": False, "error": "Notes are for a meeting or voice note in progress"}
            if not _same_recording(target, request):
                # A window still showing the meeting before: its notes are not this one's.
                return {"ok": False, "error": "That meeting has ended: notes not saved"}
            if refused := self._assistant_refusal(request, target):
                return {"ok": False, "error": refused}
            text = str(request.get("text") or "")
            with self._notes_lock:
                if appending:
                    # Added to what is there (an assistant's note), not in place of it.
                    added, there = notefile.without_pictures(text.strip()), target.notes
                    if not added:
                        return {"ok": False, "error": "There is no note to add"}
                    text = there.rstrip() + ("\n\n" if there.strip() else "") + added
                if len(text) > MEETING_NOTES_CHARS:
                    # Refused, not cut: a cut would drop the newest lines while reporting success.
                    return {
                        "ok": False,
                        "error": f"Notes are limited to {MEETING_NOTES_CHARS:,} characters; "
                        "these were not saved",
                    }
                now = typed.ASSISTANT if appending else self._typed_at(target, request.get("ago"))
                target.note_times = typed.timed(target.notes, target.note_times, text, now)
                target.notes = text
                self._write_sidecar(target)
            return {"ok": True, "chars": len(text)}
        if command == "name_live_voice":
            # A voice on the call named while the meeting records (or is being saved).
            target = self._taking_notes(lambda one: one.speakers is not None, request)
            if target is None:
                return {"ok": False, "error": "No call's voices are being told apart now"}
            if not _same_recording(target, request):
                return {"ok": False, "error": "That meeting has ended: name not saved"}
            if refused := self._assistant_refusal(request, target):
                return {"ok": False, "error": refused}
            voice = str(request.get("voice") or "")
            if not re.fullmatch(r"them-[0-9]+", voice):
                return {"ok": False, "error": f"No speaker {voice} in this meeting"}
            if request.get("via") == "mcp":
                try:
                    named = {key: {"name": name} for key, name in target.speakers.names.items()}
                    _refuse_a_merge(request, named)
                except ValueError as exc:
                    return {"ok": False, "error": in_words(exc)}
            if not target.speakers.name(voice, str(request.get("name") or "")):
                if target.speakers.sealed:
                    return {
                        "ok": False,
                        "error": "The meeting is being saved: name them in History",
                    }
                return {"ok": False, "error": f"No speaker {voice} in this meeting"}
            return {"ok": True, "voice": voice}
        if command in {
            "notes_model",
            "analyze_meetings",
            "shadow_stats",
            "write_up",
            "ask_meetings",
            "chat_thread",
            "chat_turn",
            "chat_cancel",
            "chat_clear",
            "chat_copy",
            "meeting_context",
            "set_private",
            "models",
            "speech_settings",
            "compare_transcript",
            "voices",
            "name_voice",
            "separate_voices",
            "add_meeting_note",
            "people",
            "forget_person",
            "forget_own_voice",
            "transform_transcript",
            "put_back_transcript",
            "again_choices",
            "send_preview",
            "crm_link",
            "send_to",
            "delete_permanently",
            "redact_preview",
            "redact_transcript",
            "redact_retry_chat",
            "calendar_status",
            "calendar_allow",
            "calendar_next",
            "import",
        }:
            # Outside the operation lock: none of these touch a recording, and a write-up or
            # the context is wanted while a long meeting is still being saved.
            try:
                return self._handle_unlocked(command, request)
            except (ValueError, RuntimeError, OSError) as exc:
                return {"ok": False, "error": in_words(exc)}
        # What a page shows as it opens, each list under a lock of its own: a page asks for
        # several at once, and may be opened while a dictation is being written.
        if command == "shared_words":
            try:
                return self.shared_words.command(request)
            except (OSError, ValueError) as exc:
                return {"ok": False, "error": in_words(exc)}
        if command == "recording_inbox":
            try:
                return self.recording_inbox.command(request)
            except (OSError, ValueError) as exc:
                return {"ok": False, "error": in_words(exc)}
        if command == "collection":
            try:
                return collections.command(self, request)
            except (OSError, ValueError, sqlite3.Error) as exc:
                return {"ok": False, "error": in_words(exc)}
        if command == "learned":
            return self.learned()
        if command in {"project_names", "misspelled"} and request.get("do") is None:
            lists = self.project_words if command == "project_names" else self.dictionary_offers
            return lists.command(request)
        if command == "retry_transcript":
            # Outside the operation lock: it can take minutes, and dictation goes on meanwhile.
            # The window that asked shows any failure; the recording and its text are unchanged.
            try:
                return self.retry_transcript(
                    int(request["transcript_id"]),
                    str(request["model"]) if request.get("model") else None,
                    mode=str(request["mode"]) if request.get("mode") else None,
                    as_spoken=request.get("as_spoken") is True,
                    sends_to=str(request.get("sends_to") or ""),
                    replace_corrected=request.get("replace_corrected") is True,
                    shown=str(request.get("shown") or ""),
                )
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": in_words(exc)}
        if command == "set_option" and self._only_keeps_here(
            str(request.get("key", "")), request.get("value")
        ):
            try:
                return self.set_option(str(request["key"]), request.get("value"))
            except (ValueError, RuntimeError, OSError) as exc:
                return {"ok": False, "error": in_words(exc)}
        if command in shapes.COMMANDS:
            # Outside the operation lock: a model may take a minute, and dictation goes on.
            try:
                return self.shapes.handle(request)
            except (KeyError, TypeError, ValueError, RuntimeError, OSError) as exc:
                return {"ok": False, "error": in_words(exc)}
        if command in readback.COMMANDS:
            # Outside the operation lock: Stop means now, whatever else is under way.
            try:
                return self.reader.handle(request)
            except (KeyError, TypeError, ValueError, RuntimeError, OSError) as exc:
                return {"ok": False, "error": in_words(exc)}
        if command in agents.COMMANDS:
            return self.agents.handle(command, request)
        if command in questions.COMMANDS:
            # Outside the operation lock, and at once: an agent asks after its question twice a
            # second, while the answer to it is being transcribed too.
            return self.questions.handle(command, request)
        if command == "cancel_edit":
            # The menu's Cancel Editing: never the recording begun since, nor a question.
            return {"ok": True, "cancelled": "edit" if self.cancel_edit() else ""}
        # One that names its recording is for that recording alone, though it has ended.
        loose = command == "cancel" and not self.active and not request.get("recording")
        if loose and self.cancel_edit():
            # A model editing text holds the operation lock: Cancel reaches it without.
            return {"ok": True, "cancelled": "edit"}
        if loose and self.questions.decline():
            return {"ok": True, "cancelled": "question"}
        if command == "toggle":
            try:
                request_time = float(request.get("request_time", time.monotonic()))
            except (TypeError, ValueError):
                request_time = time.monotonic()
            if request_time <= self._last_toggle_request + TOGGLE_DEBOUNCE_SECONDS:
                self._last_toggle_request = max(self._last_toggle_request, request_time)
                LOG.info("Ignored repeated toggle request")
                return {**self.status(), "ignored": True}
            self._last_toggle_request = request_time
        # Starting and ending a recording waits for no transcription. Command Mode copies the
        # selection as it starts, which must not cross a paste.
        capturing = command in CAPTURE_COMMANDS and not (
            command in {"start", "toggle"} and request.get("mode") == "command" and not self.active
        )
        if capturing:
            self._capture_lock.acquire()
        elif not self._take_operation(command):
            if request.get("source") == "hotkey":
                self._say({"kind": "error", "message": "Talkies is busy", "detail": "Try again"})
            return {"ok": False, "error": BUSY}
        detector, starts = request.get("source") == "detector", False
        try:
            if self._has_ended(request.get("recording")):
                # A time limit, a call that ended or the menu's Stop: about a recording that has
                # ended since.
                return dict(RECORDING_ENDED)
            note = bool(self.active and self.active.mode == "note")
            ends_recording = (
                command in {"stop", "cancel"}
                or (command == "toggle" and self.active)
                or (command == "stop_note" and note)
            )
            if ends_recording and self.active:
                source = request.get("source")
                LOG.info(
                    "Capture stop requested id=%s command=%s source=%s",
                    self.active.capture_id,
                    command,
                    source
                    if source in ("hotkey", "limit", "menu", "dashboard", "auto", "quiet", "return")
                    else "client",
                )
            # Only for a recording it ends: Stop clicked twice, the keys may hold the next one.
            if ends_recording and self.active and request.get("source") != "hotkey":
                self._release_hotkey()
            if (
                command in {"stop", "cancel"}
                and not self.active
                and (request.get("source") == "hotkey" or self._finishing)
            ):
                # The key let go after a start that was refused (no speech model yet, an
                # update): the pill already said why; nothing went wrong. Or Stop clicked twice:
                # what was recorded is being transcribed.
                return {"ok": False, "error": "Nothing is being recorded"}
            if command == "hold_for_update":
                # The installer is about to quit Talkies: agree only when nothing is under way,
                # and from then on refuse new recordings, so none starts in the gap between
                # this answer and the quit (one did, and was cut off).
                with self._capture_lock:
                    if (
                        self.active
                        or self._finishing
                        or self._writing_up
                        or self.analysis.status()["running"]
                        or self._separating
                        or self._retrying
                        or self.files.busy
                        or self.download.running
                        or self.meaning.download.running
                    ):
                        return {"ok": True, "held": False}
                    self._held_until = time.monotonic() + UPDATE_HOLD_SECONDS
                return {"ok": True, "held": True}
            starts = (
                command
                in {
                    "start",
                    "toggle",
                    "record_meeting",
                    "join_meeting",
                    "panel_join",
                    "record_note",
                    "transform",
                }
                and not self.active
            )
            if starts and command == "transform":
                # A transform of the selection records nothing: say which one, and who asked.
                LOG.info(
                    "Transform requested: %s from %s",
                    request.get("name") or "?",
                    request.get("source") or "a client",
                )
            elif starts and not (detector and self.calls.starts.failures):
                # Which key, menu or client began each recording: one began unexplained.
                LOG.info(
                    "Recording requested: %s %s from %s%s",
                    command,
                    request.get("mode", "dictation"),
                    request.get("source") or "a client",
                    ", hands-free" if request.get("hands_free") else "",
                )
            if starts and time.monotonic() < self._held_until:
                doing = "Restarting" if self.restart_requested else "Updating"
                if not detector:  # which tries again by itself, at each look
                    publish(
                        {
                            "kind": "error",
                            "message": f"{doing} Talkies",
                            "detail": "Try again in a moment",
                        }
                    )
                why = "" if self.restart_requested else " for an update"
                return {"ok": False, "error": f"Talkies is restarting{why}"}
            if command in second_key.COMMANDS:
                return self.second.handle(command)
            if command == "start":
                correct = request.get("correct") is True
                if correct and (refused := self.second.refuse()):
                    return refused
                return self.start(
                    str(request.get("mode", "dictation")),
                    hands_free=bool(request.get("hands_free")),
                    transform=str(request["transform"]) if request.get("transform") else None,
                    asked=request.get("asked"),
                    dictation_mode=str(request["dictation_mode"])
                    if request.get("dictation_mode")
                    else None,
                    correct=correct,
                )
            if command == "transform":
                name = str(request.get("name") or "")
                if not request.get("background"):
                    return self.transform_selection(name)
                # From the menu: answered at once, so the socket (and the menu's Cancel
                # Editing) stays free while the model works.
                if find_transform(name, self.config.named_transforms) is None:
                    return {"ok": False, "error": f"No transform called {name}"}
                if self.active:
                    return {"ok": False, "error": f"Already recording a {self.active.mode}"}
                # Cancel reaches it from now on, before it has even read the selection.
                edit = _Edit()
                with self._edit_lock:
                    self._edits.add(edit)
                threading.Thread(
                    target=self._transform_later,
                    args=(name, edit),
                    name="talkies-transform",
                    daemon=True,
                ).start()
                return {"ok": True, "working": True, "transform": name}
            if command == "set_named_transform":
                return self.update_named_transform(
                    str(request.get("name", "")),
                    str(request.get("instruction", "")),
                    key=str(request.get("key") or "") or None,
                    previous=str(request.get("previous") or "") or None,
                    adding=bool(request.get("adding")),
                )
            if command == "set_dictionary":
                entries = request.get("entries")
                return self.modes.dictionary(
                    request.get("name"),
                    [] if entries is None else entries,  # refused: only the next one removes
                    previous=str(request.get("previous") or ""),
                    adding=bool(request.get("adding")),
                    was=request.get("was"),
                )
            if command == "remove_dictionary":
                return self.modes.dictionary(request.get("name"), None, was=request.get("was"))
            if command == "set_mode":
                fields = request.get("fields")
                return self.modes.update(
                    str(request.get("name") or ""),
                    dict(fields) if isinstance(fields, dict) else {},
                    previous=str(request.get("previous") or ""),
                    adding=bool(request.get("adding")),
                    add_kind=str(request.get("add_kind") or ""),
                    remove_kind=str(request.get("remove_kind") or ""),
                )
            if command == "dictate_to_agents":  # Settings' and setup's one choice
                return self.coding.switch(request.get("on") is True)
            if command == "remove_mode":
                return self.modes.update(str(request.get("name") or ""), None)
            if command == "remove_named_transform":
                return self.update_named_transform(str(request.get("name", "")), None)
            if command == "record_meeting":
                response = self.start("meeting")
                self._detected_recording = request.get("source") == "detector"
                call = self.meeting_watcher.current
                if call is not None and response.get("ok"):
                    self.calls.recording(call.app, by_user=not self._detected_recording)
                return response
            if command == "always_record":  # the pill's Always, after "Always record Zoom calls?"
                return self.calls.always_from_now()
            if command == "join_parts":  # a call that dropped and came back, as one meeting
                second = int(request["transcript_id"])
                return self.calls.join(self.calls.part_before(second), second)
            if command == "join_meeting":
                return self.join_meeting(str(request.get("event") or ""))
            if command == "panel_join":
                return self.panel.join(str(request.get("start") or ""))
            if command == "stop":
                ending = self.active
                if ending and request.get("source") == return_key.SOURCE:
                    ending.send = request.get("send") is True
                ended = self._end(at_once=request.get("source") == "limit")
                if ending and self.active is ending:
                    ending.send = None  # it couldn't be stopped: the next way to end it says
                return ended
            if command == return_key.TURN_ON:
                return return_key.turn_on(self, lambda state: publish(state))
            if command == "use_builtin_mic":
                return self.use_builtin_microphone()
            if command == "cancel":
                if request.get("dropped") is True and self.active:
                    self.active.dropped = True
                return self._end(cancelled=True)
            if command == "hands_free":
                return self.set_hands_free()
            if command == "record_note":
                return self.record_note(from_keys=request.get("source") == "hotkey")
            if command == "stop_note":
                # The Voice notes page's Stop and save: never a dictation or meeting it can't see.
                if not note:
                    return {"ok": False, "error": "No voice note is being recorded"}
                return self._end()
            if command == "undo_paste":
                return self.undo_paste()
            if command in {"paste_here", "paste_back"}:
                return self.paste_held(back=command == "paste_back")
            if command == "bring_back":
                return self.bring_back()
            if command == "leave_held":
                return self.leave_held()
            if command == "undo":
                return self.undo_cancel(
                    int(request["transcript_id"]) if request.get("transcript_id") else None
                )
            if command in {"paste_context", "copy_context"}:
                return self.paste_meeting_context(
                    **_context_options(request), paste=command == "paste_context"
                )
            if command == "ask":
                return self.ask_assistant(
                    str(request.get("assistant", "claude")),
                    **_context_options(request, default_preset="catch_up"),
                )
            if command == "paste_last":
                return self.paste_last()
            if command == "paste_said":
                return self.paste_said(
                    int(request["transcript_id"]), or_copy=bool(request.get("or_copy"))
                )
            if command == "copy_last":
                return self.paste_last(paste=False)
            if command == "panel_paste":
                return self.panel.paste(request)
            if command == "look_paste":
                return self.look.paste(request)
            if command == "paste_transcript":
                what = request.get("what")
                return self.copy_transcript(
                    int(request["transcript_id"]),
                    str(what)
                    if what in {"notes", "mine", "shadow", "looked"}
                    or str(what).startswith("shape:")
                    else "text",
                )
            if command == "project_names":
                return self.project_words.command(request)
            if command == "misspelled":
                return self.dictionary_offers.command(request)
            if command == "dismiss_learned":
                if request.get("again") is True:
                    return self.offer_learned_again()
                lists = request.get("lists")
                return self.dismiss_learned(
                    str(request.get("heard", "")),
                    str(request.get("written", "")),
                    lists if isinstance(lists, list) else None,
                    never=request.get("never") is True,
                )
            if command == "set_replacement":
                return self.update_replacement(
                    str(request.get("phrase", "")), str(request.get("replacement", ""))
                )
            if command == "remove_replacement":
                return self.update_replacement(str(request.get("phrase", "")), None)
            if command == "set_app_style":
                style = request.get("style")
                return self.set_app_style(
                    str(request.get("app", "")), None if style is None else str(style)
                )
            if command == "set_style":
                return self.set_style(
                    str(request.get("category", "")), str(request.get("style", ""))
                )
            if command == "set_option":
                return self.set_option(str(request.get("key", "")), request.get("value"))
            if command == "set_snippet":
                return self.update_snippet(
                    str(request.get("trigger", "")),
                    str(request.get("expansion", "")),
                    only_new=request.get("only_new") is True,
                )
            if command == "remove_snippet":
                return self.update_snippet(str(request.get("trigger", "")), None)
            if command == "set_transform":
                return self.update_transform(
                    str(request.get("app", "")), str(request.get("instruction", ""))
                )
            if command == "remove_transform":
                return self.update_transform(str(request.get("app", "")), None)
            if command == "toggle":
                mode = str(request.get("mode", "dictation"))
                # A toggled recording runs until the next toggle: hands-free.
                return self._end() if self.active else self.start(mode, hands_free=True)
            if command == "shutdown":
                return {"ok": True, "shutdown": True}
            return {"ok": False, "error": f"Unknown command: {command}"}
        except Exception as exc:
            return self._failed(
                command,
                exc,
                request,
                starting=starts and command != "transform" and self.active is None,
                again=detector or request.get("source") == "limit",
            )
        finally:
            if capturing:
                self._capture_lock.release()
            else:
                self._operator = None
                self._operation_lock.release()

    def _failed(
        self,
        command: str,
        exc: BaseException,
        request: dict[str, Any],
        *,
        starting: bool = False,
        again: bool = False,
    ) -> dict[str, Any]:
        """What a request that went wrong is answered with, once it is logged and the user told.
        ``starting``: no recording began, which the pill says too, for somebody who has
        notifications off. ``again``: detection asked, or a dictation's time limit, and will ask
        again until it works."""

        if isinstance(exc, RuntimeError) and str(exc).startswith("Already recording"):
            # A second start while something records (a menu, a shortcut): not a fault.
            LOG.info("Request refused: %s (%s)", command, exc)
            if request.get("source") == "hotkey":  # nobody else would tell the user
                self._say_now({"kind": "info", "message": str(exc)})
            return {"ok": False, "error": str(exc)}
        checked = {"set_option", "set_mode", "remove_mode", "dictate_to_agents"}
        if command in checked and isinstance(exc, ValueError):
            # A value Settings checks and refuses (out of range, not on this computer): the
            # window shows why; nothing went wrong in the service.
            LOG.info("Setting refused: %s", exc)
            return {"ok": False, "error": str(exc)}
        if isinstance(exc, (outbound.Blocked, SendingOff)):
            # "Never send anything" is on, or it couldn't be recorded: said, not a fault.
            LOG.info("Nothing sent: %s (%s)", command, exc)
            self._say_now({"kind": "quiet", "message": "Nothing sent", "detail": str(exc)})
            return {"ok": False, "error": str(exc)}
        if isinstance(exc, RecordingSavedError):
            return {"ok": False, "error": str(exc)}
        if isinstance(exc, NothingRecorded):
            # A key tapped: the pill has said so (finishing.say_nothing_came), and it is no fault.
            LOG.info("Nothing recorded: %s", command)
            return {"ok": False, "error": str(exc)}
        if again:
            limit = request.get("source") == "limit"
            new = self._limit_stops.failed(exc) if limit else self.calls.failed(command, exc)
            if not new:  # told already; who asked logs a line
                return {"ok": False, "error": str(exc)}
        LOG.error("Request failed: %s", command, exc_info=exc)
        title = getattr(exc, "title", "Something went wrong")  # mic.MicrophoneRefused has one
        text, detail = in_words(exc), getattr(exc, "pill", "")
        said = text
        if disk_full(exc):
            title, text = "The disk is full", "Make room on it, then try again."
            detail = detail or DISK_FULL
        notify(title, text, urgency="critical")
        if starting:
            self._say({"kind": "error", "message": "Can’t record", "detail": detail})
        return {"ok": False, "error": said}


def _or_without(what: str, do: Callable[[], Any], instead: Any = None) -> Any:
    """Something a recording can do without: when it fails, the log says so and the rest goes on
    with ``instead``."""

    try:
        return do()
    except Exception:  # noqa: BLE001 - whatever it is, the sound matters more
        LOG.exception("Went wrong, and left out: %s", what)
        return instead


def _in_short(error: object) -> str:
    """An error as one line of the log: ffmpeg's can be a page."""

    words = " ".join(str(error or "").split())
    return words if len(words) <= 160 else words[:159] + "…"


def show_window(page: str, dashboard_url: str | None) -> None:
    """Bring the Talkies window forward on ``page``, from the service, without waiting."""

    def show() -> None:
        try:
            if IS_MACOS:
                from .macos_app import post_show_window

                post_show_window(page)
            elif dashboard_url:
                from . import gnome_window

                gnome_window.show(dashboard_url, page)
        except Exception:  # noqa: BLE001 - the pill has said it; the window is a courtesy
            LOG.warning("Couldn't open the window on %s", page, exc_info=True)

    threading.Thread(target=show, name="talkies-show-window", daemon=True).start()


def toggle_live_panel(dashboard_url: str | None) -> dict[str, Any]:
    """Show or hide the live panel, which the menu bar app holds on the Mac (macos_app); on
    Linux it is a window of its own (gnome_window.py --live-panel), else the Meeting page."""

    if not IS_MACOS:
        if not dashboard_url:
            return {"ok": False, "error": "The dashboard isn't running"}

        def toggle() -> None:
            from . import gnome_window

            if not gnome_window.show(dashboard_url, live_panel="toggle"):
                show_window("meetings", dashboard_url)

        threading.Thread(target=toggle, name="talkies-live-panel", daemon=True).start()
        return {"ok": True}
    try:
        from .macos_app import post_toggle_live_panel

        post_toggle_live_panel()
    except Exception as exc:  # noqa: BLE001 - the panel is a courtesy, as the window is
        LOG.warning("Couldn't reach the menu bar app for the live panel: %s", exc)
        return {"ok": False, "error": "Couldn't reach Talkies in the menu bar"}
    return {"ok": True}


def open_permissions() -> dict[str, Any]:
    """Open the macOS Accessibility settings; there is nothing to open on Linux."""
    if not IS_MACOS:
        return {"ok": True, "opened": None}
    from .macos import ACCESSIBILITY_SETTINGS_URL, open_accessibility_settings

    try:
        open_accessibility_settings()
    except OSError as exc:
        return {"ok": False, "error": str(exc)}
    # An update that changes the app leaves the switch on, and it no longer counts.
    notify("Switch on Talkies in the list", "If it is on already, turn it off and on again")
    return {"ok": True, "opened": ACCESSIBILITY_SETTINGS_URL}


def _open_wayland_portal() -> None:
    try:
        wayland.start_portal()
    except wayland.HelperError as exc:
        LOG.warning("Pasting on Wayland is off: %s. Text will be copied only.", exc)


def _mac_hotkey_reason(binding: str) -> str:
    keys = (
        "Hold Fn (Globe) to dictate, press Space while holding it for hands-free, Esc cancels "
        "and Control+Command+V pastes the last transcript, as in Wispr Flow."
        if binding == "Fn"
        else "Fn (Globe) matches Wispr Flow; Right Option and Right Command are alternatives."
    )
    from .macos import fn_key_system_action

    action = fn_key_system_action() if "Fn" in binding.split("+") else None
    if action:
        keys += (
            f" macOS also uses the Globe key to {action}: set System Settings → Keyboard → "
            "Press 🌐 key to → Do Nothing."
        )
    return keys


class Daemon:
    def __init__(self, service: TalkiesService | None = None) -> None:
        self.service = service or TalkiesService()
        self.running = True
        self.server: socket.socket | None = None
        self.dashboard: DashboardHandle | None = None
        self.hotkeys: HotkeyListener | None = None
        self.key_watch = KeyWatch(self._listening)
        self._failed_at: dict[str, float] = {}  # the loop's jobs that failed, when last logged
        # The threads that answer requests, and what each is at: "reading" the request,
        # "answering" it, or "ending" a recording. Only the loop's thread adds to them.
        self._answering: dict[threading.Thread, str] = {}

    def _listening(self) -> bool | None:
        """Whether the talk key is listened for; None when Settings has it off."""

        listener = self.hotkeys
        if listener is not None:
            return listener.running
        return False if self.running and self.service.config.behavior.hold_hotkey else None

    def _signal(self, _signum: int, _frame: FrameType | None) -> None:
        self.running = False
        if self.server:
            self.server.close()

    def _between_requests(self) -> None:
        """What the loop sees to now and then. One that fails, as when another program holds the
        database for longer than Talkies waits, is logged and tried again; the rest go on. An
        error that left the loop would end Talkies."""

        service = self.service
        for what, step in (
            ("Deleting old audio", service.prune_audio_if_due),
            ("Clearing the record of what left", service.prune_left_if_due),
            ("Deleting old dictations", service.prune_words_if_due),
            ("Looking at the microphones", service.rank_microphones_if_due),
            ("Releasing the model compared with", service.release_alternate_if_idle),
            ("Stopping the shadow editor", service.shadow.stop_if_idle),
            ("Reading meetings to find them by meaning", service.meaning.tick),
            ("Reading titles and notes for History's search", service.ready_search_if_idle),
            ("Clearing what was deleted from History before", service.remains.tick),
            ("Looking for an update", service.updates.check_if_due),
            ("Switching to the downloaded speech model", service.switch_to_downloaded_model),
            ("Checking the recording", service.check_recording),
            ("Listening for the talk key again", self._listen_again),
            ("Letting go of a question", service.questions.tick),
            ("Looking at the agents that wait", service.agents.tick),
            # In this process, which goes on listening for the key: it never restarts itself.
            ("Releasing the idle speech model", service.release_idle_model),
            ("Ending for the restart asked for in setup", self._end_for_setup),
        ):
            try:
                step()
            except Exception:
                now = time.monotonic()
                if now - self._failed_at.get(what, float("-inf")) >= FAILED_AGAIN_SECONDS:
                    self._failed_at[what] = now
                    LOG.exception("%s failed", what)

    def _listen_again(self) -> None:
        recovery = self.service.first_run.recovery
        recovery.check(self.service)
        if recovery.allowed_since or recovery.listening_since:
            window_home.start_again(self.service)
        elif self.service.starting_again:
            self.service.starting_again = 0.0

    def _end_for_setup(self) -> None:
        if window_home.ends_now(self.service):
            LOG.info("Stopping, for the app to start Talkies again")
            self.running = False

    def _finish_active_recording(self) -> None:
        """Close ffmpeg cleanly on shutdown so the mic is released and the WAV is valid.

        The file stays in the recordings folder; the next start recovers it into history.
        """
        # Whoever is stopping it now gets the time to; those not finished are recovered as well.
        with self.service._capture_lock:
            if not self.service.active:
                return
            try:
                self.service.recorder.stop()
            except Exception:
                LOG.exception("Could not finish the active recording during shutdown")
            finally:
                speakers = getattr(self.service.active, "speakers", None)
                if speakers is not None:  # its process ends with the recording
                    speakers.stop(wait=0)
            self.service.active = None

    def _watch_meetings(self) -> None:
        while self.running:
            try:
                self.service.check_meetings()
            except Exception:
                # Keep watching: auto mode relies on this thread to stop what it started.
                LOG.exception("Meeting detection failed; trying again shortly")
                time.sleep(MEETING_POLL_SECONDS * 5)
            try:
                # Join and record a minute before, or record a meeting in person: from the
                # events the calendar thread read, so it never waits for a read either.
                self.service.check_calendar_offers()
            except Exception:
                LOG.exception("Offering a meeting from the calendar failed")
            time.sleep(self.service.meeting_watcher.interval)

    def _watch_shared_words(self) -> None:
        while self.running:
            self.service.shared_words.poll()
            time.sleep(30)

    def _watch_calendar(self) -> None:
        """The next meeting and its brief, once a minute while the calendar is on."""

        behavior = self.service.config.behavior
        if IS_MACOS and behavior.calendar_names and behavior.calendar_source == "system":
            calendars.helper_available()  # rebuilt after an update, before the first meeting
        while self.running:
            try:
                self.service.check_calendar()
            except Exception:
                LOG.exception("Checking the calendar failed")
            time.sleep(CALENDAR_POLL_SECONDS)

    def _stop_companions(self) -> None:
        self.service.reader.close()
        self.key_watch.stop()
        if not IS_MACOS and wayland.is_wayland():
            wayland.close_helper()  # ends the portal session with the daemon
        if self.hotkeys:
            self.hotkeys.stop()
            self.hotkeys = None
            self.service.hotkeys = None
        if self.dashboard:
            self.dashboard.shutdown()
            self.dashboard = None
        self.service.analysis.close()
        self.service.files.close()
        self.service.takeout.close()  # before the store: what it wrote so far is removed
        self.service.shadow.close()  # llama-server, if the shadow cleanup started it
        self.service.first_run.close()
        self.service.sound_check.stop()
        self.service.meaning.close()
        stop_overlay()
        self.service.remains.close()  # last: it may take a moment

    def _pill_action(self, action: str) -> None:
        """A button on the pill. Cancel at once; anything else on its own thread, since Stop
        can go on to a rewrite that takes seconds, and the pill's Cancel must reach it."""

        if action == "cancel":
            self.service.begin({"command": action})
            return
        command, _, which = action.partition(":")  # a chip of what was copied while talking
        threading.Thread(
            target=self.service.handle,
            args=({"command": command, **({"copy": which} if which else {})},),
            name="talkies-pill-action",
            daemon=True,
        ).start()

    def _hold_hotkey_changed(self, _on: bool, *, ask: bool = True) -> None:
        """Start the hold-key listener, or stop it, as behavior.hold_hotkey now says. ``ask``:
        macOS may show its dialogs for what is still missing."""

        if self.hotkeys:
            self.hotkeys.stop()
            self.hotkeys = None
            self.service.hotkeys = None
        self.hotkeys = self._create_hotkey_listener(ask=ask)
        if self.hotkeys:
            self.hotkeys.trouble = _tell_key_trouble
            self.service.hotkeys = self.hotkeys
            # Transforms' shortcuts, on whichever listener this is (Mac tap, X11, evdev), and the
            # letters that pause and that go to an agent.
            self.service._apply_transform_keys()
            self.hotkeys.question_up = self.service.questions.up
            self.hotkeys.offers = self.service.questions.offers
            self.hotkeys.agents_wait = self.service.agents.up
            self.hotkeys.held_up = lambda: pill_kind() == "held"
            self.hotkeys.pausable = lambda: pauses.can_pause(self.service.active)
            self.hotkeys.resting = lambda: pauses.is_paused(self.service.active)
            self.hotkeys.returns = lambda: return_key.takes(self.service)
            self.hotkeys.cued = lambda: cues.takes(self.service)
            self.hotkeys.choice_up = lambda: pill_kind() == "choose"
            self.hotkeys.reading = lambda: self.service.reader.going
            self.hotkeys.commanding = lambda: command_key.listening(self.service)
            setter = getattr(self.hotkeys, "set_correct_key", None)
            if setter is not None:
                setter(self.service.config.behavior.correct_key)
            self.hotkeys.copying = lambda: while_talking.watching(self.service.active)
            # A dictation can be ready to paste while the talk key is held for the next one.
            self.service.injector.wait_for_keys = self.hotkeys.wait_for_release
            self.hotkeys.start()

    def _create_hotkey_listener(self, *, ask: bool = True) -> HotkeyListener | None:
        behavior = self.service.config.behavior
        if not behavior.hold_hotkey:
            return None

        listener: list[HotkeyListener] = []

        # Whether the transform shortcut held now started the recording: only then do its
        # release and Esc stop or cancel one (a meeting it was refused beside carries on).
        held_started = [False]

        def callback(action: str) -> bool | None:
            """Do what the keys said, on the listener's worker; False when a recording they
            asked for was refused, so they don't take it to be running."""

            kind, _, name = action.partition(":")
            mode_name = name.removeprefix(KEY_PREFIX) if name.startswith(KEY_PREFIX) else None
            if name == command_key.KEY_NAME or action == command_key.CANCEL:
                # When let go of and off this thread, as Read aloud's below: it copies too.
                if kind != "transform_start":
                    ends = kind in {command_key.CANCEL, "transform_cancel"}
                    threading.Thread(
                        target=command_key.cancel if ends else command_key.press,
                        args=(self.service,),
                        name="talkies-command",
                        daemon=True,
                    ).start()
                return None
            if name == readback.KEY_NAME or action == "read_stop":
                # Let go of, however long it was held: the selection is copied with no key down.
                # Off this thread, so that the talk key is heard meanwhile.
                command = "read_stop" if action == "read_stop" else "read_toggle"
                if kind in {"read_stop", "transform_tap", "transform_stop"}:
                    threading.Thread(
                        target=self.service.handle,
                        args=({"command": command, "source": "hotkey"},),
                        name="talkies-read",
                        daemon=True,
                    ).start()
                return None
            if kind == "transform_tap" and mode_name is not None:
                # A mode's shortcut tapped: that mode for the next dictation.
                self.service.handle({"command": "pick_mode", "name": mode_name, "source": "hotkey"})
                return
            if kind == "transform_start":
                # A transform's shortcut held: dictate, then the transform rewrites it. A mode's:
                # dictate in that mode.
                held = {"transform": name} if mode_name is None else {"dictation_mode": mode_name}
                response = self.service.begin(
                    {"command": "start", "mode": "dictation", **held, "source": "hotkey"}
                )
                held_started[0] = bool(response.get("ok"))
                if not held_started[0] and listener:
                    listener[0].shortcuts.cancel()
                return None
            if kind in {"transform_stop", "transform_cancel"}:
                started, held_started[0] = held_started[0], False
                if not started:
                    return None
                if kind == "transform_cancel":
                    self.service.begin({"command": "cancel", "source": "hotkey"})
                    return None
                # At once and in order: the next key's recording begins after this one's end.
                self.service.begin({"command": "stop", "source": "hotkey"})
                return None
            if kind == "transform_tap":
                # The model may take seconds: off the key thread, so Esc and the talk key
                # still work meanwhile (Cancel on the pill stops it).
                threading.Thread(
                    target=self.service.handle,
                    args=({"command": "transform", "name": name, "source": "hotkey"},),
                    name="talkies-transform",
                    daemon=True,
                ).start()
                return None
            if action in return_key.ACTIONS:
                self.service.begin(return_key.request(action))
                return None
            if action in cues.ACTIONS:
                self.service.handle({"command": action, "source": "hotkey"})
                return None
            request: dict[str, Any] = {"command": action, "mode": "dictation", "source": "hotkey"}
            if action == "record_note":
                request["mode"] = "note"
            if action == "correct":
                # The talk key with Shift: a recording like any other, about the last dictation.
                request |= {"command": "start", "correct": True}
            if action == "drop_correct":
                request |= {"command": "cancel", "dropped": True}
            if action in second_key.COMMANDS:
                # 1 or 2 pressed: made in the app off the key thread, as a transform is.
                threading.Thread(
                    target=self.service.handle,
                    args=({"command": action, "source": "hotkey"},),
                    name="talkies-correct",
                    daemon=True,
                ).start()
                return None
            if action == "start" and listener:
                # A double tap (or hold + lock key before the start) begins hands-free: as the
                # keys were then, whatever they have done while this waited its turn.
                said = getattr(listener[0], "current", None)
                request["hands_free"] = said.hands_free if said else listener[0].machine.locked
                if said:
                    request["asked"] = said.when
            response = self.service.begin(request)
            begins = action in {"start", "record_note", "correct"}
            if not begins or not isinstance(response, dict):
                return None
            return bool(response.get("ok"))

        if IS_MACOS:
            from .macos import MacHotkeyListener, permissions

            granted = permissions(prompt=ask)
            missing = [name for name, ok in granted.items() if not ok]
            if missing:
                LOG.warning("Missing macOS permissions: %s", ", ".join(missing))
            listener.append(
                MacHotkeyListener(
                    callback,
                    hold_key=behavior.hold_key,
                    note_key=behavior.note_key or None,
                    talk_button=behavior.talk_button,
                )
            )
            return listener[0]
        session = wayland.session_type()
        if session == wayland.X11:
            listener.append(
                XInputHotkeyListener(
                    callback,
                    hold_key=behavior.hold_key,
                    talk_button=behavior.talk_button,
                )
            )
            return listener[0]
        if session == wayland.WAYLAND:
            from .evdev_keys import EvdevHotkeyListener, readable_keyboards

            if not readable_keyboards():
                # The GNOME toggle shortcut (talkies toggle) still works meanwhile.
                LOG.warning("Hold key off on Wayland: %s", wayland.hold_key_advice())
                return None
            listener.append(
                EvdevHotkeyListener(
                    callback,
                    hold_key=behavior.hold_key,
                    talk_button=behavior.talk_button,
                )
            )
            return listener[0]
        return None

    def _serve_requests(self) -> None:
        """The loop: what comes over the socket, and between that what is seen to now and then."""

        assert self.server is not None
        while self.running:
            self._between_requests()
            if not self.running:
                break
            try:
                connection, _ = self.server.accept()
            except TimeoutError:
                continue
            except OSError:
                if not self.running:
                    break
                raise
            with connection:
                response = self._serve_connection(connection)
                if response.get("shutdown"):
                    self.running = False

    def _serve_connection(self, connection: socket.socket) -> dict[str, Any]:
        """Answer one request. A client that hangs up early must not take the daemon down, and one
        that says nothing, or doesn't read its answer, keeps nobody else waiting.

        What is ANSWERED_IN_TURN is done here, one after another. Anything else is done and
        answered on a thread of its own, and {} returned: beside other requests, as the window's
        always were. Who waits for each answer before asking for the next, as every client of
        Talkies does, has them done in that order. The text of a recording that ends is waited for
        on a thread too."""

        # The socket is 0600 in a 0700 folder, so only its owner can connect. Ask the kernel
        # as well, refusing anyone else (and anyone it can't name): a request can start the
        # microphone or paste into the frontmost app.
        uid = peer_uid(connection)
        if uid != os.getuid():
            LOG.warning("Refused a request on the socket from user %s", uid)
            with contextlib.suppress(OSError):
                connection.sendall(b'{"ok": false, "error": "Not Talkies\' owner"}\n')
            return {}
        try:
            payload, whole = self._read_request(connection, b"", AT_ONCE_SECONDS)
        except OSError as exc:
            LOG.warning("Client disconnected before sending a request: %s", exc)
            return {}
        answer: Any
        doing = "answering"
        if not whole:
            doing = "reading"

            def answer(own: socket.socket) -> Any:
                sent, whole = self._read_request(own, payload, REQUEST_SECONDS)
                if not whole:
                    return {"ok": False, "error": "The request didn't come within its time"}
                request = json.loads(sent.decode("utf-8"))
                doing = "ending" if request.get("command") in ANSWERED_IN_TURN else "answering"
                if not self._room_for(doing):
                    return {"ok": False, "error": BUSY}
                self._answering[threading.current_thread()] = doing
                return self.service.begin(request)

        else:
            try:
                request = json.loads(payload.decode("utf-8"))
                if request.get("command") in ANSWERED_IN_TURN:
                    done, doing = self.service.begin(request), "ending"
                    answer = (lambda *_own: done()) if callable(done) else done
                else:

                    def answer(_own: socket.socket) -> Any:
                        return self.service.begin(request)

            except Exception as exc:
                answer = {"ok": False, "error": f"Invalid request: {exc}"}
        if callable(answer):
            if self._room_for(doing) and self._answer_apart(connection, answer, doing):
                return {}
            # The words of a recording that has ended are waited for even without a thread.
            ended = doing == "ending"
            answer = self._waited_for(answer) if ended else {"ok": False, "error": BUSY}
        connection.settimeout(AT_ONCE_SECONDS)
        self._reply(connection, answer)
        return answer

    @staticmethod
    def _read_request(
        connection: socket.socket, payload: bytes, seconds: float
    ) -> tuple[bytes, bool]:
        """``payload`` with what the client sends within ``seconds``, and whether that is all."""

        until = time.monotonic() + seconds
        while not payload.endswith(b"\n") and len(payload) < 1_048_576:
            left = until - time.monotonic()
            if left <= 0:
                return payload, False
            connection.settimeout(left)
            try:
                chunk = connection.recv(65536)
            except TimeoutError:
                return payload, False
            if not chunk:
                break
            payload += chunk
        return payload, True

    def _room_for(self, doing: str) -> bool:
        """Whether one more request can be read or answered; a recording can always be ended."""

        return doing == "ending" or list(self._answering.values()).count(doing) < ANSWERS_AT_ONCE

    def _answer_apart(self, connection: socket.socket, answer: Any, doing: str) -> bool:
        """Have a thread wait for ``answer`` and send it. False if the computer has none."""

        try:
            own = connection.dup()  # the caller closes its own
        except OSError as exc:
            LOG.warning("No thread for a request: %s", exc)
            return False

        def later() -> None:
            try:
                with own:
                    response = self._waited_for(answer, own)
                    own.settimeout(ANSWER_SECONDS)
                    self._reply(own, response)
                if response.get("shutdown"):
                    self.running = False
            finally:
                self._answering.pop(threading.current_thread(), None)

        thread = threading.Thread(target=later, name="talkies-reply", daemon=True)
        self._answering[thread] = doing
        try:
            thread.start()
        except RuntimeError as exc:
            self._answering.pop(thread, None)
            own.close()
            LOG.warning("No thread for a request: %s", exc)
            return False
        return True

    @staticmethod
    def _waited_for(answer: Any, *given: Any) -> dict[str, Any]:
        """The answer itself: ``answer`` has still to be asked for with what is ``given``, and may
        then have to be waited for as well (the end of a recording)."""

        try:
            answer = answer(*given)
            return answer() if callable(answer) else answer
        except Exception as exc:
            return {"ok": False, "error": f"Invalid request: {exc}"}

    def _wind_up(self) -> None:
        """What has to be done before Talkies ends. The Mac's app gives it five seconds and then
        ends it: the user's sound is put back beside the rest, whatever that waits for."""

        self._finish_active_recording()
        sound = self.service.speakers.restore()
        self._let_answers_go()
        self.service.injector.settle()  # the user's clipboard, after a paste just made
        self._stop_companions()
        sound.result(timeout=10)

    def _let_answers_go(self) -> None:
        """At the end, a moment for what is about to be answered. A model still at work is left:
        its client is told that Talkies has gone, and the threads end with Talkies."""

        until = time.monotonic() + LAST_ANSWERS_SECONDS
        for thread in list(self._answering):
            thread.join(max(0.0, until - time.monotonic()))

    @staticmethod
    def _reply(connection: socket.socket, response: dict[str, Any]) -> None:
        try:
            connection.sendall((json.dumps(response) + "\n").encode("utf-8"))
        except OSError as exc:
            # The command still ran; only the reply was lost (e.g. a client timed out).
            LOG.warning("Client disconnected before the reply: %s", exc)

    def _open_dashboard(self) -> None:
        """Serve the window, which can add files from then on: what a crash left of the last
        ones goes first."""

        self.service.files.clear_leftovers()
        try:
            token = secrets.token_urlsafe(32)  # a new key each launch
            write_dashboard_token(token)
            self.dashboard = start_dashboard(self.service, background=True, token=token)
            self.service.dashboard_url = self.dashboard.url
            write_dashboard_port(self.dashboard.server.server_address[1])
        except OSError:
            LOG.exception("Could not start the local dashboard")

    def serve(self) -> None:
        # Everything the daemon writes from here (history, recordings, notes, voiceprints,
        # logs) is the owner's alone, and what an older Talkies left readable is repaired.
        os.umask(0o077)
        secure_user_dirs()
        outbound.begin()
        path = socket_path()
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.unlink(missing_ok=True)
        signal.signal(signal.SIGTERM, self._signal)
        signal.signal(signal.SIGINT, self._signal)
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(str(path))
        os.chmod(path, 0o600)
        # Key-repeat can launch several shortcut clients before debounce handles them.
        self.server.listen(64)
        self.server.settimeout(1)
        start_overlay(self._pill_action)
        # Always watching: Settings can turn detection on (check_meetings does nothing while
        # behavior.meeting_detection is "off").
        threading.Thread(target=self._watch_meetings, name="talkies-meetings", daemon=True).start()
        threading.Thread(target=self._watch_calendar, name="talkies-calendar", daemon=True).start()
        threading.Thread(
            target=self._watch_shared_words, name="talkies-shared-words", daemon=True
        ).start()
        if IS_MACOS:
            # After an update changes the helper's source, rebuild it now rather than inside the
            # first meeting's start (which holds every other request while swiftc runs).
            threading.Thread(
                target=systap.prepare, name="talkies-systap-build", daemon=True
            ).start()
            threading.Thread(target=mic.available, name="talkies-mic-build", daemon=True).start()
            if self.service.config.behavior.screen_ocr:  # rebuilt after an update changed it
                threading.Thread(
                    target=screen_ocr.available, name="talkies-ocr-build", daemon=True
                ).start()
            # Talkies' notification bundle; until it is built, notifications use osascript.
            threading.Thread(
                target=macos_notify.available, name="talkies-notify-build", daemon=True
            ).start()
        if IS_MACOS and macos_window.wanted():
            # The SwiftUI window, rebuilt after an update changed it (seconds of swiftc).
            threading.Thread(
                target=macos_window.available, name="talkies-window-build", daemon=True
            ).start()
        if not IS_MACOS and wayland.is_wayland() and self.service.config.behavior.paste:
            # GNOME asks the first time ever: better now than in the middle of a dictation.
            threading.Thread(
                target=_open_wayland_portal, name="talkies-wayland-portal", daemon=True
            ).start()
        self.service.hold_hotkey_changed = self._hold_hotkey_changed
        self.service.listen_again = functools.partial(self._hold_hotkey_changed, True, ask=False)
        self.key_watch.start()
        # Setup explains access before the user asks macOS for it. Already allowed keys
        # still work at login, and the listener recovers when access is granted later.
        self._hold_hotkey_changed(True, ask=False)
        self._open_dashboard()
        # A mute left behind by a crash or a forced quit.
        self.service.speakers.restore()
        try:  # and voices it was still telling apart
            if stale := self.service.recover_interrupted_voices():
                LOG.info("%d meeting(s) left telling voices apart: marked failed", stale)
        except Exception:
            LOG.exception("Checking for interrupted voice separation failed")
        if self.service.config.behavior.sound_cues or self.service.config.behavior.spoken_cues:
            self.service.speakers.prepare()
        shell_command.refresh()  # the app may have been moved since the command was put there
        LOG.info("Talkies listening at %s", path)
        if self.dashboard:
            LOG.info("Talkies dashboard listening at %s", self.dashboard.url)
        self.service.warm_model_in_background()  # ready for the first dictation after login
        # After the window, which empties the folder that files added are copied to.
        threading.Thread(
            target=self.service.recording_inbox.watch,
            args=(lambda: self.running,),
            name="talkies-recordings",
            daemon=True,
        ).start()
        try:
            self._serve_requests()
        finally:
            self._wind_up()
            path.unlink(missing_ok=True)
            dashboard_token_path().unlink(missing_ok=True)
            dashboard_port_path().unlink(missing_ok=True)


_PERMISSIONS_CACHE: tuple[float, dict[str, bool]] | None = None
_PERMISSIONS_TTL_SECONDS = 5.0


_SCREEN_CACHE: tuple[float, str] | None = None


def _screen_recording() -> str:
    """authorized | denied | unknown, for screen reading; cached as the other permissions."""

    global _SCREEN_CACHE
    now = time.monotonic()
    if _SCREEN_CACHE and now - _SCREEN_CACHE[0] < _PERMISSIONS_TTL_SECONDS:
        return _SCREEN_CACHE[1]
    answer = screen_ocr.permission()
    _SCREEN_CACHE = (now, answer)
    return answer


def _tell_key_trouble(trouble: str) -> None:
    notify("The talk key isn’t heard", trouble, urgency="critical")


def _mac_permissions() -> dict[str, bool]:
    """macOS permission state, cached briefly: the menu bar app polls status twice a second."""
    global _PERMISSIONS_CACHE
    now = time.monotonic()
    if _PERMISSIONS_CACHE and now - _PERMISSIONS_CACHE[0] < _PERMISSIONS_TTL_SECONDS:
        return dict(_PERMISSIONS_CACHE[1])
    from .macos import permissions

    granted = permissions()
    _PERMISSIONS_CACHE = (now, granted)
    return dict(granted)
