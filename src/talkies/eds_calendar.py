"""GNOME Calendar's events from Evolution Data Server, printed as JSON (run by calendars.py).

    /usr/bin/python3 -I eds_calendar.py FROM TO     (ISO 8601 times)

Runs under the system Python, which has PyGObject, and imports nothing from Talkies: the
daemon's own Python has no PyGObject. It needs no ECal or EDataServer typelibs either (Ubuntu
doesn't install them with GNOME Calendar): it asks EDS over D-Bus, as libecal itself does. The
source registry lists the calendars (those ticked in GNOME Calendar, enabled), each is opened
read-only through the calendar factory, and its events in the window come back as iCalendar
text, recurring ones as their series (calendars.py expands them). The bus names carry a version
(Sources5, Calendar8 in EDS 3.52); the highest one the session bus can start is used.

Prints {"status": "ok", "calendars": [{"name", "objects": [VEVENT text, ...]}]}, or
{"status": "unavailable" | "error", "error": "..."}.
"""

from __future__ import annotations

import configparser
import contextlib
import json
import re
import sys
from datetime import UTC, datetime
from typing import Any

PREFIX = "org.gnome.evolution.dataserver."
SOURCE_MANAGER = "/org/gnome/evolution/dataserver/SourceManager"
CALENDAR_FACTORY = "/org/gnome/evolution/dataserver/CalendarFactory"
TIMEOUT_MS = 10_000


def newest(names: list[str], kind: str) -> str | None:
    """The highest version of ``kind`` ("Sources", "Calendar") among bus names."""

    found = []
    for name in names:
        match = re.fullmatch(re.escape(PREFIX + kind) + r"(\d+)", name)
        if match:
            found.append((int(match.group(1)), name))
    return max(found)[1] if found else None


def source_calendar(data: str) -> str | None:
    """A source's display name if it is a calendar shown in GNOME Calendar, else None.

    ``data`` is the source's key file: [Data Source] DisplayName, Enabled; [Calendar] Selected.
    """

    parser = configparser.ConfigParser(interpolation=None, strict=False)
    parser.optionxform = str  # type: ignore[assignment,method-assign]
    try:
        parser.read_string(data)
    except configparser.Error:
        return None
    if not parser.has_section("Calendar"):
        return None
    truthy = {"true", "1", "yes"}
    if parser.get("Data Source", "Enabled", fallback="true").strip().lower() not in truthy:
        return None
    if parser.get("Calendar", "Selected", fallback="true").strip().lower() not in truthy:
        return None
    return parser.get("Data Source", "DisplayName", fallback="Calendar").strip() or "Calendar"


def _data_source(data: str) -> tuple[bool, str]:
    """(enabled, parent uid) from a source's key file."""

    parser = configparser.ConfigParser(interpolation=None, strict=False)
    parser.optionxform = str  # type: ignore[assignment,method-assign]
    try:
        parser.read_string(data)
    except configparser.Error:
        return False, ""
    enabled = parser.get("Data Source", "Enabled", fallback="true").strip().lower()
    return enabled in {"true", "1", "yes"}, parser.get("Data Source", "Parent", fallback="").strip()


def ancestors_enabled(uid: str, data_by_uid: dict[str, str]) -> bool:
    """Whether every source above ``uid`` (its account, the account's collection) is enabled.

    EDS treats a calendar under a disabled account as disabled, whatever its own Enabled says.
    """

    seen = {uid}
    parent = _data_source(data_by_uid.get(uid, ""))[1]
    while parent and parent not in seen and parent in data_by_uid:
        seen.add(parent)
        enabled, parent_of_parent = _data_source(data_by_uid[parent])
        if not enabled:
            return False
        parent = parent_of_parent
    return True


def time_range(start: datetime, end: datetime) -> str:
    """EDS's query for events that occur in [start, end)."""

    def stamp(when: datetime) -> str:
        return when.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")

    return f'(occur-in-time-range? (make-time "{stamp(start)}") (make-time "{stamp(end)}"))'


def read(bus: Any, glib: Any, start: datetime, end: datetime) -> dict[str, Any]:
    def call(name: str, path: str, interface: str, method: str, args: Any = None) -> Any:
        reply = bus.call_sync(name, path, interface, method, args, None, 0, TIMEOUT_MS, None)
        return reply.unpack() if reply is not None else ()

    names = list(
        call(
            "org.freedesktop.DBus",
            "/org/freedesktop/DBus",
            "org.freedesktop.DBus",
            "ListActivatableNames",
        )[0]
    )
    names += list(
        call("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "ListNames")[
            0
        ]
    )
    sources, calendars = newest(names, "Sources"), newest(names, "Calendar")
    if not sources or not calendars:
        return {"status": "unavailable", "error": "Evolution Data Server isn’t installed"}
    managed = call(
        sources, SOURCE_MANAGER, "org.freedesktop.DBus.ObjectManager", "GetManagedObjects"
    )[0]
    data_by_uid = {
        str(source["UID"]): str(source.get("Data") or "")
        for interfaces in managed.values()
        if (source := interfaces.get(PREFIX + "Source") or {}).get("UID")
    }
    found = []
    for uid, data in data_by_uid.items():
        name = source_calendar(data)
        if name is None or not ancestors_enabled(uid, data_by_uid):
            continue
        try:
            path, bus_name = call(
                calendars,
                CALENDAR_FACTORY,
                PREFIX + "CalendarFactory",
                "OpenCalendar",
                glib.Variant("(s)", (uid,)),
            )
            call(bus_name, path, PREFIX + "Calendar", "Open")
            objects = call(
                bus_name,
                path,
                PREFIX + "Calendar",
                "GetObjectList",
                glib.Variant("(s)", (time_range(start, end),)),
            )[0]
            with contextlib.suppress(Exception):  # closing is a courtesy
                call(bus_name, path, PREFIX + "Calendar", "Close")
        except Exception as exc:  # noqa: BLE001 - one calendar offline (an account): skip it
            print(f"eds_calendar: {name}: {exc}", file=sys.stderr)
            continue
        found.append({"name": name, "objects": [str(item) for item in objects]})
    return {"status": "ok", "calendars": found}


def main(argv: list[str]) -> dict[str, Any]:
    if len(argv) != 2:
        return {"status": "error", "error": "usage: eds_calendar.py FROM TO"}
    try:
        start, end = datetime.fromisoformat(argv[0]), datetime.fromisoformat(argv[1])
    except ValueError:
        return {"status": "error", "error": "FROM and TO are ISO 8601 times"}
    try:
        import gi

        gi.require_version("Gio", "2.0")
        from gi.repository import Gio, GLib
    except (ImportError, ValueError):
        return {"status": "unavailable", "error": "The system Python has no PyGObject"}
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    except Exception as exc:  # noqa: BLE001 - no session bus (an ssh login)
        return {"status": "unavailable", "error": f"No desktop session bus: {exc}"}
    try:
        return read(bus, GLib, start, end)
    except Exception as exc:  # noqa: BLE001 - said to the caller, which shows it in Settings
        return {"status": "error", "error": str(exc)}


if __name__ == "__main__":
    print(json.dumps(main(sys.argv[1:])))
