from __future__ import annotations

import argparse
import contextlib
import io
import json
import logging
import os
import shlex
import shutil
import socket
import sqlite3
import stat
import subprocess
import sys
import time
import webbrowser
from datetime import datetime
from pathlib import Path
from typing import Any

from . import (
    agent_todos,
    build,
    client,
    clips,
    cloud_comparison,
    collections,
    gnome_window,
    one_service,
    outbound,
    own_words,
    published,
    receipt,
    recording_inbox,
    shared_words,
    support,
    uninstall,
    update_flow,
    why_not,
)
from .companion import ASSISTANTS, PRESETS
from .config import (
    ensure_user_dirs,
    load_config,
    read_dashboard_token,
    runtime_dir,
    state_dir,
    write_private_file,
)
from .daemon import Daemon, socket_path
from .dashboard import write_launch_page
from .importers import command as import_command
from .install import (
    HOTKEY,
    LAUNCH_AGENT_LABEL,
    NOTE_BINDING,
    NotNow,
    busy,
    busy_with,
    install,
    install_tray,
    launch_agent_path,
    launchd_domain,
    mark_user_setup,
    talkies_command,
    told_it_waits,
    user_setup_needed,
)
from .looking import looking
from .macos_bundle import default_app_path, running_bundle
from .mcp_install import CLIENTS as MCP_CLIENTS
from .overlay import clock_text
from .platform import IS_MACOS, in_words, python_command
from .store import TranscriptStore, is_private, meeting_title
from .text import for_terminal
from .writeup import DEFAULT_TEMPLATE

# How long a service that has agreed to end may take: it saves what it records, and puts the
# computer's sound and the clipboard back.
ENDING_SECONDS = 20.0


def _app_bundle() -> Path | None:
    """The installed Talkies.app on macOS, if there is one: the one this is (from the disk image,
    wherever it was dragged to), or the one a source install built in ~/Applications."""

    if not IS_MACOS:
        return None
    path = running_bundle() or default_app_path()
    return path if (path / "Contents/MacOS").is_dir() else None


def _open_app(bundle: Path, *, show_window: bool = False) -> int:
    """Launch Talkies.app through LaunchServices, which keeps permissions attributed to it."""

    command = ["/usr/bin/open", "-a", str(bundle)]
    if not show_window:
        command.insert(1, "-g")  # do not bring anything to the front
        command += ["--args", "--background"]
    else:
        command += ["--args", "--show-window"]
    return subprocess.run(command, check=False).returncode


def _start_tray() -> None:
    """Linux: the top-bar icon back with the daemon. Quit Talkies stops both until the next login;
    opening Talkies again (its window, or any command that starts the daemon) brought back only the
    daemon, so the icon stayed away. Only an icon the user has enabled is started."""

    from .install import TRAY_SERVICE

    try:
        enabled = subprocess.run(
            ["systemctl", "--user", "is-enabled", TRAY_SERVICE],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        )
        if enabled.stdout.strip() == "enabled":
            subprocess.run(
                ["systemctl", "--user", "start", TRAY_SERVICE],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=30,
            )
    except (OSError, subprocess.SubprocessError):
        pass


def _start_daemon() -> None:
    if IS_MACOS:
        bundle = _app_bundle()
        if bundle:
            # The app starts (and supervises) the daemon as its child.
            _open_app(bundle)
            return
        command = (
            ["launchctl", "kickstart", f"{launchd_domain()}/{LAUNCH_AGENT_LABEL}"]
            if launch_agent_path().exists()
            else ["false"]
        )
    else:
        command = ["systemctl", "--user", "start", "talkies.service"]
    result = subprocess.run(
        command,
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if not IS_MACOS and result.returncode == 0:
        _start_tray()
    if result.returncode != 0:
        ensure_user_dirs()
        log_path = runtime_dir() / "daemon.log"
        with log_path.open("ab") as log:
            subprocess.Popen(
                python_command("talkies", "daemon"),
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
                start_new_session=True,
            )


CHROMIUM_BROWSERS = (
    "chromium",
    "chromium-browser",
    "google-chrome",
    "google-chrome-stable",
    "brave-browser",
    "microsoft-edge",
)


SNAPS = Path("/snap")


def _launch(command: list[str]) -> bool:
    try:
        subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        return False
    return True


def _default_browser() -> str:
    try:
        result = subprocess.run(
            ["xdg-settings", "get", "default-web-browser"],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return result.stdout.strip().lower()


def _window_log() -> Path | None:
    try:
        ensure_user_dirs()
        return runtime_dir() / "window.log"
    except OSError:
        return None


def _snap_folder(browser: str) -> Path | None:
    """Where a browser that is a snap, as Ubuntu's Firefox is, can read the launch page: of
    /run/user it is let into its own folder only. ``browser``: its desktop file's name, which
    starts with the snap's (firefox_firefox.desktop). None for any other browser."""

    name, underscore, _app = browser.partition("_")
    root = os.environ.get("XDG_RUNTIME_DIR")
    if not (name and underscore and root and (SNAPS / name).is_dir()):
        return None
    return Path(root) / f"snap.{name}"


# Run detached, so it outlives `talkies dashboard`: the browser may take a while to start.
_REMOVE_LATER = "import os, sys, time; time.sleep(float(sys.argv[1])); os.unlink(sys.argv[2])"


def _remove_later(path: Path, delay: float = 60.0) -> None:
    """Remove a launch page once the browser has had time to load it (and the next launch
    removes any left behind)."""

    _launch([sys.executable, "-I", "-c", _REMOVE_LATER, str(delay), str(path)])


def with_dashboard_key(url: str) -> str:
    """``url`` with this launch's dashboard key in its fragment (``#t=``), when it can be read."""

    token = read_dashboard_token()
    return f"{url.split('#', 1)[0]}#t={token}" if token else url


def open_dashboard(url: str, page: str | None = None) -> bool:
    """Open the dashboard on Linux in the Talkies window, else in a window of its own, else in
    the default browser.

    The Talkies window (gnome_window.py, GTK 4 and libadwaita) needs the system Python's gi.
    Without it, a Chromium-based default browser opens the dashboard as an app window, which
    is always raised: a new tab may land in a browser window hidden behind others.
    """

    # The Talkies window reads the dashboard's key itself; a browser is given it in the
    # address's fragment, which it never sends to a server (web/js keeps it for the tab and
    # takes it out of the address). On macOS webbrowser hands the address to osascript on its
    # standard input, and the browser receives it in an Apple event: on no command line.
    if IS_MACOS:
        return webbrowser.open(with_dashboard_key(url))
    # ``page`` (such as "shortcuts", for the top-bar menu's Shortcuts…) reaches only the Talkies
    # window: a browser opens the dashboard on its home page.
    if gnome_window.show(url, page, log=_window_log()):
        return True
    # On Linux every launcher below takes the address as an argument, which another account
    # can read in /proc: the browser opens an owner-only page that carries the key instead.
    token = read_dashboard_token()
    default = _default_browser()
    if token:
        try:
            page = write_launch_page(url, token, _snap_folder(default))
        except OSError:
            logging.getLogger(__name__).warning("Could not write the dashboard's launch page")
        else:
            url = page.as_uri()
            _remove_later(page)
    if any(name in default for name in ("chrom", "brave", "edge")):
        for name in CHROMIUM_BROWSERS:
            executable = shutil.which(name)
            if executable and _launch([executable, f"--app={url}"]):
                return True
    for opener in (["xdg-open", url], ["gio", "open", url]):
        if not shutil.which(opener[0]):
            continue
        try:
            result = subprocess.run(
                opener,
                check=False,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=15,
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        if result.returncode == 0:
            return True
    return webbrowser.open(url)


def send_request(
    request: dict[str, Any], *, autostart: bool = True, timeout: float = 900
) -> dict[str, Any]:
    """Send one request to the daemon.

    Failures come back as ``{"ok": False, "error": ...}``. ``unreachable`` marks a daemon that is
    not running (nothing accepted the connection); ``timeout`` marks one that is running but did
    not answer within ``timeout`` seconds, e.g. because it is transcribing a socket request.
    """

    path = socket_path()
    if not path.exists() and autostart:
        _start_and_wait(path)
    response = client.request(request, timeout=timeout, path=path)
    if autostart and response.get("refused") and _replace_abandoned(path):
        # Nothing was sent: the request goes to the daemon listening now.
        response = client.request(request, timeout=timeout, path=path)
    return response


def _start_and_wait(path: Path) -> None:
    _start_daemon()
    # The app has to start before it starts the daemon, so give it longer.
    for _ in range(150 if _app_bundle() else 50):
        if path.exists():
            break
        time.sleep(0.1)


def _replace_abandoned(path: Path) -> bool:
    """A daemon that crashed leaves its socket behind, and only a missing one starts a daemon:
    when nothing listens on ``path``, remove it and start one. True when a daemon may be
    listening now (started here, or by another client meanwhile).

    One client at a time (several shortcut clients can start at once): the second finds the
    daemon the first started, and never removes its socket."""

    import fcntl

    with (path.parent / "autostart.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        listening = _listening(path)
        if listening is None and path.exists():
            return False  # not a socket this can judge: left alone
        if not listening:
            path.unlink(missing_ok=True)
            _start_and_wait(path)
        return True


def _listening(path: Path) -> bool | None:
    """Whether a daemon listens on the socket at ``path``: asked twice, as a daemon starting
    binds its socket a moment before it listens. None when it can't be told (no file)."""

    for attempt in range(2):
        if attempt:
            time.sleep(0.3)
        probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        probe.settimeout(1.0)
        try:
            probe.connect(str(path))
        except ConnectionRefusedError:
            continue
        except TimeoutError:
            return True  # there, and busy
        except OSError:
            return None
        finally:
            probe.close()
        return True
    return False


def ask_running(request: dict[str, Any]) -> dict[str, Any]:
    """``send_request`` for a command that only reports (``only_reads``): a Talkies that isn't
    running is said to be, and never started. Starting it listens to the keyboard and loads a
    speech model, which nobody asks for by asking how things are."""

    response = send_request(request, autostart=False)
    if response.get("unreachable"):
        message = "Talkies isn't running. `talkies dashboard` opens it."
        if why := why_not.read():
            message = f"Talkies isn't running. It couldn't start: {why}"
        response = {**response, "error": message, "not_running": True}
    return response


def _say(text: str, **how: Any) -> None:
    """``print``, for what can hold other people's words (text.for_terminal)."""

    print(for_terminal(text), **how)


def print_response(response: dict[str, Any], *, quiet: bool = False) -> int:
    if quiet:
        return 0 if response.get("ok") else 1
    if response.get("text"):
        _say(response["text"])
    elif response.get("state"):
        state = response["state"]
        mode = response.get("mode")
        _say(f"{state}{f' ({mode})' if mode else ''}")
    if response.get("note_path"):
        _say(f"Saved: {response['note_path']}", file=sys.stderr)
    if not response.get("ok"):
        prefix = "" if response.get("not_running") else "talkies: "
        _say(f"{prefix}{response.get('error', 'unknown error')}", file=sys.stderr)
        return 1
    return 0


def _mac_checks(config: Any) -> dict[str, bool]:
    from . import mic
    from .audio import recorder_kind

    recorder = recorder_kind(config.audio)
    how = {"native": "microphone helper", "pyav": "PyAV, in-process", "ffmpeg": "ffmpeg"}[recorder]
    if recorder == "native" and mic.available() is None:
        # Still a way to record, though one that can lose sound: no developer tools, or an old Mac.
        how = "PyAV, in-process; no microphone helper"
    checks = {
        f"recording ({how})": recorder != "ffmpeg" or bool(shutil.which("ffmpeg")),
        "pbcopy": bool(shutil.which("pbcopy")),
        "osascript": bool(shutil.which("osascript")),
    }
    bundle = _app_bundle()
    if bundle or not launch_agent_path().exists():
        checks["Talkies.app"] = bundle is not None
    else:
        checks["launch agent (legacy; run `talkies install` to switch to Talkies.app)"] = True
    try:
        import Quartz  # noqa: F401
        import WebKit  # noqa: F401

        checks["PyObjC"] = True
    except ImportError:
        checks["PyObjC"] = False
    from . import audio, systap
    from .macos import running_fn_dictation_apps

    if systap.available():
        print("Meeting speaker audio: talkies-systap (Core Audio process tap)")
    elif audio.default_monitor_source():
        print("Meeting speaker audio: BlackHole")
    else:
        print(
            "Meeting speaker audio: not available. Install the Xcode Command Line Tools "
            "(xcode-select --install) on macOS 14.2+, or BlackHole."
        )

    others = running_fn_dictation_apps()
    checks["no other Fn dictation app running"] = not others
    if others:
        print(f"Quit {', '.join(others)}: it also listens for Fn, so both would dictate.")
    return checks


def doctor(report: Path | None = None) -> int:
    """What Talkies runs on, what it needs and what went wrong: on the screen, and in ``report``
    too, a file for whoever helps (support.py says what is never in it)."""

    if report is not None and not report.parent.is_dir():  # said now, not after all the checks
        print(f"talkies: There is no folder at {report.parent}", file=sys.stderr)
        return 1
    said = io.StringIO()
    code = 1
    try:
        with contextlib.redirect_stdout(said):
            for line in support.about():
                print(line)
            try:
                code = _checks()
            except Exception as exc:  # the rest is what is needed then
                print(f"The checks stopped: {type(exc).__name__}")
                logging.getLogger(__name__).debug("The checks stopped", exc_info=True)
            for line in support.rest():
                print(line)
    finally:
        text = support.without_home(said.getvalue())
        sys.stdout.write(text)
    if report is None:
        return code
    try:
        support.write(report, text)
    except FileExistsError:
        print(f"talkies: {report} is there already; choose another name", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"talkies: {published.problem(exc)}", file=sys.stderr)
        return 1
    print(f"\nWritten to {report}. Read it before you send it to anybody.", file=sys.stderr)
    return code


# The Ubuntu and Debian package of each program looked for below.
LINUX_PACKAGES = {
    "ffmpeg": "ffmpeg",
    "pactl": "pulseaudio-utils",
    "notify-send": "libnotify-bin",
    "xclip": "xclip",
    "xdotool": "xdotool",
    "xprop": "x11-utils",
    "xinput": "xinput",
    "xmodmap": "x11-xserver-utils",
}


def _say_what_to_install(checks: dict[str, bool]) -> None:
    missing = [
        LINUX_PACKAGES[name] for name, ok in checks.items() if not ok and name in LINUX_PACKAGES
    ]
    if missing:
        print(f"Missing: sudo apt install {' '.join(missing)}, then talkies restart")


def _checks() -> int:
    config = load_config()
    if IS_MACOS:
        return _doctor_report(config, _mac_checks(config))
    from . import wayland

    session = wayland.session_type()
    if session == wayland.WAYLAND:
        print("Session: Wayland (hold key from the keyboards, paste through the desktop portal)")
        checks = {
            "ffmpeg": bool(shutil.which("ffmpeg")),
            "pactl": bool(shutil.which("pactl")),
            "notify-send": bool(shutil.which("notify-send")),
        }
        more, advice = wayland.doctor_checks(config.behavior.hold_hotkey)
        checks.update(more)
        for line in advice:
            print(line)
        _say_what_to_install(checks)
        return _doctor_report(config, checks)
    print(
        "Session: X11 (hold key with xinput, paste with xclip and xdotool)"
        if session == wayland.X11
        else "Session: no desktop session found (DISPLAY and WAYLAND_DISPLAY are unset)"
    )
    checks = {
        "ffmpeg": bool(shutil.which("ffmpeg")),
        "pactl": bool(shutil.which("pactl")),
        "xclip": bool(shutil.which("xclip")),
        "xdotool": bool(shutil.which("xdotool")),
        "xprop": bool(shutil.which("xprop")),
        "notify-send": bool(shutil.which("notify-send")),
        "xinput": bool(shutil.which("xinput")) if config.behavior.hold_hotkey else True,
        "xmodmap": bool(shutil.which("xmodmap")) if config.behavior.hold_hotkey else True,
        "X11 session": os.environ.get("XDG_SESSION_TYPE") in {None, "x11"}
        and bool(os.environ.get("DISPLAY")),
    }
    _say_what_to_install(checks)
    return _doctor_report(config, checks)


def _voices_line(config: Any) -> str:
    from . import diarize

    if not config.behavior.separate_speakers:
        return "Telling speakers apart: off"
    if not diarize.runtime_installed():
        return "Telling speakers apart: sherpa-onnx missing (run the installer again)"
    method = config.behavior.speaker_separation
    if not diarize.available(method):
        return "Telling speakers apart: models missing (talkies download-model voices)"
    if diarize.uses_nemotron(method):
        problem = diarize.nemotron_problem()
        if not problem:
            when = "during and after" if config.behavior.live_speakers else "after"
            return (
                f"Telling speakers apart: ready, with Nemotron ({when} each meeting, "
                "on this device)"
            )
        if not diarize.available("classic"):
            return (
                f"Telling speakers apart: Nemotron doesn't load ({problem}), classic models missing"
            )
        return f"Telling speakers apart: ready, the classic way (Nemotron doesn't load: {problem})"
    return "Telling speakers apart: ready (after each meeting, on this device)"


def _doctor_report(config: Any, checks: dict[str, bool]) -> int:
    try:
        import faster_whisper  # noqa: F401

        checks["faster-whisper"] = True
    except ImportError:
        checks["faster-whisper"] = False
    for name, ok in checks.items():
        print(f"{'✓' if ok else '✗'} {name}")
    from .transcriber import resolve_model

    resolved = resolve_model(config.transcription)
    chosen = config.transcription.model
    if "/" in resolved:  # a folder or a repository, whose name may be a client's
        resolved = chosen = support.OWN_MODEL
    print(f"Model: {resolved}" + (f" ({chosen})" if chosen != resolved else ""))
    print(f"Offline inference: {'on' if config.transcription.offline else 'off'}")
    if not IS_MACOS:
        from .audio import default_monitor_source

        monitor = default_monitor_source() if shutil.which("pactl") else None
        found = (
            "the computer's own sound" if monitor else "no monitor source (is PulseAudio running?)"
        )
        print(f"Meeting speaker audio: {found}")
    print(_voices_line(config))
    print(_write_up_line(config))
    response = send_request({"command": "status"}, autostart=False)
    print(f"Daemon: {'not running' if response.get('unreachable') else response.get('state', '?')}")
    granted = response.get("permissions")
    if isinstance(granted, dict):
        # Reported by the daemon itself: macOS grants these per binary, so the terminal's
        # own permissions say nothing about the daemon's.
        for name, ok in granted.items():
            checks[f"daemon {name.replace('_', ' ')}"] = bool(ok)
            print(f"{'✓' if ok else '✗'} daemon {name.replace('_', ' ')} permission")
        if not all(granted.values()):
            # Under Talkies.app the app is what macOS asks about; a bare daemon is the Python.
            subject = "Talkies" if _app_bundle() else os.path.realpath(sys.executable)
            print(
                f"  Allow {subject} under System Settings → "
                "Privacy & Security → Accessibility and Input Monitoring. It takes effect "
                "within a few seconds.\n  If a switch is on already, turn it off and on again: "
                "after an update it may no longer count."
            )
    return 0 if all(checks.values()) else 1


def _write_up_line(config: Any) -> str:
    """Which model would write up meetings; informational, not a check."""

    from .llm import CLI_PROVIDERS, cli_provider
    from .writeup import find_model

    provider_id = config.behavior.notes_provider
    if provider_id in CLI_PROVIDERS:
        provider = cli_provider(provider_id, model=config.behavior.notes_provider_model)
        if provider is None:
            return f"Meeting write-ups: {CLI_PROVIDERS[provider_id][1]} is chosen but not installed"
        return (
            f"Meeting write-ups: with {provider.summary_label} "
            f"(sends transcripts to {provider.company}; private meetings never)"
        )
    try:
        local = find_model(config.behavior.notes_model_url, config.behavior.notes_model)
    except ValueError as exc:
        chosen = config.behavior.notes_model
        why = str(exc).replace(chosen, support.model_shown(chosen)) if chosen else exc
        return f"Meeting write-ups: {why}"
    if local is None:
        return (
            "Meeting write-ups: with Claude or ChatGPT (no local model running; start Ollama "
            "or LM Studio to write them on this computer)"
        )
    named = support.model_shown(local.model)
    return f"Meeting write-ups: on this computer with {named} ({local.server})"


def _transcribe_files(args: argparse.Namespace) -> int:
    """talkies transcribe: files in, text or subtitles out, with the local model."""

    from dataclasses import replace

    from .subtitles import FORMATS, render, transcribe_file
    from .text import normalize_text, vocabulary_terms
    from .transcriber import make_transcriber

    if args.output and len(args.files) > 1:
        print("talkies: --output takes one input file", file=sys.stderr)
        return 2
    fmt = args.format
    if fmt is None:
        suffix = args.output.suffix.lstrip(".").lower() if args.output else ""
        fmt = suffix if suffix in FORMATS else "txt"
    to_files = bool(args.output) or len(args.files) > 1
    if to_files:
        # Checked before anything is written: an output that is one of the inputs would
        # truncate that recording, and two inputs writing one output would keep only the last.
        targets = [args.output or path.with_suffix(f".{fmt}") for path in args.files]
        inputs = {path.resolve() for path in args.files}
        seen: set[Path] = set()
        for target in targets:
            resolved = target.resolve()
            # samefile also catches a hard link, or other letter case on a Mac's disk.
            if resolved in inputs or (
                target.exists() and any(_same_file(target, path) for path in args.files)
            ):
                print(f"talkies: {target} is an input file; choose another output", file=sys.stderr)
                return 2
            if resolved in seen:
                print(
                    f"talkies: two inputs would both be written to {target}; "
                    "transcribe them separately with --output",
                    file=sys.stderr,
                )
                return 2
            seen.add(resolved)
    config = load_config()
    # Automatic's Nano is for dictation: it has no word times, which subtitles and --speakers go by,
    # and knows English alone. Files keep the Parakeet or Whisper that Automatic has without it.
    transcription = replace(config.transcription, auto_nano=False)
    if args.model:
        transcription = replace(transcription, model=args.model)
    transcriber = make_transcriber(transcription, fallback=True)
    behavior = config.behavior
    vocabulary = (
        vocabulary_terms(transcription.initial_prompt, config.replacements)
        if behavior.spell_vocabulary
        else None
    )

    def clean(text: str) -> str:
        # By default, keep the meeting transcript. Written output opts into local formatting.
        return normalize_text(
            text,
            replacements=config.replacements,
            spoken_commands=False,
            fillers=behavior.remove_fillers,
            vocabulary=vocabulary,
            code=args.written,
            numbers=args.written,
        )

    failed = 0
    for path in args.files:
        chosen = path.with_suffix(f".{fmt}")
        if to_files and not args.output and not args.replace and os.path.lexists(chosen):
            # A name Talkies chose may be the person's own notes on the recording.
            print(
                f"talkies: {chosen} is there already, so {path.name} was left out. "
                "To write over such files, add --replace",
                file=sys.stderr,
            )
            failed += 1
            continue
        started = time.perf_counter()
        try:
            with own_words.listening_for(vocabulary or ()):
                if args.speakers:
                    from . import file_speakers

                    lines, voices = file_speakers.transcribe(
                        path, transcriber, clean, method=behavior.speaker_separation
                    )
                    output = file_speakers.render(lines, voices, fmt)
                    seconds = max((line["end"] for line in lines), default=0.0)
                else:
                    segments = transcribe_file(path, transcriber, clean)
                    output = render(segments, fmt)
                    seconds = segments[-1][1] if segments else 0.0
        except Exception as exc:  # a file ffmpeg can't read, a model that can't load
            # ffmpeg's errors name the file as the system's do, but aren't all an OSError.
            named = getattr(exc, "filename", None)
            why = published.problem(exc) if named else f"{path}: {exc}"
            print(f"talkies: {why}", file=sys.stderr)
            failed += 1
            continue
        took = time.perf_counter() - started
        if to_files:
            target = args.output or chosen
            target.write_text(output, encoding="utf-8")
            print(f"{target} ({_clock(seconds)} of speech in {took:.1f} s)", file=sys.stderr)
        else:
            sys.stdout.write(output)
            print(f"({_clock(seconds)} of speech in {took:.1f} s)", file=sys.stderr)
    return 1 if failed else 0


def _same_file(first: Path, second: Path) -> bool:
    try:
        return first.samefile(second)
    except OSError:
        return False


def _clock(seconds: float) -> str:
    minutes, secs = divmod(round(seconds), 60)
    return (
        f"{minutes // 60}:{minutes % 60:02d}:{secs:02d}"
        if minutes >= 60
        else f"{minutes}:{secs:02d}"
    )


def _at_a_terminal() -> bool:
    """Whether a person typed the command, rather than a shortcut or a program running it."""

    return any(stream is not None and stream.isatty() for stream in (sys.stdin, sys.stdout))


def _is_read() -> bool:
    """Whether somebody reads what is printed: a person, or a program that keeps it, as an AI
    assistant finding out what ``talkies`` is does. What a desktop shortcut prints goes nowhere."""

    if _at_a_terminal():
        return True
    try:
        kind = os.fstat(sys.stdout.fileno()).st_mode
    except (AttributeError, OSError, ValueError):  # none, or closed
        return False
    return stat.S_ISFIFO(kind) or stat.S_ISREG(kind)


def _export_benchmark(output: Path) -> int:
    """talkies export-benchmark: corrected words beside their sound, in a file only the owner can
    read. A file that is there is replaced only after a yes."""

    if output.is_dir():
        print(f"talkies: {output} is a folder: name a file in it", file=sys.stderr)
        return 1
    if output.exists():
        answer = ""
        if sys.stdin.isatty():
            with contextlib.suppress(EOFError):
                answer = input(f"{output} is there already. Replace it? [y/N] ")
        if answer.strip().lower() not in {"y", "yes"}:
            print(f"talkies: {output} is there already, and was left alone", file=sys.stderr)
            return 1
    store = TranscriptStore()
    pairs = store.corrected_pairs()
    write_private_file(output, json.dumps(pairs, indent=2) + "\n")
    print(f"Wrote {len(pairs)} corrected pair{'' if len(pairs) == 1 else 's'} to {output}")
    if kept_back := store.corrected_kept_back():
        print(f"Left out {kept_back} that {'is' if kept_back == 1 else 'are'} private or discarded")
    return 0


def _fetch_model(model: str) -> int:
    """``_download_model``, saying so when "Never send anything" (or an unwritable record of
    what left this computer) stops it, or anything else: no network, a full disk, a wrong name."""

    try:
        return _download_model(model)
    except outbound.Blocked as exc:
        print(f"talkies: {exc}", file=sys.stderr)
    except Exception as exc:  # noqa: BLE001 - the hub's errors have no kind in common
        print(f"talkies: couldn't download it: {_said(exc)}", file=sys.stderr)
    return 1


def _download_model(model: str) -> int:
    """Download a model for offline use. "auto" fetches the default for the configured
    language (Parakeet v3 where it runs) and the Whisper model that stands in for it if
    Parakeet ever cannot load (small.en for English)."""

    from . import diarize, parakeet

    if model == "auto":
        from . import speech_model
        from .transcriber import whisper_stand_in

        transcription = load_config().transcription
        wanted = list(
            dict.fromkeys([speech_model.wanted(transcription), whisper_stand_in(transcription)])
        )
        if diarize.runtime_installed():
            wanted.append("voices")
        speech, *others = wanted
        if other := speech_model.also_wanted(transcription):  # for meetings and voice notes
            others.insert(0, other)
        if code := _download_model(speech):
            # Nano's runtime may not install: Parakeet then dictates too, as it always did.
            if other is None or _fetch_model(other):
                return code
            others.remove(other)
        for name in others:  # the installers ask only whether there is a model to dictate with
            if _fetch_model(name):
                print(
                    f"Dictation works without it. To try again: talkies download-model {name}",
                    file=sys.stderr,
                )
        return 0
    if model == "voices":
        try:
            paths = diarize.model_files(offline=True)
            print("Already available offline: voice models (telling speakers apart)")
        except Exception:
            print("Downloading the voice models for telling speakers apart…")
            paths = diarize.model_files(offline=False)
        print(f"Ready: {paths[1].parent}")
        _download_nemotron()
        return 0
    from . import speech_model

    model = model.removeprefix("whisper:")
    if parakeet.is_parakeet(model) and not parakeet.runtime_installed():
        print(f"{model} needs parakeet-mlx (Apple Silicon) or onnx-asr: run the installer again")
        return 1
    from . import nano, qwen
    from .transcriber import model_available

    runtime = speech_model.runtime_of(model)  # Qwen3-ASR's or Nano's environment of its own
    automatic = model == nano.AUTOMATIC and nano.automatic(load_config().transcription)
    if nano.is_nano(model) and not automatic:
        print(f"{nano.label(model)} is experimental. For English dictation only when selected.")
    if qwen.is_qwen(model) and not qwen.runtime_installed():
        print(f"Installing {qwen.LABEL}'s runtime (PyTorch, a gigabyte or more) with uv…")
    if nano.is_nano(model) and not runtime.runtime_installed() and not runtime.unsupported():
        if runtime is nano:
            print(f"Installing {nano.label(model)}'s runtime (MLX, about half a gigabyte) with uv…")
        else:
            print(f"Installing {nano.label(model)}'s native runtime…")
    path = speech_model.local_path(model)
    if path is not None and nano.is_nano(model) and not nano.verified_copy(path, model):
        path = None  # Repair damaged conversions even if the file size still looks correct.
    if path is not None and parakeet.is_parakeet(model) and not parakeet.verified_copy(path):
        path = None  # the same for Parakeet's half-size file
    if path is not None and (runtime is None or model_available(model)):
        print(f"Already available offline: {model}")
        if parakeet.is_parakeet(model) and parakeet.outdated(model, path):
            print(f"Downloading a better version of {model}…")
            try:
                path = speech_model.fetch(model, terminal=True)
            except outbound.Blocked:
                raise
            except Exception as exc:  # noqa: BLE001 - what is here goes on working
                print(f"talkies: {exc}. The version that is here stays in use", file=sys.stderr)
    else:
        print(f"Downloading {model} for offline use…")
        if model == nano.AUTOMATIC:
            nano.keep_parakeet(load_config().transcription)
        try:
            path = speech_model.fetch(model, terminal=True)
        except RuntimeError as exc:
            if runtime is None:
                raise
            # uv missing, its install failed, or (Nano) a computer it doesn't run on
            print(f"talkies: {exc}", file=sys.stderr)
            return 1
    print(f"Ready: {path}")
    if nano.is_nano(model) and not automatic:
        print(f'To dictate with it: model = "{model}" under [transcription] in config.toml')
        if not parakeet.available(parakeet.DEFAULT):
            print(
                f"Its fallback, {parakeet.DEFAULT}, isn't downloaded: run talkies download-model "
                f"{parakeet.DEFAULT}"
            )
    return 0


def _download_nemotron() -> None:
    """Nemotron, beside the voice models: it finds who spoke when better than they do.

    Optional: when it isn't part of this install, the setting is "classic", or the download
    fails, meetings are told apart the classic way and setup carries on.
    """

    try:
        method = load_config().behavior.speaker_separation
    except Exception as exc:  # noqa: BLE001 - the voice models are in; this part is optional
        print(f'Couldn\'t read the settings ({exc}); Nemotron is fetched as for "auto"')
        method = "auto"
    if method == "classic":
        return
    try:
        from . import nemotron
    except ImportError:
        return
    try:
        try:
            path = nemotron.model_files(offline=True)
            print("Already available offline: Nemotron (who spoke when)")
        except Exception:  # noqa: BLE001 - not in the cache yet
            print(f"Downloading Nemotron for telling speakers apart ({NEMOTRON_SIZE} more)…")
            path = nemotron.model_files(offline=False)
    except Exception as exc:  # noqa: BLE001 - optional: the classic way still works
        print(f"Couldn't download Nemotron ({exc}); speakers are told apart the classic way")
        return
    print(f"Ready: {path}")


# A packaged install (the .deb) sets itself up for each user the first time it runs: the
# speech models, the background service and the keyboard shortcuts. Not before these: the
# service itself and the top-bar icon (a service too), the setup and downloads, an assistant's
# MCP pipe (stdout is its protocol), a coding agent's hook, checks, files turned into text (which
# scripts/hears.py has a package do that nobody has set up), and the macOS app.
NO_SETUP = {
    "agent-waiting",
    "reply",
    "daemon",
    "install",
    "setup",
    "download-model",
    "mcp",
    "doctor",
    "app",
    "build-app",
    "transcribe",
    "tray",
    "update",
    "uninstall",
}
NEMOTRON_SIZE = "about 400 MB"
VOICES_BYTES = 430_000_000  # that and the voice models


def _models_size() -> str:
    """What ``setup`` downloads: the speech model, the Whisper that stands in for it, the voice
    models and Nemotron. More where the GPU has room for a larger Whisper (transcriber.py)."""

    from . import speech_model
    from .transcriber import whisper_stand_in

    config = load_config().transcription
    names = {speech_model.wanted(config), whisper_stand_in(config)}
    names |= {other} if (other := speech_model.also_wanted(config)) else set()
    size = sum(speech_model.approximate_size(name) or 0 for name in names) + VOICES_BYTES
    return f"about {size / 1e9:.1f} GB"


def only_reads(args: argparse.Namespace) -> bool:
    """Whether a command only reports. Such a command never starts Talkies (``ask_running``).
    It skips ``_first_run`` too: setting Talkies up for this user starts it, and restarting it
    after an upgrade would end a recording. CRM metadata edits likewise require an already
    running service and must not trigger setup or a restart."""

    command, action = args.command, getattr(args, "action", None)
    return (
        command
        in {
            "status",
            "history",
            "captions",
            "draft",
            "format",
            "crm",
            "collection",
            "todos",
            "receipt",
        }
        or (command == "inbox" and (args.inbox_action != "scan" or not args.apply))
        or (command == "shared-words" and args.shared_action in {None, "status"})
        or (command == "folders" and action in {None, "list"})
        or (command == "templates" and action in {None, "list", "show"})
        or (command == "mode" and not (args.clear or args.default or " ".join(args.name).strip()))
        or (command == "transform" and not " ".join(args.name).strip())
        or (command == "speakers" and not (args.name or args.again or args.forget is not None))
        or (command == "chat" and args.show)
        or (command == "context" and args.print)
        or (command == "calendar" and not args.allow)
        or (command == "import" and not (args.apply or args.undo))
        or (command == "export-dictionary" and args.output is None)
        or (command == "update" and args.check)
        or (command == "uninstall" and args.dry_run)
    )


def _terminal(command: list[str]) -> list[str] | None:
    """``command`` in a new terminal window, so a setup opened from the app grid shows its
    download's progress."""

    for name, flag in (("gnome-terminal", "--"), ("kgx", "--"), ("x-terminal-emulator", "-e")):
        executable = shutil.which(name)
        if executable:
            return [executable, flag, *command]
    return None


def _update_waits() -> None:
    """Say that the version just installed starts later. Opened from the app grid or by a
    shortcut, there is no terminal to read it in: a notification too, once for each version."""

    print(
        "Talkies was updated. The new version starts once nothing is being recorded, "
        "transcribed or written up.",
        file=sys.stderr,
    )
    if not sys.stderr.isatty() and not told_it_waits():
        from .daemon import notify

        notify(
            "Talkies was updated",
            "Talkies is busy now. Open it again when nothing is being recorded, transcribed or "
            "written up, and the new version starts.",
        )


def _upgraded() -> None:
    """After the service has restarted on the version just installed: the top-bar icon too, and a
    note that it is done. A failure is said, and never keeps the command from what it is for."""

    try:
        # The icon came after the first packages: set it up for users who set up an earlier one.
        install_tray()
        mark_user_setup()
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"talkies: couldn't finish the update: {exc}", file=sys.stderr)


def _first_run(command: str | None) -> int | None:
    """This user's setup, when a packaged install needs it before ``command``.

    None to go on with ``command``; else the exit status to stop with.
    """

    if IS_MACOS or command in NO_SETUP:
        return None
    needed = user_setup_needed()
    if needed is None:
        return None
    if needed == "upgraded":
        if command == "restart":  # which does this itself, or says why not
            return None
        # The service still runs the version before the upgrade until it restarts. Not while that
        # would cut a recording off, or lose what is being made of one: the Mac's installer asks
        # the same (busy). It stays to be done, by the next command that finds Talkies idle, and
        # the window says that it waits (update_flow.Updates.waiting).
        if busy():
            _update_waits()
            return None
        subprocess.run(
            ["systemctl", "--user", "try-restart", "talkies.service"],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        _upgraded()
        return None
    if sys.stdin.isatty() and sys.stdout.isatty():
        status = setup()
        if status:
            return status
        return 0 if command is None else None  # a bare `talkies` would start dictating
    # From the app grid (no terminal): the service and shortcuts now, then on to the window,
    # whose Home downloads the speech model with its progress. A terminal only when that fails,
    # to show why. What setup says is never part of what the command prints.
    with contextlib.redirect_stdout(sys.stderr):
        status = setup(models=False)
    if status == 0:
        return 0 if command is None else None
    # The window opens at the end of a setup that goes on. Any other command was left undone.
    status = 0 if command in {None, "dashboard"} else 1
    if status:
        print(
            f"talkies: Talkies isn’t set up yet, so `talkies {command}` wasn’t run. "
            "Run it again after `talkies setup`.",
            file=sys.stderr,
        )
    talkies = talkies_command()
    terminal = _terminal([*talkies, "setup", "--open"])
    if terminal and _launch(terminal):
        return status
    from .daemon import notify

    notify(
        "Setting up Talkies",
        f"Downloading the speech models ({_models_size()}). Talkies opens when they are ready.",
    )
    ensure_user_dirs()
    with (runtime_dir() / "setup.log").open("ab") as log:
        subprocess.Popen(
            [*talkies, "setup", "--open"],
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            start_new_session=True,
        )
    return status


def setup(*, open_window: bool = False, hotkey: str = HOTKEY, models: bool = True) -> int:
    """Set Talkies up for this user: the speech models, then the service and shortcuts.

    A packaged install runs it on its first use (_first_run); ``talkies setup`` runs it again.
    Without ``models`` (a first run from the app grid) the window downloads the speech model
    instead, on its Home page.
    """

    import fcntl

    ensure_user_dirs()
    lock = (state_dir() / "setup.lock").open("w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("Talkies is already being set up in another window.")
        return 0
    print("Setting up Talkies for you. This happens once.\n")
    downloaded = 0
    if models:
        print(f"1. The speech models ({_models_size()}). They stay on this computer.")
        try:
            downloaded = _fetch_model("auto")
        except Exception as exc:  # the network, the disk, the model hub: say so and go on
            print(f"   Couldn't download them: {exc}")
            downloaded = 1
        print("\n2. Talkies' background service and keyboard shortcuts.")
    else:
        print("Talkies' background service and keyboard shortcuts.")
    waits: list[bool] = []
    try:
        service_path, hotkey_command = install(hotkey, when_busy=lambda: waits.append(True))
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        print(f"   Couldn't set them up: {exc}")
        service_path = None
    else:
        print(f"   Service: {service_path}")
        if hotkey_command:
            print(f"   Dictation: {hotkey} (press, speak, press again)")
            print(f"   Voice note: {NOTE_BINDING} (again to save)")
    if downloaded == 0 and service_path:
        mark_user_setup(restarted=not waits)
        if waits:
            _update_waits()
        if models:
            print("\nTalkies is ready. Press Ctrl+Super+Space, speak, then press it again.")
        else:
            print("\nNext, download the speech model in the Talkies window, on its Home page.")
        if open_window:
            main(["dashboard"])
        return 0
    print("\nSetup didn't finish. Run `talkies setup` to try again.")
    if open_window and sys.stdin.isatty():
        with contextlib.suppress(EOFError, KeyboardInterrupt):
            input("Press Enter to close this window.")
    return 1


def import_wispr(args: argparse.Namespace) -> int:
    from . import wispr
    from .config import save_initial_prompt, save_replacements

    database = args.database or wispr.default_database()
    if not database.exists():
        print(f"talkies: no Wispr Flow database at {database}", file=sys.stderr)
        return 1
    try:
        entries = wispr.read_dictionary(database)
    except sqlite3.Error as exc:
        print(f"talkies: could not read {database}: {exc}", file=sys.stderr)
        return 1
    config = load_config()
    imported = entries.talkies_replacements(include_snippets=args.include_snippets)
    replacements = {**config.replacements, **imported}
    prompt = entries.initial_prompt()
    current_prompt = config.transcription.initial_prompt
    write_prompt = bool(prompt) and (
        not current_prompt or current_prompt == prompt or args.replace_prompt
    )
    print(f"Vocabulary terms: {len(entries.vocabulary)} → transcription.initial_prompt")
    print(f"Replacements: {len(imported)} imported ({len(replacements)} in total)")
    if prompt and not write_prompt:
        print("Kept your existing initial_prompt; pass --replace-prompt to use Wispr's terms.")
    if args.dry_run:
        print(f"initial_prompt = {json.dumps(prompt, ensure_ascii=False)}")
    else:
        save_replacements(replacements, was=config.replacements)
        if write_prompt:
            save_initial_prompt(prompt)
        print("Saved. Run `talkies restart` to apply.")
    if args.history:
        new, known = wispr.import_history(TranscriptStore(), database, dry_run=args.dry_run)
        print(
            f"History: {new} dictations {'to import' if args.dry_run else 'imported'}"
            + (f" ({known} already there)" if known else "")
        )
    if args.benchmark:
        summary = wispr.export_benchmark(args.benchmark, database)
        print(
            f"Benchmark set: {summary.exported} clips "
            f"({summary.audio_seconds / 60:.1f} min) → {summary.manifest_path}"
        )
    return 0


HOTKEY_HELP = f"Linux: the keys that start a dictation ({HOTKEY.replace('%', '%%')} unless you say)"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="talkies",
        description="Private, local-first dictation and meeting transcription",
    )
    parser.add_argument("--version", action="version", version=build())
    subparsers = parser.add_subparsers(
        dest="command", metavar="COMMAND", title="commands", help="talkies COMMAND --help says more"
    )
    subparsers.add_parser("toggle", help="start a dictation; again to finish and paste it")
    subparsers.add_parser("note", help="start a voice note; again to save it")
    subparsers.add_parser(
        "command",
        help="Command Mode: say what to do with the selected text; again to do it",
    )
    reply = subparsers.add_parser(
        "reply", help="draft a reply to a text you give it, with a model on this computer"
    )
    reply.add_argument("instruction", nargs="+", help="what you want the reply to say")
    reply.add_argument(
        "--reference",
        required=True,
        metavar="FILE",
        help="UTF-8 conversation or reference file; - reads piped input",
    )
    subparsers.add_parser(
        "meeting", help="start recording a meeting, you and the call; again to save it"
    )
    crm = subparsers.add_parser(
        "crm", help="see or attach a meeting's CRM IDs, or preview its webhook"
    )
    crm.add_argument("transcript_id", type=int, help="saved meeting ID")
    crm.add_argument("--deal", default=None, help="exact deal ID")
    crm.add_argument("--contact", default=None, help="exact contact ID")
    crm.add_argument("--company", default=None, help="exact company ID")
    crm.add_argument("--clear", action="store_true", help="remove all CRM links")
    crm.add_argument(
        "--preview", metavar="DESTINATION", help="what Share would send to this webhook, by name"
    )
    crm.add_argument("--transcript", action="store_true", help="include transcript in the preview")
    from . import visual

    visual.arguments(
        subparsers.add_parser(
            "visual", help="put a picture and what to do about it on one page, for a coding agent"
        )
    )
    captions = subparsers.add_parser(
        "captions", help="follow a meeting in two languages, with a model on this computer"
    )
    captions.add_argument("--to", required=True, help="translation language, such as French")
    captions.add_argument("--server", default="", help="local OpenAI-compatible model URL")
    captions.add_argument("--model", default="", help="local model name")
    captions.add_argument("--interval", type=float, default=2, help="poll interval in seconds")
    captions.add_argument(
        "--timeout", type=float, default=15, help="translation timeout in seconds"
    )
    captions.add_argument(
        "--json", action="store_true", help="print caption revisions as JSON lines"
    )
    captions.add_argument(
        "--once", action="store_true", help="translate the current snapshot and end"
    )

    draft = subparsers.add_parser("draft", help="follow the words of a voice note as you speak")
    draft.add_argument("--once", action="store_true", help="print one snapshot and close the view")
    mode = subparsers.add_parser(
        "mode",
        help="list the modes, or pick one for the next dictation, such as Exact",
    )
    mode.add_argument("name", nargs="*", help="the mode's name (see Modes in the window)")
    which = mode.add_mutually_exclusive_group()
    which.add_argument("--clear", action="store_true", help="take back the mode picked")
    which.add_argument("--default", action="store_true", help="make it the default from now on")
    transform = subparsers.add_parser(
        "transform",
        help='rewrite the selected text with a saved transform, such as "Fix grammar"; '
        "with no name, list them",
    )
    transform.add_argument("name", nargs="*", help="the transform's name (see Settings)")
    start = subparsers.add_parser("start", help="begin recording")
    start.add_argument(
        "--mode", choices=["dictation", "note", "meeting", "command"], default="dictation"
    )
    subparsers.add_parser("stop", help="finish what is being recorded, and paste or save it")
    subparsers.add_parser(
        "pause",
        help="pause the meeting, voice note or hands-free dictation being recorded: nothing is "
        "captured",
    )
    subparsers.add_parser("resume", help="go on recording what was paused")
    cue = subparsers.add_parser(
        "cue", help="hands-free in a mode with cue words: go to the next one, or back one"
    )
    cue.add_argument("way", nargs="?", choices=["next", "back"], default="next")
    subparsers.add_parser(
        "read",
        help="read the selected text aloud, or the last dictation; again stops it",
    )
    context = subparsers.add_parser(
        "context",
        help="the meeting so far, for an AI assistant: paste, copy or print it",
    )
    ask = subparsers.add_parser(
        "ask", help="open Claude or ChatGPT with the meeting so far and a question"
    )
    ask.add_argument("assistant", choices=sorted(ASSISTANTS), nargs="?", default="claude")
    for meeting_parser in (context, ask):
        meeting_parser.add_argument(
            "--minutes", type=float, help="only the last N minutes (default: all of it)"
        )
        meeting_parser.add_argument("--preset", choices=sorted(PRESETS), help="question to add")
    chat = subparsers.add_parser(
        "chat",
        help="ask about a meeting in its chat, which remembers what was asked (the meeting being "
        "recorded, else the latest)",
    )
    chat.add_argument("question", nargs="*", help="what to ask")
    chat.add_argument("--meeting", type=int, help="a saved meeting's id (see talkies history)")
    chat.add_argument(
        "--preset",
        choices=sorted(key for key, (_label, asked) in PRESETS.items() if asked),
        help="ask a starter question instead",
    )
    chat.add_argument(
        "--yes",
        action="store_true",
        help="agree to send it to Claude Code or Codex (asked once for each)",
    )
    chat_do = chat.add_mutually_exclusive_group()
    chat_do.add_argument("--show", action="store_true", help="print the chat so far")
    chat_do.add_argument(
        "--clear", action="store_true", help="delete the chat, and Claude Code's or Codex's copy"
    )
    private = subparsers.add_parser(
        "private",
        help="keep the meeting being recorded (or a saved one) away from AI assistants",
    )
    private.add_argument("state", choices=["on", "off"], nargs="?", default="on")
    private.add_argument(
        "transcript_id", nargs="?", type=int, help="a saved meeting's, note's or dictation's id"
    )
    speakers = subparsers.add_parser(
        "speakers",
        help="list, name or tell apart again the speakers in a meeting (the latest by default)",
    )
    speakers.add_argument("transcript_id", nargs="?", type=int, help="a saved meeting's id")
    speakers.add_argument(
        "--name",
        action="append",
        default=[],
        metavar="VOICE=NAME",
        help="name a voice, e.g. --name them-2=Priya (the same name twice merges them)",
    )
    speakers.add_argument("--again", action="store_true", help="tell the voices apart again")
    speakers.add_argument("--people", action="store_true", help="the people Talkies knows by voice")
    speakers.add_argument(
        "--forget", metavar="NAME", help="forget a person's voice (meetings keep the name)"
    )
    calendar = subparsers.add_parser(
        "calendar",
        help="whether Talkies can read your calendar (Settings, Connections), and the next meeting",
    )
    calendar.add_argument(
        "--next", action="store_true", help="the next meeting in the hour, with its brief"
    )
    calendar.add_argument(
        "--allow", action="store_true", help="ask macOS for calendar access, as Talkies"
    )
    write = subparsers.add_parser(
        "write-up",
        help="write up notes for the latest (or a given) meeting: on this computer, or with "
        "Claude or ChatGPT",
    )
    write.add_argument("transcript_id", nargs="?", type=int, help="meeting id (see history)")
    write.add_argument(
        "--template",
        default=DEFAULT_TEMPLATE,
        help="a template's id or name: general, standup, one_on_one, interview, customer, or "
        "one of yours (talkies templates)",
    )
    write.add_argument(
        "--with",
        dest="assistant",
        choices=["local", *sorted(ASSISTANTS)],
        default="local",
        help="local: a model on this computer (Ollama, LM Studio, llama-server); default",
    )
    delivery = context.add_mutually_exclusive_group()
    delivery.add_argument("--copy", action="store_true", help="copy instead of pasting")
    delivery.add_argument("--print", action="store_true", help="print instead of pasting")
    subparsers.add_parser("cancel", help="stop recording without pasting; History keeps it")
    undo = subparsers.add_parser("undo", help="paste the last cancelled dictation")
    undo.add_argument(
        "transcript_id", nargs="?", type=int, help="its number in talkies history (or the last one)"
    )
    subparsers.add_parser(
        "undo-paste", help="undo the dictation just pasted, like Undo on the pill (10 seconds)"
    )
    dashboard = subparsers.add_parser("dashboard", help="open the Talkies window")
    dashboard.add_argument("--no-open", action="store_true", help="only print its address")
    dashboard.add_argument("--page", help="the window's page to open, such as shortcuts")
    dashboard.add_argument(
        "--live-panel",
        nargs="?",
        const="toggle",
        choices=("toggle", "show"),
        help="show the live panel (the live transcript and the meeting's chat), or hide it",
    )
    subparsers.add_parser("status", help="whether Talkies is running, and recording")
    formatter = subparsers.add_parser(
        "format", help="print a dictation's final text, for a formatter of your own"
    )
    formatter.add_argument("transcript_id", nargs="?", type=int, help="a saved dictation's id")
    formatter.add_argument("--latest", action="store_true", help="the latest eligible dictation")
    formatter.add_argument(
        "--follow", action="store_true", help="watch new final dictations as JSON lines"
    )
    history = subparsers.add_parser(
        "history",
        help="list recent dictations, voice notes and meetings, with their numbers",
        description="The newest first, each with the number that clip, chat, speakers and the "
        "other commands ask for. To find a meeting among the dictations: "
        "talkies history --mode meeting",
    )
    history.add_argument("--limit", type=int, default=10, help="how many (10, at most 100)")
    history.add_argument("--search", metavar="TEXT", help="only those containing TEXT")
    history.add_argument(
        "--folder", metavar="NAME", help="only those in this folder (none: in no folder)"
    )
    history.add_argument(
        "--mode", choices=["dictation", "note", "meeting"], help="only this kind of recording"
    )
    folders = subparsers.add_parser(
        "folders", help="list, make, rename or delete folders, and file items in them"
    )
    folders_do = folders.add_subparsers(dest="action")
    folders_do.add_parser("list", help="every folder, with how many items (the default)")
    made = folders_do.add_parser("create", help="make a folder")
    made.add_argument("name", help="what to call it")
    made.add_argument("--rule", default="", metavar="TEXT", help="meetings whose title has TEXT")
    renamed = folders_do.add_parser("rename", help="rename a folder")
    renamed.add_argument("folder", help="name or id")
    renamed.add_argument("name", help="what to call it from now on")
    ruled = folders_do.add_parser(
        "rule", help="file meetings whose title contains TEXT here as they are saved"
    )
    ruled.add_argument("folder", help="name or id")
    ruled.add_argument("text", nargs="?", default="", help="nothing to turn the rule off")
    deleted = folders_do.add_parser("delete", help="delete a folder; what is in it stays")
    deleted.add_argument("folder", help="name or id")
    moved = folders_do.add_parser("move", help="file items in a folder (see talkies history)")
    moved.add_argument("ids", type=int, nargs="+", metavar="ID", help="their numbers there")
    where = moved.add_mutually_exclusive_group(required=True)
    where.add_argument("--to", metavar="FOLDER", help="name or id")
    where.add_argument("--out", action="store_true", help="take them out of their folder")
    shadows = subparsers.add_parser(
        "shadow", help="the shadow cleanup's versions of your dictations, for judging offline"
    )
    shadows_do = shadows.add_subparsers(dest="action")
    exported = shadows_do.add_parser(
        "export", help="write dictations with a shadow version as JSON lines (never private ones)"
    )
    exported.add_argument(
        "--since", default="all", metavar="WHEN", help="7d, 12h, 2w or a date (default: all)"
    )
    exported.add_argument(
        "--out", type=Path, metavar="FILE", help="default: a new file in Talkies' state folder"
    )
    templates = subparsers.add_parser(
        "templates", help="list, add, change, duplicate or delete write-up templates"
    )
    templates_do = templates.add_subparsers(dest="action")
    templates_do.add_parser("list", help="every template, built-in and yours (the default)")
    show = templates_do.add_parser("show", help="what a template asks the notes model")
    show.add_argument("template", help="id or name")
    for verb, about in (("add", "make a template"), ("edit", "change one of your templates")):
        made = templates_do.add_parser(verb, help=about)
        if verb == "edit":
            made.add_argument("template", help="id or name")
        made.add_argument("--name", required=verb == "add", help="what to call it")
        made.add_argument(
            "--instructions", help="what the notes should cover, and how (or - to read stdin)"
        )
        made.add_argument(
            "--section",
            action="append",
            dest="sections",
            metavar="NAME",
            help="a section the notes should have, in order (repeat for more)",
        )
    copy = templates_do.add_parser("duplicate", help="copy any template into one of your own")
    copy.add_argument("template", help="id or name")
    remove = templates_do.add_parser("delete", help="delete one of your templates")
    remove.add_argument("template", help="id or name")
    install_parser = subparsers.add_parser(
        "install",
        help="install Talkies.app and open it at login (macOS), or the user service and "
        "GNOME hotkey (Linux)",
    )
    install_parser.add_argument("--hotkey", default=HOTKEY, metavar="KEYS", help=HOTKEY_HELP)
    setup_parser = subparsers.add_parser(
        "setup",
        help="set Talkies up for this user: speech models, service and shortcuts (Linux)",
    )
    setup_parser.add_argument("--hotkey", default=HOTKEY, metavar="KEYS", help=HOTKEY_HELP)
    setup_parser.add_argument("--open", action="store_true", help=argparse.SUPPRESS)
    download = subparsers.add_parser(
        "download-model", help="download a speech model, to use without a network"
    )
    download.add_argument(
        "model",
        nargs="?",
        default=None,
        help="auto (the default for your language), voices, parakeet-tdt-0.6b-v3, "
        "qwen3-asr-0.6b, whisper:small.en, ...; experimental English dictation on Mac: "
        "cohere-transcribe-2.0-nano-4bit, cohere-transcribe-2.0-4bit",
    )
    cloud_comparison.add_command(subparsers)
    benchmark = subparsers.add_parser(
        "benchmark", help="compare speech models on dictations you corrected"
    )
    benchmark.add_argument("manifest", type=Path, help="the file export-benchmark wrote")
    benchmark.add_argument(
        "--model",
        action="append",
        dest="models",
        help="a model to try, as in Settings; again for each more (your own, unless you name some)",
    )
    benchmark.add_argument("--output", type=Path, help="write the results to this file")
    benchmark.add_argument("--device", help="cpu or cuda (the one in Settings)")
    benchmark.add_argument("--compute-type", help="such as int8 (the one in Settings)")
    benchmark.add_argument("--language", help="such as en, or auto (the one in Settings)")
    benchmark.add_argument(
        "--beam-size", type=int, help="higher is slower and may be more accurate"
    )
    benchmark.add_argument("--online", action="store_true", help="allow model download")
    transcribe = subparsers.add_parser(
        "transcribe", help="transcribe audio or video files, as text or SRT/VTT subtitles"
    )
    transcribe.add_argument("files", type=Path, nargs="+", help="the audio or video files")
    transcribe.add_argument(
        "-f",
        "--format",
        choices=("txt", "srt", "vtt", "json"),
        default=None,
        help="default: from --output's extension, else txt",
    )
    transcribe.add_argument(
        "-o",
        "--output",
        type=Path,
        help="file to write (one input); default: print one file, write FILE.<format> for several",
    )
    transcribe.add_argument(
        "--replace", action="store_true", help="with several files, write over a FILE.<format>"
    )
    transcribe.add_argument("--model", help="a speech model other than the configured one")
    transcribe.add_argument(
        "--written",
        action="store_true",
        help="format spoken code and numbers locally, keeping other spoken commands as words",
    )
    transcribe.add_argument(
        "--speakers", action="store_true", help="label speakers using downloaded local models"
    )
    export = subparsers.add_parser(
        "export-benchmark", help="list the dictations you corrected and their sound, for benchmark"
    )
    export.add_argument("output", type=Path, help="the file to write, such as manifest.json")
    wispr = subparsers.add_parser(
        "import-wispr",
        help="import your Wispr Flow dictionary (read-only, local) into Talkies",
    )
    wispr.add_argument("--database", type=Path, help="Wispr Flow flow.sqlite path")
    wispr.add_argument(
        "--include-snippets", action="store_true", help="also import spoken snippet triggers"
    )
    wispr.add_argument(
        "--replace-prompt",
        action="store_true",
        help="overwrite an existing transcription.initial_prompt",
    )
    wispr.add_argument(
        "--benchmark",
        type=Path,
        metavar="DIR",
        help="also export Wispr recordings with audio as a benchmark set in DIR",
    )
    wispr.add_argument(
        "--history",
        action="store_true",
        help="also copy your past Wispr dictations into Talkies' History and Insights",
    )
    wispr.add_argument("--dry-run", action="store_true", help="show what would change")
    clips.add_parser(subparsers)
    import_command.add_parsers(subparsers)
    collections.add_parser(subparsers)
    shared_words.add_parser(subparsers)
    recording_inbox.add_parser(subparsers)
    agent_todos.add_parser(subparsers)
    receipt.add_parser(subparsers)
    doctor_parser = subparsers.add_parser(
        "doctor", help="check what Talkies needs, and what went wrong lately"
    )
    doctor_parser.add_argument(
        "--report",
        type=Path,
        metavar="FILE",
        help="write it to a file too, for support: no word you said and no names are in it",
    )
    mcp = subparsers.add_parser(
        "mcp",
        help="let AI assistants read Talkies (MCP); `talkies mcp install claude-code` connects one",
        description="On its own, serves Talkies to an AI assistant over MCP (stdio): the "
        "assistant starts it. `install` connects an assistant on this computer.",
    )
    mcp.add_argument(
        "--folder",
        action="append",
        dest="served",
        metavar="NAME",
        help="give only what is in this folder, for one client's project (more than once for more)",
    )
    mcp_do = mcp.add_subparsers(dest="mcp_command", metavar="install")
    connect = mcp_do.add_parser(
        "install",
        help="connect Claude Code, Claude Desktop, Codex or Cursor to Talkies",
        description="Adds Talkies to the assistant's own list of MCP servers. It shows the exact "
        "change and asks before making it, and keeps a copy of the file beside it. Nothing else "
        "in the file is touched.",
    )
    connect.add_argument(
        "client",
        nargs="?",
        choices=list(MCP_CLIENTS),
        help="which assistant (without it, asks about each that is on this computer)",
    )
    connect.add_argument(
        "--folder",
        action="append",
        dest="filed",  # not as above: this one would take the place of that, with nothing in it
        metavar="NAME",
        help="only for the project in the current directory, and only what is in this folder",
    )
    connect_how = connect.add_mutually_exclusive_group()
    connect_how.add_argument(
        "--print", action="store_true", help="show what to add, and change nothing"
    )
    connect_how.add_argument("--remove", action="store_true", help="disconnect it again")
    connect.add_argument(
        "--yes", action="store_true", help="make the change without asking (it is still shown)"
    )
    subparsers.add_parser(
        "next-agent", help="go to the coding agent that has waited longest for you, or the next one"
    )
    waiting = subparsers.add_parser(
        "agent-waiting",
        help="for a coding agent's hook: notify that it needs you (see docs/agent-loop.md)",
        description="Shows a notification saying which coding agent is waiting for you, and in "
        "which folder. Claude Code, Codex or Cursor runs it, once you add it as a hook.",
    )
    waiting.add_argument("event", nargs="?", help="the hook's JSON (default: read from stdin)")
    restart = subparsers.add_parser("restart", help="restart Talkies in the background")
    if not IS_MACOS:  # there, quitting the app does it
        restart.add_argument(
            "--force",
            action="store_true",
            help="even while Talkies is busy: a recording ends there, its audio kept",
        )
    update_flow.add_parser(subparsers)
    uninstall.add_parser(subparsers)
    subparsers.add_parser("daemon")  # the service itself: without a help text it isn't listed
    subparsers.add_parser("tray", help="show Talkies' icon and menu in the top bar (Linux)")
    app = subparsers.add_parser("app", help="run the Talkies menu bar app (macOS)")
    app.add_argument("--show-window", action="store_true", help="open the Talkies window")
    app.add_argument("--background", action="store_true", help=argparse.SUPPRESS)
    build_app = subparsers.add_parser(
        "build-app", help="build Talkies.app without installing it (macOS)"
    )
    build_app.add_argument("--output", type=Path, help="bundle path (default ~/Applications)")
    build_app.add_argument("--force", action="store_true", help="rebuild an unchanged bundle")
    # For isolated test builds: LaunchServices applies these to the app (LSEnvironment).
    build_app.add_argument(
        "--env", action="append", default=[], metavar="NAME=VALUE", help=argparse.SUPPRESS
    )
    build_app.add_argument("--bundle-id", help=argparse.SUPPRESS)
    return parser


def parse_env(pairs: list[str]) -> dict[str, str]:
    environment: dict[str, str] = {}
    for pair in pairs:
        name, sep, value = pair.partition("=")
        if not sep or not name:
            raise ValueError(f"Expected NAME=VALUE, got {pair!r}")
        environment[name] = value
    return environment


def _restart_linux(*, force: bool = False) -> int:
    if not force and (why := busy_with()):
        print(
            f"talkies: {why}. It was not restarted. Try again when it is done, or run "
            "`talkies restart --force` to restart it all the same.",
            file=sys.stderr,
        )
        return 1
    command = ["systemctl", "--user", "restart", "talkies.service"]
    status = subprocess.run(command, check=False).returncode
    if status == 0 and user_setup_needed() == "upgraded":  # done with this: see _first_run
        _upgraded()
    return status


def _restart_macos() -> int:
    bundle = _app_bundle()
    again = "or quit Talkies from its menu and open it again."
    if launch_agent_path().exists():
        # The agent from before the app is what runs, and has no menu: installing takes it out,
        # and one that was refused because it is busy has built the app all the same.
        again = (
            f"or run `launchctl kickstart -k {launchd_domain()}/{LAUNCH_AGENT_LABEL}` to restart "
            "it all the same. That cuts off a recording under way, whose sound comes back at the "
            "next start (what else it is working on may be lost)."
        )
    if not _end_service(again):
        return 1
    if bundle is None:
        if launch_agent_path().exists():
            command = ["launchctl", "kickstart", "-k", f"{launchd_domain()}/{LAUNCH_AGENT_LABEL}"]
            return subprocess.run(command, check=False).returncode
        _start_daemon()
    else:
        from .macos_app import app_running

        # The app supervises the daemon: a daemon that exits is started again within seconds.
        if not app_running():
            _open_app(bundle)
    if not _wait_for_socket(present=True, seconds=20):
        print("talkies: the daemon did not come back; see `talkies doctor`", file=sys.stderr)
        return 1
    return print_response(send_request({"command": "status"}, autostart=False, timeout=10))


def _end_service(again: str) -> bool:
    """Ask the service to end, for a restart, and wait until it has. When it is busy, doesn't
    answer or takes long, says so, and ``again`` as the way to do it all the same: nothing is
    started beside it, and False."""

    not_now = f"It was not restarted. Try again when it is done, {again}"
    if why := busy_with():
        print(f"talkies: {why}. {not_now}", file=sys.stderr)
        return False
    answer = send_request({"command": "shutdown"}, autostart=False, timeout=30)
    if answer.get("unreachable"):  # none was running, or one that crashed and left its socket
        _wait_for_socket(present=False)
        return True
    if answer.get("ok"):
        if _wait_for_socket(present=False, seconds=ENDING_SECONDS):
            return True
        why = "Talkies is still ending"
    else:
        why = str(answer.get("error") or "Talkies did not say whether it would end")
    if answer.get("ok") or answer.get("timeout"):
        # It may still have the request, and end once it is free.
        advice = (
            "It has not restarted, but may still end in a moment. See how it is with `talkies "
            f"status`, {again}"
        )
    else:
        advice = not_now
    print(f"talkies: {why.rstrip('.')}. {advice}", file=sys.stderr)
    return False


def _wait_for_socket(*, present: bool, seconds: float = 5) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if socket_path().exists() == present:
            return True
        time.sleep(0.1)
    return False


def _show_app_window() -> bool:
    """Show the Talkies window of the macOS app; False when there is no app to show it."""

    from .macos_app import app_running, post_show_window, wait_for_quitting

    if app_running():
        # One on its way out shows nothing any more: once it has gone, the app is opened anew.
        if (gone := wait_for_quitting()) is None:
            post_show_window()
            return True
        gone.close()
    bundle = _app_bundle()
    return bool(bundle) and _open_app(bundle, show_window=True) == 0


# Run by the computer or by another program, which keeps what they say in a log: there an error
# is wanted whole.
SERVICES = {"daemon", "app", "tray", "mcp"}


def main(argv: list[str] | None = None) -> int:
    """The terminal command. What ordinarily goes wrong is said in a line, not a traceback: a file
    or folder that can't be read or written, settings that can't be read, Ctrl-C while waiting."""

    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return _run(args, parser)
    except KeyboardInterrupt:
        print(file=sys.stderr)  # the prompt goes below ^C
        return 130
    except BrokenPipeError:  # `talkies history | head`: what read it has had enough
        with contextlib.suppress(OSError, ValueError), open(os.devnull, "w") as sink:
            os.dup2(sink.fileno(), sys.stdout.fileno())
        return 0
    except (OSError, sqlite3.Error) as exc:
        if args.command in SERVICES and not getattr(args, "mcp_command", None):
            raise
        print(f"talkies: {_said(exc)}", file=sys.stderr)
        return 1


def _said(exc: Exception) -> str:
    """An error in a line of words: "/there/file: Permission denied"."""

    if isinstance(exc, OSError) and exc.strerror:
        return f"{exc.filename}: {exc.strerror}" if exc.filename else exc.strerror
    if isinstance(exc, sqlite3.Error) and (said := in_words(exc)) != str(exc):
        return said
    if isinstance(exc, sqlite3.Error):
        return f"couldn't read or write History: {exc}"
    lines = str(exc).strip().splitlines()
    return lines[0] if lines else type(exc).__name__


def _run(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    outbound.guard()  # nothing connects off this computer unrecorded, from here on
    if args.command is None and _is_read():
        # Help must not install shortcuts, download models or restart the service.
        # A desktop shortcut with no reader still goes on to dictate.
        parser.print_help()
        return 0
    if args.command in {"compare-cloud", "transcribe-cloud"}:
        return cloud_comparison.run(args)
    if args.command == "clip":
        return clips.run(args, open_store=TranscriptStore)
    if args.command == "receipt":
        return receipt.run(args, open_store=TranscriptStore)
    if args.command == "visual":
        from . import visual

        return visual.run(args)
    ending = args.command in {"stop", "cancel"}  # with nothing running, there is nothing to end
    pausing = args.command in {
        "pause",
        "resume",
        "cue",
        "next-agent",
        "undo-paste",
    }  # nor to pause, nor anyone waiting, nor to undo
    stop = None if ending or pausing or only_reads(args) else _first_run(args.command)
    if stop is not None:
        return stop
    if args.command == "reply":
        from .replies import command as reply_command

        return reply_command(args)
    if args.command == "setup":
        if IS_MACOS:
            print("talkies: on macOS, run `talkies install`", file=sys.stderr)
            return 2
        return setup(open_window=args.open, hotkey=args.hotkey)
    if args.command == "daemon":
        # Before the service opens its history or makes a folder: all of it the owner's alone.
        os.umask(0o077)
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        )
        other = one_service.claim(
            lambda: _listening(socket_path()),
            lambda: bool(client.request({"command": "status"}, timeout=2).get("ok")),
        )
        if other is one_service.Other.RUNNING:
            # Not a failure: systemd and launchd would start it again, and again.
            print("Talkies is already running.", file=sys.stderr)
            return 0
        if other is one_service.Other.SILENT:
            # A failure, so that they do: the user would be left without a Talkies.
            print("Another Talkies hasn’t shut down yet. Try again in a minute.", file=sys.stderr)
            return 1
        try:
            daemon = Daemon()
        except Exception as exc:
            why_not.note(exc)  # for the menu and `talkies status`: nobody is there to ask
            raise
        why_not.clear()
        daemon.serve()
        return 0
    if args.command == "install":
        if IS_MACOS and (bundle := running_bundle()):
            # Building a second Talkies.app around this one's Python would leave two of them.
            print(f"talkies: {bundle} is the whole of Talkies; open it to use it", file=sys.stderr)
            return 2
        try:
            service_path, command = install(args.hotkey)
        except NotNow as exc:
            print(f"talkies: {exc}", file=sys.stderr)
            return 1
        except subprocess.CalledProcessError as exc:
            why = (exc.stderr or "").strip() or f"exit code {exc.returncode}"
            print(f"talkies: {shlex.join(map(str, exc.cmd))} failed: {why}", file=sys.stderr)
            if "Failed to connect to" in why:  # no user session: su, sudo -u, a container
                print(
                    "Talkies runs in your own login. Open a terminal on your desktop, and run "
                    "this again there, without su or sudo.",
                    file=sys.stderr,
                )
            return 1
        if IS_MACOS:
            print(f"Installed Talkies.app: {service_path}")
            print("Talkies is in the menu bar and opens when you log in.")
            return 0
        print(f"Installed service: {service_path}")
        if command:
            print(f"Global dictation hotkey: {args.hotkey}")
            print(f"Hotkey command: {command}")
            print(f"Voice note shortcut: {NOTE_BINDING} (again to save)")
        return 0
    if args.command == "app":
        if not IS_MACOS:
            print("talkies: the menu bar app is macOS-only", file=sys.stderr)
            return 2
        from .macos_app import run_app

        return run_app(show_window=args.show_window, background=args.background)
    if args.command == "tray":
        if IS_MACOS:
            print("talkies: on macOS, Talkies.app has the menu bar icon", file=sys.stderr)
            return 2
        from .linux_tray import launch

        return launch(talkies_command())
    if args.command == "build-app":
        if not IS_MACOS:
            print("talkies: Talkies.app can only be built on macOS", file=sys.stderr)
            return 2
        from .macos_bundle import BUNDLE_ID, build_app

        try:
            path = build_app(
                args.output,
                force=args.force,
                environment=parse_env(args.env) or None,
                bundle_id=args.bundle_id or BUNDLE_ID,
            )
        except (OSError, RuntimeError, ValueError) as exc:
            print(f"talkies: {exc}", file=sys.stderr)
            return 1
        print(path)
        return 0
    if args.command == "restart":
        if IS_MACOS:
            return _restart_macos()
        return _restart_linux(force=args.force)
    if args.command == "doctor":
        return doctor(args.report)
    if args.command == "update":
        return update_flow.command(args)
    if args.command == "uninstall":
        return uninstall.command(args)
    if args.command == "download-model":
        return _fetch_model(args.model or load_config().transcription.model)
    if args.command == "dashboard":
        if IS_MACOS and args.live_panel and not args.no_open:
            # The menu bar app holds the panel (macos_live_panel.py): ask it, as ⌃⌘L does.
            return print_response(send_request({"command": "live_panel"}))
        # On macOS the dashboard lives in the Talkies window rather than a browser tab.
        if IS_MACOS and not args.no_open and _show_app_window():
            return 0
        response = send_request({"command": "status"})
        if not response.get("ok"):
            return print_response(response)
        url = response.get("dashboard_url") or "http://127.0.0.1:8765/"
        print(url)
        if args.live_panel and not args.no_open:
            # Where the panel can't open (no GTK 4 window here), the Meeting page has the same.
            if gnome_window.show(str(url), log=_window_log(), live_panel=args.live_panel):
                return 0
            args.page = "meetings"
        if not args.no_open and not open_dashboard(str(url), args.page):
            print("Could not open a browser: open the address above")
        return 0
    if args.command == "transcribe":
        return _transcribe_files(args)
    if args.command == "benchmark":
        from .benchmark import (
            BenchmarkOptions,
            benchmark_to_json,
            load_pairs,
            run_benchmark,
            write_report,
        )

        config = load_config().transcription
        options = BenchmarkOptions(
            device=args.device or config.device,
            compute_type=args.compute_type or config.compute_type,
            language=args.language or config.language,
            beam_size=args.beam_size if args.beam_size is not None else config.beam_size,
            vad_filter=config.vad_filter,
            initial_prompt=config.initial_prompt,
            offline=not args.online,
            native_language_beta=config.native_language_beta,
        )
        try:
            report = run_benchmark(
                load_pairs(args.manifest),
                args.models or [config.model],
                options,
            )
        except (OSError, ValueError, RuntimeError) as exc:
            why = published.problem(exc) if isinstance(exc, OSError) else exc
            print(f"talkies: benchmark failed: {why}", file=sys.stderr)
            return 1
        if args.output:
            write_report(report, args.output)
            print(args.output)
        else:
            print(benchmark_to_json(report), end="")
        return 0 if all(item["status"] == "ok" for item in report["models"]) else 1
    if args.command == "mcp":
        folders = args.served
        if args.mcp_command == "install":
            from . import mcp_install

            folders = [*(folders or []), *(args.filed or [])]
            if args.client is None:
                if args.print or args.remove or args.yes or folders:
                    build_parser().error(f"say which assistant: {', '.join(MCP_CLIENTS)}")
                return mcp_install.offer()
            if folders:
                if args.remove:
                    build_parser().error("--remove goes without --folder (see docs/mcp.md)")
                return mcp_install.run_for_project(
                    args.client, folders, printing=args.print, yes=args.yes
                )
            return mcp_install.run(
                args.client, printing=args.print, removing=args.remove, yes=args.yes
            )
        from .mcp import serve

        return serve(folders=folders)
    if args.command == "agent-waiting":
        from . import agent_waiting

        return agent_waiting.run(args.event)
    if args.command == "import-wispr":
        return import_wispr(args)
    if args.command in {"import", "export-dictionary"}:
        return import_command.run(
            args, ask=send_request, load_config=load_config, open_store=TranscriptStore
        )
    if args.command == "shared-words":
        return shared_words.run(args, ask_running if only_reads(args) else send_request)
    if args.command == "inbox":
        first = ask_running if only_reads(args) else send_request
        return recording_inbox.run(args, first, ask_running)
    if args.command == "collection":
        return collections.run(args, ask_running)
    if args.command == "export-benchmark":
        return _export_benchmark(args.output)
    if args.command == "captions":
        from . import captions

        return captions.run(args, ask=ask_running, config=load_config())
    if args.command == "format":
        from . import formatters

        if sum((args.transcript_id is not None, args.latest, args.follow)) != 1:
            print("talkies: use format ID, format --latest, or format --follow", file=sys.stderr)
            return 2
        if args.follow:
            try:
                formatters.follow(TranscriptStore())
            except KeyboardInterrupt:
                pass
            except BrokenPipeError:
                # Avoid another failed stdout flush while Python exits after a closed pipe.
                with contextlib.suppress(OSError, ValueError), open(os.devnull, "w") as sink:
                    os.dup2(sink.fileno(), sys.stdout.fileno())
            return 0
        text = formatters.select(TranscriptStore(), args.transcript_id)
        if text is None:
            print("talkies: no eligible final dictation", file=sys.stderr)
            return 1
        print(text)
        return 0
    if args.command == "crm":
        from . import crm

        return crm.run(args, ask=ask_running)
    if args.command == "history":
        return _history(args)
    if args.command == "todos":
        return agent_todos.run(args, ask_running, _say)
    if args.command == "folders":
        return _folders(args)
    if args.command == "shadow":
        return _shadow(args)
    if args.command == "templates":
        return _templates(args)
    if args.command == "draft":
        from . import draft

        return draft.run(args, ask_running)
    if args.command == "status":
        response = ask_running({"command": "status"})
        if response.get("not_running"):
            print(response["error"])  # on stdout: it is the answer
            return 1
        for one in response.get("troubles") or []:
            print(f"{one['text']}\n", file=sys.stderr)  # what reads the state reads that alone
        return print_response(response)
    if ending:
        response = ask_running({"command": args.command})
        if response.get("not_running"):
            response["error"] = f"Talkies isn't running, so there is nothing to {args.command}."
        return print_response(response)
    request: dict[str, Any]
    if args.command in {None, "toggle"}:
        request = {"command": "toggle", "mode": "dictation"}
    elif args.command in {"note", "meeting", "command"}:
        request = {"command": "toggle", "mode": args.command}
    elif args.command == "start":
        request = {"command": "start", "mode": args.mode}
    elif args.command in {"pause", "resume"}:
        return _pause(args.command)
    elif args.command == "read":
        request = {"command": "read_toggle"}
    elif args.command == "cue":
        return print_response(ask_running({"command": f"cue_{args.way}"}))
    elif args.command == "next-agent":
        return print_response(ask_running({"command": "next_agent"}))
    elif args.command == "undo-paste":
        return print_response(ask_running({"command": "undo_paste"}))
    elif args.command == "undo":
        request = {"command": "undo", "transcript_id": args.transcript_id}
    elif args.command == "context":
        options = {"minutes": args.minutes, "preset": args.preset}
        if args.print:
            response = ask_running({"command": "meeting_context", **options})
            if response.get("ok"):
                _say(response["text"], end="")
                return 0
            return print_response(response, quiet=False)
        command = "copy_context" if args.copy else "paste_context"
        request = {"command": command, **options}
    elif args.command == "speakers":
        return _speakers(args)
    elif args.command == "chat":
        return _chat(args)
    elif args.command == "mode":
        return _mode(" ".join(args.name), clear=args.clear, default=args.default)
    elif args.command == "transform":
        return _transform(" ".join(args.name))
    elif args.command == "calendar":
        return _calendar(args)
    elif args.command == "private":
        request = {
            "command": "set_private",
            "private": args.state == "on",
            "transcript_id": args.transcript_id,
        }
    elif args.command == "write-up":
        from .templates import find

        chosen = find(args.template)
        if chosen is None:
            print(
                f"talkies: no template called {args.template!r}; see `talkies templates`",
                file=sys.stderr,
            )
            return 2
        args.template = chosen.id
        request = {
            "command": "write_up",
            "transcript_id": args.transcript_id,
            "template": args.template,
            "assistant": None if args.assistant == "local" else args.assistant,
        }
    elif args.command == "ask":
        request = {
            "command": "ask",
            "assistant": args.assistant,
            "minutes": args.minutes,
            "preset": args.preset,
        }
    else:
        request = {"command": args.command}
    response = send_request(request)
    if args.command == "private" and response.get("ok"):
        which = f"Recording {args.transcript_id}" if args.transcript_id else "This recording"
        print(
            f"{which} is private: Talkies won't hand it to AI assistants."
            if response.get("private")
            else f"{which} can be shared with AI assistants again."
        )
        if pages := response.get("pages"):
            print(" ".join(part for part in (pages["said"], pages["do"]) if part))
        return 0
    if args.command == "write-up" and response.get("ok") and response.get("writing"):
        model = response["model"]
        print(
            f"Writing up meeting {response['transcript_id']} with {model['model']} "
            f"({model['server']}). Talkies says when the notes are ready; they go in the "
            "meeting's Markdown note and in History."
        )
        return 0
    if args.command in {"context", "ask", "write-up"} and response.get("ok"):
        print(_context_summary(response))
        return 0
    return print_response(response, quiet=False)


def _pause(command: str) -> int:
    """`talkies pause` and `talkies resume`. Neither starts Talkies: there would be nothing
    to pause."""

    response = ask_running({"command": command})
    if response.get("not_running"):
        response["error"] = f"Talkies isn't running, so there is nothing to {command}."
    if not response.get("ok"):
        return print_response(response, quiet=False)
    recorded = clock_text(float(response.get("recorded") or 0.0))
    if response.get("paused"):
        print(f"Paused at {recorded}. Nothing is captured until `talkies resume`.")
    else:
        print(f"Recording again, from {recorded}.")
    return 0


def _print_chat(thread: dict[str, Any] | None) -> None:
    for message in (thread or {}).get("messages") or []:
        if message["role"] == "you":
            _say(f"> {message['text']}")
        elif message["role"] == "assistant":
            _say(f"{message['text']}\n")
        else:
            _say(f"({message['text']})")


def _chat(args: argparse.Namespace) -> int:
    """`talkies chat "question"`: the meeting's chat, answered by the model that writes up notes."""

    if args.meeting is not None and args.meeting <= 0:
        print("talkies: --meeting takes a meeting's number from History", file=sys.stderr)
        return 2
    which: dict[str, Any] = {"transcript_id": args.meeting} if args.meeting is not None else {}
    if args.show or args.clear:
        if args.clear:
            response = send_request({"command": "chat_clear", **which})
        else:
            response = ask_running({"command": "chat_thread", **which})
        if not response.get("ok"):
            return print_response(response, quiet=False)
        if args.clear:
            kept = response.get("kept") or []
            _say(
                "Chat cleared." + (f" {' and '.join(kept)} still has a copy of it." if kept else "")
                if response.get("cleared")
                else "There is no chat about this meeting."
            )
            return 1 if kept else 0
        if not response.get("thread"):
            _say(response.get("unavailable") or "No chat about this meeting yet.")
        _print_chat(response.get("thread"))
        return 0
    question = " ".join(args.question).strip()
    if not question and not args.preset:
        print("talkies: ask a question, or choose a --preset", file=sys.stderr)
        return 2
    request = {"command": "chat_turn", "question": question, "preset": args.preset, **which}
    response = send_request(request)
    if response.get("ok") and response.get("needs_consent"):
        _say(response["consent"])
        agreed = bool(args.yes)
        if not agreed and sys.stdin.isatty():
            with contextlib.suppress(EOFError):
                agreed = input("Send it? [y/N] ").strip().lower() in {"y", "yes"}
        if not agreed:
            print("Nothing was sent. Run it again with --yes to agree.", file=sys.stderr)
            return 1
        # Agreed to that CLI, about that meeting: if either changed meanwhile, it asks again.
        pinned = {key: response[key] for key in ("transcript_id", "started_at") if key in response}
        request = {k: v for k, v in request.items() if k != "transcript_id"} | pinned
        response = send_request({**request, "consent": response.get("provider") or ""})
        if response.get("ok") and response.get("needs_consent"):
            print("Settings changed meanwhile: nothing was sent. Ask again.", file=sys.stderr)
            return 1
    if not response.get("ok"):
        return print_response(response, quiet=False)
    if response.get("stopped"):
        print("Stopped.")
        return 1
    events = [m for m in response["thread"]["messages"][-4:] if m["role"] == "event"]
    for event in events[-1:]:
        if "new one" in event["text"]:
            _say(f"({event['text']})", file=sys.stderr)
    _say(response["answer"])
    return 0


def _mode(name: str, *, clear: bool = False, default: bool = False) -> int:
    """`talkies mode NAME` picks a mode for the next dictation; `talkies mode` lists them."""

    name = name.strip()
    if default and not name:
        print("Name the mode to make the default: talkies mode Exact --default", file=sys.stderr)
        return 2
    if clear and name:
        print("--clear takes no name: talkies mode --clear", file=sys.stderr)
        return 2
    if name or clear:
        request = (
            {"command": "set_option", "key": "default_mode", "value": name}
            if default
            else {"command": "pick_mode", "name": name}
        )
        response = send_request(request)
        if not response.get("ok"):
            return print_response(response, quiet=False)
        if default:
            print(f"{response.get('value') or name} is the default from now on.")
        elif clear:
            print("No mode picked: the app in front, or the default, chooses.")
        else:
            print(f"{response.get('next') or name} for your next dictation.")
        return 0
    response = ask_running({"command": "modes"})
    if not response.get("ok"):
        return print_response(response, quiet=False)
    for entry in response.get("modes") or []:
        marks = [
            "default" if entry["name"] == response.get("default") else "",
            "next dictation" if entry["name"] == response.get("next") else "",
            *(f"{kind} apps" for kind in entry.get("kinds") or []),
            *(entry.get("apps") or []),
            *(entry.get("sites") or []),
            entry.get("key") or "",
        ]
        said = ", ".join(mark for mark in marks if mark)
        print(f"  {entry['name']}" + (f"  ({said})" if said else ""))
        if entry.get("trouble"):
            print(f"      {entry['trouble']}")
    print(response.get("order") or "")
    return 0


def _transform(name: str) -> int:
    """`talkies transform NAME` rewrites the selection; `talkies transform` lists them."""

    if name.strip():
        # In the background, so the service stays free meanwhile: `talkies cancel` (or Cancel on
        # the pill) stops it.
        response = send_request({"command": "transform", "name": name, "background": True})
        if not response.get("ok"):
            return print_response(response, quiet=False)
        print(
            f"Rewriting the selection with {response.get('transform') or name}: it is replaced "
            "when the model answers. talkies cancel stops it."
        )
        return 0
    response = ask_running({"command": "status"})
    if not response.get("ok"):
        return print_response(response, quiet=False)
    transforms = response.get("transforms") or []
    if not transforms:
        print("No transforms yet: add one in Settings, Rewriting.")
    for entry in transforms:
        key = f"  ({entry['key']})" if entry.get("key") else ""
        print(f"  {entry['name']}{key}")
    return 0


def _people(response: dict[str, Any]) -> int:
    if not response.get("ok"):
        return print_response(response, quiet=False)
    people = response.get("people") or []
    if not response.get("remember", True):
        print("Remembering voices is off (behavior.remember_voices).")
    if not people:
        print("Talkies doesn't know anyone by voice yet: name a speaker after a meeting.")
    for person in people:
        meetings = f"{person['meetings']} meeting{'s' if person['meetings'] != 1 else ''}"
        _say(f"  {person['name']:<24} {meetings}, {_clock(person['seconds'])} heard")
    return 0


def _speakers(args: argparse.Namespace) -> int:
    if args.forget is not None:
        response = send_request({"command": "forget_person", "name": args.forget})
        if response.get("ok"):
            _say(f"Forgot {args.forget.strip()}'s voice; meetings keep the name.")
        return _people(response)
    if args.people:
        return _people(ask_running({"command": "people"}))
    meeting = {"transcript_id": args.transcript_id} if args.transcript_id else {}
    if args.again:
        response = send_request({"command": "separate_voices", **meeting})
        if response.get("ok"):
            _say(
                f"Telling the voices in meeting {response['transcript_id']} apart again; "
                f"see them with talkies speakers {response['transcript_id']}"
            )
            return 0
        return print_response(response, quiet=False)
    response: dict[str, Any] = {}
    for pair in args.name:
        voice, _, name = pair.partition("=")
        if not voice or not _:
            _say(f"Give --name as VOICE=NAME, e.g. them-2=Priya (got {pair!r})", file=sys.stderr)
            return 2
        response = send_request(
            {"command": "name_voice", "voice": voice.strip(), "name": name, **meeting}
        )
        if not response.get("ok"):
            return print_response(response, quiet=False)
    if not args.name:
        response = ask_running({"command": "voices", **meeting})
    if not response.get("ok"):
        return print_response(response, quiet=False)
    status = response.get("status")
    done = f" {round(float(response['progress']) * 100)}%" if response.get("progress") else ""
    _say(
        f"Meeting {response['transcript_id']}"
        + {
            "working": f": telling the voices apart…{done}",
            "failed": ": telling voices apart failed",
        }.get(str(status), "")
    )
    for voice in response.get("voices") or []:
        talk = f"{_clock(voice['seconds'])} talking, " if voice.get("seconds") else ""
        hint = ""
        if voice.get("named_by") == "voice":
            hint = "  (recognised by voice)"
        elif voice.get("hint"):  # a name to accept, and why (name_cues.py)
            hint = f"  ({voice['hint']['name']}? {voice['hint']['why']})"
        elif voice.get("suggestion"):
            hint = f"  (sounds like {voice['suggestion']['name']}?)"
        elif voice.get("invited"):
            hint = f"  ({voice['invited']}, the one person invited not named yet?)"
        _say(f"  {voice['voice']:<8} {voice['label']:<20} {talk}{voice['lines']} lines{hint}")
    if not response.get("voices") and status != "working":
        print("  No one on the call was heard.")
    if response.get("invited"):
        _say(f"  Invited, not named yet: {', '.join(response['invited'])}")
    return 0


UNTITLED = {"Meeting", "Voice note"}  # what one without a title is called: the row says so already


def _history(args: argparse.Namespace) -> int:
    store = TranscriptStore()
    folder: int | str | None = None
    if args.folder:
        if args.folder.strip().lower() == "none":
            folder = "none"
        else:
            found = store.folder(args.folder)
            if found is None:
                _say(f"talkies: no folder called {args.folder!r}", file=sys.stderr)
                return 2
            folder = int(found["id"])
    looked = looking(args.search) if (args.search or "").strip() else None
    rows = (
        store.search(
            limit=max(1, min(args.limit, 100)),
            looked=looked,
            mode=args.mode or "",
            folder=folder,
            about=True,
        )
        if looked is None or looked
        else []
    )
    for item in rows:
        said = " ".join(str(item["text"]).split())
        title = meeting_title(item) if item["mode"] in ("meeting", "note") else ""
        if title and title not in UNTITLED:
            said = f"{title[:60]}: {said}"
        where = "  (discarded)" if item["status"] == "cancelled" else ""
        where += "  (private)" if is_private(item) else ""
        where += f"  [{item['folder_name']}]" if item.get("folder_name") else ""
        _say(f"{item['id']:>4}  {item['created_at']}  {item['mode']:<9}  {said[:100]}{where}")
    if not rows:
        looked_for = f"Nothing found for {args.search!r}." if looked is not None else "Nothing yet."
        _say(looked_for, file=sys.stderr)
    return 0


def _shadow(args: argparse.Namespace) -> int:
    """``talkies shadow export``: the shadow cleanup's versions beside what was heard and pasted,
    one JSON line each, in a file only the owner can read."""

    from . import shadow

    if args.action != "export":
        print("talkies: say what to do: talkies shadow export", file=sys.stderr)
        return 2
    try:
        since = shadow.parse_since(args.since)
    except ValueError as exc:
        print(f"talkies: {exc}", file=sys.stderr)
        return 2
    try:
        path, count = shadow.export(TranscriptStore(), args.out, since)
    except OSError as exc:
        print(f"talkies: couldn't write the export: {exc}", file=sys.stderr)
        return 1
    print(f"Wrote {count} {'dictation' if count == 1 else 'dictations'} to {path}")
    return 0


def _folders(args: argparse.Namespace) -> int:
    store = TranscriptStore()
    action = args.action or "list"
    try:
        if action == "list":
            folders = store.folders()
            if not folders:
                print("No folders yet: talkies folders create NAME")
            for folder in folders:
                count = f"{folder['count']} item{'s' if folder['count'] != 1 else ''}"
                rule = f", meetings titled “…{folder['rule']}…”" if folder["rule"] else ""
                _say(f"  {folder['id']:>3}  {folder['name']:<30} {count}{rule}")
            return 0
        if action == "create":
            made = store.create_folder(args.name, args.rule)
            _say(f"Made {made['name']} (folder {made['id']})")
            return 0
        if action == "move":
            missing = [i for i in args.ids if store.get(i) is None]
            if missing:
                raise ValueError(f"No item {', '.join(map(str, missing))} in History")
        if action == "move" and args.out:
            _say(f"Took {store.move_to_folder(args.ids, None)} out of their folder")
            return 0
        key = args.to if action == "move" else args.folder
        folder = store.folder(key)
        if folder is None:
            _say(f"talkies: no folder called {key!r}", file=sys.stderr)
            return 2
        folder_id = int(folder["id"])
        if action == "rename":
            renamed = store.update_folder(folder_id, name=args.name)
            _say(f"Renamed {folder['name']} to {renamed['name']}")
        elif action == "rule":
            changed = store.update_folder(folder_id, rule=args.text)
            _say(
                f"Meetings whose title contains “{changed['rule']}” go in {changed['name']}"
                if changed["rule"]
                else f"{changed['name']} has no rule now"
            )
        elif action == "delete":
            moved = store.delete_folder(folder_id)
            items = f"{moved} item{'s' if moved != 1 else ''}"
            stay = "stays" if moved == 1 else "stay"
            _say(f"Deleted {folder['name']}; its {items} {stay} in History")
        elif action == "move":
            moved = store.move_to_folder(args.ids, folder_id)
            _say(f"Moved {moved} to {folder['name']}")
        return 0
    except ValueError as exc:
        _say(f"talkies: {exc}", file=sys.stderr)
        return 1


def _templates(args: argparse.Namespace) -> int:
    from . import templates

    action = args.action or "list"
    try:
        if action == "list":
            for template in templates.all_templates():
                kind = "built-in" if template.builtin else "yours"
                sections = f", {len(template.sections)} sections" if template.sections else ""
                print(f"  {template.id:<24} {template.name} ({kind}{sections})")
            return 0
        chosen = templates.find(args.template) if getattr(args, "template", None) else None
        if action != "add" and chosen is None:
            print(f"talkies: no template called {args.template!r}", file=sys.stderr)
            return 2
        if action == "show":
            assert chosen is not None
            print(f"{chosen.name} ({chosen.id})\n")
            print(chosen.prompt())
            return 0
        if action == "duplicate":
            assert chosen is not None
            made = templates.duplicate(chosen.id)
            print(f"Made {made.name} ({made.id}); change it with talkies templates edit {made.id}")
            return 0
        if action == "delete":
            assert chosen is not None
            templates.delete(chosen.id)
            print(f"Deleted {chosen.name}")
            return 0
        instructions = args.instructions
        if instructions == "-":
            instructions = sys.stdin.read()
        if action == "add":
            made = templates.save(
                name=args.name, instructions=instructions or "", sections=args.sections
            )
            print(f"Added {made.name} ({made.id}): talkies write-up --template {made.id}")
            return 0
        assert chosen is not None
        made = templates.save(
            template_id=chosen.id,
            name=args.name if args.name is not None else chosen.name,
            instructions=instructions if instructions is not None else chosen.instructions,
            sections=args.sections if args.sections is not None else list(chosen.sections),
        )
        print(f"Saved {made.name} ({made.id})")
        return 0
    except ValueError as exc:
        print(f"talkies: {exc}", file=sys.stderr)
        return 1


def _calendar(args: argparse.Namespace) -> int:
    """Asked of the service, so a Mac reads Calendar (and asks for access) as Talkies."""

    if args.allow:
        response = send_request({"command": "calendar_allow"})
        if response.get("ok"):
            print("macOS asks for access to your calendars; answer its prompt.")
            return 0
        return print_response(response, quiet=False)
    if args.next:
        response = ask_running({"command": "calendar_next"})
        if not response.get("ok"):
            return print_response(response, quiet=False)
        upcoming = response.get("next")
        if not upcoming:
            print("No meeting in the next hour.")
            return 0
        event = upcoming["event"]
        start = datetime.fromisoformat(event["start"]).astimezone().strftime("%H:%M")
        names = ", ".join(person["name"] for person in event.get("attendees") or [])
        _say(f"{start}  {event['title']}" + (f"  (with {names})" if names else ""))
        brief = upcoming.get("brief")
        if brief:
            _say(f"  {brief['headline']}")
            for item in brief.get("actions") or []:
                _say(f"  [ ] {item['text']}")
            for item in brief.get("decisions") or []:
                _say(f"  Decided: {item['text']}")
            for meeting in brief.get("meetings") or []:
                _say(f"  Meeting {meeting['id']}: {meeting['title']} ({meeting['why']})")
        return 0
    response = ask_running({"command": "calendar_status"})
    if not response.get("ok"):
        return print_response(response, quiet=False)
    source = (
        f"the address {response.get('address')}"
        if response.get("source") == "ics"
        else response.get("system_label", "the system calendar")
    )
    state = response.get("state")
    if state == "off":
        print("Calendar: off. Turn on Settings > Connections > Names meetings from your calendar.")
    elif state == "ok":
        upcoming = response.get("next")
        then = ""
        if upcoming:
            when = datetime.fromisoformat(upcoming["start"]).astimezone().strftime("%H:%M")
            then = f"; next: {upcoming['title']} at {when}"
        _say(f"Calendar: reading {source}, {response.get('events', 0)} events today{then}")
    else:
        _say(f"Calendar: {source}: {response.get('message') or state}")
    _say(f"Briefs before meetings: {'on' if response.get('brief') else 'off'}")
    return 0 if state in {"ok", "off"} else 1


def _context_summary(response: dict[str, Any]) -> str:
    lines = response.get("segments", 0)
    what = f"{lines} transcript line{'s' if lines != 1 else ''}"
    if response.get("assistant"):
        name = ASSISTANTS[str(response["assistant"])]["name"]
        how = "prefilled, press Return to send" if response.get("prefilled") else "on the clipboard"
        return f"Opened {name} with {what} ({how})"
    return f"{'Pasted' if response.get('delivery') == 'paste' else 'Copied'} {what}"


if __name__ == "__main__":
    raise SystemExit(main())
