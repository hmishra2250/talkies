from __future__ import annotations

import contextlib
import json
import os
import re
import stat
import tempfile
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .cleanup import LEVEL_SWITCHES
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
    microphone: str = "default"
    sample_rate: int = 16000
    channels: int = 1
    # "auto": the ffmpeg binary where there is one, else (macOS) PyAV in-process. "ffmpeg" or
    # "pyav" picks one; the TALKIES_RECORDER environment variable overrides this.
    recorder: str = "auto"


@dataclass(slots=True)
class TranscriptionConfig:
    # "auto": Parakeet v3 for English and 24 other European languages where it is installed
    # (faster, more accurate), Whisper small.en for English on a working NVIDIA GPU, else
    # Whisper (see transcriber.candidates). Or a Whisper model ("whisper:small.en",
    # "large-v3-turbo") or a Parakeet one ("parakeet-tdt-0.6b-v3", "parakeet-tdt-0.6b-v2").
    model: str = "auto"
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
    # Keep the model loaded this long after the last use; releasing it restarts the service.
    model_idle_timeout_seconds: int = 1800
    # CPU threads for transcription; 0 picks the fastest for this machine.
    cpu_threads: int = 0


@dataclass(slots=True)
class BehaviorConfig:
    paste: bool = True
    restore_clipboard: bool = True
    clipboard_restore_delay_ms: int = 350
    keep_dictation_audio: bool = True
    dictation_audio_retention_days: int = 14
    keep_note_audio: bool = True
    keep_meeting_audio: bool = True
    # Transcribe meetings and voice notes while they record (live view, MCP, fast stop).
    live_transcription: bool = True
    # When a call app (Zoom, Teams, Meet in a browser, ...) uses the microphone:
    # "notify" offers to record it, "auto" records it and stops when the call ends, "off".
    meeting_detection: str = "notify"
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
    spoken_commands: bool = True
    # Drop hesitation sounds (um, uh, er, hmm) from transcripts.
    remove_fillers: bool = True
    # "Scratch that", "never mind" and "2, actually 3" take back what was just said (not in
    # meetings, where someone else may say it).
    backtrack: bool = True
    # Ending a dictation with "press enter" pastes it and then presses Return.
    press_enter_command: bool = True
    # "First, milk. Second, eggs." and "bullet point ..." are written as lists.
    spoken_lists: bool = True
    # Tell apart the people on a call after a meeting (Speaker 1, 2, ...; name them in History).
    separate_speakers: bool = True
    # How: "nemotron" (Nemotron finds who spoke when, voiceprints split anyone it ran together),
    # "classic" (pyannote segmentation and clustering), or "auto": Nemotron once downloaded.
    speaker_separation: str = "auto"
    # A meeting's microphone and call transcribed each by itself, rather than mixed with each line
    # labelled You or Them by the louder side. It keeps more of two people talking at once (60%
    # of their words against 36%, against human transcripts) but takes about 1.6x the time, over
    # the 1.5x allowed for it, so it is off until tried on real calls; see live.py.
    separate_channels: bool = False
    # Recognise people named in earlier meetings by their voice (kept on this machine only).
    remember_voices: bool = True
    # "you know", "I mean", filler "like", a stray "yeah" and words said twice, in dictations
    # and notes (meetings stay verbatim); see text.remove_verbal_tics.
    remove_verbal_tics: bool = True
    # Spell names and terms as the window dictated into shows them (read locally, not kept).
    context_awareness: bool = True
    # Words from the dictionary and the glossary are spelled the user's way when the transcript
    # nearly has them ("PostgresQL", "type script"); see text.apply_vocabulary.
    spell_vocabulary: bool = True
    # Mute the speakers while dictating or recording a note (not a meeting), then unmute. Off
    # by default: a call or music shouldn't cut out each time someone dictates.
    mute_while_dictating: bool = False
    # A short tone when a dictation or note starts and stops (not meetings: the call would hear it).
    sound_cues: bool = False
    # The pill shows the words heard so far while you dictate (the pasted text is still the
    # final transcription). Off until it is verified on the real pill on both platforms.
    live_words: bool = False
    # A dictation stops (and is transcribed) after this many minutes: a stuck or missed key
    # release can't record forever. 0 for no limit. Notes and meetings have none.
    max_dictation_minutes: int = 10
    hold_key: str = DEFAULT_HOLD_KEY
    hold_hotkey: bool = True
    # On a Mac, this key pressed with the hold key held records a voice note (Fn+N), and again
    # saves it. Empty turns the chord off. Linux has a desktop shortcut instead (Ctrl+Super+N).
    note_key: str = "n"
    # How long a rewrite by app (see Config.transforms) may take, finding the local model
    # included, before the dictation is pasted as spoken instead.
    transform_timeout_seconds: float = 4.0
    # Who edits text: Command Mode, transforms, Rewrite by app and the Polished cleanup level.
    # "local" (the notes model above, on this computer), or "claude-cli" / "codex-cli": these
    # send the text being edited to Anthropic or OpenAI, so they are only ever chosen by the
    # user in Settings. The model is the CLI's name for one; empty for its default.
    edit_provider: str = "local"
    edit_provider_model: str = ""
    # How long a subscription CLI may take over a dictation's rewrite or polish before it is
    # pasted as spoken (they take 2 to 10 seconds; the local model has the timeout above).
    cloud_edit_timeout_seconds: float = 30.0
    # How much a dictation is cleaned up: "none", "light", "standard" (the switches as they
    # come), "polished" (standard, then the edit provider smooths it), or "custom" (the
    # switches as the user set them). Empty: whichever level the switches match (see cleanup.py).
    cleanup_level: str = ""


# Transforms a new install starts with: no shortcut each, and nothing is sent anywhere until one
# is used (with the edit provider chosen in Settings; a model on this computer by default).
DEFAULT_NAMED_TRANSFORMS = {
    "Fix grammar": "Fix spelling, grammar and punctuation. Change nothing else.",
    "Make it formal": "Rewrite this in a clear, formal tone.",
    "Make it shorter": "Make this shorter and clearer, keeping every fact.",
}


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
    # Spoken trigger -> saved text, pasted in its place ("my calendar link" -> a URL).
    snippets: dict[str, str] = field(default_factory=dict)
    # How dictations read per kind of app (messages, email, code, other) or per app by name:
    # "as-said", "formal", "casual" (no final full stop) or "lowercase".
    styles: dict[str, str] = field(default_factory=lambda: dict(_DEFAULT_STYLES))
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
    window: WindowConfig = field(default_factory=WindowConfig)


DEFAULT_CONFIG = f"""# Talkies stays offline after its speech model has been downloaded.

[audio]
microphone = "default"
sample_rate = 16000
channels = 1

[transcription]
# Benchmark other models on corrected recordings before changing the default.
# "auto" uses Parakeet v3 when installed (faster and more accurate; English and 24 other European
# languages), Whisper small.en for English on an NVIDIA GPU, else Whisper.
model = "auto"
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
# waits for it to load again. Set to 0 to keep the model warm indefinitely.
model_idle_timeout_seconds = 1800

[behavior]
paste = true
restore_clipboard = true
clipboard_restore_delay_ms = 350
keep_dictation_audio = true
dictation_audio_retention_days = 14
keep_note_audio = true
keep_meeting_audio = true
live_transcription = true
# "notify" offers to record a call that starts, "auto" records it, "off" ignores calls.
meeting_detection = "notify"
# Write up meetings with a model on this computer (Ollama, LM Studio, llama-server). Empty
# finds one by itself; set e.g. "http://127.0.0.1:11434/v1" and "llama3.2" to choose.
notes_model_url = ""
notes_model = ""
# Or write them up with a subscription you already have: "claude-cli" (Claude Code) or
# "codex-cli" (OpenAI Codex). These send the meeting's transcript to Anthropic or OpenAI;
# private meetings never are. "local" uses the model above.
notes_provider = "local"
notes_provider_model = ""
spoken_commands = true
# Drop um, uh, er and hmm from transcripts.
remove_fillers = true
# "Scratch that", "never mind" and "at 2, actually 3" take back what you just said.
backtrack = true
# End a dictation with "press enter" to paste it and press Return (to send a chat message).
press_enter_command = true
# Spoken lists ("First, ... Second, ...", "bullet point ...") are written as lists.
spoken_lists = true
# Leave out "you know", "I mean", filler "like" and words said twice (not in meetings).
remove_verbal_tics = true
# After a meeting, tell apart the people on the call (Speaker 1, 2, ...; name them in History).
separate_speakers = true
# How: "auto" (Nemotron once downloaded, else the classic way), "nemotron" or "classic".
speaker_separation = "auto"
# Transcribe your microphone and the call each by itself: more of two people talking at once
# is kept, but it takes longer.
separate_channels = false
# Name people you named in earlier meetings by their voice (voiceprints stay on this computer).
remember_voices = true
# Your dictionary words are spelled your way when the transcript nearly has them.
spell_vocabulary = true
# Mute the speakers while you dictate or record a note (not meetings); unmuted afterwards.
mute_while_dictating = false
# A short tone when a dictation or note starts and stops.
sound_cues = false
# Show the words heard so far in the pill while you dictate.
live_words = false
# Dictations stop and are transcribed after this many minutes (0: no limit).
max_dictation_minutes = 10
hold_key = "{DEFAULT_HOLD_KEY}"
hold_hotkey = true
# On a Mac, the hold key and this key record a voice note, and again save it ("" for none).
note_key = "n"
# Seconds a rewrite by app (below) may take before the dictation is pasted as spoken.
transform_timeout_seconds = 4
# Who edits text (Command Mode, transforms, Rewrite by app, the Polished level): "local" (the
# model above), or "claude-cli" / "codex-cli", which send that text to Anthropic or OpenAI.
edit_provider = "local"
# How much dictations are cleaned up: "none", "light", "standard", "polished" or "custom".
# A level sets the six cleanup switches above (they apply only with "custom"); empty follows
# the switches.
cleanup_level = ""

[window]
# The colour behind the window: "rich" (the shoreline gradient), "subtle" or "off".
background = "rich"

# Rewrite dictations into an app with the model on this computer (the notes model above) before
# they are pasted. None by default; for example: "Slack" = "Turn this into a short, friendly
# Slack message". If the model isn't running or takes too long, the dictation is pasted as said.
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


def load_config(path: Path | None = None) -> Config:
    path = path or config_dir() / "config.toml"
    if not path.exists():
        return Config()
    with path.open("rb") as handle:
        raw = tomllib.load(handle)
    audio = _section(raw, "audio")
    transcription = _section(raw, "transcription")
    behavior = _section(raw, "behavior")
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
    background = _section(raw, "window").get("background")
    behavior_config = BehaviorConfig(
        **{k: v for k, v in behavior.items() if k in BehaviorConfig.__annotations__}
    )
    # A level (other than custom) is the six cleanup switches: it sets them, whatever the
    # file says for each.
    for switch, on in LEVEL_SWITCHES.get(str(behavior_config.cleanup_level), {}).items():
        setattr(behavior_config, switch, on)
    return Config(
        audio=AudioConfig(**{k: v for k, v in audio.items() if k in AudioConfig.__annotations__}),
        transcription=TranscriptionConfig(
            **{
                k: v
                for k, v in _upgraded(transcription).items()
                if k in TranscriptionConfig.__annotations__
            }
        ),
        behavior=behavior_config,
        replacements={str(k): str(v) for k, v in replacements.items()},
        snippets={str(k): str(v) for k, v in snippets.items()},
        styles=styles,
        transforms=transforms,
        named_transforms=named,
        transform_keys={name: key for name, key in keys.items() if name in named},
        window=WindowConfig(background=background if background in BACKGROUNDS else "rich"),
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


def _atomic_write_toml(path: Path, content: str) -> None:
    """Validate TOML, then replace the file atomically, keeping its permissions."""
    tomllib.loads(content)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, prefix=path.name + ".", delete=False
    ) as handle:
        handle.write(content)
        temporary = Path(handle.name)
    try:
        temporary.chmod(stat.S_IMODE(path.stat().st_mode) if path.exists() else 0o600)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def save_replacements(replacements: dict[str, str], path: Path | None = None) -> None:
    _save_table("replacements", replacements, path)


def save_snippets(snippets: dict[str, str], path: Path | None = None) -> None:
    _save_table("snippets", snippets, path)


def save_transforms(transforms: dict[str, str], path: Path | None = None) -> None:
    _save_table("transforms", transforms, path)


def save_named_transforms(
    transforms: dict[str, str], keys: dict[str, str], path: Path | None = None
) -> None:
    """The transforms and their shortcuts, each its own table (an empty one: none at all)."""

    path = path or config_dir() / "config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    original = path.read_text(encoding="utf-8") if path.exists() else DEFAULT_CONFIG
    # Both in one write: a rename never lands without its shortcut.
    updated = _with_table(
        _with_table(original, "named_transforms", transforms), "transform_keys", keys
    )
    _atomic_write_toml(path, updated)


def _header(name: str) -> str:
    """A table's header line, which TOML lets carry spaces and a comment ("[a] # note")."""
    return rf"(?m)^[ \t]*\[[ \t]*{name}[ \t]*\][ \t]*(?:#[^\n]*)?$"


# Any header, the next table's or an array of tables' ("[[servers]]").
_ANY_SECTION = _header(r"\[?[^\n\]]+\]?")


def _save_table(name: str, values: dict[str, str], path: Path | None = None) -> None:
    """Rewrite one [name] table of string pairs, leaving the rest of the file as it was."""

    path = path or config_dir() / "config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    original = path.read_text(encoding="utf-8") if path.exists() else DEFAULT_CONFIG
    _atomic_write_toml(path, _with_table(original, name, values))


def _with_table(original: str, name: str, values: dict[str, str]) -> str:
    """The file's text with its [name] table of string pairs replaced (or added)."""

    section = re.search(_header(re.escape(name)), original)
    # JSON strings are valid TOML basic strings, line breaks (\n) included.
    lines = "".join(
        f"{json.dumps(source, ensure_ascii=False)} = {json.dumps(target, ensure_ascii=False)}\n"
        for source, target in sorted(values.items(), key=lambda pair: pair[0].casefold())
    )
    if section:
        next_section = re.search(_ANY_SECTION, original[section.end() :])
        end = section.end() + next_section.start() if next_section else len(original)
        return original[: section.end()] + "\n" + lines + original[end:]
    return original.rstrip() + f"\n\n[{name}]\n" + lines


def save_setting(section_name: str, key: str, value: str | bool, path: Path | None = None) -> None:
    """Persist one string or boolean setting without rewriting unrelated TOML settings."""
    path = path or config_dir() / "config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    original = path.read_text(encoding="utf-8") if path.exists() else DEFAULT_CONFIG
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
        updated = original[: section.end()] + body + original[end:]
    else:
        updated = original.rstrip() + f"\n\n[{section_name}]\n" + setting
    _atomic_write_toml(path, updated)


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
