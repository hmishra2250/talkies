"""A meeting's displayed start, independent of its editable subject and History cursor."""

from __future__ import annotations

import os
import re
import stat
from datetime import datetime, timedelta, timezone, tzinfo
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .config import data_dir

_EST = timezone(timedelta(hours=-5), "EST")
_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _zone(name: str) -> tzinfo:
    return ZoneInfo(name) if name and name != "EST" else _EST


def valid_zone(name: str) -> bool:
    try:
        _zone(name)
    except (ValueError, OSError, ZoneInfoNotFoundError):
        return False
    return True


def _time(value: object) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str) and ":" in value:
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            pass
    return None


def meeting_start(row: dict[str, Any], metadata: dict[str, Any]) -> object:
    """Older live meetings were indexed at save time. Recover the offset-aware start
    from the Recorded fact in Talkies' own notes. Imports already use their source date.
    """

    start = metadata.get("meeting_started_at")
    if _time(start):
        return start
    path = Path(str(row.get("note_path") or ""))
    if not metadata.get("file") and path.parent == data_dir() / "meetings":
        try:
            # A replaced note must not make listing History follow a link or block on a pipe.
            with open(path, "rb", opener=_open_note) as note:
                header = note.read(1024)
            match = re.match(rb"# [^\n]*\n\n- Recorded: ([^\n]+)\n", header)
            if match and (recorded := _time(match[1].decode("ascii"))):
                return recorded
        except (OSError, ValueError):
            pass
    return row.get("created_at")


def _open_note(name: str, flags: int) -> int:
    fd = os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise OSError("Not a regular note")
    return fd


def _local(value: object, zone: str) -> datetime | None:
    when = _time(value)
    if when is None:
        return None
    try:
        target = _zone(zone)
    except (ValueError, OSError, ZoneInfoNotFoundError):
        target = _EST  # e.g. a setting moved to a computer without its zone data
    try:
        return when.astimezone(target)
    except (OverflowError, OSError, ValueError):
        return None


def _stamp(when: datetime) -> str:
    hour = when.hour % 12 or 12
    period = "AM" if when.hour < 12 else "PM"
    return (
        f"{_MONTHS[when.month - 1]} {when.day}, {when.year}, "
        f"{hour}:{when.minute:02d} {period} {when.tzname()}"
    )


def meeting_stamp(created_at: object, zone: str = "") -> str:
    when = _local(created_at, zone)
    return _stamp(when) if when else ""


def dated_title(subject: str, created_at: object, zone: str = "") -> str:
    stamp = meeting_stamp(created_at, zone)
    return f"{subject} · {stamp}" if stamp else subject


def for_window(start: object, zone: str) -> dict[str, str]:
    when = _local(start, zone)
    if not when:
        return {}
    return {
        "meeting_stamp": _stamp(when),
        "meeting_day": when.date().isoformat(),
        "meeting_today": datetime.now(when.tzinfo).date().isoformat(),
    }
