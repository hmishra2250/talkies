import plistlib
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from talkies import cli, install
from talkies.install import service_text


def test_service_starts_with_the_graphical_session() -> None:
    unit = service_text()
    assert "WantedBy=graphical-session.target" in unit
    assert "PartOf=graphical-session.target" in unit
    assert "default.target" not in unit
    assert "Environment=DISPLAY" not in unit


# --- macOS: Talkies.app and its login item --------------------------------------------------------


@pytest.mark.macos
def test_login_agent_opens_the_app_through_launch_services() -> None:
    agent = install._login_agent(Path("/Users/me/Applications/Talkies.app"))
    assert agent["Label"] == install.LOGIN_AGENT_LABEL != install.LAUNCH_AGENT_LABEL
    assert agent["ProgramArguments"] == [
        "/usr/bin/open",
        "-g",
        "-a",
        "/Users/me/Applications/Talkies.app",
        "--args",
        "--background",
    ]
    assert agent["RunAtLoad"] is True
    assert "KeepAlive" not in agent  # the app supervises its own daemon
    assert agent["AssociatedBundleIdentifiers"] == ["dev.talkies.app"]


@pytest.mark.macos
def test_login_agent_toggle_writes_and_removes_the_plist(tmp_path) -> None:
    plist_path = tmp_path / "LaunchAgents/dev.talkies.login.plist"
    assert not install.login_agent_enabled(plist_path)
    install.write_login_agent(tmp_path / "Talkies.app", plist_path)
    assert install.login_agent_enabled(plist_path)
    with plist_path.open("rb") as handle:
        arguments = plistlib.load(handle)["ProgramArguments"]
        assert arguments[-3:] == [str(tmp_path / "Talkies.app"), "--args", "--background"]
    install.remove_login_agent(plist_path)
    assert not install.login_agent_enabled(plist_path)


@pytest.mark.macos
def test_install_app_replaces_the_daemon_agent(tmp_path, monkeypatch) -> None:
    agents = tmp_path / "LaunchAgents"
    agents.mkdir()
    old_agent = agents / f"{install.LAUNCH_AGENT_LABEL}.plist"
    old_agent.write_bytes(plistlib.dumps({"Label": install.LAUNCH_AGENT_LABEL}))
    built: list[Path] = []

    def fake_build(destination):
        built.append(destination)
        return destination

    commands: list[list[str]] = []
    monkeypatch.setattr("talkies.macos_bundle.build_app", fake_build)
    monkeypatch.setattr("talkies.daemon.socket_path", lambda: tmp_path / "gone.sock")
    monkeypatch.setattr(install, "ensure_user_dirs", lambda: None)
    quits: list[str] = []
    app = install.install_app(
        tmp_path / "Talkies.app",
        run=lambda command, check=True: commands.append(command),
        agents_dir=agents,
        quit_old=lambda: quits.append("asked") or "quit",
        quit_window=lambda: quits.append("window") or "quit",
    )
    # An older running copy goes first, or the update never shows; so does an open window,
    # which otherwise keeps the old version's executable.
    assert quits == ["asked", "window"]
    assert built == [tmp_path / "Talkies.app"] and app == built[0]
    assert not old_agent.exists()
    assert (agents / f"{install.LOGIN_AGENT_LABEL}.plist").exists()
    assert commands[0][:2] == ["launchctl", "bootout"]
    assert commands[0][2].endswith(f"/{install.LAUNCH_AGENT_LABEL}")
    assert commands[-1] == ["/usr/bin/open", "-a", str(app), "--args", "--show-window"]


@pytest.mark.macos
def test_install_leaves_the_daemon_agent_alone_while_it_records(
    tmp_path, monkeypatch, capsys
) -> None:
    old_agent = tmp_path / f"{install.LAUNCH_AGENT_LABEL}.plist"
    old_agent.write_bytes(plistlib.dumps({"Label": install.LAUNCH_AGENT_LABEL}))
    commands: list[list[str]] = []
    monkeypatch.setattr("talkies.macos_bundle.build_app", lambda destination: destination)
    monkeypatch.setattr(install, "busy_with", lambda: "Talkies is recording")

    def install_app(*_a, **_k):
        return install.install_app(
            tmp_path / "Talkies.app",
            run=lambda command, check=True: commands.append(command),
            agents_dir=tmp_path,
            quit_old=lambda: commands.append(["quit"]) or "busy",
            quit_window=lambda: "none",
        )

    monkeypatch.setattr(cli, "install", install_app)
    monkeypatch.setattr(cli, "running_bundle", lambda: None)
    assert cli.main(["install"]) == 1
    # Nothing ended, nothing opened beside it, and it still starts at login as before.
    assert commands == [] and list(tmp_path.glob("*.plist")) == [old_agent]
    said = capsys.readouterr()
    assert "Talkies is recording. Run `talkies install` again" in said.err and said.out == ""
    # One that hangs would be busy for ever, and it has no menu to quit it from.
    monkeypatch.setattr(install, "busy_with", lambda: install.NO_ANSWER)
    monkeypatch.setattr(install, "IS_MACOS", True)
    monkeypatch.setattr(install, "launch_agent_path", lambda: old_agent)
    assert cli.main(["install"]) == 1
    assert commands == [] and old_agent.exists()
    said = capsys.readouterr().err
    assert "does not answer" in said and "/dev.talkies.daemon` (what it is working on" in said


@pytest.mark.macos
def test_install_app_without_an_old_agent_only_opens_the_app(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("talkies.macos_bundle.build_app", lambda destination: destination)
    monkeypatch.setattr(install, "ensure_user_dirs", lambda: None)
    commands: list[list[str]] = []
    install.install_app(
        tmp_path / "Talkies.app",
        run=lambda command, check=True: commands.append(command),
        agents_dir=tmp_path,
        launch=False,
    )
    assert commands == []


def test_gnome_gets_the_talk_key_the_paste_meeting_and_the_voice_note_shortcuts(
    monkeypatch, tmp_path
) -> None:
    from talkies import install

    calls: list[list[str]] = []
    state = {"custom-keybindings": "@as []"}

    def run(command, **_kwargs):
        calls.append(command)
        if command[:2] == ["gsettings", "get"]:
            return subprocess.CompletedProcess(command, 0, state["custom-keybindings"] + "\n", "")
        if command[:2] == ["gsettings", "set"] and command[3] == "custom-keybindings":
            state["custom-keybindings"] = command[4]
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(install, "IS_MACOS", False)
    monkeypatch.setattr(install, "_run", run)
    monkeypatch.setattr(install, "install_service", lambda **_: tmp_path / "talkies.service")
    entries: list[list[str]] = []
    monkeypatch.setattr(install, "install_desktop_entry", lambda command: entries.append(command))
    trays: list[list[str]] = []
    monkeypatch.setattr(install, "install_tray", lambda command: trays.append(command))
    install.install("<Control>space")
    assert len(entries) == 1  # Talkies is put in the app grid
    assert trays == entries  # and in the top bar, run the same way
    assert eval(state["custom-keybindings"]) == [  # noqa: S307 - the gsettings list we wrote
        install.KEYBINDING_PATH,
        install.CONTEXT_KEYBINDING_PATH,
        install.NOTE_KEYBINDING_PATH,
    ]
    bindings = [c[-1] for c in calls if c[-2] == "binding"]
    assert bindings == ["<Control>space", "<Control><Super>m", "<Control><Super>n"]
    commands = [c[-1] for c in calls if c[-2] == "command"]
    assert commands[0].endswith(" toggle") and commands[1].endswith(" context")
    # Ctrl+Super+N starts a voice note and saves it, as fn+N does on a Mac.
    assert commands[2].endswith(" note")
    names = [c[-1] for c in calls if c[-2] == "name"]
    assert names[2] == "Talkies: record a voice note"
    # Installing again (an update) adds nothing twice.
    install.install("<Control>space")
    assert len(eval(state["custom-keybindings"])) == 3  # noqa: S307


def test_quit_running_app_leaves_a_recording_alone(monkeypatch) -> None:
    monkeypatch.setattr("talkies.macos_app.app_running", lambda path=None: True)
    monkeypatch.setattr(
        "talkies.cli.send_request", lambda request, **_: {"ok": True, "state": "recording"}
    )
    assert install.quit_running_app() == "busy"
    # Nor one of a service that runs without the app.
    monkeypatch.setattr("talkies.macos_app.app_running", lambda path=None: False)
    assert install.quit_running_app() == "busy"


def test_quit_running_app_waits_for_voices_and_for_a_daemon_that_does_not_answer(
    monkeypatch,
) -> None:
    monkeypatch.setattr("talkies.macos_app.app_running", lambda path=None: True)
    answers = [
        {"ok": True, "state": "idle", "separating": [7]},  # telling a meeting's voices apart
        {"ok": False, "error": "did not answer", "timeout": True},  # a long transcription
        {"ok": False, "error": "Could not reach Talkies daemon: broken pipe"},
    ]

    def send(request, **_):
        if request["command"] == "hold_for_update":
            return {"ok": False, "error": "Unknown command"}  # a Talkies from before holds
        return answers.pop(0)

    monkeypatch.setattr("talkies.cli.send_request", send)
    assert [install.quit_running_app() for _ in range(3)] == ["busy", "busy", "busy"]


@pytest.mark.parametrize(
    ("status", "says"),
    [
        ({"ok": True, "state": "recording"}, "Talkies is recording"),
        ({"ok": True, "state": "idle", "writing_up": [7]}, "Talkies is still working on a meeting"),
        ({"ok": True, "state": "idle", "busy": True}, "Talkies is busy"),
        ({"ok": True, "state": "idle"}, "Talkies is busy"),  # with what the status doesn't say
        ({"ok": False, "error": "did not answer", "timeout": True}, "Talkies does not answer"),
    ],
)
def test_what_talkies_is_busy_with_is_said_plainly(monkeypatch, status, says) -> None:
    def send(request, **_):
        return status if request["command"] == "status" else {"ok": True, "held": False}

    monkeypatch.setattr("talkies.cli.send_request", send)
    assert install.busy_with() == says
    monkeypatch.setattr(install, "busy", lambda: False)
    assert install.busy_with() == ""


def test_quit_running_app_leaves_talkies_alone_when_it_will_not_hold(monkeypatch) -> None:
    monkeypatch.setattr("talkies.macos_app.app_running", lambda path=None: True)
    asked: list[str] = []

    def send(request, **_):
        asked.append(request["command"])
        return {"ok": True, "held": False}  # recording, or a write-up under way

    monkeypatch.setattr("talkies.cli.send_request", send)
    assert install.quit_running_app() == "busy"
    assert asked == ["hold_for_update"]


@pytest.fixture
def old_talkies(monkeypatch, tmp_path):
    """An idle Talkies.app and its service, as stand-ins. ``go`` quits it: the outcome, and what
    was done. ``service`` is how the service takes the app's quitting: "child" (the app ends it),
    "other" (it was there before the app), "stays" (it agrees to end, and doesn't), "silent"."""

    def go(service: str, *, app: bool = True):
        done: list[str] = []
        runs = {"app": app, "service": service != "none"}

        def terminate():
            done.append("quit")
            runs["app"] = False
            if service == "child":
                runs["service"] = False

        def send(request, **_):
            if not runs["service"]:
                return {"ok": False, "error": "Could not reach", "unreachable": True}
            if request["command"] != "shutdown":
                return {"ok": True, "held": True, "state": "idle"}
            done.append("shutdown")
            if service == "silent":
                return {"ok": False, "error": "did not answer", "timeout": True}
            runs["service"] = service == "stays"
            return {"ok": True, "shutdown": True}

        lock = tmp_path / "app.lock"
        lock.write_text("4242\n")
        old = SimpleNamespace(
            terminate=terminate, bundleURL=lambda: SimpleNamespace(path=lambda: "/A/Talkies.app")
        )
        found = SimpleNamespace(runningApplicationWithProcessIdentifier_=lambda pid: old)
        monkeypatch.setitem(sys.modules, "AppKit", SimpleNamespace(NSRunningApplication=found))
        monkeypatch.setattr("talkies.macos_app.app_lock_path", lambda: lock)
        monkeypatch.setattr("talkies.macos_app.app_running", lambda path=None: runs["app"])
        monkeypatch.setattr("talkies.cli.send_request", send)
        monkeypatch.setattr(
            "talkies.cli._wait_for_socket", lambda *, present, seconds: runs["service"] == present
        )
        monkeypatch.setattr(install, "_run", lambda command, **_: done.append(command[0]))
        return install.quit_running_app(), done

    return go


def test_an_update_ends_a_service_that_the_app_leaves_running(old_talkies) -> None:
    assert old_talkies("child") == ("quit", ["quit"])  # the app has ended it
    # Started before the app, or without it: the new app would go on with the old service.
    assert old_talkies("other") == ("quit", ["quit", "shutdown"])
    assert old_talkies("other", app=False) == ("none", ["shutdown"])
    assert old_talkies("none", app=False) == ("none", [])


@pytest.mark.parametrize("service", ["stays", "silent"])
def test_an_update_never_takes_a_service_for_gone_that_is_not(old_talkies, service) -> None:
    # Nothing is replaced then, so the app that has quit is opened again.
    assert old_talkies(service) == ("stuck", ["quit", "shutdown", "/usr/bin/open"])
    assert old_talkies(service, app=False) == ("stuck", ["shutdown"])


@pytest.mark.macos
def test_install_app_leaves_a_window_with_unsaved_typing_open(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("talkies.macos_bundle.build_app", lambda destination: destination)
    monkeypatch.setattr(install, "ensure_user_dirs", lambda: None)
    commands: list[list[str]] = []
    install.install_app(
        tmp_path / "Talkies.app",
        run=lambda command, check=True: commands.append(command),
        agents_dir=tmp_path,
        quit_old=lambda: "quit",
        quit_window=lambda: "busy",
    )
    assert "unsaved typing" in capsys.readouterr().out
    assert commands[-1][:2] == ["/usr/bin/open", "-a"]


def test_install_builds_the_window_before_talkies_opens_it(monkeypatch, tmp_path) -> None:
    order: list[str] = []
    monkeypatch.setattr(install, "IS_MACOS", True)
    monkeypatch.setattr(
        install, "install_service", lambda: order.append("app") or tmp_path / "Talkies.app"
    )
    monkeypatch.setattr(
        "talkies.macos_window.available", lambda retry=False: order.append("window")
    )
    monkeypatch.setattr("talkies.systap.prepare", lambda retry=False: order.append("systap"))
    monkeypatch.setattr(
        "talkies.macos_notify.available", lambda retry=False: order.append("notifications")
    )
    install.install("Fn")
    # Built first: Talkies opens this version's window, and its daemon finds nothing to build.
    assert order.index("window") < order.index("app")
    assert "notifications" in order


def test_linux_gets_an_app_grid_entry_that_opens_the_window(tmp_path, monkeypatch) -> None:
    from talkies import install

    monkeypatch.setattr(install.shutil, "which", lambda _name: None)
    entry = install.install_desktop_entry(["/home/me/.local/bin/talkies"], home=tmp_path)
    assert entry == tmp_path / ".local/share/applications/dev.talkies.Window.desktop"
    text = entry.read_text()
    assert "Name=Talkies\n" in text
    assert "Exec=/home/me/.local/bin/talkies dashboard\n" in text
    assert "Icon=dev.talkies.Window\n" in text and "StartupWMClass=dev.talkies.Window\n" in text
    icon = tmp_path / ".local/share/icons/hicolor/scalable/apps/dev.talkies.Window.svg"
    assert icon.read_bytes().lstrip().startswith(b"<")
    spaced = install.install_desktop_entry(["/opt/my apps/python", "-m", "talkies"], home=tmp_path)
    assert 'Exec="/opt/my apps/python" -m talkies dashboard\n' in spaced.read_text()


# --- Linux: a packaged install (the .deb) ---------------------------------------------------------


def _packaged(tmp_path, monkeypatch, **paths: str) -> dict[str, str]:
    """A talkies-package.json in this Python's prefix, as scripts/package-linux.sh writes it."""

    import json

    from talkies import package

    data = {"version": "0.1.0", "command": "/usr/bin/talkies", **paths}
    prefix = tmp_path / "prefix"
    prefix.mkdir(exist_ok=True)
    (prefix / package.PACKAGE_FILE).write_text(json.dumps(data))
    monkeypatch.setattr(package.sys, "prefix", str(prefix))
    return data


def test_package_info_only_in_a_packaged_install(tmp_path, monkeypatch) -> None:
    from talkies import package

    monkeypatch.setattr(package.sys, "prefix", str(tmp_path))
    assert package.info() is None
    _packaged(tmp_path, monkeypatch)
    assert package.info()["command"] == "/usr/bin/talkies"


def test_an_unpacked_copy_of_the_package_is_not_an_install(tmp_path, monkeypatch) -> None:
    # dpkg-deb -x to look inside: its first command must not set this user up for /usr/bin.
    from talkies import package

    data = _packaged(tmp_path, monkeypatch, prefix="/opt/talkies/python")
    assert data["prefix"] == "/opt/talkies/python" and package.info() is None
    assert install.user_setup_needed(tmp_path) is None
    assert install.talkies_command()[0] != "/usr/bin/talkies"
    _packaged(tmp_path, monkeypatch, prefix=str(tmp_path / "prefix"))
    assert package.info()["command"] == "/usr/bin/talkies"


def test_a_packaged_install_runs_the_packaged_command_not_its_python(tmp_path, monkeypatch) -> None:
    from talkies import package

    monkeypatch.setattr(package.sys, "prefix", str(tmp_path))
    assert install.talkies_command()[0] != "/usr/bin/talkies"
    _packaged(tmp_path, monkeypatch)
    assert install.talkies_command() == ["/usr/bin/talkies"]
    unit = service_text(install.talkies_command())
    assert "ExecStart=/usr/bin/talkies daemon\n" in unit


def test_the_gnome_shortcuts_run_the_packaged_command(tmp_path, monkeypatch) -> None:
    _packaged(tmp_path, monkeypatch)
    calls: list[list[str]] = []

    def run(command, **_kwargs):
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, "@as []\n", "")

    monkeypatch.setattr(install, "IS_MACOS", False)
    monkeypatch.setattr(install, "_run", run)
    monkeypatch.setattr(install, "install_service", lambda **_: tmp_path / "talkies.service")
    entries: list[list[str]] = []
    monkeypatch.setattr(install, "install_desktop_entry", lambda command: entries.append(command))
    trays: list[list[str]] = []
    monkeypatch.setattr(install, "install_tray", lambda command: trays.append(command))
    _service, command = install.install("<Control>space")
    assert command == "/usr/bin/talkies toggle"
    assert entries == [["/usr/bin/talkies"]]
    assert trays == [["/usr/bin/talkies"]]
    commands = [c[-1] for c in calls if c[-2] == "command"]
    assert commands == [f"/usr/bin/talkies {verb}" for verb in ("toggle", "context", "note")]


def test_a_packaged_install_enables_the_packaged_unit(tmp_path, monkeypatch) -> None:
    vendor = tmp_path / "usr/lib/systemd/user/talkies.service"
    vendor.parent.mkdir(parents=True)
    vendor.write_text(service_text(["/usr/bin/talkies"]))
    _packaged(tmp_path, monkeypatch, unit=str(vendor))
    home = tmp_path / "home"
    own = home / ".config/systemd/user/talkies.service"
    own.parent.mkdir(parents=True)
    own.write_text("[Service]\nExecStart=/old/venv/bin/python -m talkies daemon\n")
    calls: list[list[str]] = []
    monkeypatch.setattr(install, "IS_MACOS", False)
    monkeypatch.setattr(install, "ensure_user_dirs", lambda: None)
    monkeypatch.setattr(install, "_run", lambda command, **_: calls.append(command))
    monkeypatch.setattr(install, "busy", lambda: False)
    assert install.install_service(home=home) == vendor
    assert not own.exists()  # it would shadow the package's unit
    assert "/old/venv" in own.with_name("talkies.service.before-package").read_text()
    assert calls == [
        ["systemctl", "--user", "daemon-reload"],
        ["systemctl", "--user", "reenable", "talkies.service"],
        ["systemctl", "--user", "restart", "talkies.service"],
    ]


def test_installing_over_a_talkies_that_records_leaves_it_running(
    tmp_path, monkeypatch, capsys
) -> None:
    """Every update of an install from source ends in `talkies install`."""

    calls: list[str] = []
    monkeypatch.setattr(install, "IS_MACOS", False)
    monkeypatch.setattr(install, "ensure_user_dirs", lambda: None)
    monkeypatch.setattr(install, "_run", lambda command, **_: calls.append(command[2]))
    monkeypatch.setattr(install, "busy", lambda: True)
    unit = install.install_service(home=tmp_path)
    assert "ExecStart=" in unit.read_text()  # the new one, for the next start
    assert calls == ["daemon-reload", "reenable"]
    assert "talkies restart" in capsys.readouterr().out
    told: list[str] = []
    install.install_service(home=tmp_path, when_busy=lambda: told.append("busy"))
    assert told == ["busy"] and capsys.readouterr().out == ""  # setup says it in its own way
    monkeypatch.setattr(install, "busy", lambda: False)
    install.install_service(home=tmp_path)
    assert calls[-1] == "restart"


def test_a_packaged_install_uses_its_own_app_grid_entry(tmp_path, monkeypatch) -> None:
    system_entry = tmp_path / "usr/share/applications/dev.talkies.Window.desktop"
    system_entry.parent.mkdir(parents=True)
    system_entry.write_text(install.desktop_entry_text(["/usr/bin/talkies"]))
    monkeypatch.setattr(install.shutil, "which", lambda _name: None)
    home = tmp_path / "home"
    stale = install.install_desktop_entry(["/old/venv/bin/talkies"], home=home)
    assert stale.exists()
    _packaged(tmp_path, monkeypatch, desktop=str(system_entry))
    assert install.install_desktop_entry(["/usr/bin/talkies"], home=home) == system_entry
    assert not stale.exists()  # it would hide the package's entry
    assert not (home / ".local/share/icons/hicolor/scalable/apps/dev.talkies.Window.svg").exists()
    assert "Exec=/usr/bin/talkies dashboard\n" in system_entry.read_text()


def test_user_setup_is_needed_once_per_packaged_version(tmp_path, monkeypatch) -> None:
    from talkies import package

    monkeypatch.setattr(package.sys, "prefix", str(tmp_path))
    assert install.user_setup_needed(tmp_path / "state") is None  # not packaged
    _packaged(tmp_path, monkeypatch)
    assert install.user_setup_needed(tmp_path / "state") == "first"
    install.mark_user_setup(tmp_path / "state")
    assert install.user_setup_needed(tmp_path / "state") is None
    _packaged(tmp_path, monkeypatch, version="0.2.0")
    assert install.user_setup_needed(tmp_path / "state") == "upgraded"
    # Set up while Talkies was busy: the service still has to be restarted on this version.
    install.mark_user_setup(tmp_path / "state", restarted=False)
    assert install.user_setup_needed(tmp_path / "state") == "upgraded"
    assert [install.told_it_waits(tmp_path / "state") for _ in range(3)] == [False, True, True]
    assert install.user_setup_needed(tmp_path / "state") == "upgraded"  # told, not done
    install.mark_user_setup(tmp_path / "state")
    assert install.user_setup_needed(tmp_path / "state") is None
    # The next version's wait is told of once as well, and being told leaves what is done alone.
    _packaged(tmp_path, monkeypatch, version="0.3.0")
    assert [install.told_it_waits(tmp_path / "state") for _ in range(2)] == [False, True]
    _packaged(tmp_path, monkeypatch, version="0.2.0")
    assert install.user_setup_needed(tmp_path / "state") is None
