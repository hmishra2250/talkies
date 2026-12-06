import plistlib
import subprocess
from pathlib import Path

import pytest

from talkies import install
from talkies.install import _service_text


def test_service_starts_with_the_graphical_session() -> None:
    unit = _service_text()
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
    monkeypatch.setattr(install, "install_service", lambda: tmp_path / "talkies.service")
    entries: list[list[str]] = []
    monkeypatch.setattr(install, "install_desktop_entry", lambda command: entries.append(command))
    install.install("<Control>space")
    assert len(entries) == 1  # Talkies is put in the app grid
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
    monkeypatch.setattr("talkies.macos_app.app_running", lambda path=None: False)
    assert install.quit_running_app() == "none"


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


def test_quit_running_app_leaves_talkies_alone_when_it_will_not_hold(monkeypatch) -> None:
    monkeypatch.setattr("talkies.macos_app.app_running", lambda path=None: True)
    asked: list[str] = []

    def send(request, **_):
        asked.append(request["command"])
        return {"ok": True, "held": False}  # recording, or a write-up under way

    monkeypatch.setattr("talkies.cli.send_request", send)
    assert install.quit_running_app() == "busy"
    assert asked == ["hold_for_update"]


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
    monkeypatch.setattr("talkies.systap.available", lambda retry=False: order.append("systap"))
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
