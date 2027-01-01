"""Talkies' icon and menu in the Linux top bar: the twin of the macOS menu bar icon.

The icon is a StatusNotifierItem (``org.kde.StatusNotifierItem``) and its menu a
``com.canonical.dbusmenu``, both served over the session bus with Gio and registered with
``org.kde.StatusNotifierWatcher``. Ubuntu's GNOME shows them through its AppIndicator extension;
KDE Plasma and most other desktops show them natively. Plain GNOME without that extension has
no watcher, and then there is no icon: Talkies works the same without it.

Gio comes from PyGObject, which Talkies' own Python lacks (as for the window, gnome_window.py).
``talkies tray`` therefore runs this file under the system Python (python3-gi), and that Python
loads the ``talkies`` package from this file's folder alone, never the rest of Talkies'
site-packages: only modules that need nothing but the standard library are imported here. The
menu itself is the Mac's (macos_app.menu_state and menu_items, which are plain Python), so the
two stay alike.

It runs as the systemd user service ``talkies-tray.service``, bound to ``talkies.service``.
Systemd starts a new icon when the engine restarts.

    python3 -I linux_tray.py -- TALKIES_COMMAND...
"""

from __future__ import annotations

import os
import sys

if __name__ == "__main__" and not __package__:
    # Run as a script, Python puts this folder first on sys.path, and it holds Talkies' own
    # platform.py and others: they must not shadow the standard library. The package is then
    # loaded from this folder by name, without putting Talkies' site-packages (built for
    # another Python) on the path.
    import importlib.util

    _here = os.path.dirname(os.path.abspath(__file__))
    sys.path[:] = [p for p in sys.path if os.path.abspath(p or os.curdir) != _here]
    _spec = importlib.util.spec_from_file_location(
        "talkies", os.path.join(_here, "__init__.py"), submodule_search_locations=[_here]
    )
    assert _spec and _spec.loader
    _package = importlib.util.module_from_spec(_spec)
    sys.modules["talkies"] = _package
    _spec.loader.exec_module(_package)
    from talkies.linux_tray import main as _main

    sys.exit(_main(sys.argv[1:]))

import contextlib
import importlib.util
import itertools
import logging
import signal
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import client, command_key, menu_rows, one_service
from .macos_app import (
    CHECK_FOR_UPDATES,
    POLL_SECONDS,
    WINDOW_SECONDS,
    AppCore,
    MenuItem,
    MenuState,
    drawn_request,
    hold_hint,
    key_label,
    meeting_started,
    menu_items,
    opens_live_panel,
    quit_by_user,
)

LOG = logging.getLogger("talkies.tray")

BUS_NAME = "dev.talkies.Tray"  # keeps a second copy from starting
ITEM_PATH = "/StatusNotifierItem"
MENU_PATH = "/MenuBar"
ITEM_INTERFACE = "org.kde.StatusNotifierItem"
MENU_INTERFACE = "com.canonical.dbusmenu"
WATCHER_NAME = "org.kde.StatusNotifierWatcher"
WATCHER_PATH = "/StatusNotifierWatcher"
PROPERTIES_INTERFACE = "org.freedesktop.DBus.Properties"
SYSTEM_PYTHON = "/usr/bin/python3"
ICON_DIR = Path(__file__).resolve().parent / "assets" / "tray"
SERVICE = "talkies.service"
# gnome_window.py's APP_ID and LIVE_PANEL_APP_ID: the window first, which may decline.
WINDOW_NAMES = ("dev.talkies.Window", "dev.talkies.LivePanel")

# The Mac's menu bar glyphs (macos_app.MENU_BAR_SYMBOLS) as files in ICON_DIR, which the
# item names as its IconThemePath. The Mac's warning sign has no twin: the permissions it warns
# about are macOS's, so the plain glyph stands in.
TRAY_ICONS = {
    "talkies": "talkies-tray",
    "talkies.live": "talkies-tray-live",
    "talkies.work": "talkies-tray-work",
    "talkies.off": "talkies-tray-off",
    "pause.circle": "talkies-tray-work",  # its bars dimmed: the microphone is off
    "record.circle": "talkies-tray-call",
}
DEFAULT_ICON = "talkies-tray"

# Key names as the dashboard writes them on Linux (web/js LINUX_KEYS): the Mac's menu says
# "Right Command" where a PC keyboard says "Right Super".
LINUX_KEY_NAMES = {
    "Control_L": "Ctrl",
    "Control_R": "Right Ctrl",
    "Alt_L": "Alt",
    "Alt_R": "Right Alt",
    "Super_L": "Super",
    "Super_R": "Right Super",
    "Shift_L": "Shift",
    "Shift_R": "Right Shift",
    "Caps_Lock": "Caps Lock",
    "Hyper_L": "Hyper",
    "Escape": "Esc",
    "space": "Space",
}
LINUX_DEFAULT_HOLD_KEY = "Control_R"  # config.DEFAULT_HOLD_KEY off a Mac
# The Copilot key on Linux laptops arrives as Super + Shift + a spare keysym; it is one key, so
# it is named as one (web/js describeBinding).
COPILOT_PARTS = {"XF86TouchpadOff", "F23", "XF86Copilot", "XF86Assistant"}

# Menu actions (the Mac controller's selectors) that are one daemon request each.
REQUESTS = {
    "cancelEditing:": {"command": "cancel_edit"},
    "pasteLast:": {"command": "paste_last"},
    "copyLast:": {"command": "copy_last"},
    "pasteContext:": {"command": "paste_context"},
    "commandMode:": command_key.START,
}
# What a recording begins and ends with: the item carries its request, settled when it was drawn.
DRAWN = {"primary:", "togglePause:", "cancelRecording:", "toggleNote:", "toggleMeeting:"}
# Actions that open the Talkies window, and on which page (None: the page it was on). Show
# Live Panel's "live" is the live panel instead (gnome_window.py --live-panel), which it shows
# or, when it is open, closes; "live:show" only shows it (a meeting starting).
WINDOW_PAGES = {
    "openWindow:": None,
    "openShortcuts:": "shortcuts",
    "openSettings:": "settings",
    "toggleLivePanel:": "live",
}
LIVE_PANEL_PAGES = {"live": "toggle", "live:show": "show"}


# --- the menu, from the Mac's -------------------------------------------------------------------


def linux_key_label(binding: str | None) -> str:
    def name(part: str) -> str:
        if len(part) == 1 and part.islower():
            return part.upper()  # as on the keycap
        return LINUX_KEY_NAMES.get(part) or part.removeprefix("XF86").replace("_", " ")

    parts = [part for part in (binding or LINUX_DEFAULT_HOLD_KEY).split("+") if part]
    held = {part.removesuffix("_L").removesuffix("_R") for part in parts[:-1]}
    if parts[-1] in COPILOT_PARTS and held <= {"Super", "Shift"}:
        return "the Copilot key"
    return " + ".join(name(part) for part in parts)


def linux_hold_hint(binding: str | None) -> str:
    return f"Hold {linux_key_label(binding)} to dictate, double-tap for hands-free"


def linux_text(text: str, binding: str | None) -> str:
    """``text`` from the Mac's menu with the hold key named as on a PC keyboard."""

    mac = key_label(binding)
    return text.replace(mac, linux_key_label(binding)) if mac in text else text


def linux_menu_items(
    state: MenuState, status: dict[str, Any], *, last_error: str | None = None
) -> list[MenuItem]:
    """The Mac's menu (macos_app.menu_items) as Linux shows it.

    Linux has no permissions for Talkies to ask for, and the systemd unit starts the icon at
    login, so neither of those sections appears; the hold key is named as on a PC keyboard.
    """

    binding = status.get("hold_key")
    mac_hint = hold_hint(binding)
    items = menu_items(state, status, microphone="unknown", last_error=last_error)
    return [
        MenuItem(linux_hold_hint(binding), enabled=False) if item.title == mac_hint else item
        for item in items
    ]


def tray_icon(state: MenuState) -> str:
    return TRAY_ICONS.get(state.icon, DEFAULT_ICON)


def header_label(state: MenuState) -> str:
    return f"{state.title}  {state.elapsed}" if state.elapsed else state.title


# --- dbusmenu: the items as numbered nodes ------------------------------------------------------

Props = dict[str, tuple[str, Any]]  # property name: (D-Bus signature, value)
ROOT_PROPS: Props = {"children-display": ("s", "submenu")}


@dataclass
class MenuNode:
    id: int
    props: Props
    children: list[MenuNode] = field(default_factory=list)
    item: MenuItem | None = None

    def shape(self) -> tuple[Any, ...]:
        """What makes the layout: ids, kinds and which properties each has. A change here is
        a LayoutUpdated; a change of values alone is an ItemsPropertiesUpdated."""

        return (self.id, tuple(sorted(self.props)), tuple(c.shape() for c in self.children))


def item_label(item: MenuItem) -> str:
    label = f"{item.title}  {item.trailing}" if item.trailing else item.title
    return label.replace("_", "__")  # dbusmenu takes a single underscore as a mnemonic


def item_props(item: MenuItem) -> Props:
    if item.separator:
        return {"type": ("s", "separator")}
    props: Props = {"label": ("s", item_label(item)), "enabled": ("b", bool(item.enabled))}
    if item.checked is not None:
        props["toggle-type"] = ("s", "checkmark")
        props["toggle-state"] = ("i", 1 if item.checked else 0)
    if item.submenu:
        props["children-display"] = ("s", "submenu")
    return props


class MenuIds:
    """The items' ids. An item keeps its id for as long as the menu has it, and an id is never
    given to another: a host's Event names the item by its id alone, and may come a moment after
    the menu has changed. "Pause Recording" would otherwise do what has taken its place."""

    def __init__(self) -> None:
        self._next = itertools.count(1)
        self._known: dict[tuple[Any, ...], int] = {}  # what an item does and where, to its id

    def build(self, items: list[MenuItem]) -> MenuNode:
        """The menu as dbusmenu nodes."""

        known: dict[tuple[Any, ...], int] = {}

        def nodes(items: tuple[MenuItem, ...] | list[MenuItem], parent: int) -> list[MenuNode]:
            made = []
            for item in items:
                # One that does nothing when clicked may change its words, as a download's percent.
                does = (item.action, item.represented, item.title) if item.action else ()
                key = next(k for n in itertools.count() if (k := (parent, does, n)) not in known)
                known[key] = self._known[key] if key in self._known else next(self._next)
                node = MenuNode(known[key], item_props(item), item=item)
                node.children = nodes(item.submenu, node.id)
                made.append(node)
            return made

        root = MenuNode(0, dict(ROOT_PROPS), nodes(items, 0))
        self._known = known
        return root


def index_nodes(root: MenuNode) -> dict[int, MenuNode]:
    nodes = {root.id: root}
    for child in root.children:
        nodes.update(index_nodes(child))
    return nodes


class MenuModel:
    """The menu the host was last given, and its revision."""

    def __init__(self) -> None:
        self.revision = 1
        self.root = MenuNode(0, dict(ROOT_PROPS))
        self.nodes = {0: self.root}
        self.ids = MenuIds()

    def update(self, items: list[MenuItem]) -> tuple[bool, list[tuple[int, Props]]]:
        """Take the new items: (whether the layout changed, the properties that changed)."""

        root = self.ids.build(items)
        nodes = index_nodes(root)
        if root.shape() != self.root.shape():
            self.root, self.nodes = root, nodes
            self.revision += 1
            return True, []
        changed: list[tuple[int, Props]] = []
        for node_id, node in nodes.items():
            old = self.nodes[node_id].props
            diff = {key: value for key, value in node.props.items() if old.get(key) != value}
            if diff:
                changed.append((node_id, diff))
        self.root, self.nodes = root, nodes
        return False, changed

    def layout(self, node_id: int, depth: int, names: list[str], variant: Callable) -> Any:
        """GetLayout's ``(ia{sv}av)`` for a node, ``depth`` levels down (-1: all)."""

        node = self.nodes.get(node_id)
        if node is None:
            return None
        children = []
        if depth != 0:
            children = [
                variant("(ia{sv}av)", self.layout(child.id, depth - 1, names, variant))
                for child in node.children
            ]
        return (node.id, self.properties(node, names, variant), children)

    def properties(self, node: MenuNode, names: list[str], variant: Callable) -> dict[str, Any]:
        return {
            key: variant(signature, value)
            for key, (signature, value) in node.props.items()
            if not names or key in names
        }


# --- the interfaces -----------------------------------------------------------------------------

ITEM_XML = f"""<node><interface name="{ITEM_INTERFACE}">
  <property name="Category" type="s" access="read"/>
  <property name="Id" type="s" access="read"/>
  <property name="Title" type="s" access="read"/>
  <property name="Status" type="s" access="read"/>
  <property name="WindowId" type="i" access="read"/>
  <property name="IconThemePath" type="s" access="read"/>
  <property name="IconName" type="s" access="read"/>
  <property name="IconPixmap" type="a(iiay)" access="read"/>
  <property name="IconAccessibleDesc" type="s" access="read"/>
  <property name="OverlayIconName" type="s" access="read"/>
  <property name="OverlayIconPixmap" type="a(iiay)" access="read"/>
  <property name="AttentionIconName" type="s" access="read"/>
  <property name="AttentionIconPixmap" type="a(iiay)" access="read"/>
  <property name="AttentionMovieName" type="s" access="read"/>
  <property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
  <property name="ItemIsMenu" type="b" access="read"/>
  <property name="Menu" type="o" access="read"/>
  <method name="ContextMenu"><arg name="x" type="i"/><arg name="y" type="i"/></method>
  <method name="Activate"><arg name="x" type="i"/><arg name="y" type="i"/></method>
  <method name="SecondaryActivate"><arg name="x" type="i"/><arg name="y" type="i"/></method>
  <method name="Scroll"><arg name="delta" type="i"/><arg name="orientation" type="s"/></method>
  <signal name="NewTitle"/>
  <signal name="NewIcon"/>
  <signal name="NewAttentionIcon"/>
  <signal name="NewOverlayIcon"/>
  <signal name="NewToolTip"/>
  <signal name="NewStatus"><arg name="status" type="s"/></signal>
</interface></node>"""

MENU_XML = f"""<node><interface name="{MENU_INTERFACE}">
  <property name="Version" type="u" access="read"/>
  <property name="TextDirection" type="s" access="read"/>
  <property name="Status" type="s" access="read"/>
  <property name="IconThemePath" type="as" access="read"/>
  <method name="GetLayout">
    <arg name="parentId" type="i" direction="in"/>
    <arg name="recursionDepth" type="i" direction="in"/>
    <arg name="propertyNames" type="as" direction="in"/>
    <arg name="revision" type="u" direction="out"/>
    <arg name="layout" type="(ia{{sv}}av)" direction="out"/>
  </method>
  <method name="GetGroupProperties">
    <arg name="ids" type="ai" direction="in"/>
    <arg name="propertyNames" type="as" direction="in"/>
    <arg name="properties" type="a(ia{{sv}})" direction="out"/>
  </method>
  <method name="GetProperty">
    <arg name="id" type="i" direction="in"/>
    <arg name="name" type="s" direction="in"/>
    <arg name="value" type="v" direction="out"/>
  </method>
  <method name="Event">
    <arg name="id" type="i" direction="in"/>
    <arg name="eventId" type="s" direction="in"/>
    <arg name="data" type="v" direction="in"/>
    <arg name="timestamp" type="u" direction="in"/>
  </method>
  <method name="EventGroup">
    <arg name="events" type="a(isvu)" direction="in"/>
    <arg name="idErrors" type="ai" direction="out"/>
  </method>
  <method name="AboutToShow">
    <arg name="id" type="i" direction="in"/>
    <arg name="needUpdate" type="b" direction="out"/>
  </method>
  <method name="AboutToShowGroup">
    <arg name="ids" type="ai" direction="in"/>
    <arg name="updatesNeeded" type="ai" direction="out"/>
    <arg name="idErrors" type="ai" direction="out"/>
  </method>
  <signal name="ItemsPropertiesUpdated">
    <arg name="updatedProps" type="a(ia{{sv}})"/>
    <arg name="removedProps" type="a(ias)"/>
  </signal>
  <signal name="LayoutUpdated"><arg name="revision" type="u"/><arg name="parent" type="i"/></signal>
  <signal name="ItemActivationRequested">
    <arg name="id" type="i"/><arg name="timestamp" type="u"/>
  </signal>
</interface></node>"""


def item_name(pid: int | None = None) -> str:
    """The name the item is registered under: a new one for each process, as KDE's own items
    do. The watcher drops an item when its name leaves the bus, and keeps one entry per name:
    under a fixed name, a restarted icon registered while the watcher still held the old
    process's entry, which the watcher then dropped, and the icon was gone until the next
    login."""

    return f"org.kde.StatusNotifierItem-{os.getpid() if pid is None else pid}-1"


class NoSupervisor:
    """AppCore's daemon supervisor on Linux, where systemd supervises the daemon instead."""

    alive = False

    def tick(self, daemon_reachable: bool) -> bool:
        return False

    def stop(self, timeout: float = 5.0) -> None:
        pass


def send(message: dict[str, Any], *, autostart: bool = False, timeout: float = 900) -> dict:
    """AppCore's request: straight to the socket. The icon never starts the daemon by itself:
    quitting from its menu must leave the daemon stopped."""

    return client.request(message, timeout=timeout)


class TrayIcon:
    """The StatusNotifierItem and its dbusmenu on ``connection``.

    ``variant(signature, value)`` makes a GLib.Variant and ``interface(xml)`` a
    Gio.DBusInterfaceInfo; the tests give fakes of both, and of the connection, so they never
    need a session bus. ``open_window(page)`` and ``quit_app()`` do what the menu's Open
    Talkies… and Quit Talkies do.
    """

    def __init__(
        self,
        connection: Any,
        core: AppCore,
        *,
        variant: Callable[[str, Any], Any],
        interface: Callable[[str], Any],
        open_window: Callable[[str | None], None],
        quit_app: Callable[[], None],
        bus_name: str | None = None,
        icon_dir: Path = ICON_DIR,
    ) -> None:
        self.connection = connection
        self.core = core
        self.variant = variant
        self.interface = interface
        self.open_window = open_window
        self.quit_app = quit_app
        self.bus_name = bus_name or item_name()
        self.icon_dir = icon_dir
        self.menu = MenuModel()
        self.icon = "talkies-tray-off"
        self.description = "Talkies"
        self.tooltip = ""
        self.exported = False
        self.visible = False  # a watcher is showing the item: worth polling for
        self._poll: threading.Thread | None = None
        self.meeting: str | None = None  # the meeting the last status had (meeting_started)

    # ---- on the bus -----------------------------------------------------------------------------

    def export(self) -> None:
        self.connection.register_object(
            ITEM_PATH, self.interface(ITEM_XML), self._item_call, self._item_get, None
        )
        self.connection.register_object(
            MENU_PATH, self.interface(MENU_XML), self._menu_call, self._menu_get, None
        )
        self.exported = True

    def watcher_appeared(self, *_args: Any) -> None:
        """A StatusNotifierWatcher is on the bus, at login or after GNOME Shell restarted: ask it
        to show the item. It forgets the item when this process leaves the bus."""

        self.visible = True
        self.connection.call(
            WATCHER_NAME,
            WATCHER_PATH,
            WATCHER_NAME,
            "RegisterStatusNotifierItem",
            self.variant("(s)", (self.bus_name,)),
            None,
            0,
            -1,
            None,
            self._registered,
        )

    def watcher_vanished(self, *_args: Any) -> None:
        self.visible = False

    def _registered(self, connection: Any, result: Any, *_args: Any) -> None:
        try:
            connection.call_finish(result)
        except Exception as exc:  # a GLib.Error from the watcher
            LOG.warning("The top bar did not take Talkies' icon: %s", exc)
        else:
            LOG.info("Talkies' icon is in the top bar")

    def emit(self, path: str, interface: str, name: str, signature: str | None, args: Any) -> None:
        parameters = self.variant(signature, args) if signature else None
        self.connection.emit_signal(None, path, interface, name, parameters)

    # ---- state ----------------------------------------------------------------------------------

    def tick(self) -> bool:
        """Every POLL_SECONDS on the main loop: ask the daemon for its status in the background
        (it can take seconds to answer while it transcribes), and show the last answer."""

        try:
            if self.visible and (self._poll is None or not self._poll.is_alive()):
                self._poll = threading.Thread(
                    target=self._poll_once, name="talkies-tray-poll", daemon=True
                )
                self._poll.start()
            self.refresh()
            self.follow_meetings()
        except Exception:
            LOG.exception("Refreshing the top-bar icon failed")
        return True  # keep the timer

    def follow_meetings(self) -> None:
        """A meeting has started and Settings says to open the live panel: it opens, once for
        each meeting (and stays open if it already was)."""

        status = self.core.last_good_status
        if opens_live_panel(self.meeting, status):
            self.open_window("live:show")
        self.meeting = meeting_started(status)

    def _poll_once(self) -> None:
        try:
            self.core.poll_once()
        except Exception:
            LOG.exception("Status poll failed")

    def refresh(self) -> bool:
        """Show the latest status: the icon, its tooltip and the menu. True when the menu's
        layout changed."""

        if self.core.late:
            return False
        state = self.core.state()
        status = self.core.last_good_status
        binding = status.get("hold_key")
        icon = tray_icon(state)
        description = header_label(state)
        tooltip = linux_text(state.tooltip or state.title, binding)
        if self.core.last_error:
            tooltip = f"{tooltip}\nLast error: {self.core.last_error}"
        changed: dict[str, tuple[str, Any]] = {}
        if icon != self.icon:
            self.icon = icon
            changed["IconName"] = self.item_properties()["IconName"]
            if self.exported:
                self.emit(ITEM_PATH, ITEM_INTERFACE, "NewIcon", None, None)
        if (description, tooltip) != (self.description, self.tooltip):
            self.description, self.tooltip = description, tooltip
            properties = self.item_properties()
            changed["IconAccessibleDesc"] = properties["IconAccessibleDesc"]
            changed["ToolTip"] = properties["ToolTip"]
            if self.exported:
                self.emit(ITEM_PATH, ITEM_INTERFACE, "NewToolTip", None, None)
        if changed and self.exported:
            # Hosts that cache the item's properties (GDBusProxy) refresh from this.
            values = {key: self.variant(*pair) for key, pair in changed.items()}
            self.emit(
                ITEM_PATH,
                PROPERTIES_INTERFACE,
                "PropertiesChanged",
                "(sa{sv}as)",
                (ITEM_INTERFACE, values, []),
            )
        layout, props = self.menu.update(
            linux_menu_items(state, status, last_error=self.core.last_error)
        )
        if self.exported and layout:
            self.emit(MENU_PATH, MENU_INTERFACE, "LayoutUpdated", "(ui)", (self.menu.revision, 0))
        elif self.exported and props:
            updated = [
                (node_id, {key: self.variant(*pair) for key, pair in values.items()})
                for node_id, values in props
            ]
            self.emit(
                MENU_PATH,
                MENU_INTERFACE,
                "ItemsPropertiesUpdated",
                "(a(ia{sv})a(ias))",
                (updated, []),
            )
        return layout

    def item_properties(self) -> Props:
        no_pixmap: tuple[str, Any] = ("a(iiay)", [])
        return {
            "Category": ("s", "ApplicationStatus"),
            "Id": ("s", "talkies"),
            "Title": ("s", "Talkies"),
            "Status": ("s", "Active"),
            "WindowId": ("i", 0),
            "IconThemePath": ("s", str(self.icon_dir)),
            "IconName": ("s", self.icon),
            "IconPixmap": no_pixmap,
            # What a screen reader says for the icon: the menu's first line, as on the Mac.
            "IconAccessibleDesc": ("s", self.description),
            "OverlayIconName": ("s", ""),
            "OverlayIconPixmap": no_pixmap,
            "AttentionIconName": ("s", ""),
            "AttentionIconPixmap": no_pixmap,
            "AttentionMovieName": ("s", ""),
            "ToolTip": ("(sa(iiay)ss)", ("", [], self.description, self.tooltip)),
            "ItemIsMenu": ("b", True),  # a click opens the menu, as on the Mac
            "Menu": ("o", MENU_PATH),
        }

    # ---- what the menu does ---------------------------------------------------------------------

    def perform(self, item: MenuItem) -> None:
        action = item.action
        if action in DRAWN:
            if request := drawn_request(item.represented):
                self.core.dispatch(request)
        elif action == "pasteSaid:":
            self.core.dispatch(menu_rows.paste_request(item.represented))
        elif action == "goToAgent:":
            self.core.dispatch(menu_rows.agent_request(item.represented))
        elif action == "joinNext:":
            self.core.dispatch(menu_rows.join_request(item.represented))
        elif action in REQUESTS:
            self.core.dispatch(dict(REQUESTS[action]))
        elif action == "runTransform:" and item.represented:
            self.core.dispatch(
                {"command": "transform", "name": item.represented, "background": True}
            )
        elif action == "askAssistant:" and item.represented:
            assistant, preset = item.represented.split(":", 1)
            self.core.dispatch({"command": "ask", "assistant": assistant, "preset": preset})
        elif action == "downloadModel:":
            self.core.dispatch({"command": "download_model"})
            self.open_window("home")
        elif action == "checkUpdates:":
            self.core.dispatch(dict(CHECK_FOR_UPDATES))
            self.open_window("settings")
        elif action in WINDOW_PAGES:
            self.open_window(WINDOW_PAGES[action])
        elif action == "quit:":
            self.quit_app()
        elif action not in {None, "noop:"}:
            LOG.warning("No Linux action for the menu's %s", action)

    def clicked(self, node_id: int) -> bool:
        node = self.menu.nodes.get(node_id)
        if node is None or node.item is None:
            return False
        if node.item.enabled and not node.item.submenu:
            self.perform(node.item)
        return True

    # ---- D-Bus method calls and properties ------------------------------------------------------

    def _item_call(
        self,
        _connection: Any,
        _sender: str,
        _path: str,
        _interface: str,
        method: str,
        _parameters: Any,
        invocation: Any,
    ) -> None:
        if method == "Activate":
            # Hosts that ignore ItemIsMenu open the window on a plain click.
            self.open_window(None)
        invocation.return_value(None)

    def _item_get(self, _connection: Any, _sender: str, _path: str, _iface: str, name: str) -> Any:
        pair = self.item_properties().get(name)
        return self.variant(*pair) if pair else None

    def _menu_get(self, _connection: Any, _sender: str, _path: str, _iface: str, name: str) -> Any:
        values: Props = {
            "Version": ("u", 3),
            "TextDirection": ("s", "ltr"),
            "Status": ("s", "normal"),
            "IconThemePath": ("as", [str(self.icon_dir)]),
        }
        pair = values.get(name)
        return self.variant(*pair) if pair else None

    def _menu_call(
        self,
        _connection: Any,
        _sender: str,
        _path: str,
        _interface: str,
        method: str,
        parameters: Any,
        invocation: Any,
    ) -> None:
        try:
            self._answer(method, parameters.unpack(), invocation)
        except Exception as exc:
            LOG.exception("dbusmenu %s failed", method)
            invocation.return_dbus_error("org.freedesktop.DBus.Error.Failed", str(exc))

    def _answer(self, method: str, args: tuple, invocation: Any) -> None:
        variant = self.variant
        if method == "GetLayout":
            parent, depth, names = args
            layout = self.menu.layout(parent, depth, list(names), variant)
            if layout is None:
                invocation.return_dbus_error(
                    "org.freedesktop.DBus.Error.InvalidArgs", f"No menu item {parent}"
                )
                return
            invocation.return_value(variant("(u(ia{sv}av))", (self.menu.revision, layout)))
        elif method == "GetGroupProperties":
            ids, names = args
            wanted = [self.menu.nodes[i] for i in ids if i in self.menu.nodes] if ids else []
            if not ids:
                wanted = list(self.menu.nodes.values())
            found = [(node.id, self.menu.properties(node, list(names), variant)) for node in wanted]
            invocation.return_value(variant("(a(ia{sv}))", (found,)))
        elif method == "GetProperty":
            node_id, name = args
            node = self.menu.nodes.get(node_id)
            if node is None or name not in node.props:
                invocation.return_dbus_error(
                    "org.freedesktop.DBus.Error.InvalidArgs", f"No {name} on item {node_id}"
                )
                return
            invocation.return_value(variant("(v)", (variant(*node.props[name]),)))
        elif method == "Event":
            node_id, event, _data, _timestamp = args
            if event == "clicked":
                self.clicked(node_id)
            invocation.return_value(None)
        elif method == "EventGroup":
            (events,) = args
            errors = [
                node_id
                for node_id, event, _data, _timestamp in events
                if event == "clicked" and not self.clicked(node_id)
            ]
            invocation.return_value(variant("(ai)", (errors,)))
        elif method == "AboutToShow":
            # The menu is opening: show it as it is now, not as it was at the last tick.
            self.core.look_now()
            invocation.return_value(variant("(b)", (self.refresh(),)))
        elif method == "AboutToShowGroup":
            (ids,) = args
            self.core.look_now()
            changed = self.refresh()
            invocation.return_value(variant("(aiai)", (list(ids) if changed else [], [])))
        else:
            invocation.return_dbus_error(
                "org.freedesktop.DBus.Error.UnknownMethod", f"No method {method}"
            )


# --- running it ---------------------------------------------------------------------------------


def window_command(talkies: list[str], page: str | None = None) -> list[str]:
    """``talkies dashboard``, as the app grid entry runs it: it opens the Talkies window (or a
    browser where the window can't open) and starts the daemon when it isn't running. The
    live panel's pages (LIVE_PANEL_PAGES) open the live panel instead."""

    if page in LIVE_PANEL_PAGES:
        return [*talkies, "dashboard", "--live-panel", LIVE_PANEL_PAGES[page]]
    return [*talkies, "dashboard", *(["--page", page] if page else [])]


def spawn(command: list[str]) -> None:
    try:
        subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError as exc:
        LOG.warning("Could not run %s: %s", command[0], exc)


def stop_daemon() -> None:
    """Quit Talkies, as Quit does on the Mac: the daemon too, until the next login."""

    try:
        subprocess.run(["systemctl", "--user", "stop", SERVICE], check=False, timeout=60)
    except (OSError, subprocess.SubprocessError) as exc:
        LOG.warning("Could not stop %s: %s", SERVICE, exc)


# The question before a quit that would cut something short: a program of its own, as the icon
# has no windows. GTK 4 or 3, whichever this Python has. It ends with 0 for Quit Anyway alone.
ASK_TO_QUIT = """
import sys
import gi
for version in ("4.0", "3.0"):
    try:
        gi.require_version("Gtk", version)
        break
    except ValueError:
        pass
from gi.repository import GLib, Gtk
if not (Gtk.init_check() if version == "4.0" else Gtk.init_check([])[0]):
    sys.exit(3)
loop, answer = GLib.MainLoop(), [1]
dialog = Gtk.MessageDialog(text="Quit Talkies now?", secondary_text=sys.argv[1])
dialog.set_title("Talkies")
dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
dialog.add_button("Quit Anyway", Gtk.ResponseType.ACCEPT)
dialog.set_default_response(Gtk.ResponseType.CANCEL)
def chosen(_dialog, response):
    answer[0] = 0 if response == Gtk.ResponseType.ACCEPT else 1
    loop.quit()
dialog.connect("response", chosen)
dialog.present()
loop.run()
sys.exit(answer[0])
"""
CANT_ASK = 3


def ask_to_quit(cut: list[str], *, unasked: bool = True) -> bool:
    """Whether to quit all the same, though it would cut short what ``cut`` says; ``unasked``
    where nobody can be asked."""

    command = [sys.executable, "-I", "-c", ASK_TO_QUIT, "\n\n".join(cut)]
    try:
        done = subprocess.run(command, check=False, stdin=subprocess.DEVNULL, capture_output=True)
    except OSError as exc:
        LOG.warning("Couldn't ask before quitting: %s", exc)
        return unasked
    if b"Traceback" in done.stderr or done.returncode == CANT_ASK:
        # No GTK, or no screen for it. Not quitting would leave no way to quit from here at all.
        LOG.warning("Couldn't ask before quitting: %s", done.stderr.decode(errors="replace")[-500:])
        return unasked
    return done.returncode == 0


def close_windows(
    owner: Callable[[str], int | None],
    *,
    kill: Callable[[int, int], None] = os.kill,
    seconds: float = WINDOW_SECONDS,
) -> str:
    """Ask the Talkies window to close, and then the live panel, as macos_window.quit_running:
    "none", "quit", or "busy" for a window that stays, as it holds typing not saved (and says so
    itself: gnome_window.py's terminate). ``owner(name)``: the process that has a name on the
    session bus."""

    found = "none"
    for name in WINDOW_NAMES:
        if (pid := owner(name)) is None:
            continue
        found = "quit"
        with contextlib.suppress(ProcessLookupError):
            kill(pid, signal.SIGTERM)
        until = time.monotonic() + seconds
        while owner(name) == pid:
            if time.monotonic() >= until:
                return "busy"
            time.sleep(0.1)
    return found


def stay_open(
    owner: Callable[[str], int | None],
    show: Callable[[], None],
    *,
    kill: Callable[[int, int], None] = os.kill,
) -> bool:
    """Show the window that didn't close, and say so. Whether to quit all the same: then it is
    ended, whatever it holds."""

    show()
    said = "Its window didn’t close. It may have changes that aren’t saved: quitting loses them."
    if not ask_to_quit([said], unasked=False):
        return False
    for name in WINDOW_NAMES:
        if (pid := owner(name)) is not None:
            with contextlib.suppress(ProcessLookupError):
                kill(pid, signal.SIGKILL)
    return True


def bus_owner(connection: Any, variant: Callable) -> Callable[[str], int | None]:
    """The process that has a name on the bus, by that name; None when nobody has it."""

    def owner(name: str) -> int | None:
        try:
            reply = connection.call_sync(
                "org.freedesktop.DBus",
                "/org/freedesktop/DBus",
                "org.freedesktop.DBus",
                "GetConnectionUnixProcessID",
                variant("(s)", (name,)),
                None,
                0,
                1000,
                None,
            )
        except Exception:  # a GLib.Error: the name has no owner
            return None
        return int(reply.unpack()[0])

    return owner


def tray_command(python: str, talkies: list[str]) -> list[str]:
    return [python, "-I", str(Path(__file__).resolve()), "--", *talkies]


def launch(talkies: list[str], *, env: dict[str, str] | None = None) -> int:
    """``talkies tray``: run the icon here when this Python has PyGObject, else under the system
    Python, in place of this process (so systemd watches the icon itself)."""

    if importlib.util.find_spec("gi") is not None:
        return main(["--", *talkies])
    env = os.environ if env is None else env
    python = env.get("TALKIES_GNOME_PYTHON") or SYSTEM_PYTHON
    if not os.path.exists(python):
        # Exit cleanly: systemd would otherwise restart it every few seconds, to no end.
        print("talkies: the top-bar icon needs python3-gi (PyGObject)", file=sys.stderr)
        return 0
    os.execv(python, tray_command(python, talkies))
    return 0  # not reached


def own_name(connection: Any, variant: Callable, name: str = BUS_NAME) -> bool:
    """Take ``name`` on the bus; False when another copy of the icon already has it."""

    reply = connection.call_sync(
        "org.freedesktop.DBus",
        "/org/freedesktop/DBus",
        "org.freedesktop.DBus",
        "RequestName",
        variant("(su)", (name, 4)),  # 4: DBUS_NAME_FLAG_DO_NOT_QUEUE
        None,
        0,
        -1,
        None,
    )
    return reply.unpack()[0] in {1, 4}  # the primary owner, or already it


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    talkies = args[args.index("--") + 1 :] if "--" in args else []
    talkies = talkies or ["talkies"]
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    try:
        import gi

        gi.require_version("Gio", "2.0")
        from gi.repository import Gio, GLib
    except (ImportError, ValueError) as exc:
        LOG.warning("No top-bar icon: this Python has no PyGObject (%s)", exc)
        return 0
    try:
        connection = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    except GLib.Error as exc:
        LOG.warning("No top-bar icon: no session bus (%s)", exc.message)
        return 0
    if not own_name(connection, GLib.Variant):
        LOG.info("Talkies' icon is already in the top bar")
        return 0
    name = item_name()
    own_name(connection, GLib.Variant, name)

    loop = GLib.MainLoop()

    core = AppCore(NoSupervisor(), request=send)  # type: ignore[arg-type]
    asking = threading.Lock()

    def leave() -> None:
        stop_daemon()
        GLib.idle_add(loop.quit)

    def quit_app() -> None:
        def work() -> None:
            if not asking.acquire(blocking=False):
                return  # Quit picked again, with the question still up
            try:
                owner = bus_owner(connection, GLib.Variant)
                quit_by_user(
                    cut_short=core.cut_short,
                    ask=ask_to_quit,
                    close_window=lambda: close_windows(owner),
                    stay=lambda: stay_open(owner, lambda: spawn(window_command(talkies))),
                    leave=leave,
                )
            except Exception:
                LOG.exception("Quitting failed")
            finally:
                asking.release()

        threading.Thread(target=work, name="talkies-tray-quit", daemon=True).start()

    tray = TrayIcon(
        connection,
        core,
        variant=GLib.Variant,
        interface=lambda xml: Gio.DBusNodeInfo.new_for_xml(xml).interfaces[0],
        open_window=lambda page: spawn(window_command(talkies, page)),
        quit_app=quit_app,
        bus_name=name,
    )
    _poll_quietly(core)
    tray.refresh()
    tray.export()
    Gio.bus_watch_name_on_connection(
        connection,
        WATCHER_NAME,
        Gio.BusNameWatcherFlags.NONE,
        tray.watcher_appeared,
        tray.watcher_vanished,
    )
    # The icon can also be launched directly or by an older unit. Never send a stop
    # command to a replacement daemon when retiring a stale icon.
    seen_engine = one_service.held() is True

    def tick() -> bool:
        nonlocal seen_engine
        held = one_service.held()
        if seen_engine and held is False:
            loop.quit()
            return False
        seen_engine = seen_engine or held is True
        return tray.tick()

    GLib.timeout_add(int(POLL_SECONDS * 1000), tick)
    for signum in (signal.SIGTERM, signal.SIGINT):
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signum, loop.quit)
    loop.run()
    return 0


def _poll_quietly(core: AppCore) -> None:
    try:
        core.poll_once()
    except Exception:
        LOG.exception("Status poll failed")
