"""One recording's state, from its start to its place in History, and what a paste leaves
behind for Undo and spoken edits. The service (daemon.py) starts and watches a recording;
finishing.py takes it from the stop on."""

from __future__ import annotations

from concurrent.futures import Future
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from . import live_speakers
from .live import LiveTranscript, LiveWords
from .modes import Chosen
from .pauses import Pauses
from .platform import tilde
from .questions import Question
from .shortfall import CaptureClock, Growth

# A recording this long is worth a word when it heard nothing: a silent microphone's warning
# while it records, and an entry in History when no audio was captured at all.
SILENCE_CHECK_SECONDS = 2.5
MIC_SILENT = "Microphone is silent"
DISK_FULL = "Disk full"
FOLDER_GONE = "Folder gone"  # the recordings', on a disk that was pulled out
MIC_STOPPED = "Mic stopped"  # it ended by itself: a headset that dropped


def folder_gone(path: Path) -> tuple[str, str] | None:
    """What to say, as a title and a text, when the folder a recording is written to isn't there
    any more, as on a disk that was pulled out: neither the microphone nor the call is at fault."""

    if path.parent.is_dir():
        return None
    return "The recording’s folder is gone", (
        f"Nothing more is recorded: {tilde(path.parent)} isn’t there. Connect its disk, then "
        "transcribe what was said until then in History."
    )


@dataclass(slots=True, eq=False)  # one is itself, never another with the same fields
class ActiveRecording:
    mode: str
    started_at: datetime
    path: Path
    target_window_id: str | None = None
    app_name: str | None = None
    hands_free: bool = False
    # Paired at start, even when held dictation later becomes hands-free or a voice note.
    spoken_prompt: bool = False
    live: LiveTranscript | None = None  # transcribes meetings and notes while they record
    # Tells the people on the call apart while a meeting records (live_speakers.py).
    speakers: live_speakers.LiveSpeakers | None = None
    known_voices: dict[str, Any] | None = None  # people remembered by voice, read at the start
    words: LiveWords | None = None  # a dictation's words so far, for the pill (live_words)
    copies: Any = None  # a dictation: what is copied while it records (while_talking.Copies)
    cues: Any = None  # a dictation's, in a mode with cue words: where in them it is (cues.Cueing)
    notes: str = ""  # what the user typed on the Meeting page while it recorded
    note_times: list[Any] = field(default_factory=list)  # and when, line by line (typed.py)
    never_send: bool | None = None  # a meeting: whether "Never send anything" was on as it began
    private: bool = False  # never handed to an AI assistant (Ask, paste, MCP, write-up handoff)
    warning: str | None = None  # shown on the pill instead of "Listening" (silent microphone)
    silent_noticed: bool = False  # the silent-microphone notification was shown
    remote_silent: bool = False  # sustained digital silence after call playback
    call_lost_noticed: bool = False  # the "not hearing the call" notification was shown
    call_silent_noticed: bool = False  # and the one that no sound comes from it
    endings_noticed: int = 0  # how many of the recorder's ended inputs were told about
    hearing: Any = None  # its wait for the microphone's first sound (hearing.Hearing)
    whereto: Any = None  # a dictation's: where its words will go (whereto.Whereto)
    # Hands-free: what ends it once the speaker is quiet (stopping.Stopping), if that is chosen;
    # and whether it did so without a word having been said.
    stopping: Any = None
    unsaid: bool = False
    # Return ended it (True: and is to be pressed after the paste), or Shift and Return (False: it
    # isn't, whatever was said). None: neither.
    send: bool | None = None
    failure_stage: str = "capture_error"
    wall_seconds: float | None = None
    raw_words: int | None = None
    progress_minute: int = 0
    history_saved: bool = False  # never register a second row after a late error
    transcript_id: int | None = None  # its row in History, once there is one
    let_go: bool = False  # its typed notes have been read: it is being saved and takes no more
    overlapped: bool = False  # recorded while another was being finished, or the other way round
    # The recorder's inputs that ended before it was stopped (capture.Capture.endings).
    endings: list[dict[str, Any]] = field(default_factory=list)
    # Its microphone, or the room on the disk, ended well before it was stopped, so its last words
    # may be missing.
    cut_short: bool = False
    cut_by: str = "the microphone stopped"  # why, in that case
    # A dictation: the disk filled up as it was spoken, so its sound is only the beginning.
    disk_filled: bool = False
    recorded: float | None = None  # seconds recorded, measured when the recording stopped
    # How long it has been capturing, to compare with the audio's length (shortfall.py).
    clock: CaptureClock | None = None
    growth: Growth = field(default_factory=Growth)  # and whether its file grows as it records
    selection: str | None = None  # Command Mode: the text selected when it started
    destination: Any = None  # Command Mode: the field it started in (injector.Destination)
    transform: tuple[str, str] | None = None  # a transform's (name, instruction), its key held
    # A dictation's mode, chosen as its key went down (modes.choose): another app in front, or a
    # change to the modes, doesn't change it. None: a note, a meeting or Command Mode.
    chosen: Chosen | None = None
    question: Question | None = None  # a coding agent's, which this dictation answers
    correct: bool = False  # said with Shift and the talk key, about the last dictation
    dropped: bool = False  # ... and was another program's shortcut after all
    context: Future[list[str]] | None = None  # dictation: what the window showed at the start
    # A dictation: the field it started in (an injector.Destination), read as it started.
    place: Future[Any] | None = None
    # Dictation: the project the terminal or editor works in (project_folder.FrontProject | None)
    project: Future[Any] | None = None
    calendar: dict[str, Any] | None = None  # the calendar event this meeting is (calendars.py)
    brief: dict[str, Any] | None = None  # what earlier meetings like it said (brief.py)
    chat_thread: str | None = None  # its chat (chat.py), kept with the meeting when it is saved
    # The [audio] rate and channels it records with: Settings may change them meanwhile, for the
    # next recording.
    sample_rate: int = 16000
    channels: int = 1
    # The transcriber it was started with: a meeting's may be the model chosen for meetings.
    # Settings may choose another meanwhile, for the next one. None: the service's own.
    transcriber: Any = None
    model_notice: str | None = None  # why a meeting isn't transcribed with the model chosen
    pauses: Pauses = field(default_factory=Pauses)  # a meeting's or note's (pauses.py)
    # A meeting's call: how it ended, and the one just before it may be the rest of (callwatch.py).
    call: dict[str, Any] = field(default_factory=dict)
    # Last stable UI view, kept only while this meeting finishes. Never an assistant's view.
    live_display: dict[str, Any] | None = None

    @property
    def capture_id(self) -> str:
        return self.started_at.strftime("%H%M%S%f")


@dataclass(slots=True)
class LastPaste:
    at: float
    target: str | None
    transcript_id: int | None  # None: it couldn't be saved in History
    unasked: bool = False  # no app asked for it, as was found out later


@dataclass(slots=True)
class Typed:
    """The dictation pasted last, which a spoken edit may change: when (monotonic), into which
    app or window, its History row, and what it has been in the app, the last is there now."""

    at: float
    target: str
    transcript_id: int
    versions: list[str]
    field: object | None = None  # macOS: the control pasted into (an Accessibility element)
    copied: str = ""  # what was copied while talking, at the text's end: no edit is about that
