"""The next meeting in the calendar with its brief, when it is asked for (⌘K, "next call").

Home shows the one within the hour by itself. Asked for, it is the next one within twelve hours,
which is as far as Talkies reads. Without the calendar the page says what turning it on gives, and
turns it on (next-call.js). Read on this computer, like all of the calendar (calendars.py).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from . import calendars

WITHIN = timedelta(hours=12)


def last_time(service: Any, coming: dict[str, Any]) -> dict[str, Any] | None:
    """The brief of the meeting Home shows, where "Briefs you before meetings" is off: that
    switch is about being told five minutes before. Made once for each look at the calendar."""

    held = getattr(service, "_home_brief", None)
    if held is None or held[0] is not coming:
        made = service._brief_for(coming["event"], datetime.now().astimezone())
        held = service._home_brief = (coming, made)
    return held[1]


def _next_call(service: Any, _request: dict[str, Any]) -> dict[str, Any]:
    if not service.config.behavior.calendar_names:
        return {"ok": True, "state": "off"}
    now = datetime.now().astimezone()
    try:
        coming = service.calendar.next_meetings(now, WITHIN)
    except calendars.CalendarError as exc:
        return {"ok": True, "state": exc.state, "message": str(exc)}
    # Home has it now too, not at the next look in the background, a minute away. That look
    # announces it, if it is near.
    service.check_calendar(now, announce=False)
    if not coming:
        return {"ok": True, "state": "ok", "event": None}
    event = calendars.as_meta(coming[0], source=service.calendar.source_name())
    brief = service._brief_for(event, now)
    return {
        "ok": True,
        "state": "ok",
        "event": event,
        "brief": service._shown_brief(brief) if brief else None,
    }


READS = {"/api/next-call": "next_call"}
WRITES: dict[str, tuple[str, tuple[str, ...]]] = {}
COMMANDS = {"next_call": _next_call}
