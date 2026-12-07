"""The iCalendar reader (ics.py), on invented calendars."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from talkies import ics

BERLIN = ZoneInfo("Europe/Berlin")
NEW_YORK = ZoneInfo("America/New_York")


def calendar(*events: str, extra: str = "") -> str:
    body = "".join(f"BEGIN:VEVENT\r\n{event.strip()}\r\nEND:VEVENT\r\n" for event in events)
    head = "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Talkies tests//EN\r\n"
    return f"{head}{extra}{body}END:VCALENDAR\r\n"


def window(first: datetime, last: datetime, text: str) -> list[ics.Event]:
    return ics.events(text, first, last)


DECEMBER = (datetime(2026, 12, 1, tzinfo=UTC), datetime(2027, 1, 1, tzinfo=UTC))


def test_a_timed_event_in_a_named_zone_with_folded_escaped_text_and_attendees() -> None:
    text = calendar(
        """
UID:launch-1@example.com
DTSTART;TZID=Europe/Berlin:20261207T100000
DTEND;TZID=Europe/Berlin:20261207T103000
SUMMARY:Launch review\\, part 2
DESCRIPTION:Agenda:\\n1. Dates\\n2. Owners
LOCATION:https://meet.google.com/abc-defg-hij
ORGANIZER;CN=Ana Lopez:mailto:ana@example.com
ATTENDEE;CN="Lopez, Ana";PARTSTAT=ACCEPTED:mailto:ana@example.com
ATTENDEE;CN=Ben Okafor;PARTSTAT=DECLINED:mailto:ben@exam
 ple.com
ATTENDEE;CUTYPE=ROOM;CN=Room 4:mailto:room4@example.com
ATTENDEE:mailto:chris@example.com
"""
    )
    [event] = window(*DECEMBER, text)
    assert event.title == "Launch review, part 2"
    assert event.start == datetime(2026, 12, 7, 9, 0, tzinfo=UTC)
    assert event.end - event.start == timedelta(minutes=30)
    assert event.description == "Agenda:\n1. Dates\n2. Owners"
    assert event.location == "https://meet.google.com/abc-defg-hij"
    assert event.organizer == "Ana Lopez"
    assert [(a.name, a.email, a.status, a.kind) for a in event.attendees] == [
        ("Lopez, Ana", "ana@example.com", "accepted", "person"),
        ("Ben Okafor", "ben@example.com", "declined", "person"),
        ("Room 4", "room4@example.com", "", "room"),
        ("", "chris@example.com", "", "person"),
    ]
    assert not event.all_day and not event.recurring


def test_weekly_meeting_keeps_its_local_time_across_daylight_saving() -> None:
    # Daylight saving ends in New York on 1 November 2026: 10:00 stays 10:00, UTC moves.
    text = calendar(
        """
UID:sync@example.com
DTSTART;TZID=America/New_York:20261019T100000
DTEND;TZID=America/New_York:20261019T103000
RRULE:FREQ=WEEKLY;BYDAY=MO,WE;COUNT=6
SUMMARY:Weekly sync
"""
    )
    found = window(datetime(2026, 10, 1, tzinfo=UTC), datetime(2026, 12, 1, tzinfo=UTC), text)
    starts = [event.start.astimezone(NEW_YORK) for event in found]
    assert [start.date() for start in starts] == [
        date(2026, 10, 19),
        date(2026, 10, 21),
        date(2026, 10, 26),
        date(2026, 10, 28),
        date(2026, 11, 2),
        date(2026, 11, 4),
    ]
    assert {start.hour for start in starts} == {10}
    assert found[0].start.astimezone(UTC).hour == 14 and found[-1].start.astimezone(UTC).hour == 15
    assert all(event.recurring for event in found)


def test_exdate_removes_and_recurrence_id_moves_an_occurrence() -> None:
    text = calendar(
        """
UID:standup@example.com
DTSTART;TZID=Europe/Berlin:20261130T093000
DURATION:PT15M
RRULE:FREQ=DAILY;BYDAY=MO,TU,WE,TH,FR;UNTIL=20261211T235959Z
EXDATE;TZID=Europe/Berlin:20261202T093000
SUMMARY:Standup
""",
        """
UID:standup@example.com
RECURRENCE-ID;TZID=Europe/Berlin:20261204T093000
DTSTART;TZID=Europe/Berlin:20261204T110000
DTEND;TZID=Europe/Berlin:20261204T111500
SUMMARY:Standup (moved)
""",
        """
UID:standup@example.com
RECURRENCE-ID:20261209T083000Z
DTSTART:20261209T083000Z
STATUS:CANCELLED
SUMMARY:Standup
""",
    )
    found = window(*DECEMBER, text)
    local = [
        (event.start.astimezone(BERLIN).strftime("%a %d %H:%M"), event.title) for event in found
    ]
    assert local == [
        ("Tue 01 09:30", "Standup"),
        ("Thu 03 09:30", "Standup"),
        ("Fri 04 11:00", "Standup (moved)"),
        ("Mon 07 09:30", "Standup"),
        ("Tue 08 09:30", "Standup"),
        ("Thu 10 09:30", "Standup"),
        ("Fri 11 09:30", "Standup"),
    ]
    assert all(event.end - event.start == timedelta(minutes=15) for event in found)


def test_all_day_events_span_whole_local_days() -> None:
    text = calendar(
        """
UID:offsite@example.com
DTSTART;VALUE=DATE:20261214
DTEND;VALUE=DATE:20261216
SUMMARY:Team offsite
""",
        """
UID:holiday@example.com
DTSTART;VALUE=DATE:20261225
SUMMARY:Holiday
RRULE:FREQ=YEARLY
""",
    )
    found = window(datetime(2026, 12, 1, tzinfo=UTC), datetime(2028, 1, 1, tzinfo=UTC), text)
    assert [(event.title, event.all_day) for event in found] == [
        ("Team offsite", True),
        ("Holiday", True),
        ("Holiday", True),
    ]
    offsite = found[0]
    assert offsite.start == datetime(2026, 12, 14).astimezone()
    assert offsite.end == datetime(2026, 12, 16).astimezone()
    assert found[2].start == datetime(2027, 12, 25).astimezone()


def test_monthly_and_yearly_rules_by_weekday_position_and_day_of_month() -> None:
    text = calendar(
        """
UID:review@example.com
DTSTART:20260908T150000Z
DTEND:20260908T160000Z
RRULE:FREQ=MONTHLY;BYDAY=2TU
SUMMARY:Monthly review
""",
        """
UID:retro@example.com
DTSTART:20260925T150000Z
DTEND:20260925T160000Z
RRULE:FREQ=MONTHLY;BYDAY=-1FR
SUMMARY:Retro
""",
        """
UID:invoice@example.com
DTSTART:20260131T080000Z
DTEND:20260131T081500Z
RRULE:FREQ=MONTHLY
SUMMARY:Invoices
""",
        """
UID:last-weekday@example.com
DTSTART:20260130T170000Z
DTEND:20260130T173000Z
RRULE:FREQ=MONTHLY;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=-1
SUMMARY:Month end
""",
        """
UID:thanks@example.com
DTSTART:20251127T180000Z
DTEND:20251127T200000Z
RRULE:FREQ=YEARLY;BYMONTH=11;BYDAY=4TH
SUMMARY:Thanksgiving dinner
""",
    )
    found = window(datetime(2026, 11, 1, tzinfo=UTC), datetime(2027, 1, 1, tzinfo=UTC), text)
    by_title: dict[str, list[date]] = {}
    for event in found:
        by_title.setdefault(event.title, []).append(event.start.astimezone(UTC).date())
    assert by_title == {
        "Monthly review": [date(2026, 11, 10), date(2026, 12, 8)],
        "Retro": [date(2026, 11, 27), date(2026, 12, 25)],
        # The 31st: November has none, so it is skipped.
        "Invoices": [date(2026, 12, 31)],
        "Month end": [date(2026, 11, 30), date(2026, 12, 31)],
        "Thanksgiving dinner": [date(2026, 11, 26)],
    }


def test_every_other_week_counts_weeks_from_the_first() -> None:
    text = calendar(
        """
UID:one-on-one@example.com
DTSTART;TZID=Europe/Berlin:20261103T140000
DTEND;TZID=Europe/Berlin:20261103T143000
RRULE:FREQ=WEEKLY;INTERVAL=2;BYDAY=TU
SUMMARY:1:1 with Ana
"""
    )
    found = window(*DECEMBER, text)
    assert [event.start.astimezone(BERLIN).date() for event in found] == [
        date(2026, 12, 1),
        date(2026, 12, 15),
        date(2026, 12, 29),
    ]


def test_windows_zone_names_floating_times_and_unknown_zones() -> None:
    zone = """BEGIN:VTIMEZONE\r
TZID:Custom Office Time\r
BEGIN:STANDARD\r
DTSTART:16010101T000000\r
TZOFFSETFROM:+0530\r
TZOFFSETTO:+0530\r
END:STANDARD\r
END:VTIMEZONE\r
"""
    text = calendar(
        """
UID:outlook@example.com
DTSTART;TZID=Pacific Standard Time:20261208T090000
DTEND;TZID=Pacific Standard Time:20261208T100000
SUMMARY:Outlook meeting
""",
        """
UID:mozilla@example.com
DTSTART;TZID=/mozilla.org/20050126_1/America/New_York:20261208T090000
SUMMARY:Thunderbird meeting
""",
        """
UID:custom@example.com
DTSTART;TZID=Custom Office Time:20261208T090000
DTEND;TZID=Custom Office Time:20261208T093000
SUMMARY:Custom zone
""",
        """
UID:floating@example.com
DTSTART:20261208T090000
DTEND:20261208T093000
SUMMARY:Floating
""",
        extra=zone,
    )
    found = {event.title: event for event in window(*DECEMBER, text)}
    assert found["Outlook meeting"].start == datetime(2026, 12, 8, 17, tzinfo=UTC)
    assert found["Thunderbird meeting"].start == datetime(2026, 12, 8, 14, tzinfo=UTC)
    # No DTEND or DURATION: an hour.
    assert found["Thunderbird meeting"].end - found["Thunderbird meeting"].start == timedelta(
        hours=1
    )
    assert found["Custom zone"].start == datetime(2026, 12, 8, 3, 30, tzinfo=UTC)
    assert found["Floating"].start == datetime(2026, 12, 8, 9).astimezone()


def test_cancelled_events_and_rules_it_does_not_expand() -> None:
    text = calendar(
        """
UID:gone@example.com
DTSTART:20261208T090000Z
STATUS:CANCELLED
SUMMARY:Cancelled
""",
        """
UID:hourly@example.com
DTSTART:20261208T090000Z
DURATION:PT10M
RRULE:FREQ=HOURLY;COUNT=5
SUMMARY:Hourly check
""",
        """
UID:ended@example.com
DTSTART:20261101T090000Z
RRULE:FREQ=DAILY;COUNT=3
SUMMARY:Ended in November
""",
    )
    assert [event.title for event in window(*DECEMBER, text)] == ["Hourly check"]


def test_rdate_adds_occurrences_and_garbage_is_ignored() -> None:
    text = (
        calendar(
            """
UID:extra@example.com
DTSTART:20261201T100000Z
DTEND:20261201T110000Z
RDATE:20261203T100000Z,20261210T120000Z
SUMMARY:Planning
""",
            """
UID:broken@example.com
DTSTART:yesterday
SUMMARY:Broken
""",
        )
        + "not a line\r\nEND:VTODO\r\n"
    )
    found = window(*DECEMBER, text)
    assert [event.start.day for event in found] == [1, 3, 10]
    assert found[2].start.hour == 12


def test_line_parsing_and_durations() -> None:
    assert ics.parse_line('ATTENDEE;CN="Doe: Jane";ROLE=CHAIR:mailto:jane@example.com') == (
        "ATTENDEE",
        {"CN": "Doe: Jane", "ROLE": "CHAIR"},
        "mailto:jane@example.com",
    )
    assert ics.parse_line("no colon here") is None
    assert ics.parse_duration("PT1H30M") == timedelta(hours=1, minutes=30)
    assert ics.parse_duration("P1W") == timedelta(weeks=1)
    assert ics.parse_duration("-P1DT2H") == -timedelta(days=1, hours=2)
    assert ics.parse_duration("P") is None
    assert ics.resolve_zone("Not/A_Zone") is None
    assert ics.resolve_zone("../../etc/passwd") is None


def _one(body: str) -> str:
    return (
        f"BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:a\nSUMMARY:Sync\n{body}\nEND:VEVENT\nEND:VCALENDAR\n"
    )


def test_daily_rules_keep_their_day_filters_and_unexpanded_parts_count_once() -> None:
    window = (datetime(2026, 11, 1, tzinfo=UTC), datetime(2027, 3, 1, tzinfo=UTC))
    monthly_ish = ics.events(
        _one("DTSTART:20261201T100000Z\nRRULE:FREQ=DAILY;BYMONTHDAY=1;COUNT=3"), *window
    )
    assert [event.start.date().isoformat() for event in monthly_ish] == [
        "2026-12-01",
        "2027-01-01",
        "2027-02-01",
    ]
    by_hour = ics.events(_one("DTSTART:20261201T100000Z\nRRULE:FREQ=DAILY;BYHOUR=9,10"), *window)
    assert len(by_hour) == 1  # documented: such an event counts on its first date only


def test_one_broken_event_leaves_the_others_and_rdates_dont_run_away() -> None:
    text = (
        "BEGIN:VCALENDAR\n"
        "BEGIN:VEVENT\nUID:a\nSUMMARY:Bad month\nDTSTART:20200101T100000Z\n"
        "RRULE:FREQ=YEARLY;BYMONTH=13\nEND:VEVENT\n"
        "BEGIN:VEVENT\nUID:b\nSUMMARY:Long\nDTSTART:20261202T100000Z\nDURATION:P99999999W\n"
        "END:VEVENT\n"
        "BEGIN:VEVENT\nUID:c\nSUMMARY:Birthday\nDTSTART:20200101T100000Z\nRRULE:FREQ=YEARLY\n"
        "RDATE:20261205T100000Z\nEND:VEVENT\n"
        "BEGIN:VEVENT\nUID:d\nSUMMARY:Review\nDTSTART:20261203T100000Z\nEND:VEVENT\n"
        "END:VCALENDAR\n"
    )
    found = ics.events(text, datetime(2026, 12, 1, tzinfo=UTC), datetime(2027, 1, 1, tzinfo=UTC))
    assert [event.title for event in found] == ["Review", "Birthday"]  # the broken ones left out
