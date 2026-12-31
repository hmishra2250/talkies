"""The Linux top-bar icon (linux_tray.py) against a fake session bus: never a real one."""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from talkies import client, install, linux_tray
from talkies.companion import PRESETS
from talkies.linux_tray import (
    ITEM_INTERFACE,
    ITEM_PATH,
    MENU_INTERFACE,
    MENU_PATH,
    WATCHER_NAME,
    AppCore,
    NoSupervisor,
    TrayIcon,
)
from talkies.macos_app import MENU_BAR_SYMBOLS

READY = {"ok": True, "state": "idle", "hold_key": "Control_R", "model_ready": True}


class Variant:
    """Stands in for GLib.Variant: the signature and the value, as given."""

    def __init__(self, signature: str, value: Any) -> None:
        self.signature, self.value = signature, value

    def unpack(self) -> Any:
        return plain(self.value)

    def __repr__(self) -> str:
        return f"Variant({self.signature!r}, {self.value!r})"


def plain(value: Any) -> Any:
    """A value with its variants unwrapped, to compare with plain Python."""

    if isinstance(value, Variant):
        return plain(value.value)
    if isinstance(value, dict):
        return {key: plain(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return type(value)(plain(item) for item in value)
    return value


class Invocation:
    def __init__(self) -> None:
        self.value: Any = "unanswered"
        self.error: tuple[str, str] | None = None

    def return_value(self, value: Any) -> None:
        self.value = value

    def return_dbus_error(self, name: str, message: str) -> None:
        self.error = (name, message)


class Connection:
    """Records what the icon does on the bus."""

    def __init__(self, register_error: Exception | None = None) -> None:
        self.objects: dict[str, tuple[Any, ...]] = {}
        self.signals: list[tuple[str, str, str, Any]] = []
        self.calls: list[tuple[Any, ...]] = []
        self.register_error = register_error

    def register_object(self, path, interface, call, get, set_property) -> int:
        self.objects[path] = (interface, call, get, set_property)
        return len(self.objects)

    def emit_signal(self, destination, path, interface, name, parameters) -> None:
        self.signals.append((path, interface, name, plain(parameters)))

    def call(self, bus, path, interface, method, parameters, *rest) -> None:
        self.calls.append((bus, path, interface, method, plain(parameters)))
        callback = rest[-1]
        callback(self, "result")

    def call_finish(self, result) -> None:
        if self.register_error:
            raise self.register_error

    def call_sync(self, bus, path, interface, method, parameters, *rest) -> Variant:
        self.calls.append((bus, path, interface, method, plain(parameters)))
        return Variant("(u)", (1,))

    # What a host does, through the methods and properties the icon registered.
    def invoke(self, path: str, method: str, *args: Any) -> Invocation:
        _interface, call, _get, _set = self.objects[path]
        invocation = Invocation()
        name = ITEM_INTERFACE if path == ITEM_PATH else MENU_INTERFACE
        call(self, ":1.9", path, name, method, Variant("(...)", args), invocation)
        return invocation

    def get(self, path: str, name: str) -> Any:
        _interface, _call, get, _set = self.objects[path]
        return plain(get(self, ":1.9", path, ITEM_INTERFACE, name))

    def take_signals(self) -> list[tuple[str, str, str, Any]]:
        signals, self.signals = self.signals, []
        return signals


class Daemon:
    """The daemon's socket: answers status with ``status`` and records every other request."""

    def __init__(self, status: dict[str, Any]) -> None:
        self.status = status
        self.requests: list[dict[str, Any]] = []
        self.polls = 0

    def __call__(self, message: dict[str, Any], **_kwargs: Any) -> dict[str, Any]:
        if message["command"] == "status":
            self.polls += 1
            return dict(self.status)
        self.requests.append(message)
        return {"ok": True}


def make_tray(status: dict[str, Any] | None = None, **connection: Any):
    daemon = Daemon(dict(READY if status is None else status))
    core = AppCore(NoSupervisor(), request=daemon)  # type: ignore[arg-type]
    # Requests go out at once, not on a thread, so a test sees them as soon as it clicks.
    core.dispatch = lambda message: daemon(message)  # type: ignore[method-assign]
    windows: list[str | None] = []
    quits: list[bool] = []
    bus = Connection(**connection)
    tray = TrayIcon(
        bus,
        core,
        variant=Variant,
        interface=lambda xml: ("interface", xml),
        open_window=windows.append,
        quit_app=lambda: quits.append(True),
    )
    core.poll_once()
    tray.refresh()
    tray.export()
    tray.watcher_appeared(bus, WATCHER_NAME, ":1.2")
    bus.take_signals()
    return tray, bus, daemon, windows, quits


def layout(bus: Connection) -> tuple[int, Any]:
    invocation = bus.invoke(MENU_PATH, "GetLayout", 0, -1, [])
    revision, root = plain(invocation.value)
    return revision, root


def entries(node: Any) -> list[tuple[str, dict[str, Any], list[Any]]]:
    """(label or "-" for a separator, properties, children) for each item under ``node``."""

    _id, _props, children = node
    found = []
    for child in children:
        _child_id, props, grandchildren = child
        label = "-" if props.get("type") == "separator" else props["label"]
        found.append((label, props, grandchildren))
    return found


def labels(bus: Connection) -> list[str]:
    return [label for label, _props, _children in entries(layout(bus)[1])]


def item_id(bus: Connection, label: str) -> int:
    def search(node: Any) -> int | None:
        node_id, props, children = node
        if props.get("label") == label:
            return node_id
        for child in children:
            found = search(child)
            if found is not None:
                return found
        return None

    found = search(layout(bus)[1])
    assert found is not None, f"no menu item {label!r} in {labels(bus)}"
    return found


def click(bus: Connection, label: str) -> Invocation:
    return bus.invoke(MENU_PATH, "Event", item_id(bus, label), "clicked", Variant("s", ""), 0)


def recording(mode: str, seconds: int = 65) -> dict[str, Any]:
    started = (datetime.now() - timedelta(seconds=seconds)).isoformat()
    return {**READY, "state": "recording", "mode": mode, "started_at": started}


# --- registration -------------------------------------------------------------------------------


def test_the_icon_and_its_menu_are_on_the_bus_and_registered_with_the_watcher() -> None:
    tray, bus, *_ = make_tray()
    assert set(bus.objects) == {ITEM_PATH, MENU_PATH}
    assert ITEM_INTERFACE in bus.objects[ITEM_PATH][0][1]
    assert MENU_INTERFACE in bus.objects[MENU_PATH][0][1]
    assert bus.calls == [
        (
            WATCHER_NAME,
            "/StatusNotifierWatcher",
            WATCHER_NAME,
            "RegisterStatusNotifierItem",
            (f"org.kde.StatusNotifierItem-{os.getpid()}-1",),
        )
    ]
    # A name of its own for each process: a restarted icon must not share the old one's entry.
    assert linux_tray.item_name(41) != linux_tray.item_name(42)
    assert tray.visible
    assert bus.get(ITEM_PATH, "Id") == "talkies"
    assert bus.get(ITEM_PATH, "Status") == "Active"
    assert bus.get(ITEM_PATH, "ItemIsMenu") is True  # a click opens the menu, as on the Mac
    assert bus.get(ITEM_PATH, "Menu") == MENU_PATH
    assert bus.get(ITEM_PATH, "IconName") == "talkies-tray"
    theme = Path(bus.get(ITEM_PATH, "IconThemePath"))
    assert (theme / "talkies-tray.svg").is_file()
    assert bus.get(ITEM_PATH, "IconAccessibleDesc") == "Talkies is ready"
    assert bus.get(MENU_PATH, "Version") == 3


def test_a_watcher_that_refuses_the_icon_is_only_logged(caplog) -> None:
    make_tray(register_error=RuntimeError("no"))
    assert "did not take" in caplog.text


def test_it_polls_the_daemon_only_while_a_watcher_shows_it() -> None:
    tray, bus, daemon, *_ = make_tray()
    tray.watcher_vanished(bus, WATCHER_NAME)
    polls = daemon.polls
    assert tray.tick() is True  # the timer keeps running
    assert daemon.polls == polls
    tray.watcher_appeared(bus, WATCHER_NAME, ":1.3")
    tray.tick()
    assert tray._poll is not None
    tray._poll.join(timeout=5)
    assert daemon.polls == polls + 1
    assert bus.calls[-1][3] == "RegisterStatusNotifierItem"  # again, for a new watcher


def test_every_menu_bar_glyph_has_a_top_bar_icon() -> None:
    for kind, (glyph, _symbol) in MENU_BAR_SYMBOLS.items():
        name = linux_tray.TRAY_ICONS.get(glyph, linux_tray.DEFAULT_ICON)
        assert (linux_tray.ICON_DIR / f"{name}.svg").is_file(), kind


# --- the menu -----------------------------------------------------------------------------------


def test_the_menu_at_rest_is_the_macs_without_its_permissions() -> None:
    _tray, bus, *_ = make_tray()
    assert labels(bus) == [
        "Talkies is ready",
        "Hold Right Ctrl to dictate, double-tap for hands-free",
        "-",
        "Start Dictation",
        "Record a Voice Note",
        "Record a Meeting",
        "-",
        "Paste Last Meeting",
        "Ask About Last Meeting",
        "-",
        "Paste Last Transcript",
        "Copy Last Transcript",
        "-",
        "Open Talkies…",
        "Show Live Panel",
        "Shortcuts…",
        "-",
        "Quit Talkies",
    ]
    items = {label: (props, children) for label, props, children in entries(layout(bus)[1])}
    assert items["Talkies is ready"][0]["enabled"] is False
    # The panel is another process's window: Show Live Panel is a plain item, no check box.
    assert items["Show Live Panel"][0]["enabled"] is True
    assert "toggle-type" not in items["Show Live Panel"][0]
    assert items["Start Dictation"][0]["enabled"] is True
    ask, children = items["Ask About Last Meeting"]
    assert ask["children-display"] == "submenu"
    names = [child[1]["label"] for child in children]
    assert names[0] == "Claude" and "ChatGPT" in names
    assert PRESETS["catch_up"][0] in names


def test_the_menu_while_a_meeting_records() -> None:
    tray, bus, *_ = make_tray(recording("meeting"))
    found = labels(bus)
    assert found[0].startswith("Recording a meeting  1:0")  # the elapsed time, after the title
    assert found[2:8] == [
        "Stop and Save",
        "Pause Recording",
        "Cancel Recording",
        "Record a Voice Note",
        "Stop Meeting Recording",
        "-",
    ]
    assert "Paste Meeting So Far" in found
    items = {label: props for label, props, _children in entries(layout(bus)[1])}
    assert items["Record a Voice Note"]["enabled"] is False
    assert bus.get(ITEM_PATH, "IconName") == "talkies-tray-live"


def test_the_menu_while_a_meeting_is_paused() -> None:
    paused = {**recording("meeting"), "paused": True, "recorded": 754.0}
    tray, bus, daemon, *_ = make_tray(paused)
    found = labels(bus)
    assert found[0] == "Meeting paused  12:34"
    assert "Resume Recording" in found and "Pause Recording" not in found
    assert bus.get(ITEM_PATH, "IconName") == "talkies-tray-work"  # not the live icon
    assert tray.tooltip == "Meeting paused. Nothing is being recorded."
    click(bus, "Resume Recording")
    assert daemon.requests == [{"command": "resume"}]


def test_when_the_daemon_is_not_running_the_menu_says_so() -> None:
    _tray, bus, *_ = make_tray({"ok": False, "unreachable": True})
    found = labels(bus)
    assert found[0] == "Talkies isn't running"
    items = {label: props for label, props, _children in entries(layout(bus)[1])}
    assert items["Start Dictation"]["enabled"] is False
    assert items["Open Talkies…"]["enabled"] is True and items["Quit Talkies"]["enabled"]
    assert bus.get(ITEM_PATH, "IconName") == "talkies-tray-off"


def test_layout_depth_and_property_filters() -> None:
    _tray, bus, *_ = make_tray()
    revision, (root_id, root_props, children) = plain(
        bus.invoke(MENU_PATH, "GetLayout", 0, 1, ["label"]).value
    )
    assert root_id == 0 and root_props == {}
    first = children[0]
    assert first[1] == {"label": "Talkies is ready"} and first[2] == []
    missing = bus.invoke(MENU_PATH, "GetLayout", 999, -1, [])
    assert missing.error and "InvalidArgs" in missing.error[0]


def test_group_properties_and_single_properties() -> None:
    _tray, bus, *_ = make_tray()
    quit_id = item_id(bus, "Quit Talkies")
    (found,) = plain(bus.invoke(MENU_PATH, "GetGroupProperties", [quit_id], ["label"]).value)
    assert found == [(quit_id, {"label": "Quit Talkies"})]
    (everything,) = plain(bus.invoke(MENU_PATH, "GetGroupProperties", [], []).value)
    assert len(everything) > 15
    value = bus.invoke(MENU_PATH, "GetProperty", quit_id, "enabled")
    assert plain(value.value) == (True,)
    assert bus.invoke(MENU_PATH, "GetProperty", quit_id, "icon-name").error
    assert bus.invoke(MENU_PATH, "Nonsense").error[0].endswith("UnknownMethod")


def test_underscores_are_not_mnemonics() -> None:
    from talkies.macos_app import MenuItem

    assert linux_tray.item_label(MenuItem("Last Error: no_such_file")) == (
        "Last Error: no__such__file"
    )


# --- what the items do --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        ("Start Dictation", {"command": "start", "mode": "dictation"}),
        ("Record a Voice Note", {"command": "start", "mode": "note"}),
        ("Record a Meeting", {"command": "start", "mode": "meeting"}),
        ("Paste Last Meeting", {"command": "paste_context"}),
        ("Paste Last Transcript", {"command": "paste_last"}),
        ("Copy Last Transcript", {"command": "copy_last"}),
        (PRESETS["catch_up"][0], {"command": "ask", "assistant": "claude", "preset": "catch_up"}),
    ],
)
def test_each_item_at_rest_sends_the_daemon_its_request(label, expected) -> None:
    _tray, bus, daemon, windows, quits = make_tray()
    invocation = click(bus, label)
    assert invocation.value is None and invocation.error is None
    assert daemon.requests == [expected]
    assert windows == [] and quits == []


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        ("Stop and Save", {"command": "stop"}),
        ("Pause Recording", {"command": "pause"}),
        ("Cancel Recording", {"command": "cancel"}),
        ("Stop Meeting Recording", {"command": "stop"}),
        ("Paste Meeting So Far", {"command": "paste_context"}),
    ],
)
def test_each_item_while_a_meeting_records_sends_its_request(label, expected) -> None:
    _tray, bus, daemon, *_ = make_tray(recording("meeting"))
    click(bus, label)
    assert daemon.requests == [expected]


def test_dictation_stops_and_pastes() -> None:
    _tray, bus, daemon, *_ = make_tray(recording("dictation"))
    click(bus, "Stop and Paste")
    assert daemon.requests == [{"command": "stop"}]


def test_a_disabled_item_does_nothing() -> None:
    _tray, bus, daemon, *_ = make_tray(recording("meeting"))
    click(bus, "Record a Voice Note")
    bus.invoke(MENU_PATH, "Event", 1, "clicked", Variant("s", ""), 0)  # the status line
    assert daemon.requests == []


def test_check_for_updates_asks_the_service_and_opens_settings() -> None:
    _tray, bus, daemon, windows, _quits = make_tray({**READY, "update": {"state": "idle"}})
    click(bus, "Check for Updates…")
    assert daemon.requests == [{"command": "update_check", "source": "menu"}]
    assert windows == ["settings"]


def test_open_talkies_shortcuts_and_quit() -> None:
    _tray, bus, daemon, windows, quits = make_tray()
    click(bus, "Open Talkies…")
    click(bus, "Shortcuts…")
    assert windows == [None, "shortcuts"]
    click(bus, "Quit Talkies")
    assert quits == [True]
    assert daemon.requests == []


def test_show_live_panel_shows_or_hides_the_live_panel() -> None:
    _tray, bus, daemon, windows, _quits = make_tray(recording("meeting"))
    click(bus, "Show Live Panel")
    assert windows == ["live"]
    assert daemon.requests == []
    # gnome_window.py's own panel, through talkies dashboard: shown, or closed when open.
    assert linux_tray.window_command(["/usr/bin/talkies"], "live") == [
        "/usr/bin/talkies",
        "dashboard",
        "--live-panel",
        "toggle",
    ]
    assert linux_tray.window_command(["/usr/bin/talkies"], "live:show")[-2:] == [
        "--live-panel",
        "show",
    ]


def test_a_meeting_starting_opens_the_live_panel_when_settings_say_so() -> None:
    tray, _bus, daemon, windows, _quits = make_tray({**READY, "open_live_panel": True})
    tray.follow_meetings()
    assert windows == []
    daemon.status = {**recording("meeting"), "open_live_panel": True}
    tray.core.poll_once()
    tray.follow_meetings()
    tray.follow_meetings()  # once for each meeting: closed again, it stays closed
    assert windows == ["live:show"]
    daemon.status = {**READY, "open_live_panel": True}
    tray.core.poll_once()
    tray.follow_meetings()
    daemon.status = {**recording("meeting", seconds=5), "open_live_panel": False}
    tray.core.poll_once()
    tray.follow_meetings()  # the setting off (the default)
    assert windows == ["live:show"]


def test_downloading_the_speech_model_opens_the_window_on_home() -> None:
    status = {**READY, "model_ready": False, "model_size": 670_000_000}
    _tray, bus, daemon, windows, _quits = make_tray(status)
    click(bus, "Download Speech Model (670 MB)…")
    assert daemon.requests == [{"command": "download_model"}]
    assert windows == ["home"]


def test_event_groups_report_unknown_items() -> None:
    _tray, bus, daemon, *_ = make_tray()
    start = item_id(bus, "Start Dictation")
    events = [(start, "clicked", Variant("s", ""), 0), (999, "clicked", Variant("s", ""), 0)]
    invocation = bus.invoke(MENU_PATH, "EventGroup", events)
    assert plain(invocation.value) == ([999],)
    assert daemon.requests == [{"command": "start", "mode": "dictation"}]


def test_activating_the_icon_opens_the_window() -> None:
    _tray, bus, _daemon, windows, _quits = make_tray()
    assert bus.invoke(ITEM_PATH, "Activate", 0, 0).value is None
    assert windows == [None]


# --- status updates -----------------------------------------------------------------------------


def test_a_recording_changes_the_icon_and_the_menu_layout() -> None:
    tray, bus, daemon, *_ = make_tray()
    revision = tray.menu.revision
    daemon.status = recording("note", seconds=5)
    tray.core.poll_once()
    assert tray.refresh() is True
    names = [(signal[1], signal[2]) for signal in bus.signals]
    assert (ITEM_INTERFACE, "NewIcon") in names
    assert (ITEM_INTERFACE, "NewToolTip") in names
    assert (MENU_INTERFACE, "LayoutUpdated") in names
    changed = next(s for s in bus.signals if s[2] == "PropertiesChanged")
    interface, values, _invalidated = changed[3]
    assert interface == ITEM_INTERFACE and values["IconName"] == "talkies-tray-live"
    assert values["IconAccessibleDesc"].startswith("Recording a voice note  0:0")
    layout_updated = next(s for s in bus.signals if s[2] == "LayoutUpdated")
    assert layout_updated[3] == (revision + 1, 0)
    assert bus.get(ITEM_PATH, "ToolTip")[3] == "Recording a voice note…"


def test_the_elapsed_time_updates_the_first_line_without_a_new_layout() -> None:
    tray, bus, daemon, *_ = make_tray(recording("meeting", seconds=5))
    revision = tray.menu.revision
    daemon.status = recording("meeting", seconds=70)
    tray.core.poll_once()
    assert tray.refresh() is False
    assert tray.menu.revision == revision
    updated = [s for s in bus.signals if s[2] == "ItemsPropertiesUpdated"]
    assert len(updated) == 1
    (changes, removed) = updated[0][3]
    assert removed == [] and len(changes) == 1
    node_id, props = changes[0]
    assert node_id == 1 and props["label"].startswith("Recording a meeting  1:1")


def test_nothing_is_sent_when_nothing_changed() -> None:
    tray, bus, *_ = make_tray()
    tray.core.poll_once()
    assert tray.refresh() is False
    assert bus.signals == []


def test_about_to_show_brings_the_menu_up_to_date() -> None:
    tray, bus, daemon, *_ = make_tray()
    assert plain(bus.invoke(MENU_PATH, "AboutToShow", 0).value) == (False,)
    daemon.status = recording("dictation")
    tray.core.poll_once()
    assert plain(bus.invoke(MENU_PATH, "AboutToShow", 0).value) == (True,)
    assert "Stop and Paste" in labels(bus)
    daemon.status = dict(READY)
    tray.core.poll_once()
    assert plain(bus.invoke(MENU_PATH, "AboutToShowGroup", [0, 4]).value) == ([0, 4], [])


def test_the_daemon_going_away_shows_on_the_icon() -> None:
    tray, bus, daemon, *_ = make_tray()
    daemon.status = {"ok": False, "unreachable": True}
    tray.core.poll_once()
    tray.refresh()
    assert bus.get(ITEM_PATH, "IconName") == "talkies-tray-off"
    assert labels(bus)[0] == "Talkies isn't running"
    daemon.status = dict(READY)  # systemd restarted it
    tray.core.poll_once()
    tray.refresh()
    assert bus.get(ITEM_PATH, "IconName") == "talkies-tray"


def test_hold_keys_are_named_as_on_a_pc_keyboard() -> None:
    assert linux_tray.linux_key_label("Control_R") == "Right Ctrl"
    assert linux_tray.linux_key_label("Super_R") == "Right Super"
    assert linux_tray.linux_key_label("Super_L+Shift_L+XF86TouchpadOff") == "the Copilot key"
    assert linux_tray.linux_key_label("Control_L+XF86TouchpadOff") == "Ctrl + TouchpadOff"
    assert linux_tray.linux_key_label("Alt_R+x") == "Right Alt + X"
    assert linux_tray.linux_key_label(None) == "Right Ctrl"
    tooltip = "Talkies is ready. Hold Right Command to dictate."
    assert linux_tray.linux_text(tooltip, "Super_R") == (
        "Talkies is ready. Hold Right Super to dictate."
    )
    tray, bus, *_ = make_tray({**READY, "hold_key": "Super_R"})
    assert labels(bus)[1] == "Hold Right Super to dictate, double-tap for hands-free"
    assert bus.get(ITEM_PATH, "ToolTip")[3] == "Talkies is ready. Hold Right Super to dictate."


# --- running it ---------------------------------------------------------------------------------


def test_open_talkies_runs_talkies_dashboard() -> None:
    assert linux_tray.window_command(["/usr/bin/talkies"]) == ["/usr/bin/talkies", "dashboard"]
    assert linux_tray.window_command(["/usr/bin/talkies"], "shortcuts") == [
        "/usr/bin/talkies",
        "dashboard",
        "--page",
        "shortcuts",
    ]


def test_quit_stops_the_daemon_service(monkeypatch) -> None:
    ran: list[list[str]] = []
    monkeypatch.setattr(linux_tray.subprocess, "run", lambda command, **_: ran.append(command))
    linux_tray.stop_daemon()
    assert ran == [["systemctl", "--user", "stop", "talkies.service"]]


def test_the_icon_asks_the_socket_and_never_starts_the_daemon(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(client, "socket_path", lambda: tmp_path / "missing.sock")
    response = linux_tray.send({"command": "status"}, autostart=True, timeout=0.5)
    assert response["ok"] is False and response["unreachable"] is True


def test_client_and_daemon_agree_on_the_socket() -> None:
    from talkies import daemon

    assert client.socket_path() == daemon.socket_path()


def test_talkies_tray_runs_the_icon_under_the_system_python(monkeypatch, tmp_path) -> None:
    python = tmp_path / "python3"
    python.write_text("")
    executed: list[tuple[str, list[str]]] = []
    monkeypatch.setattr(linux_tray.importlib.util, "find_spec", lambda name: None)
    monkeypatch.setattr(linux_tray.os, "execv", lambda path, args: executed.append((path, args)))
    env = {"TALKIES_GNOME_PYTHON": str(python)}
    linux_tray.launch(["/usr/bin/talkies"], env=env)
    script = str(Path(linux_tray.__file__).resolve())
    assert executed == [(str(python), [str(python), "-I", script, "--", "/usr/bin/talkies"])]


def test_without_pygobject_talkies_tray_exits_cleanly(monkeypatch, tmp_path, capsys) -> None:
    monkeypatch.setattr(linux_tray.importlib.util, "find_spec", lambda name: None)
    missing = {"TALKIES_GNOME_PYTHON": str(tmp_path / "none")}
    assert linux_tray.launch(["talkies"], env=missing) == 0  # systemd won't restart it
    assert "python3-gi" in capsys.readouterr().err


def test_the_script_loads_only_the_standard_library_and_its_own_package(tmp_path) -> None:
    # -S: no site-packages at all, as the system Python has none of Talkies' dependencies. The
    # script loads the package from its folder and needs nothing else; without gi it says so
    # and exits 0.
    script = Path(linux_tray.__file__).resolve()
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)}
    done = subprocess.run(
        [sys.executable, "-I", "-S", str(script), "--", "talkies"],
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert "Traceback" not in done.stderr


# --- installing it ------------------------------------------------------------------------------


def test_the_tray_unit_starts_with_the_desktop_session() -> None:
    unit = install.tray_service_text(["/usr/bin/talkies"])
    assert "ExecStart=/usr/bin/talkies tray\n" in unit
    assert "PartOf=graphical-session.target talkies.service" in unit
    assert "BindsTo=talkies.service" in unit
    assert "After=graphical-session.target talkies.service" in unit
    assert "WantedBy=graphical-session.target talkies.service" in unit
    assert "Restart=on-failure" in unit


def test_install_tray_writes_enables_and_restarts_the_unit(tmp_path) -> None:
    calls: list[list[str]] = []

    def run(command, **_):
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, "", "")

    path = install.install_tray(["/home/me/.local/bin/talkies"], home=tmp_path, run=run)
    assert path == tmp_path / ".config/systemd/user/talkies-tray.service"
    assert "ExecStart=/home/me/.local/bin/talkies tray" in path.read_text()
    assert calls == [
        ["systemctl", "--user", "daemon-reload"],
        ["systemctl", "--user", "reenable", "talkies-tray.service"],
        ["systemctl", "--user", "restart", "talkies-tray.service"],
    ]


def test_install_tray_reports_a_unit_systemd_would_not_start(tmp_path) -> None:
    def run(command, **_):
        return subprocess.CompletedProcess(command, 1 if "restart" in command else 0, "", "")

    assert install.install_tray(["talkies"], home=tmp_path, run=run) is None


def test_a_packaged_install_enables_the_packaged_tray_unit(tmp_path, monkeypatch) -> None:
    from talkies import package

    vendor = tmp_path / "usr/lib/systemd/user/talkies-tray.service"
    vendor.parent.mkdir(parents=True)
    vendor.write_text(install.tray_service_text(["/usr/bin/talkies"]))
    monkeypatch.setattr(package, "info", lambda: {"tray_unit": str(vendor)})
    home = tmp_path / "home"
    own = home / ".config/systemd/user/talkies-tray.service"
    own.parent.mkdir(parents=True)
    own.write_text("[Service]\nExecStart=/old/bin/talkies tray\n")
    ok = subprocess.CompletedProcess([], 0, "", "")
    assert install.install_tray(home=home, run=lambda command, **_: ok) == vendor
    assert not own.exists()  # it would shadow the package's unit


# --- a click that comes late ----------------------------------------------------------------------


def late_click(bus: Connection, tray: TrayIcon, daemon: Daemon, label: str, then: dict) -> None:
    """Click ``label`` by the id it was shown with, once the menu has changed to ``then``."""

    shown = item_id(bus, label)
    daemon.status = then
    tray.core.poll_once()
    tray.refresh()
    bus.invoke(MENU_PATH, "Event", shown, "clicked", Variant("s", ""), 0)


def test_an_id_is_never_given_to_another_item() -> None:
    said = {"said": [{"id": 7, "text": "Hello"}]}
    meeting = {**recording("meeting"), "recording_id": "A", "menu": {**said, "recording": "Call"}}
    tray, bus, daemon, *_ = make_tray(meeting)
    late_click(bus, tray, daemon, "Pause Recording", {**READY, "menu": said})
    assert daemon.requests == []  # it was "paste the last one"
    waits = {**said, "agents": [{"id": "a", "text": "Claude waits"}]}
    tray, bus, daemon, *_ = make_tray({**READY, "menu": waits})
    late_click(bus, tray, daemon, "Start Dictation", {**READY, "menu": said})
    assert daemon.requests == [{"command": "start", "mode": "dictation"}]


def test_a_menu_that_changes_and_changes_back_reuses_no_id() -> None:
    tray, bus, daemon, *_ = make_tray({**recording("note"), "recording_id": "A"})
    first = item_id(bus, "Stop and Save")
    late_click(bus, tray, daemon, "Stop and Save", dict(READY))
    daemon.status = {**recording("note"), "recording_id": "B"}
    tray.core.poll_once()
    tray.refresh()
    assert item_id(bus, "Stop and Save") != first
    click(bus, "Stop and Save")
    assert daemon.requests == [{"command": "stop", "recording": "B"}]


def test_a_menu_about_to_show_asks_the_daemon_first() -> None:
    _tray, bus, daemon, *_ = make_tray(recording("meeting"))
    daemon.status = dict(READY)
    assert plain(bus.invoke(MENU_PATH, "AboutToShow", 0).value) == (True,)
    assert "Start Dictation" in labels(bus)


def test_one_late_answer_takes_no_stop_from_the_menu() -> None:
    tray, bus, daemon, *_ = make_tray(recording("meeting"))
    before = labels(bus)
    daemon.status = {"ok": False, "timeout": True}
    tray.core.poll_once()
    assert not tray.refresh() and labels(bus) == before


# --- quitting -------------------------------------------------------------------------------------


def test_quit_closes_the_window_and_the_live_panel() -> None:
    here = {"dev.talkies.Window": 41, "dev.talkies.LivePanel": 42}
    asked: list[int] = []

    def kill(pid: int, _signal: int) -> None:
        asked.append(pid)
        for name in [name for name, owner in here.items() if owner == pid]:
            del here[name]

    assert linux_tray.close_windows(here.get, kill=kill) == "quit"
    assert asked == [41, 42]
    assert linux_tray.close_windows(here.get, kill=kill) == "none"


def test_a_window_with_typing_not_saved_stays() -> None:
    here = {"dev.talkies.Window": 41, "dev.talkies.LivePanel": 42}
    asked: list[int] = []
    outcome = linux_tray.close_windows(
        here.get, kill=lambda pid, _signal: asked.append(pid), seconds=0.0
    )
    assert outcome == "busy" and asked == [41]  # and the live panel stays with it


@pytest.mark.parametrize(
    ("code", "stderr", "quits"),
    [(0, b"", True), (1, b"", False), (3, b"", True), (1, b"Traceback: no Gtk", True)],
)
def test_the_question_before_a_quit(monkeypatch, code, stderr, quits) -> None:
    asked: list[list[str]] = []

    def run(command, **_how):
        asked.append(command)
        return subprocess.CompletedProcess(command, code, b"", stderr)

    monkeypatch.setattr(linux_tray.subprocess, "run", run)
    assert linux_tray.ask_to_quit(["A meeting is being recorded."]) is quits
    assert asked[0][-1] == "A meeting is being recorded."
    compile(linux_tray.ASK_TO_QUIT, "ask", "exec")


def test_the_windows_names_are_the_ones_it_has() -> None:
    from talkies import gnome_window

    assert linux_tray.WINDOW_NAMES == (gnome_window.APP_ID, gnome_window.LIVE_PANEL_APP_ID)


@pytest.mark.parametrize(("anyway", "ended"), [(True, [41, 42]), (False, [])])
def test_a_window_that_stays_is_shown_and_ended_only_if_the_user_says_so(
    monkeypatch, anyway, ended
) -> None:
    here = {"dev.talkies.Window": 41, "dev.talkies.LivePanel": 42}
    done: list[object] = []
    monkeypatch.setattr(linux_tray, "ask_to_quit", lambda _said, unasked: anyway)
    quits = linux_tray.stay_open(
        here.get, lambda: done.append("shown"), kill=lambda pid, _signal: done.append(pid)
    )
    assert quits is anyway and done == ["shown", *ended]


def test_a_window_that_stays_is_never_ended_unasked(monkeypatch) -> None:
    def run(*_command, **_how):
        raise OSError("no python")

    monkeypatch.setattr(linux_tray.subprocess, "run", run)
    assert not linux_tray.stay_open({"dev.talkies.Window": 41}.get, lambda: None, kill=pytest.fail)
