"""Launcher and access recovery after a Linux install or permissions change."""

import subprocess
from pathlib import Path

import pytest
from test_service import service

from talkies import first_run, install, uninstall, wayland


@pytest.fixture
def linux_paths(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "desktop data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "desktop config"))
    monkeypatch.setattr(install.package, "info", lambda: None)
    monkeypatch.setattr(install.shutil, "which", lambda _: None)
    monkeypatch.setattr(install, "ensure_user_dirs", lambda: None)
    monkeypatch.setattr(install, "busy", lambda: False)
    monkeypatch.setattr(install, "IS_MACOS", False)
    monkeypatch.setattr(uninstall, "IS_MACOS", False)
    calls = []

    def run(command, **options):
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(install, "_run", run)
    return tmp_path, calls


def test_launcher_and_service_reinstall_use_the_current_xdg_directories(linux_paths):
    root, calls = linux_paths
    entry = install.install_desktop_entry(["/opt/talkies/bin/talkies"])
    unit = install.install_service()
    tray = install.install_tray(["/opt/talkies/bin/talkies"])
    assert entry == root / "desktop data/applications/dev.talkies.Window.desktop"
    assert (root / "desktop data/icons/hicolor/scalable/apps/dev.talkies.Window.svg").is_file()
    assert unit == root / "desktop config/systemd/user/talkies.service"
    assert tray == root / "desktop config/systemd/user/talkies-tray.service"
    install.install_desktop_entry(["/opt/new-talkies/bin/talkies"])
    assert "/opt/new-talkies/bin/talkies dashboard" in entry.read_text()
    assert not (root / "home/.local/share/applications/dev.talkies.Window.desktop").exists()
    assert ["systemctl", "--user", "restart", "talkies.service"] in calls
    assert ["systemctl", "--user", "restart", "talkies-tray.service"] in calls
    plan = uninstall.plan()
    assert entry in plan.program and unit in plan.program and tray in plan.program


@pytest.mark.parametrize("value", ["", "relative/data"])
def test_launcher_rejects_relative_xdg_locations(linux_paths, monkeypatch, value):
    root, _ = linux_paths
    monkeypatch.setenv("XDG_DATA_HOME", value)
    entry = install.install_desktop_entry(["/opt/talkies"])
    assert entry == root / "home/.local/share/applications/dev.talkies.Window.desktop"


def test_desktop_exec_preserves_percent_signs_in_executable_paths():
    assert "Exec=/opt/100%%/talkies dashboard\n" in install.desktop_entry_text(
        ["/opt/100%/talkies"]
    )
    assert 'Exec="/opt/100%% ready/talkies" dashboard\n' in install.desktop_entry_text(
        ["/opt/100% ready/talkies"]
    )


def test_disabled_linux_hold_key_does_not_require_keyboard_device_access(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    monkeypatch.setattr(first_run, "IS_MACOS", False)
    monkeypatch.setattr(wayland, "session_type", lambda env=None: wayland.WAYLAND)
    instance.config.behavior.hold_hotkey = False
    instance.config.behavior.paste = False
    assert instance.handle({"command": "setup_status"})["access"] == []


def test_linux_keyboard_recovery_reports_actual_group_state(tmp_path, monkeypatch):
    from talkies import evdev_keys

    instance = service(tmp_path, monkeypatch)
    monkeypatch.setattr(first_run, "IS_MACOS", False)
    monkeypatch.setattr(wayland, "session_type", lambda env=None: wayland.WAYLAND)
    monkeypatch.setattr(evdev_keys, "readable_keyboards", lambda paths=None: [])
    monkeypatch.setattr(wayland, "listed_in_input_group", lambda: True)
    monkeypatch.setattr(wayland, "in_input_group", lambda: True)
    instance.config.behavior.paste = False
    keyboard = instance.handle({"command": "setup_status"})["access"][0]
    assert keyboard["state"] == "needed" and keyboard["log_in_again"] is False
    assert keyboard["command"] == ""
    assert "already" in keyboard["detail"] and "Ctrl+Super+Space" in keyboard["detail"]
    monkeypatch.setattr(wayland, "in_input_group", lambda: False)
    keyboard = instance.handle({"command": "setup_status"})["access"][0]
    assert keyboard["log_in_again"] is True and "Log out and back in" in keyboard["detail"]
