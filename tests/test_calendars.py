"""Calendar sources, event matching and invitee suggestions (calendars.py, eds_calendar.py)."""

from __future__ import annotations

import json
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from talkies import calendars, eds_calendar
from talkies.calendars import CalendarError, CalendarReader, FeedCache
from talkies.ics import Attendee, Event

NOW = datetime(2026, 12, 7, 10, 2, tzinfo=UTC)
ANA = Attendee("Ana Lopez", "ana@example.com")
BEN = Attendee("", "ben.okafor@example.com")
ME = Attendee("Sam Reed", "sam@example.com", current_user=True)
ROOM = Attendee("Room 4", "room4@example.com", kind="room")


def event(title: str, start_minutes: int, length: int = 30, **extra: object) -> Event:
    start = NOW + timedelta(minutes=start_minutes)
    fields: dict[str, object] = {"attendees": (ANA, ME)}
    fields.update(extra)
    return Event(
        uid=title.lower().replace(" ", "-"),
        title=title,
        start=start,
        end=start + timedelta(minutes=length),
        **fields,  # type: ignore[arg-type]
    )


# ---- events ----------------------------------------------------------------------------------


def test_call_links_and_people() -> None:
    found = event(
        "Launch",
        0,
        url="https://meet.google.com/abc-defg-hij",
        location="Room 4; https://us02web.zoom.us/j/123456789?pwd=x",
        description="Backup: https://teams.microsoft.com/l/meetup-join/19%3a123",
        attendees=(ANA, BEN, ME, ROOM, Attendee("ana lopez", "ANA@example.com")),
    )
    assert [service for service, _link in calendars.call_links(found)] == [
        "Google Meet",
        "Zoom",
        "Microsoft Teams",
    ]
    assert [calendars.display_name(person) for person in calendars.people(found)] == [
        "Ana Lopez",
        "Ben Okafor",
    ]
    meta = calendars.as_meta(found, source="ics", matched_by="link")
    assert meta["attendees"] == [
        {"name": "Ana Lopez", "email": "ana@example.com"},
        {"name": "Ben Okafor", "email": "ben.okafor@example.com", "from_address": True},
    ]
    assert meta["link"] == "https://meet.google.com/abc-defg-hij"
    zoom = event("Zoom", 0, url="https://us02web.zoom.us/j/123456789?pwd=secret")
    assert calendars.as_meta(zoom, source="ics")["link"] == "https://us02web.zoom.us/j/123456789"
    assert meta["title"] == "Launch" and meta["source"] == "ics" and meta["matched_by"] == "link"


def test_the_event_under_way_nearest_now_names_the_meeting() -> None:
    events = [
        event("Earlier", -60),  # over 30 minutes ago, plus 10 late: not this
        event("Weekly sync", 0),
        event("Next", 10),  # starts soon, but one is under way
        event("All hands", -5, all_day=True),
        event("Declined", 0, declined=True),
        event("Focus time", 0, attendees=()),  # nobody else, no link: not a meeting
    ]
    match = calendars.match_event(events, NOW)
    assert match is not None and match.event.title == "Weekly sync" and match.reason == "time"
    assert calendars.match_event([event("Focus time", 0, attendees=(ME,))], NOW) is None
    # Joining five minutes early.
    early = calendars.match_event([event("Interview", 5)], NOW)
    assert early is not None and early.event.title == "Interview"
    assert calendars.match_event([event("Tomorrow", 60 * 20)], NOW) is None


def test_the_call_app_and_window_title_pick_the_event() -> None:
    zoom = event("Customer call", 0, location="https://acme.zoom.us/j/999")
    meet = event("Design review", 0, url="https://meet.google.com/xyz-abcd-efg")
    meet_other = event("Other Meet", 0, url="https://meet.google.com/qqq-wwww-eee")
    plain = event("Weekly sync", -2)
    events = [zoom, meet, meet_other, plain]
    by_app = calendars.match_event(events, NOW, app="Zoom")
    assert by_app is not None and by_app.event is zoom and by_app.reason == "link"
    by_code = calendars.match_event(
        events, NOW, app="Google Meet", window_title="Meet - xyz-abcd-efg"
    )
    assert by_code is not None and by_code.event is meet and by_code.reason == "link"
    # A Teams call: the Zoom and Meet events are other calls; the one without a link may be it.
    teams = calendars.match_event(events, NOW, app="Microsoft Teams")
    assert teams is not None and teams.event is plain
    titled = calendars.match_event(
        events, NOW, app="Microsoft Teams", window_title="Weekly sync | Microsoft Teams"
    )
    assert titled is not None and titled.event is plain and titled.reason == "title"


def test_upcoming_meetings() -> None:
    events = [event("Soon", 4), event("Later", 90), event("Just started", -3), event("Gone", -30)]
    assert [
        found.title for found in calendars.upcoming(events, NOW, within=timedelta(minutes=10))
    ] == [
        "Just started",
        "Soon",
    ]


# ---- invitee suggestions ----------------------------------------------------------------------


def test_invitees_are_offered_for_unnamed_voices() -> None:
    calendar = {"attendees": [{"name": "Ana Lopez"}, {"name": "Ben Okafor"}, {"name": "Chen Wu"}]}
    voices = {
        "them-1": {"name": "Ana Lopez"},
        "them-2": {"name": None},
        "them-3": {"name": None, "suggestion": {"name": "Maya"}},
    }
    offered = calendars.attendee_suggestions(calendar, voices)
    assert offered == {"invited": ["Ben Okafor", "Chen Wu"], "by_voice": {}}
    # One unnamed voice, one person left: that voice is offered that name.
    voices["them-4"] = {"name": "Chen Wu"}
    assert calendars.attendee_suggestions(calendar, voices) == {
        "invited": ["Ben Okafor"],
        "by_voice": {"them-2": "Ben Okafor"},
    }
    # A 1:1 never told apart: "Them" is the one other person.
    assert calendars.attendee_suggestions({"attendees": [{"name": "Ana Lopez"}]}, {}) == {
        "invited": ["Ana Lopez"],
        "by_voice": {"them": "Ana Lopez"},
    }
    assert calendars.attendee_suggestions(None, voices) == {"invited": [], "by_voice": {}}
    # People in the room aren't offered names by themselves.
    room = {"room-1": {"name": None}, "them-1": {"name": "Ana Lopez"}}
    assert calendars.attendee_suggestions(
        {"attendees": [{"name": "Ana Lopez"}, {"name": "Ben Okafor"}]}, room
    ) == {"invited": ["Ben Okafor"], "by_voice": {}}


# ---- the Swift helper's JSON contract --------------------------------------------------------


HELPER_EVENTS = {
    "status": "authorized",
    "events": [
        {
            "id": "ABC-123",
            "title": "Weekly sync",
            "start": NOW.timestamp(),
            "end": (NOW + timedelta(minutes=30)).timestamp(),
            "all_day": False,
            "location": "",
            "url": "https://meet.google.com/abc-defg-hij",
            "notes": "Agenda",
            "calendar": "Work",
            "status": "confirmed",
            "recurring": True,
            "organizer": "Ana Lopez",
            "declined": False,
            "attendees": [
                {
                    "name": "Ana Lopez",
                    "email": "ana@example.com",
                    "status": "accepted",
                    "type": "person",
                    "me": False,
                },
                {
                    "name": "Sam Reed",
                    "email": "sam@example.com",
                    "status": "accepted",
                    "type": "person",
                    "me": True,
                },
                {"name": "Room 4", "email": "", "status": "", "type": "room", "me": False},
            ],
        },
        {"id": "broken", "title": "No times"},
        "not an event",
    ],
}


def fake_helper(tmp_path: Path, answer: dict[str, object], exit_code: int = 0) -> Path:
    """A stand-in for talkies-calendar: prints ``answer`` and records its arguments."""

    path = tmp_path / "talkies-calendar"
    record = tmp_path / "args.json"
    path.write_text(
        "#!/bin/sh\n"
        f"printf '%s\\n' \"$@\" > {record}\n"
        f"cat <<'JSON'\n{json.dumps(answer)}\nJSON\n"
        f"exit {exit_code}\n"
    )
    path.chmod(0o755)
    return path


def test_helper_events_are_read_and_asked_for_the_window(tmp_path: Path) -> None:
    helper = fake_helper(tmp_path, HELPER_EVENTS)
    found = calendars.eventkit_events(NOW - timedelta(hours=1), NOW + timedelta(hours=1), helper)
    assert (tmp_path / "args.json").read_text().split() == [
        "events",
        str(int((NOW - timedelta(hours=1)).timestamp())),
        str(int((NOW + timedelta(hours=1)).timestamp())),
    ]
    [sync] = found
    assert sync.title == "Weekly sync" and sync.start == NOW and sync.calendar == "Work"
    assert sync.recurring and sync.organizer == "Ana Lopez"
    assert [(a.name, a.current_user, a.kind) for a in sync.attendees] == [
        ("Ana Lopez", False, "person"),
        ("Sam Reed", True, "person"),
        ("Room 4", False, "room"),
    ]
    # The user and the room aren't offered as names.
    assert calendars.as_meta(sync, source="eventkit")["attendees"] == [
        {"name": "Ana Lopez", "email": "ana@example.com"}
    ]
    # The user's own name is kept apart: never offered for a voice on the call.
    assert calendars.as_meta(sync, source="eventkit")["you"] == "Sam Reed"


@pytest.mark.parametrize(
    ("status", "state"),
    [
        ("undetermined", "permission"),
        ("denied", "denied"),
        ("restricted", "denied"),
        ("write-only", "denied"),
        ("error", "error"),
    ],
)
def test_helper_permission_answers(tmp_path: Path, status: str, state: str) -> None:
    helper = fake_helper(tmp_path, {"status": status, "events": []})
    with pytest.raises(CalendarError) as raised:
        calendars.eventkit_events(NOW, NOW + timedelta(hours=1), helper)
    assert raised.value.state == state
    expected = "error" if status == "error" else state
    assert calendars.eventkit_permission(helper) == expected


def test_helper_failures_say_what_went_wrong(tmp_path: Path) -> None:
    broken = tmp_path / "talkies-calendar"
    broken.write_text("#!/bin/sh\necho 'not json'\n")
    broken.chmod(0o755)
    with pytest.raises(CalendarError, match="can’t read"):
        calendars.eventkit_events(NOW, NOW + timedelta(hours=1), broken)
    with pytest.raises(CalendarError) as missing:
        calendars.eventkit_events(NOW, NOW + timedelta(hours=1), tmp_path / "absent")
    assert missing.value.state == "unavailable"
    assert calendars.eventkit_permission(tmp_path / "absent") == "unavailable"


def test_the_helper_source_has_every_command_the_contract_names() -> None:
    from importlib import resources

    source = resources.files("talkies").joinpath("native/calendar.swift").read_text()
    for word in ('"status"', '"request"', '"events"', "requestFullAccessToEvents", "isCurrentUser"):
        assert word in source
    for key in (
        "id",
        "title",
        "start",
        "end",
        "all_day",
        "location",
        "url",
        "notes",
        "calendar",
        "recurring",
        "organizer",
        "declined",
        "attendees",
        "email",
        "type",
        "me",
    ):
        assert f'"{key}"' in source


# ---- Linux: Evolution Data Server ------------------------------------------------------------


SOURCE = "org.gnome.evolution.dataserver.Source"
SYNC_VEVENT = (
    "BEGIN:VEVENT\r\nUID:sync@example.com\r\nDTSTART;TZID=Europe/Berlin:20261130T110000\r\n"
    "DTEND;TZID=Europe/Berlin:20261130T113000\r\nRRULE:FREQ=WEEKLY;BYDAY=MO\r\n"
    "SUMMARY:Weekly sync\r\nATTENDEE;CN=Ana Lopez:mailto:ana@example.com\r\nEND:VEVENT\r\n"
)


def test_eds_answers_are_expanded_per_calendar() -> None:
    payload = {
        "status": "ok",
        "calendars": [
            {"name": "Personal", "objects": [SYNC_VEVENT]},
            {"name": "Empty", "objects": []},
        ],
    }
    [found] = calendars.parse_eds(payload, NOW - timedelta(hours=1), NOW + timedelta(hours=1))
    assert (
        found.title == "Weekly sync"
        and found.calendar == "Personal"
        and found.start == NOW - timedelta(minutes=2)
    )
    with pytest.raises(CalendarError) as raised:
        calendars.parse_eds({"status": "unavailable", "error": "no bus"}, NOW, NOW)
    assert raised.value.state == "unavailable"
    with pytest.raises(CalendarError):
        calendars.parse_eds({"status": "error", "error": "boom"}, NOW, NOW)


def test_eds_runs_the_helper_under_the_system_python(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[list[str]] = []

    def run(command: list[str], **_: object) -> SimpleNamespace:
        seen.append(command)
        return SimpleNamespace(stdout=json.dumps({"status": "ok", "calendars": []}), returncode=0)

    monkeypatch.setattr(calendars, "eds_python", lambda: "/usr/bin/python3")
    assert calendars.eds_events(NOW, NOW + timedelta(hours=1), run=run) == []
    assert seen[0][:2] == ["/usr/bin/python3", "-I"]
    assert seen[0][2].endswith("eds_calendar.py")
    assert seen[0][3:] == [NOW.isoformat(), (NOW + timedelta(hours=1)).isoformat()]


def test_eds_helper_picks_calendars_and_the_newest_bus_names() -> None:
    names = [
        "org.gnome.evolution.dataserver.Calendar7",
        "org.gnome.evolution.dataserver.Calendar8",
        "org.gnome.evolution.dataserver.Sources5",
        "org.gnome.evolution.dataserver.CalendarX",
    ]
    assert eds_calendar.newest(names, "Calendar") == "org.gnome.evolution.dataserver.Calendar8"
    assert eds_calendar.newest(names, "AddressBook") is None
    shown = (
        "[Data Source]\nDisplayName=Personal\nEnabled=true\n\n"
        "[Calendar]\nBackendName=local\nSelected=true\n"
    )
    assert eds_calendar.source_calendar(shown) == "Personal"
    assert eds_calendar.source_calendar(shown.replace("Selected=true", "Selected=false")) is None
    assert eds_calendar.source_calendar(shown.replace("Enabled=true", "Enabled=false")) is None
    assert eds_calendar.source_calendar("[Data Source]\nDisplayName=Mail\n[Mail Account]\n") is None
    assert eds_calendar.time_range(NOW, NOW + timedelta(hours=1)) == (
        '(occur-in-time-range? (make-time "20261207T100200Z") (make-time "20261207T110200Z"))'
    )
    assert eds_calendar.main(["x"])["status"] == "error"


def test_eds_helper_reads_each_calendar_over_dbus() -> None:
    """eds_calendar.read against a fake session bus (the real one is tested on GNOME)."""

    class Reply:
        def __init__(self, value: tuple[object, ...]) -> None:
            self.value = value

        def unpack(self) -> tuple[object, ...]:
            return self.value

    calls: list[tuple[str, str, str]] = []
    personal = "[Data Source]\nDisplayName=Personal\n[Calendar]\nSelected=true\n"
    work = "[Data Source]\nDisplayName=Work\n[Calendar]\nSelected=true\n"

    class Bus:
        def call_sync(self, name, path, interface, method, args, *_rest):  # type: ignore[no-untyped-def]
            calls.append((name, interface, method))
            if method == "ListActivatableNames":
                return Reply(
                    (
                        [
                            "org.gnome.evolution.dataserver.Sources5",
                            "org.gnome.evolution.dataserver.Calendar8",
                        ],
                    )
                )
            if method == "ListNames":
                return Reply(([],))
            if method == "GetManagedObjects":
                return Reply(
                    (
                        {
                            "/1": {SOURCE: {"UID": "personal", "Data": personal}},
                            "/2": {SOURCE: {"UID": "work", "Data": work}},
                            "/3": {SOURCE: {"UID": "mail", "Data": "[Mail]\n"}},
                        },
                    )
                )
            if method == "OpenCalendar":
                if args.value[0] == "work":
                    raise RuntimeError("account offline")
                return Reply(("/calendar/1", "org.gnome.evolution.dataserver.Calendar8"))
            if method == "GetObjectList":
                return Reply(([SYNC_VEVENT],))
            return Reply(())

    glib = SimpleNamespace(Variant=lambda kind, value: SimpleNamespace(kind=kind, value=value))
    answer = eds_calendar.read(Bus(), glib, NOW, NOW + timedelta(hours=1))
    assert answer == {"status": "ok", "calendars": [{"name": "Personal", "objects": [SYNC_VEVENT]}]}
    assert (
        "org.gnome.evolution.dataserver.Calendar8",
        "org.gnome.evolution.dataserver.Calendar",
        "Close",
    ) in calls
    assert not any(
        method in {"CreateObjects", "ModifyObjects", "RemoveObjects"} for _n, _i, method in calls
    )


# ---- a calendar address ------------------------------------------------------------------------


FEED = "BEGIN:VCALENDAR\r\nVERSION:2.0\r\n" + SYNC_VEVENT + "END:VCALENDAR\r\n"


def test_addresses_are_checked_and_masked(tmp_path: Path) -> None:
    secret = "https://calendar.google.com/calendar/ical/me%40example.com/private-abc123/basic.ics"
    assert calendars.normalise_address(secret) == secret
    assert calendars.normalise_address("webcal://p01-caldav.icloud.com/published/2/xyz") == (
        "https://p01-caldav.icloud.com/published/2/xyz"
    )
    assert calendars.masked(secret) == "https://calendar.google.com/…"
    icloud = "https://p01-caldav.icloud.com/published/2/token123"
    assert "token123" not in calendars.masked(icloud)
    assert calendars.masked(str(tmp_path / "work.ics")) == str(tmp_path / "work.ics")
    with pytest.raises(ValueError, match="spaces"):
        calendars.normalise_address("https://example.com/a b.ics?key=secret")
    with pytest.raises(CalendarError, match="https") as refused:
        calendars.fetch("http://example.com/a.ics?key=secret")
    assert "secret" not in str(refused.value)
    assert calendars.stored_address("webcal://example.com/a.ics") == "https://example.com/a.ics"
    assert "private-abc123" not in calendars.masked(secret)
    with pytest.raises(ValueError, match="https"):
        calendars.normalise_address("http://example.com/cal.ics")
    with pytest.raises(ValueError, match="full path"):
        calendars.normalise_address("cal.ics")
    with pytest.raises(ValueError, match="No file"):
        calendars.normalise_address(str(tmp_path / "missing.ics"))
    feed = tmp_path / "work.ics"
    feed.write_text(FEED)
    assert calendars.normalise_address(f"file://{feed}") == str(feed)
    assert calendars.normalise_address("  ") == ""
    assert calendars.fetch(str(feed)) == FEED
    (tmp_path / "other.txt").write_text("hello")
    with pytest.raises(CalendarError, match="isn’t an iCalendar"):
        calendars.fetch(str(tmp_path / "other.txt"))


def test_the_address_is_fetched_at_most_every_15_minutes_and_cached(tmp_path: Path) -> None:
    fetched: list[str] = []
    clock = SimpleNamespace(now=1_000_000.0)
    failing = {"on": False}

    def fetcher(address: str) -> str:
        fetched.append(address)
        if failing["on"]:
            raise CalendarError("Couldn’t fetch the calendar: offline")
        return FEED

    settings = SimpleNamespace(
        calendar_names=True, calendar_source="ics", calendar_ics="https://example.com/a.ics"
    )
    cache = FeedCache(tmp_path / "calendar")
    reader = CalendarReader(lambda: settings, cache=cache, clock=lambda: clock.now, fetcher=fetcher)
    [found] = reader.events(NOW - timedelta(hours=1), NOW + timedelta(hours=1))
    assert found.title == "Weekly sync"
    assert (tmp_path / "calendar" / "feed.ics").stat().st_mode & 0o777 == 0o600
    assert "a.ics" not in (tmp_path / "calendar" / "feed.json").read_text()  # only a digest
    clock.now += 600
    reader.events(NOW - timedelta(hours=2), NOW + timedelta(hours=1))  # another window, same copy
    assert len(fetched) == 1
    # A new reader (a restart) uses the copy on disk while it is fresh.
    again = CalendarReader(lambda: settings, cache=cache, clock=lambda: clock.now, fetcher=fetcher)
    again.events(NOW - timedelta(hours=1), NOW + timedelta(hours=1))
    assert len(fetched) == 1
    # Offline later: the last copy is used, and not fetched again on every look.
    clock.now += 3600
    failing["on"] = True
    again.forget()
    assert again.events(NOW - timedelta(hours=1), NOW + timedelta(hours=1))
    assert len(fetched) == 2
    again._snapshot = None
    again.events(NOW - timedelta(hours=1), NOW + timedelta(hours=1))
    assert len(fetched) == 2
    # Another address never uses this one's copy.
    settings.calendar_ics = "https://example.com/b.ics"
    again.forget()
    with pytest.raises(CalendarError, match="offline"):
        again.events(NOW - timedelta(hours=1), NOW + timedelta(hours=1))
    assert again.last_error is not None


def test_describe_says_what_settings_shows(tmp_path: Path) -> None:
    settings = SimpleNamespace(calendar_names=False, calendar_source="system", calendar_ics="")
    reader = CalendarReader(
        lambda: settings,
        cache=FeedCache(tmp_path),
        system=lambda start, end: [event("Weekly sync", 3)],
    )
    assert calendars.describe(reader, NOW)["state"] == "off"
    settings.calendar_names = True
    info = calendars.describe(reader, NOW)
    assert info["state"] == "ok" and info["events"] == 1 and info["next"]["title"] == "Weekly sync"

    def refused(start: datetime, end: datetime) -> list[Event]:
        raise CalendarError("Talkies needs access to your calendars", "permission")

    reader = CalendarReader(lambda: settings, cache=FeedCache(tmp_path), system=refused)
    assert calendars.describe(reader, NOW)["state"] == "permission"
    settings.calendar_source = "ics"
    assert calendars.describe(reader, NOW)["state"] == "unavailable"  # no address yet


def test_https_fetches_refuse_a_redirect_to_http() -> None:
    handler = calendars._HttpsOnly()
    with pytest.raises(Exception, match="https"):
        handler.redirect_request(None, None, 302, "Found", {}, "http://example.com/a.ics")


def test_eds_helper_script_runs_standalone(tmp_path: Path) -> None:
    """It must import nothing from Talkies: the system Python runs it by path."""

    script = Path(eds_calendar.__file__)
    done = subprocess.run(
        ["python3", "-I", str(script), "nonsense", "times"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert json.loads(done.stdout)["status"] == "error"


@pytest.mark.skipif(
    not (calendars.IS_MACOS and shutil.which("swiftc")), reason="builds the helper with swiftc"
)
def test_the_real_helper_compiles_and_answers_without_asking(tmp_path: Path) -> None:
    """Only ``status`` and ``events`` run: ``request`` would show macOS's prompt."""

    from talkies.systap import _developer_tools, compile_command

    if not _developer_tools():
        pytest.skip("no Xcode command line tools")
    source = tmp_path / "calendar.swift"
    from importlib import resources

    source.write_bytes(resources.files("talkies").joinpath("native/calendar.swift").read_bytes())
    helper = tmp_path / "talkies-calendar"
    built = subprocess.run(
        compile_command(str(shutil.which("swiftc")), source, helper),
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert built.returncode == 0, built.stderr
    state = calendars.eventkit_permission(helper)
    assert state in {"ok", "permission", "denied"}
    if state == "ok":
        calendars.eventkit_events(NOW, NOW + timedelta(hours=1), helper)  # parses
    else:
        with pytest.raises(CalendarError):
            calendars.eventkit_events(NOW, NOW + timedelta(hours=1), helper)
    usage = subprocess.run(
        [str(helper), "events", "x"], capture_output=True, text=True, check=False
    )
    assert json.loads(usage.stdout)["status"] == "error"


def test_eds_leaves_out_calendars_of_a_disabled_account() -> None:
    sources = {
        "account": "[Data Source]\nDisplayName=Work\nEnabled=false\n[Collection]\n",
        "work-cal": "[Data Source]\nDisplayName=Team\nEnabled=true\nParent=account\n"
        "[Calendar]\nSelected=true\n",
        "local": "[Data Source]\nDisplayName=Personal\nParent=local-stub\n[Calendar]\n",
        "local-stub": "[Data Source]\nDisplayName=On this computer\n",
    }
    assert not eds_calendar.ancestors_enabled("work-cal", sources)
    assert eds_calendar.ancestors_enabled("local", sources)


def test_another_meet_call_or_a_finished_event_is_not_the_meeting() -> None:
    other = event("Planning", -2, url="https://meet.google.com/abc-defg-hij")
    tab = "Meet - xyz-wxyz-abc"  # a different Meet code
    assert calendars.match_event([other], NOW, app="Google Meet", window_title=tab) is None
    assert calendars.match_event([other], NOW, app="Google Meet").reason == "link"
    just_ended = event("Standup", -31, length=30)  # ended a minute ago, started 31 min ago
    running = event("Design review", -40, length=60)
    assert calendars.match_event([just_ended, running], NOW).event.title == "Design review"


def test_forgetting_never_waits_for_a_slow_fetch_nor_keeps_its_result(tmp_path: Path) -> None:
    import threading

    started, release = threading.Event(), threading.Event()

    def slow(address: str) -> str:
        started.set()
        release.wait(5)
        return FEED

    settings = SimpleNamespace(
        calendar_names=True, calendar_source="ics", calendar_ics="https://example.com/a.ics"
    )
    cache = FeedCache(tmp_path / "calendar")
    reader = CalendarReader(lambda: settings, cache=cache, fetcher=slow)
    reading = threading.Thread(
        target=reader.events, args=(NOW - timedelta(hours=1), NOW + timedelta(hours=1))
    )
    reading.start()
    assert started.wait(5)
    settings.calendar_ics = ""  # the address removed in Settings while it was being fetched
    done = threading.Event()
    threading.Thread(target=lambda: (reader.forget(), done.set())).start()
    assert done.wait(1)  # not blocked behind the fetch
    cache.clear()
    release.set()
    reading.join(5)
    assert not (tmp_path / "calendar" / "feed.ics").exists()  # the old address's copy not kept
    assert reader._snapshot is None


def test_settings_say_when_an_older_copy_is_in_use(tmp_path: Path) -> None:
    clock = SimpleNamespace(now=1_000_000.0)
    failing = {"on": False}

    def fetcher(address: str) -> str:
        if failing["on"]:
            raise CalendarError("The calendar address answered 404 Not Found")
        return FEED

    settings = SimpleNamespace(
        calendar_names=True, calendar_source="ics", calendar_ics="https://example.com/a.ics"
    )
    reader = CalendarReader(
        lambda: settings, cache=FeedCache(tmp_path), clock=lambda: clock.now, fetcher=fetcher
    )
    assert "refresh_error" not in calendars.describe(reader, NOW)
    clock.now += 3600
    failing["on"] = True
    reader._snapshot = None
    info = calendars.describe(reader, NOW)
    assert info["state"] == "ok" and info["refresh_error"].endswith("404 Not Found")
    # Nothing is recorded or offered from that older copy: a meeting may be cancelled since.
    assert reader.cached_events() is None
    failing["on"] = False
    clock.now += calendars.RETRY_SECONDS + 1
    reader._snapshot = None
    calendars.describe(reader, NOW)
    assert reader.cached_events() is not None


# ---- what the meeting detector and the calendar's offers use -------------------------------------


def test_the_link_to_join_is_an_https_address_from_the_event() -> None:
    zoom = event("Customer call", 0, location="Room 4, us02web.zoom.us/j/123456789?pwd=abc")
    # Written without its scheme: opened as https, with Zoom's passcode kept to get straight in.
    assert calendars.join_link(zoom) == "https://us02web.zoom.us/j/123456789?pwd=abc"
    meet = event("Weekly sync", 0, url="https://meet.google.com/abc-defg-hij")
    assert calendars.join_link(meet) == "https://meet.google.com/abc-defg-hij"
    # The call service's address is all that is taken from a longer one, never what wraps it.
    wrapped = event("Review", 0, description="https://evil.example/?u=meet.google.com/abc-defg-hij")
    assert calendars.join_link(wrapped) == "https://meet.google.com/abc-defg-hij"
    assert calendars.join_link(event("Planning", 0, description="file:///etc/passwd")) is None
    assert calendars.join_link(event("Lunch", 0, location="Cafe on the corner")) is None


def test_who_else_is_invited_in_a_few_words() -> None:
    chen = Attendee("Chen Wu", "chen@example.com")
    assert calendars.invitees_phrase(event("1:1", 0, attendees=(ANA, ME))) == "Ana Lopez"
    pair = event("Review", 0, attendees=(ANA, BEN, ME, ROOM))
    assert calendars.invitees_phrase(pair) == "Ana Lopez and Ben Okafor"
    assert calendars.invitees_phrase(event("Planning", 0, attendees=(ANA, BEN, chen))) == (
        "Ana Lopez and 2 others"
    )
    assert calendars.invitees_phrase(event("Focus", 0, attendees=(ME,))) == ""


def test_only_a_link_or_the_window_title_confirms_a_call() -> None:
    zoom = event("Customer call", 0, location="https://acme.zoom.us/j/999")
    in_person = event("Design review", 0)  # invitees, no link
    by_link = calendars.confirmed_event([zoom, in_person], NOW, app="Zoom")
    assert by_link is not None and by_link.event is zoom and by_link.reason == "link"
    # A WhatsApp call during the in-person meeting matches it by time alone: not confirmed,
    # though a recording the user starts is still named after it.
    assert calendars.confirmed_event([in_person], NOW, app="WhatsApp") is None
    assert calendars.match_event([in_person], NOW, app="WhatsApp").reason == "time"
    by_title = calendars.confirmed_event(
        [in_person], NOW, app="Chrome", window_title="Design review"
    )
    assert by_title is not None and by_title.reason == "title"


def test_a_call_long_before_its_meeting_or_after_it_doesnt_confirm_it() -> None:
    later = event("Customer call", 14, location="https://acme.zoom.us/j/999")
    assert calendars.confirmed_event([later], NOW, app="Zoom") is None  # a call of one's own
    assert calendars.confirmed_event(
        [later], NOW + timedelta(minutes=10), app="Zoom"
    )  # joined early
    assert calendars.confirmed_event([later], later.end, app="Zoom") is None  # over


def test_a_meet_tab_in_another_room_doesnt_confirm_a_meeting_by_its_name() -> None:
    standup = event("Standup", 0, location="https://meet.google.com/abc-defg-hij")
    other = calendars.confirmed_event(
        [standup], NOW, app="Google Meet", window_title="Meet - Standup - xyz-wxyz-xyz"
    )
    assert other is None
    own = calendars.confirmed_event(
        [standup], NOW, app="Google Meet", window_title="Meet - Standup - abc-defg-hij"
    )
    assert own is not None and own.event is standup


def test_an_event_matching_by_time_alone_doesnt_hide_the_one_the_call_is() -> None:
    # Four hours into a five-hour Zoom workshop, an in-person lunch starts: the Zoom call is
    # still the workshop.
    workshop = event("Zoom workshop", -240, 300, location="https://acme.zoom.us/j/555")
    lunch = event("Team lunch", 0)
    found = calendars.confirmed_event([workshop, lunch], NOW, app="Zoom")
    assert found is not None and found.event is workshop


def test_join_opens_the_meeting_not_a_chat_and_keeps_its_passcode() -> None:
    meetup = "https://teams.microsoft.com/l/meetup-join/19%3ameeting_abc%40thread.v2/0"
    teams = event(
        "Planning",
        0,
        url="https://teams.microsoft.com/l/chat/0/0?users=ana@example.com",
        description=f"Join the meeting: {meetup}",
    )
    assert calendars.join_link(teams) == meetup
    zoom = event("Sync", 0, location="https://us02web.zoom.us/j/123?pwd=A%2BB")
    assert calendars.join_link(zoom) == "https://us02web.zoom.us/j/123?pwd=A%2BB"


def test_cached_events_never_read_the_calendar(tmp_path: Path) -> None:
    settings = SimpleNamespace(calendar_names=True, calendar_source="system", calendar_ics="")
    clock = SimpleNamespace(now=1000.0)
    reads: list[datetime] = []
    failing = [False]

    def system(start: datetime, end: datetime) -> list[Event]:
        reads.append(start)
        if failing[0]:
            raise CalendarError("The calendar took too long to answer")
        return [event("Weekly sync", 3)]

    reader = CalendarReader(
        lambda: settings, cache=FeedCache(tmp_path), clock=lambda: clock.now, system=system
    )
    assert reader.cached_events() is None  # nothing read yet: nothing is read for it
    assert reads == []
    reader.next_meetings(NOW, timedelta(minutes=60))
    assert [found.title for found in reader.cached_events()] == ["Weekly sync"]
    assert len(reads) == 1
    clock.now += calendars.CACHED_SECONDS + 1
    assert reader.cached_events() is None  # too old to go by
    failing[0] = True
    with pytest.raises(CalendarError):
        reader.next_meetings(NOW + timedelta(minutes=1), timedelta(minutes=60))
    assert reader.cached_events() is None  # the last read failed
    failing[0] = False
    reader.next_meetings(NOW + timedelta(minutes=2), timedelta(minutes=60))
    assert reader.cached_events()
    settings.calendar_names = False
    assert reader.cached_events() is None  # turned off: nothing from it
