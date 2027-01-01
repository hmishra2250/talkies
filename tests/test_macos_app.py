"""Talkies.app: the menu bar app's pure logic, the bundle builder, and the CLI hooks.

Nothing here imports AppKit or WebKit, so it runs on Linux CI; the few tests that compile and
sign a real bundle only run on macOS.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from talkies import cli, macos_app, macos_bundle

pytestmark = pytest.mark.macos

ON_MAC = sys.platform == "darwin" and shutil.which("clang") is not None


# --- bundle -------------------------------------------------------------------------------------


def test_info_plist_describes_a_menu_bar_app() -> None:
    plist = macos_bundle.info_plist(version="1.2.3", python="/venv/bin/python")
    assert plist["CFBundleIdentifier"] == "dev.talkies.app"
    assert plist["CFBundleName"] == "Talkies"
    assert plist["CFBundleExecutable"] == "Talkies"
    assert plist["CFBundlePackageType"] == "APPL"
    assert plist["LSUIElement"] is True
    assert plist["LSMinimumSystemVersion"] == "13.0"
    assert "microphone" in str(plist["NSMicrophoneUsageDescription"]).lower()
    # Calendar access is asked of Talkies (the helper's responsible app): macOS 14+, then 13.
    assert "calendar" in str(plist["NSCalendarsFullAccessUsageDescription"]).lower()
    assert plist["NSCalendarsUsageDescription"] == plist["NSCalendarsFullAccessUsageDescription"]
    assert "NSAudioCaptureUsageDescription" in plist
    assert plist["CFBundleShortVersionString"] == "1.2.3"
    assert plist["TalkiesPython"] == "/venv/bin/python"
    assert "LSEnvironment" not in plist


def test_info_plist_carries_test_environment() -> None:
    plist = macos_bundle.info_plist(environment={"XDG_STATE_HOME": "/tmp/x"}, icon=False)
    assert plist["LSEnvironment"] == {"XDG_STATE_HOME": "/tmp/x"}
    assert "CFBundleIconFile" not in plist


def test_launcher_spawns_python_as_a_child() -> None:
    source = macos_bundle.launcher_source("/Users/me/.local/share/uv/tools/talkies/bin/python")
    assert 'PYTHON = "/Users/me/.local/share/uv/tools/talkies/bin/python";' in source
    assert "posix_spawn(&pid, PYTHON" in source
    assert "execv" not in source and "execl" not in source
    assert '"talkies"' in source and '"app"' in source
    assert "kill(child, sig)" in source  # forwards SIGTERM/SIGINT
    assert "WEXITSTATUS" in source
    assert "TALKIES_APP_BUNDLE" in source


def test_launcher_string_escaping_is_byte_exact() -> None:
    assert macos_bundle._c_string('a"b\\c') == '"a\\042b\\134c"'
    assert macos_bundle._c_string("é") == '"\\303\\251"'
    assert macos_bundle._c_string("??=") == '"\\077\\077="'  # no trigraphs


def test_fingerprint_tracks_launcher_and_plist() -> None:
    plist = macos_bundle.info_plist(python="/a")
    source = macos_bundle.launcher_source("/a")
    same = macos_bundle.fingerprint(macos_bundle.info_plist(python="/a"), source)
    assert macos_bundle.fingerprint(plist, source) == same
    assert macos_bundle.fingerprint(plist, macos_bundle.launcher_source("/b")) != same
    assert macos_bundle.fingerprint(macos_bundle.info_plist(python="/b"), source) != same


def test_an_update_leaves_the_app_and_so_its_permissions_alone(tmp_path, monkeypatch) -> None:
    """macOS knows an app signed ad hoc by its signature: signed again for a new version, it had
    lost the microphone, the talk key and pasting."""

    launcher = macos_bundle.launcher_source("/a")
    plist = macos_bundle.info_plist(version="0.1.0", python="/a")  # as 0.1.0 built it
    built = macos_bundle.fingerprint(
        plist, launcher, macos_bundle.icon_digest(macos_bundle.icon_source())
    )
    app = tmp_path / "Talkies.app"
    (app / "Contents/Resources").mkdir(parents=True)
    (app / "Contents/Resources/talkies-build.json").write_text(json.dumps({"fingerprint": built}))
    signed: list[str] = []
    monkeypatch.setattr(macos_bundle, "_signature_valid", lambda _app: True)
    monkeypatch.setattr(macos_bundle, "_compile_launcher", lambda *_a: signed.append("again"))
    monkeypatch.setattr(macos_bundle, "write_icns", lambda *_a: None)
    monkeypatch.setattr(
        macos_bundle.subprocess, "run", lambda *_a, **_k: SimpleNamespace(returncode=0)
    )
    assert macos_bundle.build_app(app, python="/a", register=False) == app and signed == []


def test_icon_comes_from_the_packaged_asset_and_is_fingerprinted(tmp_path) -> None:
    source = macos_bundle.icon_source()
    assert source is not None and source.name == "icon-1024.png"
    plist = macos_bundle.info_plist(python="/a")
    launcher = macos_bundle.launcher_source("/a")
    digest = macos_bundle.icon_digest(source)
    assert macos_bundle.fingerprint(plist, launcher, digest) == macos_bundle.fingerprint(
        plist, launcher, macos_bundle.icon_digest(source)
    )
    other = tmp_path / "icon.png"
    other.write_bytes(source.read_bytes() + b"changed")
    assert macos_bundle.fingerprint(plist, launcher, macos_bundle.icon_digest(other)) != (
        macos_bundle.fingerprint(plist, launcher, digest)
    )
    assert macos_bundle.icon_digest(None).startswith("drawn-")


@pytest.mark.skipif(not ON_MAC, reason="needs macOS sips and iconutil")
def test_icns_is_built_from_the_asset(tmp_path) -> None:
    output = tmp_path / "Talkies.icns"
    macos_bundle.write_icns(output, macos_bundle.icon_source())
    assert output.read_bytes()[:4] == b"icns"
    assert output.stat().st_size > 50_000


def test_dashboard_port_can_be_moved_for_isolated_runs() -> None:
    from talkies.dashboard import DEFAULT_PORT, dashboard_port

    assert DEFAULT_PORT == 8765
    assert dashboard_port({}) == 8765
    assert dashboard_port({"TALKIES_DASHBOARD_PORT": "18765"}) == 18765
    assert dashboard_port({"TALKIES_DASHBOARD_PORT": "0"}) == 0
    assert dashboard_port({"TALKIES_DASHBOARD_PORT": "nope"}) == 8765
    assert dashboard_port({"TALKIES_DASHBOARD_PORT": "70000"}) == 8765


def test_dashboard_binds_the_overridden_port(monkeypatch) -> None:
    from talkies.dashboard import start_dashboard
    from talkies.store import TranscriptStore

    monkeypatch.setenv("TALKIES_DASHBOARD_PORT", "0")  # any free port
    handle = start_dashboard(TranscriptStore.__new__(TranscriptStore))
    try:
        assert handle.server.server_address[1] not in (0, 8765)
    finally:
        handle.shutdown()


def test_iconset_has_every_size_iconutil_needs() -> None:
    names = dict(macos_bundle.iconset_entries())
    assert names["icon_16x16.png"] == 16
    assert names["icon_512x512@2x.png"] == 1024
    assert len(names) == 10


def test_default_app_path_can_be_overridden(monkeypatch, tmp_path) -> None:
    monkeypatch.delenv("TALKIES_APP_PATH", raising=False)
    assert macos_bundle.default_app_path() == Path.home() / "Applications/Talkies.app"
    monkeypatch.setenv("TALKIES_APP_PATH", str(tmp_path / "T.app"))
    assert macos_bundle.default_app_path() == tmp_path / "T.app"


@pytest.mark.skipif(not ON_MAC, reason="needs macOS with clang and codesign")
def test_build_app_signs_and_skips_unchanged_rebuilds(tmp_path) -> None:
    build = {"bundle_id": "dev.talkies.app.test", "register": False}
    app = macos_bundle.build_app(tmp_path / "Talkies.app", python="/usr/bin/false", **build)
    assert (app / "Contents/MacOS/Talkies").exists()
    assert app.stat().st_mode & 0o777 == 0o755  # readable, so app search can list it
    verify = subprocess.run(["codesign", "--verify", "--strict", str(app)], capture_output=True)
    assert verify.returncode == 0, verify.stderr
    details = subprocess.run(["codesign", "-dv", str(app)], capture_output=True, text=True)
    assert "Identifier=dev.talkies.app.test" in details.stderr
    binary = app / "Contents/MacOS/Talkies"
    before = binary.stat().st_mtime_ns
    macos_bundle.build_app(app, python="/usr/bin/false", **build)
    assert binary.stat().st_mtime_ns == before
    macos_bundle.build_app(app, python="/usr/bin/true", **build)
    assert binary.stat().st_mtime_ns != before


@pytest.mark.skipif(not ON_MAC, reason="needs macOS with clang")
def test_launcher_runs_the_child_and_returns_its_status(tmp_path) -> None:
    out = tmp_path / "out.txt"
    fake_python = tmp_path / "python"
    fake_python.write_text(
        f'#!/bin/sh\necho "$@|$TALKIES_APP_BUNDLE" > "{out}"\nexit 3\n', encoding="utf-8"
    )
    fake_python.chmod(0o755)
    executable = tmp_path / "X.app/Contents/MacOS/Talkies"
    executable.parent.mkdir(parents=True)
    macos_bundle._compile_launcher(macos_bundle.launcher_source(str(fake_python)), executable)
    result = subprocess.run([str(executable), "-psn_0_1234", "--show-window"], check=False)
    assert result.returncode == 3
    args, bundle = out.read_text(encoding="utf-8").strip().split("|")
    assert args == "-m talkies app --show-window"
    assert Path(bundle).resolve() == (tmp_path / "X.app").resolve()


# --- menu bar logic -----------------------------------------------------------------------------


def test_key_labels_and_hint_follow_the_wispr_defaults() -> None:
    assert macos_app.key_label("Fn") == "fn"
    assert macos_app.key_label("Alt_R") == "Right Option"
    assert macos_app.key_label("Super_R") == "Right Command"
    assert macos_app.key_label("keycode:99") == "keycode:99"
    assert macos_app.hold_hint("Fn") == "Hold fn to dictate, fn + Space for hands-free"
    assert macos_app.hold_hint("Alt_R").startswith("Hold Right Option to dictate")


def test_menu_state_for_each_daemon_state() -> None:
    granted = {"accessibility": True, "input_monitoring": True}
    idle = macos_app.menu_state(
        {"ok": True, "state": "idle", "hold_key": "Fn", "permissions": granted}
    )
    assert (idle.kind, idle.title, idle.available, idle.recording) == (
        "ready",
        "Talkies is ready",
        True,
        False,
    )
    assert idle.tooltip == "Talkies is ready. Hold fn to dictate."
    assert idle.icon == macos_app.MENU_BAR_SYMBOLS["ready"][0]
    recording = macos_app.menu_state(
        {
            "ok": True,
            "state": "recording",
            "mode": "note",
            "started_at": "2026-12-05T10:00:00+00:00",
        },
        now=datetime(2026, 12, 5, 10, 1, 5, tzinfo=UTC),
    )
    assert recording.kind == "recording" and recording.recording and recording.mode == "note"
    assert (recording.title, recording.elapsed) == ("Recording a voice note", "1:05")
    hands_free = macos_app.menu_state(
        {"ok": True, "state": "recording", "mode": "dictation", "hands_free": True}
    )
    assert hands_free.kind == "hands_free" and hands_free.title == "Listening hands-free"
    transcribing = macos_app.menu_state({"ok": True, "state": "idle", "busy": True})
    assert transcribing.kind == "transcribing" and transcribing.busy
    stopping = macos_app.menu_state({"ok": True, "state": "idle"}, pending="stop")
    assert stopping.kind == "transcribing"
    loading = macos_app.menu_state({"ok": True, "busy": True, "model_loaded": False})
    assert loading.kind == "loading"
    slow = macos_app.menu_state({"ok": False, "timeout": True})
    assert slow.busy and slow.available
    starting = macos_app.menu_state({"ok": False, "unreachable": True}, starting=True)
    assert starting.kind == "starting" and starting.title == "Starting Talkies"
    stopped = macos_app.menu_state(None)
    assert stopped.kind == "stopped" and not stopped.available
    blocked = macos_app.menu_state(
        {"ok": True, "state": "idle", "permissions": {"accessibility": False}}
    )
    assert blocked.kind == "permission" and blocked.needs_permission
    mic_denied = macos_app.menu_state(
        {"ok": True, "state": "idle", "permissions": granted}, microphone="denied"
    )
    assert mic_denied.kind == "permission"
    # An unasked microphone is asked on the first recording; it is not a problem yet.
    mic_new = macos_app.menu_state(
        {"ok": True, "state": "idle", "permissions": granted}, microphone="undetermined"
    )
    assert mic_new.kind == "ready"


def test_every_state_has_a_symbol_and_text() -> None:
    for kind in ("ready", "recording", "hands_free", "transcribing", "loading", "permission"):
        assert kind in macos_app.MENU_BAR_SYMBOLS and kind in macos_app.MENU_TEXT
    for kind in ("starting", "stopped"):
        assert kind in macos_app.MENU_BAR_SYMBOLS and kind in macos_app.MENU_TEXT
    assert all(len(pair) == 2 and all(pair) for pair in macos_app.MENU_BAR_SYMBOLS.values())


GRANTED = {"accessibility": True, "input_monitoring": True}


def _titles(items) -> list[str]:
    return ["—" if item.separator else item.title for item in items]


def test_menu_at_rest_is_the_shipping_menu_in_the_spec_order() -> None:
    status = {"ok": True, "state": "idle", "hold_key": "Fn", "permissions": GRANTED}
    state = macos_app.menu_state(status, microphone="granted")

    items = macos_app.menu_items(state, status, microphone="granted", login_enabled=True)

    assert _titles(items) == [
        "Talkies is ready",
        "Hold fn to dictate, fn + Space for hands-free",
        "—",
        "Start Dictation",
        "Record a Voice Note",
        "Record a Meeting",
        "—",
        "Paste Last Meeting",
        "Ask About Last Meeting",
        "—",
        "Paste Last Transcript",
        "Copy Last Transcript",
        "—",
        "Open Talkies…",
        "Show Live Panel",
        "Shortcuts…",
        "—",
        "Permissions: All Allowed",
        "—",
        "Open at Login",
        "Quit Talkies",
    ]
    by_title = {item.title: item for item in items}
    assert by_title["Talkies is ready"].header and not by_title["Talkies is ready"].enabled
    assert not by_title["Hold fn to dictate, fn + Space for hands-free"].enabled
    assert (by_title["Paste Last Meeting"].key, by_title["Paste Last Meeting"].modifiers) == (
        "m",
        "ctrl+cmd",
    )
    assert by_title["Paste Last Transcript"].key == "v"
    assert by_title["Copy Last Transcript"].key == "c"
    assert (by_title["Open Talkies…"].key, by_title["Open Talkies…"].modifiers) == (",", "cmd")
    assert by_title["Quit Talkies"].key == "q" and by_title["Quit Talkies"].action == "quit:"
    assert by_title["Open at Login"].checked is True
    permissions = by_title["Permissions: All Allowed"]
    assert permissions.checked is True and not permissions.enabled
    ask = by_title["Ask About Last Meeting"]
    assert ask.enabled and ask.action is None
    assert [item.title for item in ask.submenu if not item.enabled] == ["Claude", "ChatGPT"]
    questions = [item for item in ask.submenu if item.enabled]
    assert len(questions) == 2 * len(macos_app.ASK_PRESETS)
    assert {item.represented for item in questions} == {
        f"{assistant}:{preset}"
        for assistant, _ in macos_app.ASSISTANT_MENU
        for preset in macos_app.ASK_PRESETS
    }
    assert all(item.indent == 1 and item.action == "askAssistant:" for item in questions)


def test_the_menu_offers_a_check_for_updates_then_the_update() -> None:
    def item(status: dict) -> object:
        full = {"ok": True, "state": "idle", "permissions": GRANTED, **status}
        items = macos_app.menu_items(macos_app.menu_state(full), full, microphone="granted")
        return next((item for item in items if item.action == "checkUpdates:"), None)

    assert item({}) is None  # an older service, which can't check
    for state in ("idle", "checking", "current", "failed"):
        assert item({"update": {"state": state}}).title == "Check for Updates…"
    for state in ("available", "ready"):
        assert item({"update": {"state": state}}).title == "Update Available…"
    # Marked as the menu's, so that Settings scrolls to the answer.
    assert macos_app.CHECK_FOR_UPDATES == {"command": "update_check", "source": "menu"}


def test_menu_while_dictating_matches_the_spec() -> None:
    status = {
        "ok": True,
        "state": "recording",
        "mode": "dictation",
        "app": "Slack",
        "started_at": "2026-12-05T10:00:00+00:00",
        "permissions": GRANTED,
    }
    state = macos_app.menu_state(
        status, microphone="granted", now=datetime(2026, 12, 5, 10, 0, 12, tzinfo=UTC)
    )

    items = macos_app.menu_items(state, status, microphone="granted", login_enabled=False)

    assert _titles(items) == [
        "Listening in Slack",
        "—",
        "Stop and Paste",
        "Cancel Recording",
        "Record a Voice Note",
        "Record a Meeting",
        "—",
        "Paste Last Transcript",
        "Copy Last Transcript",
        "—",
        "Open Talkies…",
        "Show Live Panel",
        "Shortcuts…",
        "—",
        "Permissions: All Allowed",
        "—",
        "Open at Login",
        "Quit Talkies",
    ]
    by_title = {item.title: item for item in items}
    assert by_title["Listening in Slack"].trailing == "0:12"
    assert by_title["Stop and Paste"].enabled and by_title["Stop and Paste"].action == "primary:"
    cancel = by_title["Cancel Recording"]
    assert (cancel.key, cancel.modifiers, cancel.enabled) == ("\x1b", "none", True)
    for title in ("Record a Voice Note", "Record a Meeting", "Paste Last Transcript"):
        assert not by_title[title].enabled
    assert by_title["Open at Login"].checked is False


@pytest.mark.parametrize("mode", ["meeting", "note"])
def test_a_paused_recording_in_the_menu(mode) -> None:
    status = {
        "ok": True,
        "state": "recording",
        "mode": mode,
        "started_at": "2026-12-05T10:00:00+00:00",
        "away": 0.0,
        "permissions": GRANTED,
    }
    now = datetime(2026, 12, 5, 10, 30, 0, tzinfo=UTC)

    def shown(**changes):
        state = macos_app.menu_state({**status, **changes}, microphone="granted", now=now)
        items = macos_app.menu_items(state, {**status, **changes}, microphone="granted")
        return state, {item.title: item for item in items}

    going, items = shown()
    assert going.elapsed == "30:00" and macos_app.pause_request(going) == {"command": "pause"}
    assert items["Pause Recording"].action == "togglePause:" and items["Pause Recording"].enabled
    # Paused, the clock stands where it was and the microphone's live glyph is gone.
    paused, items = shown(paused=True, recorded=600.0, away=1200.0)
    assert paused.elapsed == "10:00" and "paused" in paused.title
    assert paused.icon != going.icon
    assert macos_app.pause_request(paused) == {"command": "resume"}
    assert "Pause Recording" not in items and items["Stop and Save"].enabled
    # Going again, the time away isn't in it.
    assert shown(away=1200.0)[0].elapsed == "10:00"


def test_a_hands_free_dictation_can_be_paused_from_the_menu() -> None:
    status = {
        **{"ok": True, "state": "recording", "mode": "dictation", "hands_free": True},
        **{"started_at": "2026-12-05T10:00:00+00:00", "permissions": GRANTED},
        **{"can_pause": True, "pause_key": "p"},
    }

    def items(**changes):
        state = macos_app.menu_state({**status, **changes}, microphone="granted")
        found = macos_app.menu_items(state, {**status, **changes}, microphone="granted")
        return state, {item.title: item for item in found}

    pause = items()[1]["Pause Recording"]
    assert (pause.key, pause.modifiers, pause.enabled) == ("p", "ctrl+cmd", True)
    state, paused = items(paused=True, recorded=42.0)
    assert state.title == "Dictation paused" and state.elapsed == "0:42"
    assert "Your words are kept" in state.tooltip
    assert paused["Resume Recording"].action == "togglePause:"
    assert paused["Stop and Paste"].enabled
    held = items(hands_free=False, can_pause=False)[1]  # letting go of the key ends it
    assert "Pause Recording" not in held


def test_the_live_panel_item_is_checked_while_the_panel_is_open() -> None:
    status = {"ok": True, "state": "idle", "permissions": GRANTED}
    state = macos_app.menu_state(status, microphone="granted")

    def item(**kwargs):
        items = macos_app.menu_items(state, status, microphone="granted", **kwargs)
        return next(entry for entry in items if entry.title == "Show Live Panel")

    shown, hidden = item(live_panel=True), item(live_panel=False)
    assert (shown.action, shown.key, shown.modifiers) == ("toggleLivePanel:", "l", "ctrl+cmd")
    assert shown.enabled and shown.checked is True
    assert hidden.enabled and hidden.checked is False
    # Without a panel to check (the Linux tray), a plain item.
    assert item().checked is None
    # Offered while Talkies records, and while it isn't running (the panel says it's starting).
    recording = {"ok": True, "state": "recording", "mode": "meeting", "permissions": GRANTED}
    items = macos_app.menu_items(macos_app.menu_state(recording), recording, live_panel=True)
    assert next(entry for entry in items if entry.title == "Show Live Panel").enabled
    items = macos_app.menu_items(macos_app.menu_state(None), {}, live_panel=False)
    assert next(entry for entry in items if entry.title == "Show Live Panel").enabled


def test_the_live_panel_shortcut_is_no_other_items() -> None:
    status = {"ok": True, "state": "recording", "mode": "meeting", "permissions": GRANTED}
    items = macos_app.menu_items(macos_app.menu_state(status), status, live_panel=False)
    keys = [(entry.key, entry.modifiers) for entry in items if entry.key]
    assert len(keys) == len(set(keys))
    assert ("l", "ctrl+cmd") in keys
    # And Control+Command+L works anywhere: the daemon's key listener hears it, as ⌃⌘M.
    from talkies import macos

    assert "live_panel" in macos.MAC_COMMAND_SHORTCUTS.values()
    assert "Control+Super+l" in macos.MAC_RESERVED_SHORTCUTS.values()


def test_the_live_panel_page_is_the_compact_live_view() -> None:
    url = macos_app.live_panel_url("http://127.0.0.1:8765/", "k" * 40)
    assert url == f"http://127.0.0.1:8765/?shell=mac&compact=1#t={'k' * 40}&page=live"
    assert macos_app.live_panel_url("http://127.0.0.1:9000/", None) == (
        "http://127.0.0.1:9000/?shell=mac&compact=1#live"
    )
    # The window's own address is unchanged.
    assert "compact" not in macos_app.window_url("http://127.0.0.1:8765/", view="meetings")


def test_the_live_panel_first_opens_in_the_top_right_corner() -> None:
    # A 1440 x 900 screen whose menu bar takes 25 points: AppKit's visible frame, y up.
    x, y, width, height = macos_app.live_panel_rect((0, 0, 1440, 875))
    assert (width, height) == macos_app.LIVE_PANEL_METRICS["default_size"] == (360, 520)
    assert (x + width, y + height) == (1440 - 20, 875 - 20)
    # A second screen to the left, and one too small for the default size.
    assert macos_app.live_panel_rect((-1920, 0, 1920, 1080))[0] == -20 - 360
    assert macos_app.live_panel_rect((0, 0, 300, 400)) == (20, 20, 260, 360)


def test_the_live_panel_remembers_where_it_was_put(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    path = macos_app.live_panel_frame_path()
    assert path == tmp_path / "talkies" / "live-panel-frame"
    assert path != macos_app.window_frame_path()
    assert macos_app.load_window_frame(path) is None
    macos_app.save_window_frame("1060 340 360 520 0 0 1440 875 ", path)
    assert macos_app.load_window_frame(path) == "1060 340 360 520 0 0 1440 875"


def test_the_live_panel_opens_once_when_a_meeting_starts() -> None:
    meeting = {
        "ok": True,
        "state": "recording",
        "mode": "meeting",
        "started_at": "2026-12-08T10:00:00-05:00",
        "open_live_panel": True,
    }
    idle = {"ok": True, "state": "idle", "open_live_panel": True}
    assert macos_app.meeting_started(meeting) == "2026-12-08T10:00:00-05:00"
    assert macos_app.meeting_started(idle) is None
    assert macos_app.meeting_started({**meeting, "mode": "dictation"}) is None
    assert macos_app.opens_live_panel(None, meeting)
    # The same meeting again (the user closed the panel): it stays closed.
    assert not macos_app.opens_live_panel("2026-12-08T10:00:00-05:00", meeting)
    # The next meeting opens it again; the setting off, or a dictation, never does.
    later = {**meeting, "started_at": "2026-12-08T11:00:00-05:00"}
    assert macos_app.opens_live_panel("2026-12-08T10:00:00-05:00", later)
    assert not macos_app.opens_live_panel(None, {**meeting, "open_live_panel": False})
    assert not macos_app.opens_live_panel(
        None, {key: v for key, v in meeting.items() if key != "open_live_panel"}
    )
    assert not macos_app.opens_live_panel(None, {**meeting, "mode": "note"})
    assert not macos_app.opens_live_panel(None, idle)
    assert not macos_app.opens_live_panel(None, {})


def test_the_live_panel_loads_its_page_once_talkies_answers() -> None:
    from talkies.macos_live_panel import live_panel_target

    base, key = "http://127.0.0.1:8765/", "k" * 40
    page = macos_app.live_panel_url(base, key)
    # Before Talkies answers: the placeholder, once.
    assert live_panel_target(None, None, False, None) == "placeholder"
    assert live_panel_target("placeholder", None, False, None) is None
    assert live_panel_target("placeholder", base, False, key) is None
    # Then the page, once.
    assert live_panel_target("placeholder", base, True, key) == page
    assert live_panel_target(page, base, True, key) is None
    # A status that comes late (the daemon saving a long meeting) keeps the page shown.
    assert live_panel_target(page, base, False, key) is None
    # A restarted daemon (a new key, another port) loads the page again; so does a failed load.
    assert live_panel_target(page, base, True, "n" * 40) == macos_app.live_panel_url(base, "n" * 40)
    assert live_panel_target(page, "http://127.0.0.1:9000/", True, key) == (
        macos_app.live_panel_url("http://127.0.0.1:9000/", key)
    )
    assert live_panel_target(None, base, True, key) == page


def test_menu_while_recording_a_meeting_offers_the_meeting_so_far() -> None:
    status = {"ok": True, "state": "recording", "mode": "meeting", "permissions": GRANTED}
    state = macos_app.menu_state(status, microphone="granted")

    items = macos_app.menu_items(state, status, microphone="granted")
    titles = _titles(items)

    assert titles[0] == "Recording a meeting"
    assert "Stop and Save" in titles and "Stop Meeting Recording" in titles
    assert "Paste Meeting So Far" in titles and "Ask About This Meeting" in titles
    assert "Open at Login" not in titles  # not running from the app bundle


def test_menu_lists_missing_permissions_and_errors() -> None:
    status = {"ok": True, "state": "idle", "permissions": {"accessibility": False}}
    state = macos_app.menu_state(status, microphone="granted")

    items = macos_app.menu_items(state, status, microphone="granted", last_error="boom")
    by_title = {item.title: item for item in items}

    assert items[0].title == "Talkies needs permission"
    assert items[0].tooltip == "Last error: boom"
    assert "Last Error: boom" in by_title
    assert by_title["Microphone"].checked is True
    allow = by_title["Accessibility (paste) — Allow…"]
    assert (allow.action, allow.represented, allow.enabled) == (
        "openPermission:",
        "accessibility",
        True,
    )
    assert by_title["Input Monitoring (hold key) — Allow…"].represented == "input_monitoring"
    # After an update a switch can be on and no longer count, which macOS doesn't say.
    already = "Switched On Already? Turn It Off and On"
    assert by_title[already].enabled is False
    both = {**status, "permissions": {"accessibility": True, "input_monitoring": True}}
    only_microphone = macos_app.menu_items(state, both, microphone="denied")
    assert already not in [item.title for item in only_microphone]


def test_menu_while_busy_or_stopped_disables_commands() -> None:
    for status in ({"ok": True, "state": "idle", "busy": True}, None):
        state = macos_app.menu_state(status)
        items = macos_app.menu_items(state, status or {})
        by_title = {item.title: item for item in items}
        assert not by_title["Start Dictation"].enabled
        assert "Paste Last Meeting" not in by_title
        assert by_title["Open Talkies…"].enabled and by_title["Quit Talkies"].enabled


def test_detected_meeting_names_the_app() -> None:
    status = {"ok": True, "state": "idle", "meeting_detected": "Zoom"}
    items = macos_app.menu_items(macos_app.menu_state(status), status)

    assert "Record Zoom Meeting" in _titles(items)


@pytest.mark.skipif(not ON_MAC, reason="needs AppKit")
def test_rendered_menu_uses_the_talkies_face() -> None:
    pytest.importorskip("AppKit")
    from AppKit import NSFont, NSMenu
    from Foundation import NSObject

    from talkies import macos_fonts

    status = {"ok": True, "state": "idle", "hold_key": "Fn", "permissions": GRANTED}
    state = macos_app.menu_state(status, microphone="granted")
    items = macos_app.menu_items(state, status, microphone="granted", login_enabled=True)
    menu = NSMenu.alloc().init()
    menu.setAutoenablesItems_(False)

    header = macos_app.render_menu(menu, items, NSObject.alloc().init())

    assert menu.font().familyName() == macos_fonts.UI_FAMILY
    assert menu.font().pointSize() == NSFont.menuFontOfSize_(0).pointSize()
    assert menu.numberOfItems() == len(items)
    assert header is menu.itemAtIndex_(0)
    assert str(header.attributedTitle().string()) == "Talkies is ready"
    ask = menu.itemWithTitle_("Ask About Last Meeting").submenu()
    assert ask.font().familyName() == macos_fonts.UI_FAMILY
    quit_item = menu.itemWithTitle_("Quit Talkies")
    assert quit_item.image() is None  # no automatic icon pushing the check column over


def test_elapsed_label() -> None:
    now = datetime(2026, 12, 5, 10, 0, 7, tzinfo=UTC)
    assert macos_app.elapsed_label("2026-12-05T10:00:00+00:00", now) == "0:07"
    assert macos_app.elapsed_label(None, now) == ""
    assert macos_app.elapsed_label("garbage", now) == ""


def test_window_url_marks_the_native_shell() -> None:
    assert macos_app.window_url("http://127.0.0.1:8765/") == "http://127.0.0.1:8765/?shell=mac"
    assert (
        macos_app.window_url("http://127.0.0.1:8765/?a=1", view="shortcuts")
        == "http://127.0.0.1:8765/?a=1&shell=mac#shortcuts"
    )
    assert macos_app.window_url("http://127.0.0.1:9/?shell=mac").count("shell=mac") == 1
    # The window says when it draws the sidebar's glass, so the page leaves the sidebar clear.
    assert (
        macos_app.window_url("http://127.0.0.1:9/", view="home", vibrancy=True)
        == "http://127.0.0.1:9/?shell=mac&vibrancy=1#home"
    )


def test_the_web_view_window_gives_the_page_the_dashboard_key() -> None:
    assert (
        macos_app.window_url("http://127.0.0.1:9/", view="home", token="k" * 43)
        == "http://127.0.0.1:9/?shell=mac#t=" + "k" * 43 + "&page=home"
    )
    assert macos_app.window_url("http://127.0.0.1:9/", token="k" * 43).endswith("#t=" + "k" * 43)


def test_the_web_view_window_opens_only_web_mail_and_settings_links() -> None:
    assert macos_app.opens_outside("https://example.org/")
    assert macos_app.opens_outside("mailto:a@example.org")
    assert macos_app.opens_outside("x-apple.systempreferences:com.apple.preference.security")
    for url in ("file:///etc/passwd", "ssh://host", "javascript:alert(1)", "", None):
        assert not macos_app.opens_outside(url)


def test_the_launcher_isolates_only_the_bundled_python() -> None:
    # A development build's launcher stays as it was (test_a_development_launcher_is_unchanged).
    dev = macos_bundle.launcher_source("/a/b/python")
    assert '"-IB"' not in dev and "@PYTHON_FLAGS@" not in dev
    bundled = macos_bundle.launcher_source("python/bin/python3", in_bundle=True)
    assert 'args[n++] = (char *)PYTHON;\n    args[n++] = "-IB";\n    args[n++] = "-m";' in bundled


def test_window_metrics_follow_the_design_spec() -> None:
    metrics = macos_app.WINDOW_METRICS
    assert metrics["default_size"] == (960, 680)
    assert metrics["min_size"] == (760, 520)
    assert metrics["drag_strip_height"] == 28
    assert macos_app.USER_AGENT_APP_NAME == "TalkiesMac"
    assert set(macos_app.WINDOW_BACKGROUND) == {"light", "dark"}


def test_window_frame_is_remembered_in_the_state_dir(tmp_path) -> None:
    path = tmp_path / "state/window-frame"
    assert macos_app.load_window_frame(path) is None
    macos_app.save_window_frame("255 182 960 680 0 0 1470 923 ", path)
    assert macos_app.load_window_frame(path) == "255 182 960 680 0 0 1470 923"


def test_double_click_follows_the_system_setting() -> None:
    assert macos_app.double_click_action(None) == "zoom"
    assert macos_app.double_click_action("Maximize") == "zoom"
    assert macos_app.double_click_action("Minimize") == "minimize"
    assert macos_app.double_click_action("None") == "none"


def test_primary_and_mode_requests() -> None:
    idle = macos_app.menu_state({"ok": True, "state": "idle"})
    dictating = macos_app.menu_state({"ok": True, "state": "recording", "mode": "dictation"})
    noting = macos_app.menu_state({"ok": True, "state": "recording", "mode": "note"})
    assert macos_app.primary_request(idle) == {"command": "start", "mode": "dictation"}
    assert macos_app.primary_request(dictating) == {"command": "stop"}
    assert macos_app.mode_request(idle, "note") == {"command": "start", "mode": "note"}
    assert macos_app.mode_request(noting, "note") == {"command": "stop"}


def test_only_local_pages_stay_in_the_window() -> None:
    assert macos_app.is_local_url("http://127.0.0.1:8765/")
    assert macos_app.is_local_url("http://localhost:8765/api/history")
    assert macos_app.is_local_url("about:blank")
    assert not macos_app.is_local_url("https://github.com/hmishra2250/talkies")
    assert not macos_app.is_local_url("http://127.0.0.1.evil.example/")
    assert not macos_app.is_local_url("mailto:someone@example.com")


def test_backoff_doubles_for_crash_loops_and_resets_after_healthy_runs() -> None:
    assert macos_app.next_backoff(0, 2) == 1.0
    assert macos_app.next_backoff(1, 2) == 2.0
    assert macos_app.next_backoff(40, 2) == macos_app.MAX_BACKOFF_SECONDS
    assert macos_app.next_backoff(40, 3600) == 1.0


def test_daemon_environment_finds_homebrew_ffmpeg() -> None:
    env = macos_app.daemon_environment({"PATH": "/usr/bin:/bin"})
    path = env["PATH"].split(":")
    assert path[:2] == ["/usr/bin", "/bin"]
    assert "/opt/homebrew/bin" in path and "/usr/local/bin" in path
    assert env["PYTHONUNBUFFERED"] == "1"
    assert macos_app.daemon_command("/venv/bin/python") == [
        "/venv/bin/python",
        "-IB" if sys.flags.dont_write_bytecode else "-I",
        "-m",
        "talkies",
        "daemon",
    ]


class FakeProcess:
    def __init__(self) -> None:
        self.pid = 4242
        self.code: int | None = None
        self.terminated = False

    def poll(self) -> int | None:
        return self.code

    def terminate(self) -> None:
        self.terminated = True
        self.code = -15

    def wait(self, timeout: float | None = None) -> int | None:
        return self.code

    def kill(self) -> None:
        self.code = -9


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def make_supervisor(tmp_path: Path) -> tuple[macos_app.DaemonSupervisor, list, Clock]:
    spawned: list[FakeProcess] = []

    def popen(command, **kwargs):
        assert command[-2:] == ["talkies", "daemon"]
        assert "start_new_session" not in kwargs  # stays in the app's process group
        process = FakeProcess()
        spawned.append(process)
        return process

    clock = Clock()
    supervisor = macos_app.DaemonSupervisor(
        ["/venv/bin/python", "-m", "talkies", "daemon"],
        log_path=tmp_path / "logs/daemon.log",
        pid_path=tmp_path / "daemon.pid",
        popen=popen,
        clock=clock,
    )
    return supervisor, spawned, clock


def test_supervisor_starts_restarts_with_backoff_and_stops(tmp_path) -> None:
    supervisor, spawned, clock = make_supervisor(tmp_path)
    assert supervisor.tick(daemon_reachable=False)
    assert len(spawned) == 1 and supervisor.alive
    assert (tmp_path / "daemon.pid").read_text().strip() == "4242"
    assert not supervisor.tick(daemon_reachable=False)  # still starting: no second daemon
    spawned[0].code = 1  # crashed right away
    clock.now += 2
    assert not supervisor.tick(daemon_reachable=False)  # waits out the backoff
    clock.now += 1.1
    assert supervisor.tick(daemon_reachable=False)
    assert len(spawned) == 2 and supervisor.restarts == 1
    supervisor.stop()
    assert spawned[1].terminated
    assert not (tmp_path / "daemon.pid").exists()
    assert not supervisor.tick(daemon_reachable=False)  # quitting: never restarts


def test_supervisor_leaves_a_running_daemon_alone(tmp_path) -> None:
    supervisor, spawned, _clock = make_supervisor(tmp_path)
    assert not supervisor.tick(daemon_reachable=True)
    assert spawned == []
    supervisor.stop()  # nothing of ours to stop


def test_reap_orphan_ignores_pids_that_are_not_talkies(tmp_path, monkeypatch) -> None:
    supervisor, _spawned, _clock = make_supervisor(tmp_path)
    (tmp_path / "daemon.pid").write_text("1\n")
    assert not supervisor.reap_orphan()
    assert not (tmp_path / "daemon.pid").exists()
    killed: list[tuple[int, int]] = []
    monkeypatch.setattr(macos_app, "_is_talkies_daemon", lambda pid: True)
    monkeypatch.setattr(macos_app, "_pid_alive", lambda pid: False)
    monkeypatch.setattr(macos_app.os, "kill", lambda pid, sig: killed.append((pid, sig)))
    (tmp_path / "daemon.pid").write_text("777\n")
    assert supervisor.reap_orphan()
    assert killed == [(777, macos_app.signal.SIGTERM)]


def test_core_polls_status_and_only_a_refused_daemon_counts_as_gone(tmp_path) -> None:
    replies = iter(
        [
            {"ok": False, "unreachable": True},
            {"ok": False, "timeout": True},
            {"ok": True, "state": "idle", "dashboard_url": "http://127.0.0.1:8765/"},
        ]
    )
    calls: list[dict] = []

    def request(payload, *, autostart=True, timeout=900):
        calls.append({**payload, "autostart": autostart, "timeout": timeout})
        return next(replies)

    supervisor = SimpleNamespace(alive=False, ticks=[])
    supervisor.tick = lambda daemon_reachable: supervisor.ticks.append(daemon_reachable)
    core = macos_app.AppCore(supervisor, request=request)
    core.poll_once()
    core.poll_once()
    assert core.state().busy
    core.poll_once()
    assert supervisor.ticks == [False, True, True]
    assert all(call["autostart"] is False for call in calls)
    assert calls[0]["timeout"] == macos_app.STATUS_TIMEOUT_SECONDS
    assert core.last_good_status["dashboard_url"] == "http://127.0.0.1:8765/"
    assert core.state().title == "Talkies is ready"


def test_core_dispatches_slow_requests_off_the_calling_thread() -> None:
    seen: list[tuple[dict, str | None]] = []
    core_ref: list[macos_app.AppCore] = []

    def request(payload, *, autostart=True, timeout=900):
        seen.append((payload, core_ref[0].pending))
        return {"ok": payload["command"] != "stop", "error": "Talkies is busy"}

    supervisor = SimpleNamespace(alive=True, tick=lambda daemon_reachable: None)
    core = macos_app.AppCore(supervisor, request=request)
    core_ref.append(core)
    core.dispatch({"command": "stop"}).join(timeout=5)
    assert seen[0] == ({"command": "stop"}, "stop")
    assert core.pending is None
    assert core.last_error == "Talkies is busy"


def test_single_instance_lock(tmp_path) -> None:
    lock_path = tmp_path / "run/app.lock"
    assert not macos_app.app_running(lock_path)
    held = macos_app.acquire_single_instance(lock_path)
    assert held is not None
    assert macos_app.app_running(lock_path)
    assert macos_app.acquire_single_instance(lock_path) is None
    held.close()
    assert not macos_app.app_running(lock_path)


def test_importing_the_app_module_does_not_need_appkit() -> None:
    code = (
        "import sys, talkies.macos_app, talkies.macos_bundle; "
        "print(any(m in sys.modules for m in ('AppKit', 'WebKit', 'Foundation', 'objc')))"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert result.stdout.strip() == "False"


# --- CLI ----------------------------------------------------------------------------------------


def test_cli_parses_app_commands() -> None:
    parser = cli.build_parser()
    assert parser.parse_args(["app", "--show-window"]).show_window
    assert not parser.parse_args(["app"]).show_window
    args = parser.parse_args(
        ["build-app", "--output", "/tmp/T.app", "--force", "--env", "A=1", "--env", "B=x=y"]
    )
    assert args.output == Path("/tmp/T.app") and args.force
    assert cli.parse_env(args.env) == {"A": "1", "B": "x=y"}
    with pytest.raises(ValueError):
        cli.parse_env(["nope"])


def test_app_commands_refuse_to_run_off_macos(monkeypatch, capsys) -> None:
    monkeypatch.setattr(cli, "IS_MACOS", False)
    assert cli.main(["app"]) == 2
    assert cli.main(["build-app"]) == 2
    assert "macOS" in capsys.readouterr().err


def test_send_request_tells_a_missing_daemon_from_a_slow_one(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(cli, "socket_path", lambda: tmp_path / "missing.sock")
    response = cli.send_request({"command": "status"}, autostart=False, timeout=0.5)
    assert response["ok"] is False and response["unreachable"] is True
    assert "timeout" not in response


def test_dashboard_on_macos_shows_the_app_window(monkeypatch) -> None:
    monkeypatch.setattr(cli, "IS_MACOS", True)
    shown: list[bool] = []
    monkeypatch.setattr(cli, "_show_app_window", lambda: shown.append(True) or True)
    monkeypatch.setattr(cli, "send_request", lambda *a, **k: pytest.fail("no browser path"))
    assert cli.main(["dashboard"]) == 0
    assert shown == [True]


def test_start_daemon_on_macos_opens_the_app(monkeypatch, tmp_path) -> None:
    app = tmp_path / "Talkies.app"
    (app / "Contents/MacOS").mkdir(parents=True)
    monkeypatch.setattr(cli, "IS_MACOS", True)
    monkeypatch.setenv("TALKIES_APP_PATH", str(app))
    commands: list[list[str]] = []
    monkeypatch.setattr(
        cli.subprocess,
        "run",
        lambda command, **kwargs: commands.append(command) or SimpleNamespace(returncode=0),
    )
    cli._start_daemon()
    assert commands == [["/usr/bin/open", "-g", "-a", str(app), "--args", "--background"]]


def test_open_app_with_window_passes_the_flag(monkeypatch, tmp_path) -> None:
    commands: list[list[str]] = []
    monkeypatch.setattr(
        cli.subprocess,
        "run",
        lambda command, **kwargs: commands.append(command) or SimpleNamespace(returncode=0),
    )
    assert cli._open_app(tmp_path / "T.app", show_window=True) == 0
    assert commands == [["/usr/bin/open", "-a", str(tmp_path / "T.app"), "--args", "--show-window"]]


def test_environment_is_not_leaked_by_tests() -> None:
    # Guard: the tests above must not have pointed the real CLI at a scratch bundle.
    assert os.environ.get("TALKIES_APP_PATH") is None


@pytest.mark.parametrize(("background", "shown"), [(False, 1), (True, 0)])
def test_second_launch_shows_the_running_apps_window(monkeypatch, background, shown) -> None:
    # Opening Talkies again from Spotlight or Finder must bring up the running app's window;
    # Talkies' own background launches (restart, login) must not.
    posts: list[None] = []
    monkeypatch.setattr(macos_app, "acquire_single_instance", lambda: None)
    monkeypatch.setattr(macos_app, "post_show_window", lambda: posts.append(None))
    assert macos_app.run_app(background=background) == 0
    assert len(posts) == shown


def test_a_window_opened_before_the_first_status_moves_to_the_real_dashboard() -> None:
    # Cold launch: the port isn't known yet, so the window opens on the default...
    assert macos_app.native_window_base({}) == (macos_app.DEFAULT_DASHBOARD_URL, True)
    assert macos_app.native_window_base({"dashboard_url": "http://127.0.0.1:9/"}) == (
        "http://127.0.0.1:9/",
        False,
    )
    # ...and is moved once Talkies says it serves another one.
    moved = {"dashboard_url": "http://127.0.0.1:51234/"}
    assert macos_app.moved_window_base(True, moved) == "http://127.0.0.1:51234/"
    assert macos_app.moved_window_base(False, moved) is None
    assert macos_app.moved_window_base(True, {}) is None
    default = {"dashboard_url": macos_app.DEFAULT_DASHBOARD_URL}
    assert macos_app.moved_window_base(True, default) is None


# --- the speech model on first run ---------------------------------------------------------------


def _model_menu(status: dict) -> list:
    status = {"ok": True, "state": "idle", "hold_key": "Fn", "permissions": GRANTED, **status}
    state = macos_app.menu_state(status, microphone="granted")
    items = macos_app.menu_items(state, status, microphone="granted")
    return [item for item in items if "Speech Model" in item.title]


def test_menu_offers_the_speech_model_while_it_is_missing() -> None:
    assert _model_menu({"model_ready": True}) == []
    assert _model_menu({}) == []  # an older service says nothing about it
    (item,) = _model_menu({"model_ready": False, "model_size": 2_471_596_080})
    assert item.title == "Download Speech Model (2.5 GB)…"
    assert item.action == "downloadModel:" and item.enabled
    (item,) = _model_menu({"model_ready": False, "model_size": 661_191_781})
    assert item.title == "Download Speech Model (661 MB)…"


def test_menu_shows_the_speech_model_download_and_a_retry() -> None:
    downloading = {"state": "downloading", "percent": 42, "total": 2_471_596_080}
    (item,) = _model_menu({"model_ready": False, "model_download": downloading})
    assert item.title == "Downloading Speech Model, 42%" and not item.enabled
    (item,) = _model_menu({"model_ready": False, "model_download": {"state": "loading"}})
    assert item.title == "Loading Speech Model" and not item.enabled
    failed = {"state": "failed", "error": "Couldn’t reach the model hub"}
    (item,) = _model_menu({"model_ready": False, "model_download": failed})
    assert item.title == "Try the Speech Model Download Again…" and item.action == "downloadModel:"


def test_menu_offers_the_better_model_while_v2_dictates() -> None:
    offered = {"model_ready": True, "model_upgrade": "parakeet-tdt-0.6b-v3"}
    (item,) = _model_menu({**offered, "model_size": 2_508_532_829})
    assert item.title == "Download Better Speech Model (2.5 GB)…"
    assert item.action == "downloadModel:" and item.enabled
    downloading = {"state": "downloading", "percent": 7}
    (item,) = _model_menu({**offered, "model_download": downloading})
    assert item.title == "Downloading Speech Model, 7%"
    # Its download goes on showing once it is here and loading.
    (item,) = _model_menu({"model_ready": True, "model_download": {"state": "loading"}})
    assert item.title == "Loading Speech Model"
    assert _model_menu({"model_ready": True, "model_download": {"state": "done"}}) == []


def test_a_dictation_refused_for_the_model_is_not_a_menu_error() -> None:
    def request(payload, *, autostart=True, timeout=900):
        return {"ok": False, "error": "Download the speech model first", "model_ready": False}

    supervisor = SimpleNamespace(alive=True, tick=lambda daemon_reachable: None)
    core = macos_app.AppCore(supervisor, request=request)
    core.dispatch({"command": "start", "mode": "dictation"}).join(timeout=5)
    assert core.last_error is None


# --- the menu goes with what Talkies does ---------------------------------------------------------


def _meeting(ident: str = "A", **more) -> dict:
    return {"ok": True, "state": "recording", "mode": "meeting", "recording_id": ident, **more}


def _core(request, **how) -> macos_app.AppCore:
    supervisor = SimpleNamespace(alive=True, tick=lambda daemon_reachable: None)
    return macos_app.AppCore(supervisor, request=request, **how)


def test_a_recording_is_shown_while_the_one_before_is_transcribed() -> None:
    status = _meeting("B", busy=True)
    state = macos_app.menu_state(status)
    assert state.recording and state.icon == "talkies.live"
    items = {item.title: item for item in macos_app.menu_items(state, status)}
    assert items["Stop and Save"].enabled and items["Cancel Recording"].enabled
    # The Stop of A is answered only when its words are there: B is another recording.
    assert macos_app.menu_state(status, pending="stop", pending_for="A").recording
    ending = macos_app.menu_state(status, pending="stop", pending_for="B")
    assert ending.busy and not ending.recording


def test_an_item_carries_the_request_it_was_drawn_with() -> None:
    def requests(status: dict) -> dict:
        items = macos_app.menu_items(macos_app.menu_state(status), status)
        return {item.title: macos_app.drawn_request(item.represented) for item in items}

    drawn = requests(_meeting(editing=True))
    stop = {"command": "stop", "recording": "A"}
    assert drawn["Stop and Save"] == drawn["Stop Meeting Recording"] == stop
    assert drawn["Pause Recording"] == {"command": "pause", "recording": "A"}
    assert drawn["Cancel Recording"] == {"command": "cancel", "recording": "A"}
    assert requests(_meeting(paused=True))["Resume Recording"]["command"] == "resume"
    idle = requests({"ok": True, "state": "idle"})
    assert idle["Start Dictation"] == {"command": "start", "mode": "dictation"}
    assert idle["Record a Meeting"] == {"command": "start", "mode": "meeting"}
    assert macos_app.drawn_request(None) is None and macos_app.drawn_request("7") is None


def test_cancel_editing_is_not_cancel_recording() -> None:
    status = _meeting(editing=True)
    items = macos_app.menu_items(macos_app.menu_state(status), status)
    actions = {item.title: item.action for item in items}
    assert actions["Cancel Editing"] == "cancelEditing:"
    assert actions["Cancel Recording"] == "cancelRecording:"


def test_a_failed_click_is_told_for_a_minute_or_until_the_next_recording() -> None:
    now, status = [100.0], {"ok": True, "state": "idle"}

    def request(payload, **_how):
        if payload["command"] == "status":
            return dict(status)
        late = payload["command"] == "stop"
        return {"ok": False, "error": "No", **({"ended": True} if late else {})}

    core = _core(request, clock=lambda: now[0])
    core.dispatch({"command": "paste_last"}).join(5)
    core.poll_once()
    assert core.last_error == "No"
    now[0] += macos_app.ERROR_SECONDS
    core.poll_once()
    assert core.last_error is None
    core.dispatch({"command": "paste_last"}).join(5)
    status.update(_meeting("B"))
    core.poll_once()
    assert core.last_error is None
    core.dispatch({"command": "stop", "recording": "A"}).join(5)  # clicked too late: no error
    assert core.last_error is None


def test_another_request_doesnt_end_the_wait_for_a_stop() -> None:
    go = threading.Event()

    def request(payload, **_how):
        if payload["command"] == "stop":
            go.wait(5)
        return {"ok": True, "state": "idle"}

    core = _core(request)
    stopping = core.dispatch({"command": "stop", "recording": "A"})
    core.dispatch({"command": "update_check"}).join(5)
    assert core.pending == "stop"
    go.set()
    stopping.join(5)
    assert core.pending is None


def test_a_menu_that_opens_asks_how_things_are_now() -> None:
    status = _meeting()
    core = _core(lambda _payload, **_how: dict(status))
    core.poll_once()
    status = {"ok": True, "state": "idle"}
    core.look_now(5)
    assert not core.state().recording and core.state().title == "Talkies is ready"


def test_a_menu_that_opens_never_waits_long_nor_takes_an_older_answer() -> None:
    go, polling, slow = threading.Event(), threading.Event(), [False]

    def request(_payload, **_how):
        if slow[0]:
            slow[0] = False
            polling.set()
            go.wait(5)
            return _meeting()
        return {"ok": True, "state": "idle"}

    core = _core(request)
    slow[0] = True
    began = time.monotonic()
    core.look_now(0.05)
    assert time.monotonic() - began < 2 and polling.is_set()
    core.poll_once()  # asked later, and answered first
    go.set()
    time.sleep(0.1)
    assert not core.state().recording


def _after(old: list, new: list) -> list:
    shown = list(old)
    for start, end, items in macos_app.menu_changes(old, new):
        shown[start:end] = items
    return shown


def test_an_open_menu_changes_only_what_is_different() -> None:
    rows = {"menu": {"said": [{"id": 7, "text": "Hello"}], "recording": "Standup"}}
    recording, idle = {**_meeting(), **rows}, {"ok": True, "state": "idle", **rows}

    def items(status: dict) -> list:
        return macos_app.menu_items(macos_app.menu_state(status), status)

    old, new = items(recording), items(idle)
    assert _after(old, new) == new and _after(new, old) == old
    touched = [
        item for start, end, _new in macos_app.menu_changes(old, new) for item in old[start:end]
    ]
    assert "Quit Talkies" not in [item.title for item in touched]
    # The elapsed time alone is no change: the drop-down under the pointer stays open.
    later = [replace(item, trailing="9:59") if item.header else item for item in old]
    assert macos_app.menu_changes(old, later) == []


@pytest.mark.skipif(not ON_MAC, reason="needs AppKit")
def test_an_open_nsmenu_is_updated_in_place() -> None:
    pytest.importorskip("AppKit")
    from AppKit import NSMenu
    from Foundation import NSObject

    def items(status: dict) -> list:
        return macos_app.menu_items(macos_app.menu_state(status), status)

    old, new = items(_meeting()), items({"ok": True, "state": "idle"})
    menu, target = NSMenu.alloc().init(), NSObject.alloc().init()
    macos_app.render_menu(menu, old, target)
    last = menu.itemAtIndex_(menu.numberOfItems() - 1)
    macos_app.update_menu(menu, old, new, target)
    shown = [menu.itemAtIndex_(index) for index in range(menu.numberOfItems())]
    assert [str(item.title()) for item in shown] == [item.title for item in new]
    assert shown[-1] is last  # Quit Talkies, untouched
    start = next(item for item in shown if item.title() == "Start Dictation")
    assert macos_app.drawn_request(start.representedObject())["command"] == "start"


# --- quitting -------------------------------------------------------------------------------------


def test_only_a_fresh_window_request_in_our_runtime_can_quit_once(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    marker = macos_app.runtime_dir() / "window-quit"
    marker.parent.mkdir()
    request = "B66E216D-FF9B-4086-A98A-29E299AE4E66"
    assert not macos_app.take_window_quit(request)
    marker.write_text(request)
    for wrong in (None, "", "unrelated", request.lower()):
        assert not macos_app.take_window_quit(wrong)
    assert macos_app.take_window_quit(request)
    assert not marker.exists()
    assert not macos_app.take_window_quit(request)
    marker.write_text(request)
    os.utime(marker, (1, 1))
    assert not macos_app.take_window_quit(request)


@pytest.mark.parametrize(
    ("cut", "anyway", "window", "did"),
    [
        ([], None, "none", ["window", "leave"]),
        (["A meeting"], True, "quit", ["ask", "window", "leave"]),
        (["A meeting"], False, "quit", ["ask"]),  # Cancel: nothing has been closed
        ([], False, "busy", ["window", "stay"]),  # it holds typing not saved
        ([], True, "busy", ["window", "stay", "leave"]),  # or hangs: Quit Anyway
    ],
)
def test_a_quit_the_user_picks_asks_first(cut, anyway, window, did) -> None:
    done: list[str] = []

    def note(what: str, answer=None):
        return lambda *_: (done.append(what), answer)[1]

    left = macos_app.quit_by_user(
        cut_short=lambda: cut,
        ask=note("ask", anyway),
        close_window=note("window", window),
        stay=note("stay", anyway),
        leave=note("leave"),
    )
    assert done == did and left is ("leave" in did)


def test_what_a_quit_cuts_short_is_the_services_to_say() -> None:
    assert _core(lambda *_a, **_h: {"ok": True, "cut_short": ["A meeting"]}).cut_short() == [
        "A meeting"
    ]
    assert _core(lambda *_a, **_h: {"ok": False, "unreachable": True}).cut_short() == []
    (line,) = _core(lambda *_a, **_h: {"ok": False, "timeout": True}).cut_short()
    assert "doesn’t answer" in line


def test_talkies_opened_while_it_quits_waits_for_its_turn(tmp_path) -> None:
    path = tmp_path / "app.lock"
    held = macos_app.acquire_single_instance(path)
    assert macos_app.wait_for_quitting(path, seconds=5) is None  # it stays: show its window
    macos_app.mark_quitting(path)
    threading.Timer(0.3, held.close).start()
    lock = macos_app.wait_for_quitting(path, seconds=5)
    assert lock is not None
    assert macos_app.QUITTING not in path.read_text()  # the new one's own
    lock.close()


# --- the controller, without its app --------------------------------------------------------------


@pytest.fixture(scope="module")
def controller_class():
    """The app's own class, defined once: AppKit takes a class's name once in a process."""

    if not ON_MAC:
        pytest.skip("needs AppKit")
    objc = pytest.importorskip("objc")
    pytest.importorskip("WebKit")
    macos_app._define_ui()
    return objc.lookUpClass("TalkiesAppController")


@pytest.fixture
def controller(controller_class, monkeypatch):
    from AppKit import NSMenu

    monkeypatch.setattr(macos_app, "microphone_status", lambda: "granted")
    shown = _meeting()
    supervisor = SimpleNamespace(alive=True, tick=lambda daemon_reachable: None, stop=lambda: None)
    core = macos_app.AppCore(supervisor, request=lambda payload, **_how: dict(shown))
    made = controller_class.alloc().initWithCore_showWindow_(core, False)
    made.now = shown  # what the service says when asked
    button = SimpleNamespace(setImage_=lambda _image: None, setToolTip_=lambda _text: None)
    made.statusItem = SimpleNamespace(button=lambda: button)
    made.menu = NSMenu.alloc().init()
    return made


def _shown(menu) -> list[str]:
    return [str(menu.itemAtIndex_(index).title()) for index in range(menu.numberOfItems())]


def test_window_quit_reaches_the_same_protected_quit_once(controller, monkeypatch) -> None:
    ran = threading.Event()
    calls = []

    def quitting(**actions):
        calls.append(actions)
        ran.set()
        return False

    monkeypatch.setattr(macos_app, "quit_by_user", quitting)
    marker = macos_app.runtime_dir() / "window-quit"
    marker.parent.mkdir(parents=True, exist_ok=True)
    request = "B66E216D-FF9B-4086-A98A-29E299AE4E66"
    note = SimpleNamespace(object=lambda: request)
    marker.write_text(request)
    controller.quitNotification_(note)
    assert ran.wait(2)
    assert not marker.exists()
    assert calls[0]["cut_short"] == controller.core.cut_short
    assert calls[0]["close_window"] == controller.closeWindow
    controller.quitNotification_(note)
    assert len(calls) == 1


def test_the_menu_opens_on_now_and_changes_while_it_is_open(controller) -> None:
    controller.menuNeedsUpdate_(controller.menu)  # nothing has been polled yet
    assert "Stop and Save" in _shown(controller.menu)
    stop = controller.menu.itemWithTitle_("Stop and Save")
    controller.now.clear()
    controller.now.update({"ok": True, "state": "idle"})
    controller.core.poll_once()
    controller.tick_(None)
    assert "Stop and Save" not in _shown(controller.menu)
    assert "Start Dictation" in _shown(controller.menu)
    asked: list[dict] = []
    controller.core.dispatch = asked.append
    controller.primary_(stop)  # clicked all the same
    assert asked == [{"command": "stop", "recording": "A"}]


def test_one_late_answer_takes_no_stop_from_the_open_menu(controller) -> None:
    controller.menuNeedsUpdate_(controller.menu)
    before = _shown(controller.menu)
    controller.now.clear()
    controller.now.update({"ok": False, "timeout": True})
    controller.core.poll_once()
    controller.tick_(None)
    assert _shown(controller.menu) == before and "Stop and Save" in before
    controller.core._good_at -= macos_app.LATE_SECONDS  # none for longer: it is busy
    controller.tick_(None)
    assert "Stop and Save" not in _shown(controller.menu)


@pytest.mark.parametrize(
    ("answer", "outcome"), [(True, "busy"), (False, "quit"), (None, "quit"), ("never", "busy")]
)
def test_the_apps_own_window_is_asked_about_typing_too(
    controller, monkeypatch, answer, outcome
) -> None:
    from PyObjCTools import AppHelper

    def evaluate(script, answered) -> None:
        assert "hasUnsavedWork()" in script
        if answer != "never":
            answered(answer, None)

    controller.webview = SimpleNamespace(evaluateJavaScript_completionHandler_=evaluate)
    monkeypatch.setattr(AppHelper, "callAfter", lambda work, *given: work(*given))
    monkeypatch.setattr(macos_app, "WINDOW_SECONDS", 0.05)
    monkeypatch.setattr("talkies.macos_window.quit_running", lambda **_how: "quit")
    assert controller.closeWindow() == outcome


def test_the_microphones_permission_is_seen_with_the_menu_closed(controller, monkeypatch) -> None:
    controller.now.update({"state": "idle", "permissions": {"accessibility": True}})
    controller.core.poll_once()
    controller.tick_(None)
    assert controller.core.state().title == "Talkies is ready"
    monkeypatch.setattr(macos_app, "microphone_status", lambda: "denied")
    controller.mic_at -= macos_app.MICROPHONE_SECONDS
    controller.tick_(None)
    assert controller.core.state().needs_permission


def test_an_app_that_quits_says_so_beside_its_lock(controller) -> None:
    lock = macos_app.acquire_single_instance()
    controller.applicationWillTerminate_(None)
    assert macos_app.QUITTING in macos_app.app_lock_path().read_text().split()
    lock.close()


def _fallback_engine(controller, monkeypatch, *, draft=False, deferred=False):
    """A fallback page with a controllable clock, lease and draft-check completion."""
    state = {"held": True, "now": 0.0, "draft": draft}
    calls, callbacks = [], []

    def evaluate(script, answered):
        if "hasUnsavedWork()" in script:
            if deferred:
                callbacks.append(answered)
            else:
                answered(state["draft"], None)
        else:
            calls.append(script)

    controller.core.supervisor.stop_restarting_if_absent = lambda: False
    controller.window = SimpleNamespace(close=lambda: calls.append("closed"))
    controller.webview = SimpleNamespace(evaluateJavaScript_completionHandler_=evaluate)
    controller.loadDashboard = lambda: calls.append("loaded")
    monkeypatch.setattr(macos_app.one_service, "held", lambda: state["held"])
    monkeypatch.setattr(macos_app.time, "monotonic", lambda: state["now"])
    return state, calls, callbacks


def test_fallback_closes_after_proved_engine_exit_and_grace(controller, monkeypatch):
    state, calls, _ = _fallback_engine(controller, monkeypatch)
    controller.checkWindowEngine()
    assert calls == []
    state.update(held=False, now=1)
    controller.checkWindowEngine()
    assert controller.engine_stopped and calls == ["window.talkiesBackendStopped?.()"]
    state["now"] = 4.9
    controller.checkWindowEngine()
    assert "closed" not in calls
    state["now"] = 5
    controller.checkWindowEngine()
    assert calls[-1] == "closed"
    state["now"] = 6
    controller.checkWindowEngine()
    assert calls.count("closed") == 1


def test_fallback_preserves_draft_after_exit_and_after_restart(controller, monkeypatch):
    state, calls, _ = _fallback_engine(controller, monkeypatch, draft=True)
    state.update(held=False, now=1)
    controller.checkWindowEngine()
    state["now"] = 5
    controller.checkWindowEngine()
    state["held"] = True
    controller.checkWindowEngine()
    assert controller.engine_stopped
    assert calls == ["window.talkiesBackendStopped?.()"]  # no reload destroys typing


def test_fallback_reauthenticates_after_brief_restart(controller, monkeypatch):
    state, calls, _ = _fallback_engine(controller, monkeypatch)
    state.update(held=False, now=1)
    controller.checkWindowEngine()
    state.update(held=True, now=2)
    controller.checkWindowEngine()
    assert not controller.engine_stopped
    assert calls == [
        "window.talkiesBackendStopped?.()",
        "window.talkiesBackendRestored?.()",
        "loaded",
    ]


def test_fallback_ignores_old_draft_checks_after_a_replacement(controller, monkeypatch):
    state, calls, callbacks = _fallback_engine(controller, monkeypatch, deferred=True)
    state.update(held=False, now=1)
    controller.checkWindowEngine()
    state["now"] = 5
    controller.checkWindowEngine()
    state.update(held=True, now=6)
    controller.checkWindowEngine()
    state.update(held=False, now=7)
    controller.checkWindowEngine()
    callbacks[0](False, None)  # old close callback cannot shorten the new engine's grace
    callbacks[1](False, None)  # old recovery callback cannot load a stopped engine
    assert "closed" not in calls and "loaded" not in calls and controller.engine_stopped


@pytest.mark.parametrize("held", [True, None, False])
def test_retiring_stranded_supervisor_never_kills_or_races_a_replacement(
    tmp_path, monkeypatch, held
):
    supervisor, spawned, clock = make_supervisor(tmp_path)
    supervisor.tick(daemon_reachable=False)
    monkeypatch.setattr(macos_app.one_service, "held", lambda: held)
    assert not supervisor.stop_restarting_if_absent()  # alive child may be starting
    assert not supervisor.stopping and not spawned[0].terminated
    spawned[0].code = 1
    clock.now += 1
    assert not supervisor.stop_restarting_if_absent()  # the poll hasn't seen that it ended
    supervisor.tick(daemon_reachable=False)
    for wait in (0.5, 0.5, 1.0):  # before the next try, as it is due, and a moment later
        clock.now += wait
        assert not supervisor.stop_restarting_if_absent()
    clock.now += 1
    retired = supervisor.stop_restarting_if_absent()
    assert retired is (held is False)
    assert supervisor.stopping is retired
    assert not spawned[0].terminated
    if retired:
        assert not supervisor.tick(daemon_reachable=False)
        assert len(spawned) == 1  # the poller cannot spawn after the final absence check


@pytest.mark.parametrize("poll_at", [0, 2, 4, 6, 8])  # twentieths of a second after the check
@pytest.mark.parametrize("life", [0.3, 1.0, 3.0])
def test_a_service_that_keeps_crashing_is_still_retried(
    controller, monkeypatch, life, poll_at
) -> None:
    """Its restarts come further and further apart: the menu stays, with the reason, until one
    of them works. The poll that restarts it and the check of the window keep their own time."""

    now, starts, quits = [0.0], [], []

    class Service:
        pid = None

        def __init__(self, *_args, **_how) -> None:
            self.at = now[0]
            starts.append(self.at)
            self.healthy = len(starts) == 6
            self.life = 60.3 if len(starts) == 1 else life

        def poll(self):
            return None if self.healthy or now[0] - self.at < self.life else 1

    supervisor = macos_app.DaemonSupervisor(["talkies"], popen=Service, clock=lambda: now[0])
    monkeypatch.setattr(controller.core, "supervisor", supervisor)
    monkeypatch.setattr(
        controller.core, "_request", lambda *_args, **_how: {"ok": False, "unreachable": True}
    )
    monkeypatch.setattr(macos_app.why_not, "read", lambda: "The history file is damaged")
    monkeypatch.setattr(
        macos_app.one_service,
        "held",
        lambda: supervisor.alive and now[0] - supervisor.process.at >= 0.3,
    )
    monkeypatch.setattr(macos_app.time, "monotonic", lambda: now[0])
    check = controller.checkWindowEngine.__func__
    cells = dict(zip(check.__code__.co_freevars, check.__closure__, strict=True))
    monkeypatch.setattr(
        cells["nsapp"],
        "cell_contents",
        lambda: SimpleNamespace(terminate_=lambda _sender: quits.append(now[0])),
    )
    reasons = set()
    for twentieth in range(120 * 20):
        now[0] = twentieth / 20
        if twentieth % 11 == poll_at:  # it asks for the status, then waits half a second
            controller.core.poll_once()
        if twentieth % 10 == 0:
            controller.checkWindowEngine()
            if controller.engine_missing:
                reasons.add(controller.menuState().why)
    assert quits == [] and not supervisor.stopping
    assert len(starts) == 6 and supervisor.alive and not controller.engine_missing
    assert reasons - {""} == {"The history file is damaged"}  # none until the next poll


def test_lost_engine_hides_live_panel_without_a_fallback_window(controller, monkeypatch):
    state = {"held": True, "now": 0.0}
    calls = []
    controller.live_panel = SimpleNamespace(hide=lambda: calls.append("hidden"))
    controller.core.supervisor.stop_restarting_if_absent = lambda: calls.append("retired") or False
    monkeypatch.setattr(macos_app.one_service, "held", lambda: state["held"])
    monkeypatch.setattr(macos_app.time, "monotonic", lambda: state["now"])
    controller.checkWindowEngine()
    state.update(held=False, now=1)
    controller.checkWindowEngine()
    assert calls == ["hidden"] and controller.engine_missing
    assert controller.menuState().kind == "stopped"
    state["now"] = 5
    controller.checkWindowEngine()
    assert calls == ["hidden", "retired"]


def test_never_started_engine_retains_its_recoverable_launch_menu(controller, monkeypatch):
    state = {"now": 0.0}
    calls = []
    controller.core.supervisor.stop_restarting_if_absent = lambda: calls.append("retired") or False
    monkeypatch.setattr(macos_app.one_service, "held", lambda: False)
    monkeypatch.setattr(macos_app.time, "monotonic", lambda: state["now"])
    controller.checkWindowEngine()
    state["now"] = 5
    controller.checkWindowEngine()
    assert calls == [] and not controller.engine_seen


def test_fallback_catches_fast_restart_that_did_not_leave_a_lock_gap(controller, monkeypatch):
    from talkies import config

    state, calls, _ = _fallback_engine(controller, monkeypatch)
    controller.loaded_token = "old-token"
    monkeypatch.setattr(config, "read_dashboard_token", lambda: "new-token")
    controller.checkWindowEngine()
    assert controller.engine_stopped and calls == ["window.talkiesBackendStopped?.()"]
    state["now"] = 1
    controller.checkWindowEngine()
    assert not controller.engine_stopped and calls[-1] == "loaded"


def test_all_owned_pages_protect_drafts_and_recover_after_discard(controller, monkeypatch):
    state, calls, _ = _fallback_engine(controller, monkeypatch)
    controller.look = SimpleNamespace(
        web=SimpleNamespace(
            evaluateJavaScript_completionHandler_=lambda script, reply: (
                reply(state["look_draft"], None) if reply else calls.append("look:" + script)
            )
        )
    )
    state.update(held=False, now=1, look_draft=True)
    controller.checkWindowEngine()
    state.update(held=True, now=2)
    controller.checkWindowEngine()
    assert controller.engine_stopped and "loaded" not in calls
    state.update(now=4, look_draft=False)
    controller.checkWindowEngine()
    assert not controller.engine_stopped and "loaded" in calls


@pytest.mark.parametrize(
    ("proof_ok", "token_changes", "engine_gone", "loads"),
    [
        (False, False, False, 0),
        (True, True, False, 0),
        (True, False, True, 0),
        (True, False, False, 1),
    ],
)
def test_fallback_load_requires_proof_and_a_current_engine(
    controller, monkeypatch, proof_ok, token_changes, engine_gone, loads
):
    from PyObjCTools import AppHelper

    from talkies import config, gnome_window

    token = {"value": "a" * 43}
    checked, loaded = [], []
    controller.now.update(ok=True, dashboard_url="http://127.0.0.1:9876/")
    controller.core.poll_once()
    controller.webview = SimpleNamespace(loadRequest_=loaded.append)
    monkeypatch.setattr(config, "read_dashboard_token", lambda: token["value"])
    monkeypatch.setattr(macos_app.one_service, "held", lambda: not engine_gone)
    monkeypatch.setattr(AppHelper, "callAfter", lambda work, *args: work(*args))
    monkeypatch.setattr(
        macos_app.threading, "Thread", lambda *, target, **_kw: SimpleNamespace(start=target)
    )

    def verify(url, secret):
        checked.append((url, secret))
        if token_changes:
            token["value"] = "b" * 43
        return proof_ok

    monkeypatch.setattr(gnome_window, "is_dashboard", verify)
    controller.loadDashboard()
    assert checked == [("http://127.0.0.1:9876/", "a" * 43)]
    assert len(loaded) == loads
    assert controller.needs_load is (not loads)
    assert not controller.dashboard_loading
