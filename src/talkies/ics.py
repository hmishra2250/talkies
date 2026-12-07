"""A small iCalendar (RFC 5545) reader: the events in a window of time, recurring ones expanded.

Standard library only. It reads what calendar apps publish (a Google Calendar "secret address in
iCal format", an Outlook or Fastmail .ics link, a file exported from any calendar app, and the
VEVENTs GNOME's Evolution Data Server hands out) well enough to name a meeting and list who was
invited. It is a reader for that, not a full implementation:

- Times: UTC ("Z"), floating (this computer's time zone), and TZID. A TZID is looked up as an
  IANA name ("Europe/Berlin"), then as a Windows name Outlook uses ("W. Europe Standard Time"),
  then by the IANA name at the end of a longer one ("/mozilla.org/.../America/New_York"). An
  unknown TZID with a VTIMEZONE takes that zone's standard offset, without daylight saving.
- All-day events (VALUE=DATE), DTEND or DURATION (else an hour, or a day for all-day ones).
- RRULE with FREQ DAILY, WEEKLY, MONTHLY or YEARLY, and INTERVAL, COUNT, UNTIL, BYDAY (with
  ordinals in MONTHLY and YEARLY: "2TU", "-1FR"), BYMONTHDAY, BYMONTH, BYSETPOS and WKST.
  Repeats are computed in the event's own time zone, so a weekly 10:00 meeting stays at 10:00
  across daylight saving changes. Other rule parts (BYWEEKNO, BYYEARDAY, BYHOUR, ...) and
  HOURLY or finer repeats are not expanded: such an event counts only on its first date.
- EXDATE and RDATE (dates and times, not periods), RECURRENCE-ID (a moved or changed occurrence
  replaces the one it names), and STATUS:CANCELLED (left out).
- ATTENDEE and ORGANIZER with their CN names, CUTYPE (rooms and resources are not people) and
  PARTSTAT.
"""

from __future__ import annotations

import calendar as _calendar
import contextlib
import re
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo

# A recurring event is expanded at most this many periods from its start: a daily meeting since
# 1990 is about 13,000, so this only stops a rule that never reaches the window.
MAX_PERIODS = 60_000
DESCRIPTION_CHARS = 4000

# Rule parts this reader doesn't apply: an event with one counts on its first date only, rather
# than on days the rule wouldn't pick.
UNEXPANDED = frozenset({"BYWEEKNO", "BYYEARDAY", "BYHOUR", "BYMINUTE", "BYSECOND"})

WEEKDAYS = {"MO": 0, "TU": 1, "WE": 2, "TH": 3, "FR": 4, "SA": 5, "SU": 6}

# Outlook and Exchange name time zones the Windows way. The common ones; others fall back to
# the VTIMEZONE's standard offset.
WINDOWS_ZONES = {
    "UTC": "UTC",
    "Coordinated Universal Time": "UTC",
    "GMT Standard Time": "Europe/London",
    "Greenwich Standard Time": "Atlantic/Reykjavik",
    "W. Europe Standard Time": "Europe/Berlin",
    "Romance Standard Time": "Europe/Paris",
    "Central Europe Standard Time": "Europe/Budapest",
    "Central European Standard Time": "Europe/Warsaw",
    "E. Europe Standard Time": "Europe/Chisinau",
    "FLE Standard Time": "Europe/Kiev",
    "GTB Standard Time": "Europe/Bucharest",
    "Russian Standard Time": "Europe/Moscow",
    "Israel Standard Time": "Asia/Jerusalem",
    "Arabian Standard Time": "Asia/Dubai",
    "India Standard Time": "Asia/Kolkata",
    "China Standard Time": "Asia/Shanghai",
    "Singapore Standard Time": "Asia/Singapore",
    "Tokyo Standard Time": "Asia/Tokyo",
    "Korea Standard Time": "Asia/Seoul",
    "AUS Eastern Standard Time": "Australia/Sydney",
    "New Zealand Standard Time": "Pacific/Auckland",
    "Eastern Standard Time": "America/New_York",
    "Central Standard Time": "America/Chicago",
    "Mountain Standard Time": "America/Denver",
    "US Mountain Standard Time": "America/Phoenix",
    "Pacific Standard Time": "America/Los_Angeles",
    "Alaskan Standard Time": "America/Anchorage",
    "Hawaiian Standard Time": "Pacific/Honolulu",
    "Atlantic Standard Time": "America/Halifax",
    "E. South America Standard Time": "America/Sao_Paulo",
    "SA Pacific Standard Time": "America/Bogota",
    "South Africa Standard Time": "Africa/Johannesburg",
}


@dataclass(frozen=True, slots=True)
class Attendee:
    """Someone invited to an event, as the calendar lists them."""

    name: str
    email: str = ""
    status: str = ""  # accepted, declined, tentative, needs-action ("" when not said)
    kind: str = "person"  # person, room, resource, group
    current_user: bool = False  # the user themselves (EventKit says so; an .ics file can't)

    def as_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "email": self.email,
            **({"status": self.status} if self.status else {}),
            **({"kind": self.kind} if self.kind != "person" else {}),
            **({"me": True} if self.current_user else {}),
        }


@dataclass(frozen=True, slots=True)
class Event:
    """One occurrence of a calendar event, with aware start and end times."""

    uid: str
    title: str
    start: datetime
    end: datetime
    all_day: bool = False
    location: str = ""
    url: str = ""
    description: str = ""
    attendees: tuple[Attendee, ...] = ()
    organizer: str = ""
    status: str = ""  # confirmed, tentative, cancelled
    declined: bool = False  # the user said no (known from EventKit, not from an .ics file)
    calendar: str = ""  # the calendar's name in the calendar app
    recurring: bool = False


@dataclass(slots=True)
class Component:
    name: str
    properties: list[tuple[str, dict[str, str], str]] = field(default_factory=list)
    children: list[Component] = field(default_factory=list)

    def first(self, name: str) -> tuple[dict[str, str], str] | None:
        for key, params, value in self.properties:
            if key == name:
                return params, value
        return None

    def value(self, name: str) -> str:
        found = self.first(name)
        return found[1] if found else ""

    def all(self, name: str) -> list[tuple[dict[str, str], str]]:
        return [(params, value) for key, params, value in self.properties if key == name]


# ---- reading ----------------------------------------------------------------------------------


def unfold(text: str) -> list[str]:
    """Content lines: a line starting with a space or tab continues the one before."""

    lines: list[str] = []
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if raw[:1] in {" ", "\t"} and lines:
            lines[-1] += raw[1:]
        elif raw:
            lines.append(raw)
    return lines


def parse_line(line: str) -> tuple[str, dict[str, str], str] | None:
    """NAME;PARAM=value;PARAM="quoted:value":VALUE -> (NAME, {PARAM: value}, VALUE)."""

    index, quoted, length = 0, False, len(line)
    while index < length:
        char = line[index]
        if char == '"':
            quoted = not quoted
        elif char == ":" and not quoted:
            break
        index += 1
    if index >= length:
        return None
    head, value = line[:index], line[index + 1 :]
    parts: list[str] = []
    current, quoted = "", False
    for char in head:
        if char == '"':
            quoted = not quoted
            current += char
        elif char == ";" and not quoted:
            parts.append(current)
            current = ""
        else:
            current += char
    parts.append(current)
    name = parts[0].strip().upper()
    if not name:
        return None
    params: dict[str, str] = {}
    for part in parts[1:]:
        key, _, raw = part.partition("=")
        params[key.strip().upper()] = raw.strip().strip('"')
    return name, params, value


def parse(text: str) -> list[Component]:
    """The top-level components (normally one VCALENDAR), each with its children."""

    roots: list[Component] = []
    stack: list[Component] = []
    for line in unfold(text):
        parsed = parse_line(line)
        if parsed is None:
            continue
        name, params, value = parsed
        if name == "BEGIN":
            component = Component(value.strip().upper())
            (stack[-1].children if stack else roots).append(component)
            stack.append(component)
        elif name == "END":
            # Close up to the matching BEGIN; a stray END is ignored.
            wanted = value.strip().upper()
            for depth in range(len(stack) - 1, -1, -1):
                if stack[depth].name == wanted:
                    del stack[depth:]
                    break
        elif stack:
            stack[-1].properties.append((name, params, value))
    return roots


def unescape(value: str) -> str:
    """TEXT values: \\n is a line break; \\, \\; and \\\\ stand for themselves."""

    def swap(match: re.Match[str]) -> str:
        char = match.group(1)
        return "\n" if char in "nN" else char

    return re.sub(r"\\(.)", swap, value)


def _walk(components: Iterable[Component], name: str) -> Iterator[Component]:
    for component in components:
        if component.name == name:
            yield component
        yield from _walk(component.children, name)


# ---- time ---------------------------------------------------------------------------------------


def resolve_zone(tzid: str, offsets: dict[str, tzinfo] | None = None) -> tzinfo | None:
    """The time zone a TZID names, or None to treat the time as floating (this computer's)."""

    tzid = tzid.strip().strip('"')
    if not tzid:
        return None
    names = [tzid, WINDOWS_ZONES.get(tzid, "")]
    parts = [part for part in tzid.split("/") if part]
    names += ["/".join(parts[-3:]), "/".join(parts[-2:])] if len(parts) > 1 else []
    for name in names:
        if not name or name.startswith((".", "/")):
            continue
        try:
            return ZoneInfo(name)
        except Exception:  # noqa: BLE001 - unknown, malformed, or no time zone data
            continue
    return (offsets or {}).get(tzid)


def _vtimezone_offsets(components: Iterable[Component]) -> dict[str, tzinfo]:
    """Each VTIMEZONE's standard offset, for TZIDs that aren't IANA or Windows names."""

    found: dict[str, tzinfo] = {}
    for zone in _walk(components, "VTIMEZONE"):
        tzid = zone.value("TZID").strip()
        standard = next((child for child in zone.children if child.name == "STANDARD"), None)
        source = standard or (zone.children[0] if zone.children else None)
        if not tzid or source is None:
            continue
        offset = _parse_offset(source.value("TZOFFSETTO"))
        if offset is not None:
            found[tzid] = timezone(offset, tzid)
    return found


def _parse_offset(value: str) -> timedelta | None:
    match = re.fullmatch(r"([+-])(\d\d)(\d\d)(\d\d)?", value.strip())
    if not match:
        return None
    sign = -1 if match.group(1) == "-" else 1
    hours, minutes, seconds = int(match.group(2)), int(match.group(3)), int(match.group(4) or 0)
    return sign * timedelta(hours=hours, minutes=minutes, seconds=seconds)


@dataclass(frozen=True, slots=True)
class When:
    """A DTSTART-like value: the wall clock it says, and where (None: floating; a date: all day)."""

    wall: datetime  # naive
    zone: tzinfo | None
    all_day: bool = False

    def aware(self) -> datetime:
        return localize(self.wall, self.zone)


def localize(wall: datetime, zone: tzinfo | None) -> datetime:
    """A wall-clock time in ``zone``, or in this computer's time zone when floating."""

    return wall.replace(tzinfo=zone) if zone is not None else wall.astimezone()


def parse_when(value: str, params: dict[str, str], offsets: dict[str, tzinfo]) -> When | None:
    value = value.strip()
    if params.get("VALUE", "").upper() == "DATE" or re.fullmatch(r"\d{8}", value):
        try:
            day = datetime.strptime(value[:8], "%Y%m%d")
        except ValueError:
            return None
        return When(day, None, all_day=True)
    match = re.fullmatch(r"(\d{8})T(\d{4,6})(Z?)", value)
    if not match:
        return None
    try:
        wall = datetime.strptime(match.group(1) + match.group(2).ljust(6, "0"), "%Y%m%d%H%M%S")
    except ValueError:
        return None
    if match.group(3):
        return When(wall, UTC)
    tzid = params.get("TZID", "")
    return When(wall, resolve_zone(tzid, offsets) if tzid else None)


def parse_duration(value: str) -> timedelta | None:
    """P1W, P1D, PT1H30M, -PT15M, P1DT2H ..."""

    match = re.fullmatch(
        r"([+-])?P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", value.strip()
    )
    if not match or value.strip().rstrip("T").endswith("P"):
        return None
    weeks, days, hours, minutes, seconds = (int(part or 0) for part in match.groups()[1:])
    try:
        span = timedelta(weeks=weeks, days=days, hours=hours, minutes=minutes, seconds=seconds)
    except OverflowError:
        return None
    return -span if match.group(1) == "-" else span


# ---- recurrence ---------------------------------------------------------------------------------


def parse_rule(value: str) -> dict[str, str]:
    rule: dict[str, str] = {}
    for part in value.split(";"):
        key, _, raw = part.partition("=")
        if key.strip():
            rule[key.strip().upper()] = raw.strip().upper()
    return rule


def _ints(text: str) -> list[int]:
    values = []
    for part in text.split(","):
        try:
            values.append(int(part))
        except ValueError:
            continue
    return values


def _bydays(text: str) -> list[tuple[int, int]]:
    """BYDAY=MO,-1FR,2TU -> [(0, 0), (-1, 4), (2, 1)]: (ordinal, 0 for every, weekday)."""

    days = []
    for part in text.split(","):
        match = re.fullmatch(r"([+-]?\d{1,2})?(MO|TU|WE|TH|FR|SA|SU)", part.strip())
        if match:
            days.append((int(match.group(1) or 0), WEEKDAYS[match.group(2)]))
    return days


def _month_days(year: int, month: int, rule: dict[str, str], start: datetime) -> list[date]:
    """The days of one month a MONTHLY (or YEARLY, by month) rule picks."""

    length = _calendar.monthrange(year, month)[1]
    picked: list[date] = []
    if "BYMONTHDAY" in rule:
        for day in _ints(rule["BYMONTHDAY"]):
            actual = day if day > 0 else length + day + 1
            if 1 <= actual <= length:
                picked.append(date(year, month, actual))
    if "BYDAY" in rule:
        by_day: list[date] = []
        for ordinal, weekday in _bydays(rule["BYDAY"]):
            matching = [
                date(year, month, day)
                for day in range(1, length + 1)
                if date(year, month, day).weekday() == weekday
            ]
            if ordinal == 0:
                by_day += matching
            elif -len(matching) <= ordinal <= len(matching) and ordinal != 0:
                by_day.append(matching[ordinal - 1 if ordinal > 0 else ordinal])
        # Both given: the days that are both (BYMONTHDAY=13;BYDAY=FR is Friday the 13th).
        picked = [day for day in picked if day in by_day] if "BYMONTHDAY" in rule else by_day
    if "BYMONTHDAY" not in rule and "BYDAY" not in rule and start.day <= length:
        picked.append(date(year, month, start.day))  # a 31st skips months without one
    return sorted(set(picked))


def _set_positions(days: list[date], rule: dict[str, str]) -> list[date]:
    if "BYSETPOS" not in rule or not days:
        return days
    chosen = []
    for position in _ints(rule["BYSETPOS"]):
        if 0 < position <= len(days):
            chosen.append(days[position - 1])
        elif -len(days) <= position < 0:
            chosen.append(days[position])
    return sorted(set(chosen))


def _period_days(rule: dict[str, str], start: datetime, period: int) -> list[date] | None:
    """The days in the ``period``-th period after the start's (None: not a rule this expands)."""

    frequency = rule.get("FREQ", "")
    interval = max([1, *_ints(rule.get("INTERVAL", "1"))[:1]])
    months = {month for month in _ints(rule.get("BYMONTH", "")) if 1 <= month <= 12}
    weekdays = {weekday for _ordinal, weekday in _bydays(rule.get("BYDAY", ""))}
    first = start.date()
    if frequency == "DAILY":
        day = first + timedelta(days=period * interval)
        keep = (not weekdays or day.weekday() in weekdays) and (not months or day.month in months)
        if keep and "BYMONTHDAY" in rule:
            length = _calendar.monthrange(day.year, day.month)[1]
            wanted = {d if d > 0 else length + d + 1 for d in _ints(rule["BYMONTHDAY"])}
            keep = day.day in wanted
        return [day] if keep else []
    if frequency == "WEEKLY":
        week_start = WEEKDAYS.get(rule.get("WKST", "MO"), 0)
        monday = first - timedelta(days=(first.weekday() - week_start) % 7)
        base = monday + timedelta(weeks=period * interval)
        wanted = weekdays or {first.weekday()}
        days = [base + timedelta(days=offset) for offset in range(7)]
        picked = [day for day in days if day.weekday() in wanted]
        picked = [day for day in picked if not months or day.month in months]
        return _set_positions(picked, rule)
    if frequency == "MONTHLY":
        index = first.month - 1 + period * interval
        year, month = first.year + index // 12, index % 12 + 1
        if months and month not in months:
            return []
        return _set_positions(_month_days(year, month, rule, start), rule)
    if frequency == "YEARLY":
        year = first.year + period * interval
        if "BYWEEKNO" in rule or "BYYEARDAY" in rule:
            return None
        if not months and "BYDAY" in rule and "BYMONTHDAY" not in rule:
            return None  # BYDAY across a whole year ("20MO"): not expanded
        days: list[date] = []
        for month in sorted(months or {first.month}):
            days += _month_days(year, month, rule, start)
        return _set_positions(sorted(days), rule)
    return None


def _rule_starts(
    start: datetime, rule: dict[str, str], until: datetime | None
) -> Iterator[datetime]:
    """Wall-clock starts the rule makes, in order, from the first (always DTSTART itself)."""

    count = _ints(rule.get("COUNT", ""))
    remaining = count[0] if count else None
    yield start
    if remaining is not None:
        remaining -= 1
    if UNEXPANDED & rule.keys() or _period_days(rule, start, 0) is None:
        return  # a rule this reader doesn't expand: the first occurrence only
    for period in range(MAX_PERIODS):
        days = _period_days(rule, start, period) or []
        for day in days:
            when = datetime.combine(day, start.time())
            if when <= start:
                continue
            if until is not None and when > until:
                return
            if remaining is not None:
                if remaining <= 0:
                    return
                remaining -= 1
            yield when
        if remaining is not None and remaining <= 0:
            return


def _until(value: str, first: When, offsets: dict[str, tzinfo]) -> datetime | None:
    """UNTIL, as a wall-clock time in the event's own zone (inclusive)."""

    if not value:
        return None
    when = parse_when(value, {}, offsets)
    if when is None:
        return None
    if when.all_day:
        return when.wall + timedelta(days=1) - timedelta(microseconds=1)
    if when.zone is UTC and first.zone is not UTC:
        aware = when.wall.replace(tzinfo=UTC)
        local = aware.astimezone(first.zone) if first.zone is not None else aware.astimezone()
        return local.replace(tzinfo=None)
    return when.wall


# ---- events -------------------------------------------------------------------------------------


def _attendee(params: dict[str, str], value: str) -> Attendee:
    email = re.sub(r"^mailto:", "", value.strip(), flags=re.IGNORECASE)
    name = unescape(params.get("CN", "")).strip()
    kind = params.get("CUTYPE", "INDIVIDUAL").lower()
    return Attendee(
        name=name if name and name != email else "",
        email=email if "@" in email else "",
        status=params.get("PARTSTAT", "").lower(),
        kind={"individual": "person"}.get(kind, kind),
    )


def _link(component: Component) -> str:
    for key in ("X-GOOGLE-CONFERENCE", "CONFERENCE", "URL"):
        value = component.value(key).strip()
        if value:
            return value
    return ""


@dataclass(slots=True)
class _Master:
    component: Component
    first: When
    length: timedelta


def _length(component: Component, first: When, offsets: dict[str, tzinfo]) -> timedelta:
    end = component.first("DTEND")
    if end is not None:
        until = parse_when(end[1], end[0], offsets)
        if until is not None:
            span = until.aware() - first.aware() if not first.all_day else until.wall - first.wall
            if span >= timedelta(0):
                return span
    duration = parse_duration(component.value("DURATION"))
    if duration is not None and duration >= timedelta(0):
        return duration
    return timedelta(days=1) if first.all_day else timedelta(hours=1)


def _occurrence(master: _Master, wall: datetime, *, recurring: bool) -> Event:
    component = master.component
    if master.first.all_day:
        start = wall.astimezone()  # all day: midnight here, whatever zone it was made in
        end = (wall + master.length).astimezone()
    else:
        start = localize(wall, master.first.zone)
        end = start + master.length
    organizer = component.first("ORGANIZER")
    return Event(
        uid=component.value("UID").strip(),
        title=unescape(component.value("SUMMARY")).strip(),
        start=start,
        end=end,
        all_day=master.first.all_day,
        location=unescape(component.value("LOCATION")).strip(),
        url=_link(component),
        description=unescape(component.value("DESCRIPTION"))[:DESCRIPTION_CHARS],
        attendees=tuple(_attendee(params, value) for params, value in component.all("ATTENDEE")),
        organizer=unescape(organizer[0].get("CN", "")).strip() if organizer else "",
        status=component.value("STATUS").strip().lower(),
        recurring=recurring,
    )


def _instant(when: When) -> datetime | date:
    return when.wall.date() if when.all_day else when.aware()


def events(text: str, start: datetime, end: datetime, *, calendar: str = "") -> list[Event]:
    """The events in [start, end) of an iCalendar text, recurring ones expanded, by start time.

    ``start`` and ``end`` must be aware. Cancelled events and occurrences are left out.
    """

    roots = parse(text)
    offsets = _vtimezone_offsets(roots)
    masters: list[_Master] = []
    overrides: dict[str, list[tuple[datetime | date, _Master]]] = {}
    for component in _walk(roots, "VEVENT"):
        found = component.first("DTSTART")
        try:
            first = parse_when(found[1], found[0], offsets) if found else None
            if first is None:
                continue
            master = _Master(component, first, _length(component, first, offsets))
        except (ValueError, OverflowError, ArithmeticError):
            continue  # one broken event, not the whole calendar
        recurrence = component.first("RECURRENCE-ID")
        if recurrence is not None:
            moved = parse_when(recurrence[1], recurrence[0], offsets)
            if moved is not None:
                uid = component.value("UID").strip()
                overrides.setdefault(uid, []).append((_instant(moved), master))
                continue
        masters.append(master)

    found_events: list[Event] = []

    def keep(event: Event) -> None:
        if event.status != "cancelled" and event.end > start and event.start < end:
            found_events.append(replace(event, calendar=calendar) if calendar else event)

    for master in masters:
        try:
            _expand(master, overrides, offsets, start, end, keep)
        except (ValueError, OverflowError, ArithmeticError, _calendar.IllegalMonthError):
            continue  # a rule this reader can't follow: leave that event out, keep the others
    for moved in overrides.values():
        for _instant_key, master in moved:
            with contextlib.suppress(ValueError, OverflowError, ArithmeticError):
                keep(_occurrence(master, master.first.wall, recurring=True))
    found_events.sort(key=lambda event: (event.start, event.title))
    return found_events


def _expand(
    master: _Master,
    overrides: dict[str, list[tuple[datetime | date, _Master]]],
    offsets: dict[str, tzinfo],
    start: datetime,
    end: datetime,
    keep: Callable[[Event], None],
) -> None:
    """Each occurrence of one event that may fall in [start, end), handed to ``keep``."""

    component = master.component
    uid = component.value("UID").strip()
    replaced = {instant for instant, _ in overrides.get(uid, [])}
    excluded: set[datetime | date] = set()
    for params, value in component.all("EXDATE"):
        for part in value.split(","):
            when = parse_when(part, params, offsets)
            if when is not None:
                excluded.add(_instant(when))
    rule_text = component.value("RRULE")
    rdates = [
        when
        for params, value in component.all("RDATE")
        if params.get("VALUE", "").upper() != "PERIOD"
        for part in value.split(",")
        if (when := parse_when(part, params, offsets)) is not None
    ]
    recurring = bool(rule_text or rdates)
    walls: Iterable[datetime]
    if rule_text:
        rule = parse_rule(rule_text)
        until = _until(rule.get("UNTIL", ""), master.first, offsets)
        walls = _rule_starts(master.first.wall, rule, until)
    else:
        walls = [master.first.wall]
    extra = [
        # An RDATE in another zone than DTSTART: its instant, on the event's wall clock.
        when.wall
        if when.all_day or when.zone is master.first.zone
        else when.aware().astimezone(master.first.zone).replace(tzinfo=None)
        if master.first.zone is not None
        else when.aware().astimezone().replace(tzinfo=None)
        for when in rdates
    ]

    def occurrences() -> Iterator[tuple[datetime, Event]]:
        for wall in walls:
            event = _occurrence(master, wall, recurring=recurring)
            if event.start >= end:
                break  # the rule's starts only grow from here
            yield wall, event
        for wall in extra:  # RDATEs, in any order
            yield wall, _occurrence(master, wall, recurring=recurring)

    seen: set[datetime] = set()
    for wall, event in occurrences():
        if wall in seen:
            continue
        seen.add(wall)
        instant: datetime | date = wall.date() if master.first.all_day else event.start
        if instant in excluded or instant in replaced:
            continue
        keep(event)
