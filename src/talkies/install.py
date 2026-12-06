from __future__ import annotations

import ast
import os
import plistlib
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

from .config import ensure_user_dirs
from .platform import IS_MACOS

LAUNCH_AGENT_LABEL = "dev.talkies.daemon"
KEYBINDING_PATH = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/talkies/"
# Paste the meeting so far into the focused app (an assistant's chat box): ⌃⌘M on a Mac.
CONTEXT_KEYBINDING_PATH = (
    "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/talkies-context/"
)
CONTEXT_BINDING = "<Control><Super>m"
# Start a voice note, and again save it: Fn+N on a Mac.
NOTE_KEYBINDING_PATH = (
    "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/talkies-note/"
)
NOTE_BINDING = "<Control><Super>n"


def _run(command: list[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, check=check, capture_output=True, text=True)


def _service_text() -> str:
    executable = f"{shlex.quote(sys.executable)} -m talkies daemon"
    # Start with the desktop session rather than default.target: by the time
    # graphical-session.target is reached, GNOME has imported DISPLAY and
    # XAUTHORITY into the user manager. Starting earlier left the hotkey
    # listener and overlay unable to authenticate with X after a reboot.
    return f"""[Unit]
Description=Talkies local speech service
PartOf=graphical-session.target
After=graphical-session.target pipewire.service

[Service]
Type=simple
ExecStart={executable}
Restart=on-failure
RestartSec=2

[Install]
WantedBy=graphical-session.target
"""


def launch_agent_path() -> Path:
    return Path.home() / "Library/LaunchAgents" / f"{LAUNCH_AGENT_LABEL}.plist"


def launchd_domain() -> str:
    return f"gui/{os.getuid()}"


def _launch_agent(log_path: Path) -> dict[str, object]:
    # launchd starts agents with a bare PATH; ffmpeg usually lives in Homebrew's prefix.
    ffmpeg = shutil.which("ffmpeg")
    path_entries = [str(Path(ffmpeg).parent)] if ffmpeg else []
    path_entries += ["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin"]
    return {
        "Label": LAUNCH_AGENT_LABEL,
        "ProgramArguments": [sys.executable, "-m", "talkies", "daemon"],
        "RunAtLoad": True,
        # Restart after a crash, but not after a clean `launchctl bootout` or shutdown request.
        "KeepAlive": {"SuccessfulExit": False},
        "ThrottleInterval": 5,
        "ProcessType": "Interactive",
        "EnvironmentVariables": {
            "PATH": ":".join(dict.fromkeys(path_entries)),
            "LANG": "en_US.UTF-8",
            "PYTHONUNBUFFERED": "1",
        },
        "StandardOutPath": str(log_path),
        "StandardErrorPath": str(log_path),
    }


def install_launch_agent() -> Path:
    ensure_user_dirs()
    plist_path = launch_agent_path()
    log_path = Path.home() / "Library/Logs/talkies/daemon.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    plist_path.parent.mkdir(parents=True, exist_ok=True)
    with plist_path.open("wb") as handle:
        plistlib.dump(_launch_agent(log_path), handle)
    domain = launchd_domain()
    # bootout fails harmlessly when the agent is not loaded yet.
    _run(["launchctl", "bootout", f"{domain}/{LAUNCH_AGENT_LABEL}"], check=False)
    _run(["launchctl", "bootstrap", domain, str(plist_path)])
    _run(["launchctl", "kickstart", "-k", f"{domain}/{LAUNCH_AGENT_LABEL}"], check=False)
    return plist_path


LOGIN_AGENT_LABEL = "dev.talkies.login"


def login_agent_path() -> Path:
    return Path.home() / "Library/LaunchAgents" / f"{LOGIN_AGENT_LABEL}.plist"


def _login_agent(app_path: Path) -> dict[str, object]:
    """Open Talkies.app at login.

    launchd only asks LaunchServices to open the bundle (no KeepAlive: the app supervises its own
    daemon), so the app, not launchd or Python, stays the process macOS attributes permissions to.
    """

    from .macos_bundle import BUNDLE_ID

    return {
        "Label": LOGIN_AGENT_LABEL,
        "ProgramArguments": ["/usr/bin/open", "-g", "-a", str(app_path), "--args", "--background"],
        "RunAtLoad": True,
        "LimitLoadToSessionType": "Aqua",
        # Lets System Settings → General → Login Items show "Talkies" instead of "open".
        "AssociatedBundleIdentifiers": [BUNDLE_ID],
    }


def write_login_agent(app_path: Path, plist_path: Path | None = None) -> Path:
    """Open the app at the next login. launchd reads the file then; nothing is loaded now."""

    plist_path = plist_path or login_agent_path()
    plist_path.parent.mkdir(parents=True, exist_ok=True)
    with plist_path.open("wb") as handle:
        plistlib.dump(_login_agent(app_path), handle)
    return plist_path


def remove_login_agent(plist_path: Path | None = None) -> None:
    (plist_path or login_agent_path()).unlink(missing_ok=True)


def login_agent_enabled(plist_path: Path | None = None) -> bool:
    return (plist_path or login_agent_path()).exists()


def retire_daemon_launch_agent(run=_run, plist_path: Path | None = None) -> bool:
    """Stop and remove the pre-app `dev.talkies.daemon` agent. True when there was one."""

    plist_path = plist_path or launch_agent_path()
    if not plist_path.exists():
        return False
    run(["launchctl", "bootout", f"{launchd_domain()}/{LAUNCH_AGENT_LABEL}"], check=False)
    plist_path.unlink(missing_ok=True)
    return True


def quit_running_app(*, timeout: float = 15.0) -> str:
    """Quit a Talkies.app that is already running, so the one just built opens in its place.

    ``open -a`` only brings a running copy forward: without this an update reached the page
    but never the app itself (its window, pill and menu), until the next login. Returns "none"
    (nothing running), "quit", "busy" (recording, transcribing, writing up or telling voices
    apart, or not answering: left alone) or "stuck".
    """

    from .macos_app import app_lock_path, app_running

    if not app_running():
        return "none"
    from .cli import send_request

    held = send_request({"command": "hold_for_update"}, autostart=False, timeout=5)
    if held.get("ok") and held.get("held") is False:
        return "busy"
    status = send_request({"command": "status"}, autostart=False, timeout=5)
    if (
        status.get("ok")
        and not held.get("held")
        and (
            status.get("state") == "recording"
            or status.get("busy")
            or status.get("writing_up")
            or status.get("separating")
        )
    ):
        return "busy"
    if not status.get("ok") and not status.get("unreachable"):
        # Running but not answering (a long transcription holds it): busy, not idle. Quitting
        # it now could lose a meeting before it is saved.
        return "busy"
    try:
        pid = int(app_lock_path().read_text().split()[0])
        from AppKit import NSRunningApplication

        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
    except (OSError, ValueError, IndexError, ImportError):
        return "stuck"
    if app is None:
        return "none"
    app.terminate()
    deadline = time.monotonic() + timeout
    while app_running() and time.monotonic() < deadline:
        time.sleep(0.2)
    return "stuck" if app_running() else "quit"


def install_app(
    app_path: Path | None = None,
    *,
    run=_run,
    launch: bool = True,
    agents_dir: Path | None = None,
    quit_old=None,
    quit_window=None,
) -> Path:
    """Build Talkies.app, open it at login instead of the bare daemon, and start it (in place
    of an older copy still running)."""

    from .daemon import socket_path
    from .macos_bundle import build_app, default_app_path

    ensure_user_dirs()
    app = build_app(app_path or default_app_path())
    login_plist = agents_dir / f"{LOGIN_AGENT_LABEL}.plist" if agents_dir else None
    daemon_plist = agents_dir / f"{LAUNCH_AGENT_LABEL}.plist" if agents_dir else None
    write_login_agent(app, login_plist)
    if retire_daemon_launch_agent(run, daemon_plist):
        # Let the old daemon release its socket, so the app starts its own instead of adopting it.
        deadline = time.monotonic() + 5
        while socket_path().exists() and time.monotonic() < deadline:
            time.sleep(0.1)
    if launch:
        outcome = (quit_old or quit_running_app)()
        if outcome == "busy":
            print("Talkies is busy: quit and reopen it afterwards to use this version.")
        elif outcome == "stuck":
            print("The running Talkies did not quit: quit and reopen it to use this version.")
        # The SwiftUI window runs on its own: left open, it would keep the old version's
        # executable however often Talkies opens it.
        if quit_window is None:
            from .macos_window import quit_running as quit_window
        if quit_window() == "busy":
            print("The Talkies window has unsaved typing: close it and reopen it for this version.")
        run(["/usr/bin/open", "-a", str(app), "--args", "--show-window"], check=False)
    return app


def install_service() -> Path:
    if IS_MACOS:
        return install_app()
    ensure_user_dirs()
    service_path = Path.home() / ".config/systemd/user/talkies.service"
    service_path.parent.mkdir(parents=True, exist_ok=True)
    service_path.write_text(_service_text(), encoding="utf-8")
    _run(["systemctl", "--user", "daemon-reload"])
    # reenable drops links left by older units that were wanted by default.target.
    _run(["systemctl", "--user", "reenable", "talkies.service"])
    _run(["systemctl", "--user", "restart", "talkies.service"])
    return service_path


def install_hotkey(
    binding: str,
    command: str,
    *,
    path: str = KEYBINDING_PATH,
    name: str = "Talkies dictation",
) -> None:
    schema = "org.gnome.settings-daemon.plugins.media-keys"
    result = _run(["gsettings", "get", schema, "custom-keybindings"])
    raw = result.stdout.strip()
    paths: list[str]
    if raw.startswith("@as"):
        paths = []
    else:
        value = ast.literal_eval(raw)
        paths = [str(item) for item in value]
    if path not in paths:
        paths.append(path)
    _run(["gsettings", "set", schema, "custom-keybindings", repr(paths)])
    custom_schema = "org.gnome.settings-daemon.plugins.media-keys.custom-keybinding"
    target = f"{custom_schema}:{path}"
    _run(["gsettings", "set", target, "name", name])
    _run(["gsettings", "set", target, "command", command])
    _run(["gsettings", "set", target, "binding", binding])


DESKTOP_ID = "dev.talkies.Window"  # the GNOME window's app id, so its window groups under it


def _desktop_exec(argument: str) -> str:
    """One Exec= argument, quoted as the desktop entry spec asks when it needs to be."""

    if not any(char in argument for char in ' \t"`$\\'):
        return argument
    escaped = "".join("\\" + char if char in '"`$\\' else char for char in argument)
    return f'"{escaped}"'


def install_desktop_entry(command: list[str], *, home: Path | None = None) -> Path:
    """Put Talkies in the app grid (Activities, the dock's app list): it opens the window.

    Linux only. The entry runs ``command`` + ``dashboard``; the icon is the app's own.
    """

    home = home or Path.home()
    icon = home / ".local/share/icons/hicolor/scalable/apps" / f"{DESKTOP_ID}.svg"
    icon.parent.mkdir(parents=True, exist_ok=True)
    icon.write_bytes((Path(__file__).parent / "assets/icon.svg").read_bytes())
    entry = home / ".local/share/applications" / f"{DESKTOP_ID}.desktop"
    entry.parent.mkdir(parents=True, exist_ok=True)
    exec_line = " ".join(_desktop_exec(part) for part in [*command, "dashboard"])
    entry.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Talkies\n"
        "Comment=Dictation, voice notes and meetings, transcribed on this computer\n"
        f"Exec={exec_line}\n"
        f"Icon={DESKTOP_ID}\n"
        "Terminal=false\n"
        "Categories=Utility;AudioVideo;Audio;\n"
        "Keywords=dictation;speech;transcribe;voice;meeting;notes;\n"
        f"StartupWMClass={DESKTOP_ID}\n"
        "StartupNotify=true\n",
        encoding="utf-8",
    )
    if shutil.which("update-desktop-database"):
        _run(["update-desktop-database", str(entry.parent)], check=False)
    return entry


def install(binding: str) -> tuple[Path, str | None]:
    if IS_MACOS:
        # There is no GNOME-style custom shortcut to register; the hold key is the trigger.
        # service_path is Talkies.app. The meeting audio helper is built now, not on the first
        # meeting, and outside the app bundle so its signature (and permissions) never change.
        # The window is built before Talkies starts, so the window it opens is this version's,
        # and the daemon finds it built rather than building it a second time alongside.
        from . import macos_notify, macos_window, systap

        macos_window.available(retry=True)
        service_path = install_service()
        systap.available(retry=True)
        macos_notify.available(retry=True)
        return service_path, None
    service_path = install_service()
    command_path = Path(sys.executable).parent / "talkies"
    if not command_path.exists():
        talkies = f"{shlex.quote(sys.executable)} -m talkies"
    else:
        talkies = shlex.quote(str(command_path))
    command = f"{talkies} toggle"
    install_desktop_entry(
        [str(command_path)] if command_path.exists() else [sys.executable, "-m", "talkies"]
    )
    install_hotkey(binding, command)
    install_hotkey(
        CONTEXT_BINDING,
        f"{talkies} context",
        path=CONTEXT_KEYBINDING_PATH,
        name="Talkies: paste the meeting so far",
    )
    install_hotkey(
        NOTE_BINDING,
        f"{talkies} note",
        path=NOTE_KEYBINDING_PATH,
        name="Talkies: record a voice note",
    )
    return service_path, command
