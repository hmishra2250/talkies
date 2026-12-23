"""The part of libatspi that linux_context uses, asked of the accessibility bus directly.

libatspi opens a connection of its own to every app it meets. Until at-spi2-core 2.62 (and 2.60.7)
an app built on ATK (GTK 3, and what else loads its bridge) never lets go of one that has closed:
with libdbus 1.16 (seen on Debian 13), two or three open files stay behind in the app each time a
helper of Talkies has read the screen and gone. At 1,024 such an app hangs or dies. With libdbus
1.14 (seen on Ubuntu 24.04) the files are closed. Over the bus, which every app is connected to
anyway, no connection is opened, and nothing is left behind.

The names are libatspi's, so linux_context reads the same either way; the enumerations are its
own, which come without a connection. Runs in the helper (the system's Python, with gi).
"""

from __future__ import annotations

import os
from functools import lru_cache
from types import SimpleNamespace
from typing import Any

TIMEOUT_MS = 800  # as libatspi's: an app that hangs must not hold a dictation up
A11Y = "org.a11y.atspi."
ROOT = "/org/a11y/atspi/accessible/root"
NULL = "/org/a11y/atspi/null"
CHILDREN_AT_ONCE = 500  # more than that, and they are asked for one by one


class Bus:
    """The accessibility bus, and every element seen on it: one object each, so that the same
    element found twice is the same object, as with libatspi."""

    def __init__(self, connection: Any, variant: Any) -> None:
        self.connection = connection
        self.variant = variant  # GLib.Variant
        self.elements: dict[tuple[str, str], Element] = {}

    def call(self, name: str, path: str, method: str, signature: str = "", *values: Any) -> Any:
        """What ``method`` (with its interface) answers, unpacked; GLib.Error when it doesn't."""

        interface, _, member = method.rpartition(".")
        asked = self.variant(f"({signature})", values) if signature else None
        reply = self.connection.call_sync(
            name, path, interface, member, asked, None, 0, TIMEOUT_MS, None
        ).unpack()
        return reply[0] if len(reply) == 1 else reply

    def element(self, reference: tuple[str, str]) -> Element | None:
        name, path = reference
        if not name or path == NULL:
            return None
        return self.elements.setdefault((name, path), Element(self, name, path))


class States:
    def __init__(self, words: list[int]) -> None:
        self._bits = sum(word << (32 * index) for index, word in enumerate(words))

    def contains(self, state: Any) -> bool:
        return bool(self._bits >> int(state) & 1)


class Element:
    """An app, a window or anything in it."""

    def __init__(self, bus: Bus, name: str, path: str) -> None:
        self._bus = bus
        self.path = path
        self.app = SimpleNamespace(bus_name=name)
        self._children: list[tuple[str, str]] | None = None

    def ask(self, method: str, signature: str = "", *values: Any) -> Any:
        return self._bus.call(self.app.bus_name, self.path, f"{A11Y}{method}", signature, *values)

    def get(self, interface: str, name: str) -> Any:
        return self._bus.call(
            self.app.bus_name,
            self.path,
            "org.freedesktop.DBus.Properties.Get",
            "ss",
            f"{A11Y}{interface}",
            name,
        )

    def get_name(self) -> str:
        return str(self.get("Accessible", "Name"))

    def get_description(self) -> str:
        return str(self.get("Accessible", "Description"))

    def get_role(self) -> Any:
        return enums().Role(self.ask("Accessible.GetRole"))

    def get_state_set(self) -> States:
        return States(self.ask("Accessible.GetState"))

    def get_child_count(self) -> int:
        """How many there are. The children themselves are asked for along with it: one question
        instead of one for each."""

        self._children = None
        count = int(self.get("Accessible", "ChildCount"))
        if 0 < count <= CHILDREN_AT_ONCE:
            children = self.ask("Accessible.GetChildren")
            if len(children) == count:
                self._children = children
        return count

    def get_child_at_index(self, index: int) -> Element | None:
        if self._children is not None:
            return self._bus.element(self._children[index])
        return self._bus.element(self.ask("Accessible.GetChildAtIndex", "i", index))

    def get_process_id(self) -> int:
        bus = "org.freedesktop.DBus"
        return int(
            self._bus.call(
                bus,
                "/org/freedesktop/DBus",
                f"{bus}.GetConnectionUnixProcessID",
                "s",
                self.app.bus_name,
            )
        )

    def get_text_iface(self) -> Element | None:
        return self if f"{A11Y}Text" in self.ask("Accessible.GetInterfaces") else None


class Text:
    @staticmethod
    def get_character_count(element: Element) -> int:
        return int(element.get("Text", "CharacterCount"))

    @staticmethod
    def get_caret_offset(element: Element) -> int:
        return int(element.get("Text", "CaretOffset"))

    @staticmethod
    def get_text(element: Element, start: int, end: int) -> str:
        return str(element.ask("Text.GetText", "ii", start, end))

    @staticmethod
    def get_n_selections(element: Element) -> int:
        return int(element.ask("Text.GetNSelections"))

    @staticmethod
    def get_selection(element: Element, index: int) -> Any:
        start, end = element.ask("Text.GetSelection", "i", index)
        return SimpleNamespace(start_offset=start, end_offset=end)


class Component:
    @staticmethod
    def grab_focus(element: Element) -> bool:
        return bool(element.ask("Component.GrabFocus"))


def enums() -> Any:
    """libatspi's own enumerations. Reading them connects to nothing."""

    import gi

    gi.require_version("Atspi", "2.0")
    from gi.repository import Atspi

    return Atspi


def over(bus: Bus, state_type: Any) -> Any:
    """``bus`` under the names of libatspi's module."""

    return SimpleNamespace(
        StateType=state_type,
        Text=Text,
        Component=Component,
        get_desktop=lambda _index: bus.element((f"{A11Y}Registry", ROOT)),
    )


@lru_cache(maxsize=1)
def load() -> Any:
    """Connect to the accessibility bus, once for each helper."""

    from gi.repository import Gio, GLib

    address = os.environ.get("AT_SPI_BUS_ADDRESS")
    if not address:
        session = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        address = session.call_sync(
            "org.a11y.Bus", "/org/a11y/bus", "org.a11y.Bus", "GetAddress", None, None, 0, 2000, None
        ).unpack()[0]
    flags = Gio.DBusConnectionFlags
    connection = Gio.DBusConnection.new_for_address_sync(
        address, flags.AUTHENTICATION_CLIENT | flags.MESSAGE_BUS_CONNECTION, None, None
    )
    return over(Bus(connection, GLib.Variant), enums().StateType)
