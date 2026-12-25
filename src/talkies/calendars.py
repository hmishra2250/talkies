"""The user's calendar, read on this computer: meeting names, who was invited, and what's next.

Off until the user turns it on in Settings ("Names meetings from your calendar"). Three sources:

- ``system`` on a Mac: Calendar's events through EventKit, read by a small Swift helper
  (native/calendar.swift, built like the system audio helper) that prints JSON. macOS asks once
  for calendar access, naming Talkies (the helper's responsible app), which needs
  NSCalendarsFullAccessUsageDescription in Talkies.app's Info.plist.
- ``system`` on Linux: GNOME Calendar's events from Evolution Data Server, asked over D-Bus by
  eds_calendar.py under the system Python (the one with PyGObject, as the top-bar icon uses).
  It needs no ECal or EDataServer typelibs: EDS's D-Bus calendar hands out iCalendar text.
- ``ics``: a calendar address the user pasted (a Google Calendar "secret address in iCal
  format", an Outlook or iCloud published calendar) or an .ics file. Talkies fetches that one
  address over HTTPS, at most every 15 minutes, and keeps the last copy in its state folder.

Nothing read from a calendar leaves the computer. A matched event's title, times and invitees
are kept with the meeting it names (in the history database and its Markdown note).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from http.client import HTTPException
from importlib import resources
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from . import ics, outbound
from .config import data_dir, locked_file, state_dir
from .ics import Attendee, Event
from .platform import IS_MACOS, settings_page

LOG = logging.getLogger(__name__)

SOURCES = ("system", "ics")
HELPER_NAME = "talkies-calendar"
SYSTEM_PYTHON = "/usr/bin/python3"
HELPER_TIMEOUT = 15.0
FETCH_TIMEOUT = 20.0
MAX_FEED_BYTES = 20 * 1024 * 1024
REFRESH_SECONDS = 15 * 60  # a calendar address is fetched at most this often
STALE_SECONDS = 7 * 24 * 3600  # a cached copy older than this is not used when a fetch fails
EVENTS_SECONDS = 120  # events read from the calendar are reused this long
# The meeting detector and the calendar's offers use the events read last, never reading the
# calendar themselves (a read can take seconds), when they were read this recently: the daemon
# reads them about once a minute while the calendar is on.
CACHED_SECONDS = 5 * 60
RETRY_SECONDS = 5 * 60  # after a failed fetch, the address isn't tried again sooner than this
# An event is the meeting being recorded from shortly before it starts until a little after it
# ends: people join early, and meetings run over.
EARLY = timedelta(minutes=15)
LATE = timedelta(minutes=10)
# A call confirms an event (and may be recorded by itself) only from a few minutes before it
# starts until it ends: a personal call a quarter of an hour early isn't that meeting.
CONFIRM_EARLY = timedelta(minutes=5)
# System Settings > Privacy & Security > Calendars
PERMISSION_URL = "x-apple.systempreferences:com.apple.preference.security?Privacy_Calendars"

# Call links in an event (its URL, location or description), by the service the meeting
# detector names (meetings.CALL_APPS and CALL_TITLES).
CALL_LINKS: tuple[tuple[str, str], ...] = (
    (r"meet\.google\.com/[a-z]{3}-[a-z]{4}-[a-z]{3}", "Google Meet"),
    # A passcode in the query (Zoom's pwd=) may be percent-encoded: kept whole.
    (r"(?:[\w-]+\.)?zoom(?:gov)?\.us/(?:j|my|w|s)/[\w.?=&%-]+", "Zoom"),
    # Not a link to a Teams chat: that isn't a meeting to join.
    (r"teams\.(?:microsoft|live)\.com/(?!l/chat/)[\w/%.?=&:-]+", "Microsoft Teams"),
    (r"[\w-]+\.webex\.com/[\w/.?=&%-]+", "Webex"),
    (r"whereby\.com/[\w-]+", "Whereby"),
    (r"meet\.jit\.si/[\w-]+", "Jitsi Meet"),
    (r"app\.slack\.com/huddle/[\w/-]+", "Slack"),
    (r"facetime\.apple\.com/join[\w#?=&;/-]*", "FaceTime"),
    (r"discord(?:app)?\.(?:gg|com)/[\w/-]+", "Discord"),
)
MEET_CODE = re.compile(r"\b([a-z]{3}-[a-z]{4}-[a-z]{3})\b")


class CalendarError(RuntimeError):
    """The calendar couldn't be read; the message says why, for Settings."""

    def __init__(self, message: str, state: str = "error") -> None:
        super().__init__(message)
        self.state = state  # error, permission, denied, unavailable


# ---- events -----------------------------------------------------------------------------------


def call_links(event: Event) -> list[tuple[str, str]]:
    """(service, link) for each call link in the event, the event's own URL first."""

    found: list[tuple[str, str]] = []
    for text in (event.url, event.location, event.description):
        for pattern, service in CALL_LINKS:
            for match in re.finditer(r"(?:https?://)?" + pattern, text or "", flags=re.IGNORECASE):
                pair = (service, match.group(0))
                if pair not in found:
                    found.append(pair)
    return found


def join_link(event: Event) -> str | None:
    """The call link to open to join the event, or None.

    Only ever an http(s) address found by ``call_links`` (one written without its scheme gets
    https), with nothing in it a program opening it could read as anything else. Its query is
    kept: Zoom's passcode there lets the user straight in.
    """

    for _service, link in call_links(event):
        url = link if re.match(r"https?://", link, flags=re.IGNORECASE) else "https://" + link
        if any(char.isspace() or ord(char) < 32 or char in "\"'<>\\`" for char in url):
            continue
        try:
            parts = urlsplit(url)
        except ValueError:
            continue
        if parts.scheme.lower() in {"http", "https"} and parts.hostname:
            return url
    return None


def people(event: Event) -> list[Attendee]:
    """The people invited, the user and rooms left out, each once."""

    seen: set[str] = set()
    found = []
    for attendee in event.attendees:
        if attendee.kind not in {"person", "unknown"} or attendee.current_user:
            continue
        name = display_name(attendee)
        key = (attendee.email or name).casefold()
        if not name or key in seen:
            continue
        seen.add(key)
        found.append(attendee)
    return found


def display_name(attendee: Attendee) -> str:
    """Their name, or one made from their address ("ana.lopez@..." -> "Ana Lopez")."""

    if attendee.name.strip():
        return " ".join(attendee.name.split())
    local = attendee.email.split("@", 1)[0]
    words = [word for word in re.split(r"[._+-]+", local) if word and not word.isdigit()]
    return " ".join(word.capitalize() for word in words)


def invitees_phrase(event: Event) -> str:
    """Who else is invited, in a few words: "Ana Lopez", "Ana Lopez and Ben Okafor", "Ana Lopez
    and 3 others"; "" for nobody."""

    names = [display_name(attendee) for attendee in people(event)]
    if len(names) <= 2:
        return " and ".join(names)
    return f"{names[0]} and {len(names) - 1} others"


def meeting_like(event: Event) -> bool:
    """Someone else is invited, or there is a call link: a focus block or a reminder isn't."""

    return bool(people(event) or call_links(event))


def as_meta(event: Event, *, source: str, matched_by: str = "") -> dict[str, Any]:
    """What a meeting keeps of the event that names it."""

    return {
        "title": event.title,
        "start": event.start.isoformat(timespec="seconds"),
        "end": event.end.isoformat(timespec="seconds"),
        "uid": event.uid,
        "source": source,
        **({"calendar": event.calendar} if event.calendar else {}),
        **({"organizer": event.organizer} if event.organizer else {}),
        # Whether the calendar said which invitee is the user (EventKit does; an .ics doesn't),
        # so that the user isn't taken for someone two meetings share.
        "self_known": any(attendee.current_user for attendee in event.attendees),
        # The user's own name there, never offered for a voice on the call (name_cues.py).
        **(
            {"you": display_name(you)}
            if (you := next((a for a in event.attendees if a.current_user), None))
            and display_name(you)
            else {}
        ),
        # A name made from an address may not be how it is spelled (meeting_words.py).
        **({"you_from_address": True} if you and not you.name.strip() else {}),
        "attendees": [
            {
                "name": display_name(attendee),
                **({"email": attendee.email} if attendee.email else {}),
                **({} if attendee.name.strip() else {"from_address": True}),
            }
            for attendee in people(event)
        ],
        # The call's link without its query: Zoom puts the passcode there (?pwd=...).
        **(
            {"link": links[0][1].split("?", 1)[0].split("#", 1)[0]}
            if (links := call_links(event))
            else {}
        ),
        **({"matched_by": matched_by} if matched_by else {}),
    }


@dataclass(frozen=True, slots=True)
class Match:
    event: Event
    reason: str  # link, title or time


def match_event(
    events: Iterable[Event],
    now: datetime,
    *,
    app: str | None = None,
    window_title: str | None = None,
) -> Match | None:
    """The event a meeting starting ``now`` is, if any.

    Only events under way (or starting within 15 minutes, or ended within 10) count, never
    all-day ones, ones the user declined, or ones with nobody else invited and no call link. A
    call Talkies detected (``app``: "Zoom", "Google Meet") rules out events whose link is for
    another service, and picks the event whose link it is; a browser tab's title (``window_title``)
    with the Meet code or the event's name picks that event. Otherwise the event under way that
    started nearest to now.
    """

    title_text = (window_title or "").casefold()
    best: tuple[float, Event, str] | None = None
    for event in events:
        if event.all_day or event.declined or event.status == "cancelled":
            continue
        if not (event.start - EARLY <= now < event.end + LATE):
            continue
        links = call_links(event)
        services = {service for service, _link in links}
        named = len(event.title) >= 4 and event.title.casefold() in title_text
        if not (people(event) or links or named):
            continue
        if app and services and app not in services and not named:
            continue  # a Zoom meeting in the calendar, a Meet call on the computer
        score, reason = 0.0, "time"
        codes = {code for _service, link in links for code in MEET_CODE.findall(link.lower())}
        tab_codes = set(MEET_CODE.findall(title_text))
        if codes and tab_codes and not codes & tab_codes and not named:
            continue  # another Meet call than this event's
        if codes and codes & tab_codes:
            score, reason = score + 300, "link"
        elif app and app in services:
            score, reason = score + 100, "link"
        if named:
            score += 150
            reason = reason if reason == "link" else "title"
        if event.start <= now < event.end:
            score += 30  # under way, ahead of one about to start or just ended
        score -= abs((now - event.start).total_seconds()) / 120  # half a point a minute
        if best is None or score > best[0]:
            best = (score, event, reason)
    return Match(best[1], best[2]) if best else None


def confirmed_event(
    events: Iterable[Event],
    now: datetime,
    *,
    app: str | None = None,
    window_title: str | None = None,
) -> Match | None:
    """The event a call detected ``now`` is, only when the call itself confirms it: the event's
    call link is for the call's app (or has the Meet code its tab shows), or the call's window
    shows the event's name. Stricter than match_event, as what it finds may be recorded without
    the user: only from a few minutes before the event (CONFIRM_EARLY) until it ends, never a
    Meet tab showing another room's code (whatever its title), and events matching by time
    alone don't take part at all, so one can't hide the event the call is.
    """

    title_text = (window_title or "").casefold()
    tab_codes = set(MEET_CODE.findall(title_text))
    best: tuple[float, Event, str] | None = None
    for event in events:
        if event.all_day or event.declined or event.status == "cancelled":
            continue
        if not (event.start - CONFIRM_EARLY <= now < event.end):
            continue
        links = call_links(event)
        services = {service for service, _link in links}
        codes = {code for _service, link in links for code in MEET_CODE.findall(link.lower())}
        if codes and tab_codes and not codes & tab_codes:
            continue  # the tab is another Meet room than this event's, whatever it's called
        named = len(event.title) >= 4 and event.title.casefold() in title_text
        if app and services and app not in services and not named:
            continue  # a Zoom meeting in the calendar, a Meet call on the computer
        score, reason = 0.0, ""
        if codes and codes & tab_codes:
            score, reason = 300, "link"
        elif app and app in services:
            score, reason = 100, "link"
        if named:
            score, reason = score + 150, reason or "title"
        if not reason:
            continue  # by time alone: not confirmed
        if event.start <= now:
            score += 30  # under way, ahead of one about to start
        score -= abs((now - event.start).total_seconds()) / 120
        if best is None or score > best[0]:
            best = (score, event, reason)
    return Match(best[1], best[2]) if best else None


def upcoming(events: Iterable[Event], now: datetime, *, within: timedelta) -> list[Event]:
    """Meetings starting in the next ``within`` (or that started up to 5 minutes ago)."""

    return sorted(
        (
            event
            for event in events
            if not event.all_day
            and not event.declined
            and event.status != "cancelled"
            and now - timedelta(minutes=5) <= event.start <= now + within
            and meeting_like(event)
        ),
        key=lambda event: event.start,
    )


def attendee_suggestions(
    calendar: dict[str, Any] | None, voices: dict[str, dict[str, Any]] | None
) -> dict[str, Any]:
    """Names from the invitation to offer for a meeting's voices.

    ``invited``: the people invited whose names no voice has yet, in the invitation's order.
    ``by_voice``: when exactly one voice on the call is unnamed (and has no voice-based
    suggestion) and exactly one invited person is left, that voice and that name.
    """

    voices = voices or {}
    taken = {str(value.get("name") or "").casefold() for value in voices.values()}
    invited: list[str] = []
    for attendee in (calendar or {}).get("attendees") or []:
        name = " ".join(str(attendee.get("name") or "").split())[:60]
        if name and name.casefold() not in taken and name not in invited:
            invited.append(name)
    open_voices = [
        key
        for key, value in voices.items()
        if not value.get("name") and not value.get("suggestion") and not key.startswith("room-")
    ]
    if not voices:
        open_voices = ["them"]  # the call never told apart: "Them" is one voice
    by_voice = {open_voices[0]: invited[0]} if len(open_voices) == 1 and len(invited) == 1 else {}
    return {"invited": invited, "by_voice": by_voice}


# ---- macOS: EventKit through the Swift helper -------------------------------------------------


def helper_path() -> Path:
    from .macos_bundle import bundled_helper

    return bundled_helper(HELPER_NAME) or data_dir() / "bin" / HELPER_NAME


def _helper_source() -> bytes:
    return resources.files("talkies").joinpath("native/calendar.swift").read_bytes()


def build_helper(*, force: bool = False) -> Path | None:
    """Compile the EventKit helper if missing or changed (like systap.build); None if it can't."""

    if not IS_MACOS:
        return None
    from .macos_bundle import bundled_helper
    from .systap import built_from

    bundled = bundled_helper(HELPER_NAME)
    if bundled is not None:
        return bundled  # signed with Talkies.app: never rebuilt in place
    path = helper_path()
    source = _helper_source()
    digest = hashlib.sha256(source).hexdigest()
    if not force and built_from(path) == digest:
        return path
    # Turned on in Settings, it is wanted by macOS's question and by Settings' own look at once;
    # and the installer builds it beside the Talkies it started.
    with locked_file(path):
        return _build_helper(source, path, digest, force=force)


def _build_helper(source: bytes, path: Path, digest: str, *, force: bool) -> Path | None:
    from .systap import _developer_tools, built_from, compile_command

    stamp, failed = path.with_suffix(".sha256"), path.with_suffix(".failed")
    if not force and built_from(path) == digest:
        return path  # by whoever had the lock before
    if not force and failed.exists() and failed.read_text().strip() == digest:
        return None
    swiftc = shutil.which("swiftc")
    if swiftc is None or not _developer_tools():
        LOG.info("No developer tools (xcode-select --install): no calendar on this Mac")
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    source_path = path.with_suffix(".swift")
    source_path.write_bytes(source)
    building = path.with_name(path.name + ".building")
    result = subprocess.run(
        compile_command(swiftc, source_path, building),
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    if result.returncode != 0:
        LOG.warning("Could not build %s: %s", HELPER_NAME, result.stderr.strip()[-2000:])
        building.unlink(missing_ok=True)
        failed.write_text(digest + "\n")
        return None
    building.replace(path)
    stamp.write_text(digest + "\n")
    failed.unlink(missing_ok=True)
    LOG.info("Built %s", path)
    return path


def helper_available(*, retry: bool = False) -> Path | None:
    try:
        return build_helper(force=retry)
    except (OSError, subprocess.SubprocessError):
        LOG.exception("Could not prepare %s", HELPER_NAME)
        return None


# The helper's answers: EventKit's authorization, as the helper names it.
PERMISSION_STATES = {
    "authorized": "ok",
    "undetermined": "permission",
    "denied": "denied",
    "restricted": "denied",
    "write-only": "denied",
}


def _run_helper(path: Path, *args: str, timeout: float = HELPER_TIMEOUT) -> dict[str, Any]:
    try:
        result = subprocess.run(
            [str(path), *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired as exc:
        raise CalendarError("The calendar took too long to answer") from exc
    except OSError as exc:
        raise CalendarError(f"Couldn’t run the calendar helper: {exc}", "unavailable") from exc
    try:
        payload = json.loads(result.stdout or "{}")
    except ValueError as exc:
        raise CalendarError("The calendar helper gave an answer Talkies can’t read") from exc
    if not isinstance(payload, dict):
        raise CalendarError("The calendar helper gave an answer Talkies can’t read")
    if result.returncode != 0 and not payload.get("status"):
        raise CalendarError(result.stderr.strip()[-300:] or "The calendar helper failed")
    return payload


def _epoch(value: object) -> datetime | None:
    try:
        return datetime.fromtimestamp(float(value), UTC).astimezone()  # type: ignore[arg-type]
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def parse_helper_events(payload: dict[str, Any]) -> list[Event]:
    """The helper's ``events`` answer as events (see native/calendar.swift for the contract)."""

    state = PERMISSION_STATES.get(str(payload.get("status") or ""), "error")
    if state == "permission":
        raise CalendarError("Talkies needs access to your calendars", "permission")
    if state == "denied":
        raise CalendarError(
            "Calendar access is off for Talkies in System Settings › Privacy & Security › "
            "Calendars",
            "denied",
        )
    if state != "ok":
        raise CalendarError(str(payload.get("error") or "The calendar couldn’t be read"))
    found = []
    for raw in payload.get("events") or []:
        if not isinstance(raw, dict):
            continue
        start, end = _epoch(raw.get("start")), _epoch(raw.get("end"))
        if start is None or end is None:
            continue
        attendees = []
        for person in raw.get("attendees") or []:
            if not isinstance(person, dict):
                continue
            attendees.append(
                Attendee(
                    name=str(person.get("name") or "").strip(),
                    email=str(person.get("email") or "").strip(),
                    status=str(person.get("status") or ""),
                    kind=str(person.get("type") or "person"),
                    current_user=bool(person.get("me")),
                )
            )
        found.append(
            Event(
                uid=str(raw.get("id") or ""),
                title=str(raw.get("title") or "").strip(),
                start=start,
                end=end,
                all_day=bool(raw.get("all_day")),
                location=str(raw.get("location") or ""),
                url=str(raw.get("url") or ""),
                description=str(raw.get("notes") or "")[: ics.DESCRIPTION_CHARS],
                attendees=tuple(attendees),
                organizer=str(raw.get("organizer") or ""),
                status=str(raw.get("status") or ""),
                declined=bool(raw.get("declined")),
                calendar=str(raw.get("calendar") or ""),
                recurring=bool(raw.get("recurring")),
            )
        )
    return found


def eventkit_events(start: datetime, end: datetime, path: Path | None = None) -> list[Event]:
    path = path or helper_available()
    if path is None or not path.exists():
        raise CalendarError(
            "Reading Calendar needs Xcode’s command line tools (xcode-select --install)",
            "unavailable",
        )
    payload = _run_helper(path, "events", str(int(start.timestamp())), str(int(end.timestamp())))
    return parse_helper_events(payload)


def eventkit_permission(path: Path | None = None, *, ask: bool = False) -> str:
    """ok, permission (not asked yet), denied, or unavailable. ``ask`` shows macOS's prompt."""

    path = path or helper_available()
    if path is None or not path.exists():
        return "unavailable"
    try:
        payload = _run_helper(path, "request" if ask else "status", timeout=120 if ask else 10)
    except CalendarError as exc:
        return exc.state
    return PERMISSION_STATES.get(str(payload.get("status") or ""), "error")


# ---- Linux: Evolution Data Server over D-Bus ---------------------------------------------------


def eds_python() -> str | None:
    for python in (os.environ.get("TALKIES_GNOME_PYTHON"), SYSTEM_PYTHON):
        if python and os.path.exists(python):
            return python
    return None


def eds_events(
    start: datetime, end: datetime, *, run: Callable[..., Any] | None = None
) -> list[Event]:
    """GNOME Calendar's events, through eds_calendar.py under the system Python."""

    python = eds_python()
    if python is None:
        raise CalendarError("GNOME Calendar needs the system Python 3", "unavailable")
    script = Path(str(resources.files("talkies").joinpath("eds_calendar.py")))
    runner = run or subprocess.run
    try:
        result = runner(
            [
                python,
                "-I",
                str(script),
                start.astimezone(UTC).isoformat(),
                end.astimezone(UTC).isoformat(),
            ],
            capture_output=True,
            text=True,
            timeout=HELPER_TIMEOUT,
            check=False,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired as exc:
        raise CalendarError("GNOME Calendar took too long to answer") from exc
    except OSError as exc:
        raise CalendarError(f"Couldn’t ask GNOME Calendar: {exc}", "unavailable") from exc
    try:
        payload = json.loads(result.stdout or "{}")
    except ValueError as exc:
        raise CalendarError("GNOME Calendar gave an answer Talkies can’t read") from exc
    return parse_eds(payload, start, end)


def parse_eds(payload: dict[str, Any], start: datetime, end: datetime) -> list[Event]:
    """eds_calendar.py's answer: each calendar's iCalendar objects, expanded in the window."""

    status = str(payload.get("status") or "")
    if status == "unavailable":
        raise CalendarError(
            str(payload.get("error") or "Evolution Data Server isn’t running"), "unavailable"
        )
    if status != "ok":
        raise CalendarError(str(payload.get("error") or "GNOME Calendar couldn’t be read"))
    found: list[Event] = []
    for calendar in payload.get("calendars") or []:
        if not isinstance(calendar, dict):
            continue
        objects = [str(item) for item in calendar.get("objects") or [] if item]
        if not objects:
            continue
        text = "BEGIN:VCALENDAR\r\nVERSION:2.0\r\n" + "".join(objects) + "\r\nEND:VCALENDAR\r\n"
        found += ics.events(text, start, end, calendar=str(calendar.get("name") or ""))
    found.sort(key=lambda event: (event.start, event.title))
    return found


# ---- an iCalendar address or file ----------------------------------------------------------------


def normalise_address(value: str) -> str:
    """A calendar address as saved: https (webcal:// becomes https://) or an .ics file's path.

    Plain http is refused: the address is often a secret (Google's "secret address"), and over
    http anyone on the network could read it, and the calendar.
    """

    value = value.strip()
    if not value:
        return ""
    if len(value) > 2000:
        raise ValueError("That address is too long")
    lowered = value.lower()
    if lowered.startswith("webcal://"):
        value = "https://" + value[len("webcal://") :]
        lowered = value.lower()
    if lowered.startswith("https://"):
        if any(char.isspace() or ord(char) < 32 for char in value):
            raise ValueError("That address has spaces in it: paste it again")
        try:
            host = urlsplit(value).hostname
        except ValueError:
            host = None
        if not host:
            raise ValueError("That isn’t a calendar address")
        return value
    if lowered.startswith("http://"):
        raise ValueError("Use the calendar’s https:// address")
    if lowered.startswith("file://"):
        value = urlsplit(value).path
    path = Path(value).expanduser()
    if not path.is_absolute():
        raise ValueError("Paste an https:// calendar address, or the full path of an .ics file")
    if not path.is_file():
        raise ValueError(f"No file at {path}")
    return str(path)


def stored_address(value: str) -> str:
    """An address as config.toml has it, read the way Settings would have saved it."""

    value = value.strip()
    lowered = value.lower()
    if lowered.startswith("webcal://"):
        return "https://" + value[len("webcal://") :]
    if lowered.startswith("file://"):
        return urlsplit(value).path
    return value


def masked(address: str) -> str:
    """The address as Settings shows it: only its host, since any part of the path can be the
    secret (Google's private-… folder, iCloud's /published/2/<token>)."""

    if not address:
        return ""
    if not re.match(r"[a-z][a-z0-9+.-]*://", address, re.IGNORECASE):
        return address  # a file's path
    try:
        host = urlsplit(address).hostname
    except ValueError:
        host = None
    return f"https://{host}/…" if host else "a web address"


class _HttpsOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        if not str(newurl).lower().startswith("https://"):
            raise urllib.error.URLError("the calendar address redirected away from https")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(address: str, *, timeout: float = FETCH_TIMEOUT) -> str:
    """The calendar at an https address, or in a file."""

    if re.match(r"[a-z][a-z0-9+.-]*://", address, re.IGNORECASE) and not address.lower().startswith(
        "https://"
    ):
        raise CalendarError("Use the calendar’s https:// address")
    if not address.lower().startswith("https://"):
        try:
            with open(address, "rb") as handle:
                data = handle.read(MAX_FEED_BYTES + 1)
        except OSError as exc:
            raise CalendarError(f"Couldn’t read {address}: {exc.strerror or exc}") from exc
    else:
        request = urllib.request.Request(
            address, headers={"User-Agent": "Talkies", "Accept": "text/calendar, */*"}
        )
        trip = outbound.Trip(
            outbound.FETCHED, urlsplit(address).hostname or "your calendar", "calendar", daily=True
        )
        try:
            with (
                outbound.leave(trip),
                outbound.urlopen(request, timeout=timeout, handlers=[_HttpsOnly]) as response,
            ):
                data = response.read(MAX_FEED_BYTES + 1)
        except outbound.Blocked as exc:
            raise CalendarError(str(exc)) from None
        except urllib.error.HTTPError as exc:
            raise CalendarError(f"The calendar address answered {exc.code} {exc.reason}") from None
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            reason = getattr(exc, "reason", exc)
            raise CalendarError(f"Couldn’t fetch the calendar: {reason}") from None
        except (ValueError, HTTPException):
            # Never the exception's own text: it can quote the address, secret and all.
            raise CalendarError("Couldn’t fetch the calendar: that address isn’t valid") from None
    if len(data) > MAX_FEED_BYTES:
        raise CalendarError("The calendar is larger than 20 MB")
    text = data.decode("utf-8", errors="replace")
    if "BEGIN:VCALENDAR" not in text[:4096].upper():
        raise CalendarError("That address isn’t an iCalendar (.ics) calendar")
    return text


class FeedCache:
    """The last copy of the calendar address, in the state folder (owner-only)."""

    def __init__(self, folder: Path | None = None) -> None:
        self.folder = folder or state_dir() / "calendar"

    def _paths(self) -> tuple[Path, Path]:
        return self.folder / "feed.ics", self.folder / "feed.json"

    def load(self, address: str) -> tuple[str, float] | None:
        feed, meta = self._paths()
        try:
            info = json.loads(meta.read_text(encoding="utf-8"))
            if info.get("address") != _digest(address):
                return None
            return feed.read_text(encoding="utf-8"), float(info.get("fetched_at") or 0)
        except (OSError, ValueError, TypeError):
            return None

    def save(self, address: str, text: str, fetched_at: float) -> None:
        feed, meta = self._paths()
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        for path, content in (
            (feed, text),
            (meta, json.dumps({"address": _digest(address), "fetched_at": fetched_at})),
        ):
            temporary = path.with_suffix(path.suffix + ".tmp")
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(content)
            temporary.replace(path)

    def clear(self) -> None:
        for path in self._paths():
            path.unlink(missing_ok=True)


def _digest(address: str) -> str:
    return hashlib.sha256(address.encode()).hexdigest()


# ---- the reader the daemon keeps ---------------------------------------------------------------


@dataclass(slots=True)
class Snapshot:
    """Events read for a window of time, and when."""

    key: tuple[str, str, int, int]
    events: list[Event]
    read_at: float


class CalendarReader:
    """Reads the chosen calendar, caching events a couple of minutes and an address's copy.

    ``settings`` returns the behaviour settings (``calendar_names``, ``calendar_source``,
    ``calendar_ics``) each time, so Settings' changes apply at once.
    """

    def __init__(
        self,
        settings: Callable[[], Any],
        *,
        cache: FeedCache | None = None,
        clock: Callable[[], float] = time.time,
        fetcher: Callable[[str], str] = fetch,
        system: Callable[[datetime, datetime], list[Event]] | None = None,
    ) -> None:
        self.settings = settings
        self.cache = cache or FeedCache()
        self.clock = clock
        self.fetcher = fetcher
        self.system = system or (eventkit_events if IS_MACOS else eds_events)
        self._lock = threading.Lock()  # the state below; never held while reading
        self._reading = threading.Lock()  # one read of the calendar at a time
        self._generation = 0  # forget() bumps it: a read started before is not kept
        self._snapshot: Snapshot | None = None
        self._feed: tuple[str, str, float] | None = None  # (address, text, fetched_at)
        self._failed: tuple[str, float, CalendarError] | None = None  # the last failed fetch
        self.last_error: CalendarError | None = None
        # The address couldn't be fetched, so an older copy is in use: Settings says so.
        self.refresh_error: CalendarError | None = None

    @property
    def enabled(self) -> bool:
        return bool(getattr(self.settings(), "calendar_names", False))

    def source(self) -> str:
        source = str(getattr(self.settings(), "calendar_source", "system") or "system")
        return source if source in SOURCES else "system"

    def source_name(self) -> str:
        if self.source() == "ics":
            return "ics"
        return "eventkit" if IS_MACOS else "eds"

    def address(self) -> str:
        return stored_address(str(getattr(self.settings(), "calendar_ics", "") or ""))

    def forget(self) -> None:
        """Drop what was read: the source or address changed. Never waits for a read."""

        with self._lock:
            self._generation += 1
            self._snapshot = None
            self._feed = None
            self._failed = None
            self.last_error = None
            self.refresh_error = None

    def _fresh(self, key: tuple[str, str, int, int]) -> list[Event] | None:
        snapshot = self._snapshot
        if snapshot and snapshot.key == key and self.clock() - snapshot.read_at < EVENTS_SECONDS:
            return list(snapshot.events)
        return None

    def events(self, start: datetime, end: datetime) -> list[Event]:
        """Events in [start, end), from the cache when read in the last couple of minutes."""

        source = self.source()
        key = (source, self.address(), int(start.timestamp()) // 60, int(end.timestamp()) // 60)
        with self._lock:
            if (found := self._fresh(key)) is not None:
                return found
        with self._reading:
            with self._lock:
                if (found := self._fresh(key)) is not None:
                    return found  # read by another thread meanwhile
                generation = self._generation
            try:
                if source == "ics":
                    found = self._ics_events(start, end, generation)
                else:
                    found = self.system(start, end)
            except CalendarError as exc:
                with self._lock:
                    if generation == self._generation:
                        self.last_error = exc
                raise
            with self._lock:
                if generation == self._generation:  # the settings didn't change meanwhile
                    self.last_error = None
                    self._snapshot = Snapshot(key, found, self.clock())
            return list(found)

    def _ics_events(self, start: datetime, end: datetime, generation: int) -> list[Event]:
        address = self.address()
        if not address:
            raise CalendarError(
                f"Paste your calendar’s address in {settings_page()}", "unavailable"
            )
        text = self._feed_text(address, generation)
        return ics.events(text, start, end)

    def _feed_text(self, address: str, generation: int) -> str:
        now = self.clock()
        with self._lock:
            feed, failed = self._feed, self._failed
        if feed and feed[0] == address and now - feed[2] < REFRESH_SECONDS:
            return feed[1]
        cached = self.cache.load(address)
        usable = cached if cached and now - cached[1] < STALE_SECONDS else None
        if cached and now - cached[1] < REFRESH_SECONDS:
            with self._lock:
                if generation == self._generation:
                    self._feed = (address, cached[0], cached[1])
            return cached[0]
        if failed and failed[0] == address and now - failed[1] < RETRY_SECONDS:
            if usable:
                return usable[0]  # failed a moment ago: not tried again on every look
            raise failed[2]
        try:
            text = self.fetcher(address)
        except CalendarError as exc:
            with self._lock:
                if generation == self._generation:
                    self._failed = (address, now, exc)
                    self.refresh_error = exc if usable else None
            if usable:
                LOG.info("Using the calendar fetched %d min ago", (now - usable[1]) // 60)
                return usable[0]
            raise
        with self._lock:
            if generation != self._generation:
                return text  # the address changed or was removed meanwhile: keep nothing
            self._failed = None
            self.refresh_error = None
            self.cache.save(address, text, now)
            self._feed = (address, text, now)
        return text

    def cached_events(self) -> list[Event] | None:
        """The events read last, without reading the calendar: for the meeting detector and the
        calendar's offers, which must never wait for a read. None when the calendar is off, its
        last read failed, nothing was read in the last few minutes (CACHED_SECONDS), or its
        address couldn't be fetched and an older copy is in use: a meeting cancelled since may
        be in that copy, and a call must not be recorded for it."""

        if not self.enabled:
            return None
        with self._lock:
            snapshot = self._snapshot
            if snapshot is None or self.last_error is not None or self.refresh_error is not None:
                return None
            if self.clock() - snapshot.read_at > CACHED_SECONDS:
                return None
            return list(snapshot.events)

    def fetched_at(self) -> float | None:
        if self.source() != "ics":
            return None
        cached = self.cache.load(self.address()) if self.address() else None
        return cached[1] if cached else None

    def find(
        self, now: datetime, *, app: str | None = None, window_title: str | None = None
    ) -> Match | None:
        found = self.events(now - timedelta(hours=12), now + timedelta(hours=12))
        return match_event(found, now, app=app, window_title=window_title)

    def next_meetings(self, now: datetime, within: timedelta) -> list[Event]:
        return upcoming(
            self.events(now - timedelta(hours=12), now + timedelta(hours=12)), now, within=within
        )


def describe(reader: CalendarReader, now: datetime | None = None) -> dict[str, Any]:
    """What Settings shows about the calendar: whether it can be read, and what's next."""

    now = now or datetime.now().astimezone()
    source = reader.source()
    info: dict[str, Any] = {
        "enabled": reader.enabled,
        "source": source,
        "system_label": "Calendar" if IS_MACOS else "GNOME Calendar",
        "address": masked(reader.address()),
    }
    if not reader.enabled:
        return {**info, "state": "off"}
    with contextlib.suppress(Exception):
        fetched = reader.fetched_at()
        if fetched:
            info["fetched_at"] = (
                datetime.fromtimestamp(fetched).astimezone().isoformat(timespec="seconds")
            )
    try:
        today = reader.events(now - timedelta(hours=12), now + timedelta(hours=12))
    except CalendarError as exc:
        return {**info, "state": exc.state, "message": str(exc)}
    coming = upcoming(today, now, within=timedelta(hours=12))
    info["state"] = "ok"
    if reader.source() == "ics" and reader.refresh_error is not None:
        info["refresh_error"] = str(reader.refresh_error)  # reading an older copy
    info["events"] = len(today)
    if coming:
        info["next"] = {"title": coming[0].title, "start": coming[0].start.isoformat()}
    return info
