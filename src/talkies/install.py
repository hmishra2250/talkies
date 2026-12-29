from __future__ import annotations

import ast
import contextlib
import os
import plistlib
import shlex
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

from . import package
from .config import ensure_user_dirs, state_dir
from .platform import IS_MACOS, python_command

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
HOTKEY = "<Control><Super>space"  # dictation: `talkies install --hotkey` changes it


def _run(command: list[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, check=check, capture_output=True, text=True)


def talkies_command() -> list[str]:
    """How the service, shortcuts and app grid entry run Talkies.

    A packaged install's /usr/bin/talkies, never the Python inside the package: that path is
    the package's to change. Else the ``talkies`` beside this Python, or this Python itself.
    """

    packaged = package.info()
    if packaged and packaged.get("command"):
        return [packaged["command"]]
    command_path = Path(sys.executable).parent / "talkies"
    return [str(command_path)] if command_path.exists() else python_command("talkies")


def service_text(command: list[str] | None = None) -> str:
    """The systemd user unit that runs ``command daemon`` (this Python's ``-m talkies``).

    scripts/package-linux.sh writes the packaged copy with ``/usr/bin/talkies``.
    """

    command = command or python_command("talkies")
    executable = " ".join(shlex.quote(part) for part in [*command, "daemon"])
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


TRAY_SERVICE = "talkies-tray.service"


def tray_service_text(command: list[str] | None = None) -> str:
    """The systemd user unit that runs ``command tray``: Talkies' icon in the top bar.

    A unit of its own, not a thread of the daemon: the daemon's Python has no PyGObject, and
    apart, the icon outlives a daemon restart (showing that Talkies isn't running meanwhile).
    Like the daemon's unit it starts and stops with the desktop session, and systemd restarts
    it if it crashes. scripts/package-linux.sh writes the packaged copy with
    ``/usr/bin/talkies``.
    """

    command = command or python_command("talkies")
    executable = " ".join(shlex.quote(part) for part in [*command, "tray"])
    return f"""[Unit]
Description=Talkies icon in the top bar
PartOf=graphical-session.target
After=graphical-session.target

[Service]
Type=simple
ExecStart={executable}
Restart=on-failure
RestartSec=5

[Install]
WantedBy=graphical-session.target
"""


def setup_mark(directory: Path | None = None) -> Path:
    """Where a packaged install notes the version this user's setup was done for, and on a second
    line the version whose wait for a restart the user was told of."""

    return (directory or state_dir()) / "package-setup"


def user_setup_needed(directory: Path | None = None) -> str | None:
    """For a packaged install: "first" before this user's setup (service, shortcuts, models),
    "upgraded" when it was done for another version or the service has yet to restart on this
    one, else None (also outside a package)."""

    packaged = package.info()
    if not packaged:
        return None
    try:
        done = setup_mark(directory).read_text("utf-8").partition("\n")[0].strip()
    except OSError:
        return "first"
    return None if done == packaged.get("version", "") else "upgraded"


def mark_user_setup(directory: Path | None = None, *, restarted: bool = True) -> None:
    """Note that this user's setup is done. Not ``restarted``: the service was busy and still runs
    what it ran before, so a later command has to restart it, as after an upgrade."""

    packaged = package.info() or {}
    mark = setup_mark(directory)
    mark.parent.mkdir(parents=True, exist_ok=True)
    done = packaged.get("version", "") if restarted else "waits for a restart"
    mark.write_text(done + "\n", encoding="utf-8")


def told_it_waits(directory: Path | None = None) -> bool:
    """Whether the user has been told that this version waits for a restart. Now they have."""

    version = (package.info() or {}).get("version", "")
    mark = setup_mark(directory)
    try:
        done, _, told = mark.read_text("utf-8").partition("\n")
    except OSError:
        return False
    if told.strip() == version:
        return True
    with contextlib.suppress(OSError):  # a full disk: they are told again
        mark.write_text(f"{done}\n{version}\n", encoding="utf-8")
    return False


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
        "ProgramArguments": python_command("talkies", "daemon"),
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


def busy() -> bool:
    """Whether the running Talkies has work that stopping it now could lose: recording,
    transcribing, writing up, telling voices apart, or not answering. When it doesn't, it is asked
    to start nothing new for a minute (hold_for_update)."""

    from .cli import send_request

    held = send_request({"command": "hold_for_update"}, autostart=False, timeout=5)
    if held.get("ok") and held.get("held") is False:
        return True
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
        return True
    # Running but not answering (a long transcription holds it): busy, not idle. Quitting it
    # now could lose a meeting before it is saved.
    return not status.get("ok") and not status.get("unreachable")


NO_ANSWER = "Talkies does not answer"


def busy_with() -> str:
    """What keeps Talkies from being stopped now (``busy``), as the user is told; "" for nothing."""

    from .cli import send_request

    if not busy():
        return ""
    status = send_request({"command": "status"}, autostart=False, timeout=2)
    if status.get("timeout"):
        return NO_ANSWER
    if status.get("state") == "recording":
        return "Talkies is recording"
    if status.get("writing_up") or status.get("separating"):
        return "Talkies is still working on a meeting"
    return "Talkies is busy"


def when_it_hangs(then: str) -> str:
    """What to do about a service that gives NO_ANSWER and may never: how to end it here, what
    that can cost, and ``then``."""

    if not IS_MACOS:
        end = "end it with `systemctl --user stop talkies.service`"
    elif launch_agent_path().exists():  # from before the app: it has no menu to quit it from
        end = f"end it with `launchctl bootout {launchd_domain()}/{LAUNCH_AGENT_LABEL}`"
    else:
        end = "quit Talkies from its menu"
    return (
        f"{NO_ANSWER}. If it still doesn't in a few minutes, {end} (what it is working on may be "
        f"lost), then {then}."
    )


def quit_running_app(*, timeout: float = 15.0) -> str:
    """Quit a Talkies.app that is already running, so the one just built opens in its place.

    ``open -a`` only brings a running copy forward: without this an update reached the page
    but never the app itself (its window, pill and menu), until the next login. Returns "none"
    (nothing running), "quit", "busy" (recording, transcribing, writing up or telling voices
    apart, or not answering: left alone) or "stuck".

    The app ends the service it started itself. One started before it, or while no app runs,
    would live on, and the new app would work with the old service: that one is asked to end.
    """

    from .macos_app import app_lock_path, app_running

    if busy():
        return "busy"
    if not app_running():
        return "none" if _service_ended() else "stuck"
    try:
        pid = int(app_lock_path().read_text().split()[0])
        from AppKit import NSRunningApplication

        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
    except (OSError, ValueError, IndexError, ImportError):
        return "stuck"
    if app is None:
        return "none" if _service_ended() else "stuck"
    bundle = app.bundleURL()
    app.terminate()
    deadline = time.monotonic() + timeout
    while app_running() and time.monotonic() < deadline:
        time.sleep(0.2)
    if app_running():
        return "stuck"
    if _service_ended():
        return "quit"
    if bundle is not None:  # nothing will be replaced: Talkies stays open, as it was
        _run(["/usr/bin/open", "-g", "-a", bundle.path(), "--args", "--background"], check=False)
    return "stuck"


def _service_ended() -> bool:
    """Whether no service is left, once one that still answers has been asked to end."""

    from .cli import ENDING_SECONDS, _wait_for_socket, send_request

    answer = send_request({"command": "shutdown"}, autostart=False, timeout=5)
    if answer.get("unreachable"):
        return True
    return bool(answer.get("ok")) and _wait_for_socket(present=False, seconds=ENDING_SECONDS)


class NotNow(RuntimeError):
    """Talkies is recording or saving something: nothing was stopped."""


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
    of an older copy still running). NotNow when the bare daemon is busy: it goes on as it was,
    and nothing is opened beside it."""

    from .daemon import socket_path
    from .macos_bundle import build_app, default_app_path

    ensure_user_dirs()
    app = build_app(app_path or default_app_path())
    login_plist = agents_dir / f"{LOGIN_AGENT_LABEL}.plist" if agents_dir else None
    daemon_plist = agents_dir / f"{LAUNCH_AGENT_LABEL}.plist" if agents_dir else None
    if (daemon_plist or launch_agent_path()).exists() and (why := busy_with()):
        if why == NO_ANSWER:
            raise NotNow(when_it_hangs("run `talkies install` again"))
        raise NotNow(f"{why}. Run `talkies install` again when it is done, to use this version.")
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


def _say_busy() -> None:
    print("Talkies is busy: run `talkies restart` afterwards to use this version.")


def install_service(*, home: Path | None = None, when_busy: Callable[[], None] = _say_busy) -> Path:
    """The service, set up and running this version. One that is busy (Linux) is left as it is:
    ``when_busy`` is told."""

    if IS_MACOS:
        return install_app()
    ensure_user_dirs()
    service_path = (
        _linux_user_dir("XDG_CONFIG_HOME", ".config", home) / "systemd/user/talkies.service"
    )
    packaged = package.info()
    vendor = package.installed(packaged.get("unit")) if packaged else None
    if vendor:
        # The package's unit (/usr/lib/systemd/user). A per-user copy from an earlier install
        # would shadow it, still running that install's Python: set it aside.
        if service_path.exists():
            service_path.replace(service_path.with_name("talkies.service.before-package"))
        service_path = vendor
    else:
        service_path.parent.mkdir(parents=True, exist_ok=True)
        service_path.write_text(service_text(), encoding="utf-8")
    _run(["systemctl", "--user", "daemon-reload"])
    # reenable drops links left by older units that were wanted by default.target.
    _run(["systemctl", "--user", "reenable", "talkies.service"])
    if busy():  # restarting now would end a recording, or lose what is being made of one
        when_busy()
    else:
        _run(["systemctl", "--user", "restart", "talkies.service"])
    return service_path


def install_tray(
    command: list[str] | None = None, *, home: Path | None = None, run=None
) -> Path | None:
    """Show Talkies' icon in the top bar now and at every login (Linux): its systemd user unit,
    enabled and (re)started. None when systemd would not start it; Talkies works without it.

    A packaged install ships the unit in /usr/lib/systemd/user, as it does the daemon's.
    """

    run = run or _run
    unit_path = _linux_user_dir("XDG_CONFIG_HOME", ".config", home) / "systemd/user" / TRAY_SERVICE
    packaged = package.info()
    vendor = package.installed(packaged.get("tray_unit")) if packaged else None
    if vendor:
        # A per-user copy from an earlier install would shadow the package's unit.
        unit_path.unlink(missing_ok=True)
        unit_path = vendor
    else:
        unit_path.parent.mkdir(parents=True, exist_ok=True)
        unit_path.write_text(tray_service_text(command or talkies_command()), encoding="utf-8")
    run(["systemctl", "--user", "daemon-reload"], check=False)
    enabled = run(["systemctl", "--user", "reenable", TRAY_SERVICE], check=False)
    # restart, not start: after an upgrade the icon still runs the version before it.
    started = run(["systemctl", "--user", "restart", TRAY_SERVICE], check=False)
    return unit_path if enabled.returncode == 0 and started.returncode == 0 else None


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

    argument = argument.replace("%", "%%")  # Literal percent, never a desktop field code.
    if not any(char in argument for char in ' \t"`$\\'):
        return argument
    escaped = "".join("\\" + char if char in '"`$\\' else char for char in argument)
    return f'"{escaped}"'


def desktop_entry_text(command: list[str]) -> str:
    """The app grid entry: it runs ``command`` + ``dashboard``, which opens the window."""

    exec_line = " ".join(_desktop_exec(part) for part in [*command, "dashboard"])
    return (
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
        "StartupNotify=true\n"
    )


def _linux_user_dir(variable: str, fallback: str, home: Path | None = None) -> Path:
    """Use the desktop's XDG location, or an explicitly supplied account for tests and repair."""

    configured = os.environ.get(variable, "")
    if home is None and configured and Path(configured).is_absolute():
        return Path(configured)
    return (home or Path.home()) / fallback


def _user_entry_paths(home: Path | None = None) -> tuple[Path, Path]:
    data = _linux_user_dir("XDG_DATA_HOME", ".local/share", home)
    return (
        data / "applications" / f"{DESKTOP_ID}.desktop",
        data / "icons/hicolor/scalable/apps" / f"{DESKTOP_ID}.svg",
    )


def install_desktop_entry(command: list[str], *, home: Path | None = None) -> Path:
    """Put Talkies in the app grid (Activities, the dock's app list): it opens the window.

    Linux only. The entry runs ``command`` + ``dashboard``; the icon is the app's own. A
    packaged install ships its own entry and icon in /usr/share: this one would hide it.
    """

    entry, icon = _user_entry_paths(home)
    packaged = package.info()
    system_entry = package.installed(packaged.get("desktop")) if packaged else None
    if system_entry:
        for path in (entry, icon):
            path.unlink(missing_ok=True)
        _refresh_desktop_database(entry.parent)
        return system_entry
    icon.parent.mkdir(parents=True, exist_ok=True)
    icon.write_bytes((Path(__file__).parent / "assets/icon.svg").read_bytes())
    entry.parent.mkdir(parents=True, exist_ok=True)
    entry.write_text(desktop_entry_text(command), encoding="utf-8")
    _refresh_desktop_database(entry.parent)
    return entry


def _refresh_desktop_database(directory: Path) -> None:
    if directory.is_dir() and shutil.which("update-desktop-database"):
        _run(["update-desktop-database", str(directory)], check=False)


def install(binding: str, *, when_busy: Callable[[], None] = _say_busy) -> tuple[Path, str | None]:
    if IS_MACOS:
        # There is no GNOME-style custom shortcut to register; the hold key is the trigger.
        # service_path is Talkies.app. The meeting audio helper is built now, not on the first
        # meeting, and outside the app bundle so its signature (and permissions) never change.
        # The window is built before Talkies starts, so the window it opens is this version's,
        # and the daemon finds it built rather than building it a second time alongside.
        from . import calendars, macos_notify, macos_window, mic, systap
        from .config import load_config

        macos_window.available(retry=True)
        service_path = install_service()
        systap.prepare(retry=True)
        mic.available(retry=True)
        macos_notify.available(retry=True)
        if load_config().behavior.calendar_names:
            calendars.helper_available(retry=True)  # else built when the calendar is turned on
        return service_path, None
    service_path = install_service(when_busy=when_busy)
    talkies_parts = talkies_command()
    talkies = " ".join(shlex.quote(part) for part in talkies_parts)
    command = f"{talkies} toggle"
    install_desktop_entry(talkies_parts)
    install_tray(talkies_parts)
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
