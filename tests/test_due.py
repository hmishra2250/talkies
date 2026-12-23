"""When a to-do is due, from its own words: the right day, or none."""

from __future__ import annotations

import time
from datetime import date, datetime, timedelta

import pytest

from talkies import due

# December 2026: the 21st is a Monday, the 24th a Thursday.
MON, TUE, WED, THU, FRI, SAT, SUN = (datetime(2026, 12, day, 15) for day in range(21, 28))


def day(text: str, held: datetime = TUE) -> str | None:
    found = due.read(text, held)
    return found.day.strftime("%m-%d") if found else None


@pytest.mark.parametrize(
    ("text", "held", "expected"),
    [
        ("You: send Priya the export numbers by Thursday", TUE, "12-24"),
        ("Leo: confirm the release checklist by friday.", TUE, "12-25"),
        ("Send it by Thu", TUE, "12-24"),
        ("Send it by Thursday", FRI, "12-31"),
        ("Send it by Thursday", THU, "12-31"),  # nobody calls today Thursday
        ("Send it this coming Thursday", THU, "12-31"),
        ("Send the numbers no later than Thursday", TUE, "12-24"),
        ("Send the numbers, Thursday at the latest", TUE, "12-24"),
        ("Send the numbers (Thursday)", TUE, "12-24"),
        ("Send the numbers – Thursday", TUE, "12-24"),
        ("Send the numbers, due Thursday", TUE, "12-24"),
        ("By Thursday, send the numbers", TUE, "12-24"),
        ("Ines: bring the onboarding screens on Thursday", TUE, "12-24"),
        ("On Thursday, send Leo the screens", TUE, "12-24"),
        ("Priya will send the numbers by Thursday", TUE, "12-24"),
        ("You to send the numbers on Thursday", TUE, "12-24"),
        ("Send it by EOD Thursday", TUE, "12-24"),
        ("Send it by end of day Thursday", TUE, "12-24"),
        ("Send it by the end of Thursday", TUE, "12-24"),
        ("Send it by 3pm on Thursday", TUE, "12-24"),
        ("Send it by noon Thursday", TUE, "12-24"),
        ("Send it by Thursday 3pm", TUE, "12-24"),
        ("Make sure the tests are green by Friday", TUE, "12-25"),
        ("Send it by Thursday so that we can decide on Friday", TUE, "12-24"),
        ("Send it by Thursday [12:04]", TUE, "12-24"),
        ("Send Thursday’s numbers by Monday", TUE, "12-28"),
        ("Send it Friday", TUE, "12-25"),
        ("Post the update Thursday at 3pm", TUE, "12-24"),
        ("Send the invoice - due by Friday EOD", TUE, "12-25"),
        ("Send the invoice. Deadline: Friday", TUE, "12-25"),
        ("Send Priya the report on Friday’s numbers by Thursday", TUE, "12-24"),
        ("Check the logs this afternoon", TUE, "12-22"),
        ("Don’t forget to send it by Thursday", TUE, "12-24"),
        ("Book a table by Thursday", TUE, "12-24"),
        ("Book a table, Thursday at the latest", TUE, "12-24"),
        ("Get back to Ana on Thursday", TUE, "12-24"),
        # before
        ("Send the agenda before Friday", TUE, "12-24"),
        ("Send the agenda before Friday’s call", TUE, "12-25"),
        ("Send the agenda before Friday's design review", TUE, "12-25"),
        ("Send the agenda in time for Friday's demo", TUE, "12-25"),
        ("Send the agenda before tomorrow", TUE, "12-22"),
        ("Send the agenda before the 24th", TUE, "12-23"),
        # today, tomorrow, in some days
        ("Send Priya the agenda tomorrow", TUE, "12-23"),
        ("Call Priya back tomorrow morning", TUE, "12-23"),
        ("Call Priya back first thing tomorrow", TUE, "12-23"),
        ("Call Priya back today", TUE, "12-22"),
        ("Call Priya back by EOD", TUE, "12-22"),
        ("Call Priya back by the end of the day", TUE, "12-22"),
        ("Call Priya back the day after tomorrow", TUE, "12-24"),
        ("Send the draft in two days", TUE, "12-24"),
        ("Send the draft within 3 days", TUE, "12-25"),
        ("Send the draft within a week", TUE, "12-29"),
        ("Send the draft in two weeks", TUE, "01-05"),
        # the week, the month, the year
        ("Send the draft by the end of the week", TUE, "12-25"),
        ("Send the draft by the end of the week", FRI, "12-25"),
        ("Send the draft by end of week", MON, "12-25"),
        ("Send the draft by the end of next week", TUE, "01-01"),
        ("Send the draft before the weekend", TUE, "12-25"),
        ("Read the draft over the weekend", TUE, "12-27"),
        ("Send the draft by the end of the month", TUE, "12-31"),
        ("Send the draft at the end of the month", TUE, "12-31"),
        ("Send the draft by EOM", TUE, "12-31"),
        ("Send the draft by the end of next month", TUE, "01-31"),
        ("Send the draft by the end of January", TUE, "01-31"),
        ("Send the draft by the end of the year", TUE, "12-31"),
        ("Send the draft by the end of the month", datetime(2027, 2, 10, 9), "02-28"),
        ("Send the draft by the end of the month", datetime(2028, 2, 29, 9), "02-29"),
        ("Send the draft by the end of next month", datetime(2027, 1, 31, 9), "02-28"),
        # dates
        ("Send the draft by the 28th", TUE, "12-28"),
        ("Send the draft by the 12th", TUE, "01-12"),
        ("Send the draft by January 12", TUE, "01-12"),
        ("Send the draft by Jan 12th", TUE, "01-12"),
        ("Send the draft by 12 January", TUE, "01-12"),
        ("Send the draft by the 12th of January", TUE, "01-12"),
        ("Send the draft by January 12, 2027", TUE, "01-12"),
        ("Send the draft by 2027-01-12", TUE, "01-12"),
        ("Send the draft by December 22", TUE, "12-22"),
        ("Send the draft by Monday, December 28", TUE, "12-28"),
        ("Send the draft by Monday the 28th", TUE, "12-28"),
        ("Send the draft by Thursday the 24th", THU, "12-24"),
        ("Send the draft by May 5", datetime(2027, 4, 20, 9), "05-05"),
        ("Send May the draft by March 3", datetime(2027, 2, 20, 9), "03-03"),
        # next
        ("Send it by next Friday", FRI, "01-01"),
        ("Send it by next Monday", THU, "12-28"),
        ("Send it by Thursday next week", TUE, "12-31"),
        ("Send it next week on Thursday", TUE, "12-31"),
        ("Send it by this Friday", TUE, "12-25"),
    ],
)
def test_the_day_is_read_from_the_words(text: str, held: datetime, expected: str | None) -> None:
    assert day(text, held) == expected


@pytest.mark.parametrize(
    "text",
    [
        "Write one page on how single sign-on will work",
        "Send it by three",
        "Send it by 3",
        "Send it by 5 pm",
        "Send it before the next call",
        "Send it by our next meeting",
        "Send it soon",
        "Send it by next Friday",  # on a Tuesday: three days away, or ten
        "Send it by next Thursday",
        "Send it by next week",  # its Monday, or its Friday
        "Send it early next week",
        "Send it by mid-January",
        "Send it in January",
        "Send it by March",
        "Send it by May",
        "Get it reviewed by May",
        "Get it approved by April",
        "Ask May about the budget",
        "March the numbers over to Ana",
        "Try the new version with the March archive",
        "Send Noor the two dates for next week",
        "Look at the Thursday thing",
        "Do the Thursday thing",
        "Prepare the Friday demo",
        "Send Thursday’s numbers to Priya",
        "Send Priya the numbers from Thursday",
        "Send Priya the numbers of last Thursday",
        "Move the review to Friday",
        "Move the review from Thursday to Friday",
        "Cancel Thursday",
        "Confirm Thursday",
        "Confirm tomorrow",
        "Prepare slides for tomorrow",
        "Prepare for the call on Thursday",
        "Book a room for Thursday",
        "Send the document we discussed on Monday",
        "Send the pictures shown on Monday",
        "Find out whether legal signs by Friday",
        "Confirm that legal signs by Friday",
        "Ask Sam to send it by Friday",
        "Ask Sam if he can send it by Friday",
        "Tell the team we ship on Friday",
        "Follow up on Thursday’s numbers",
        "Follow up on Thursday numbers",
        "Send it by Thursday or Friday",
        "Send it by Thursday/Friday",
        "Send it between Monday and Wednesday",
        "Send the draft by Thursday and the final by Monday",
        "Send it, but not before Friday",
        "Send it no earlier than Friday",
        "Wait until Friday",
        "Keep it running until Friday",
        "Send it after Friday",
        "Send a report every Friday",
        "Send a report on Fridays",
        "Send it by Friday week",
        "Send it a week from Friday",
        "Send it a week from tomorrow",
        "Send it in a day or two",
        "Send it in two or three days",
        "Send it by the 22nd",  # today, or in a month
        "Send it by the third review",
        "Meet on the 12th floor",
        "Get it signed by the 3rd party",
        "Send it by Monday the 29th",  # which is a Tuesday
        "Send it by February 30",
        "Send it by December 1",  # three weeks ago
        "Send it by December 1, 2026",
        "Send it by 1/12",
        "Send it by Thursday 31",
        "Send it by Thursday, or Friday if needed",
        "Send it by Thursday (or Friday)",
        "Send it by Thursday at the earliest",
        "Do not send it by Thursday",
        "Review the tickets due today",
        "Chase the invoices due by December 31",
        "Tell Ana the new date, January 12",
        "Remind the team of the deadline: Friday",
        "Book a table on Friday",
        "Book the train to Bonn (Monday)",
        "Leo: back on Monday",
        "Leo: out next week",
        "Extend the pilot until the end of January",
        "Prepare the month-end close",
        "Send the report by Friday every week",
        "Close the books by the 5th of each month",
        "Archive everything before January 1",
        "Delete the recordings from before December 28",
        "Renew the certificate, it expires on January 3",
        "Renew the certificate expiring on January 3",
        "Update the page on May 5",
        "Move everything due by Friday to Monday",
        "Extend the trial by two weeks",
        "Reply to Sam, who needs an answer by Friday",
        "Send Ana two options, Monday and Friday",
        "Protect the panel from sun by the window",
        "She sat by the window",
        "",
    ],
)
def test_without_a_day_that_is_certain_there_is_none(text: str) -> None:
    assert day(text, TUE) is None


def test_a_day_a_short_month_does_not_have_is_none() -> None:
    february, april = datetime(2027, 2, 10, 9), datetime(2027, 4, 5, 9)
    assert day("Send it by the 31st", february) is None
    assert day("Send it by the 31st", april) is None
    assert day("Send it by the 31st", datetime(2027, 3, 5, 9)) == "03-31"
    assert day("Send it by the 30th", datetime(2027, 1, 31, 9)) is None


@pytest.mark.parametrize("held", [SAT, SUN])
def test_the_end_of_the_week_on_a_weekend_is_not_sure(held: datetime) -> None:
    assert day("Send it by the end of the week", held) is None
    assert day("Finish the draft this week", held) is None
    assert day("Send it by next Friday", SUN) is None


def test_after_midnight_only_what_both_days_agree_on() -> None:
    night = datetime(2026, 12, 25, 0, 30)  # Thursday's late call, or Friday's first
    assert day("Call Priya back tomorrow", night) is None
    assert day("Send it by Friday", night) is None
    assert day("Send it by Monday", night) == "12-28"
    assert day("Send it by the end of the month", night) == "12-31"
    assert day("Call Priya back tomorrow", datetime(2026, 12, 25, 6)) == "12-26"
    # Begun before midnight, over after it.
    began, over = datetime(2026, 12, 24, 23, 30), datetime(2026, 12, 25, 0, 40)
    assert due.read("Call Priya back tomorrow", began, over) is None
    assert due.read("Send it by Monday", began, over) == due.Due(date(2026, 12, 28))


def test_a_week_is_a_week_and_not_a_day_of_it() -> None:
    this = due.read("Finish the draft this week", TUE)
    after = due.read("Finish the draft next week", TUE)
    assert this == due.Due(date(2026, 12, 25), week=True)
    assert after == due.Due(date(2027, 1, 1), week=True)

    def says(found: due.Due, on: int) -> tuple[str, str]:
        shown = due.shown(found, date(2026, 12, 1) + timedelta(days=on - 1))
        return shown["when"], shown["says"]

    assert says(after, 22) == ("later", "Due next week")
    assert says(this, 22) == ("later", "Due this week")
    assert says(this, 25) == says(this, 27) == ("today", "Due this week")
    assert says(this, 28) == ("late", "Was due last week")
    assert says(this, 28 + 7) == ("late", "Was due 2 weeks ago")


def test_the_day_is_said_in_words() -> None:
    found = due.Due(date(2026, 12, 24))
    said = [
        due.shown(found, date(2026, 12, 24) + timedelta(days=away))["says"]
        for away in (-20, -7, -6, -2, -1, 0, 1, 2, 6, 7)
    ]
    assert said == [
        "Due December 24",
        "Due December 24",
        "Due Thursday",
        "Due Thursday",
        "Due tomorrow",
        "Due today",
        "Was due yesterday",
        "Was due Thursday",
        "Was due Thursday",
        "Was due December 24",
    ]
    assert due.shown(found, date(2026, 12, 22)) == {
        "day": "2026-12-24",
        "when": "later",
        "says": "Due Thursday",
    }


@pytest.fixture
def zone(monkeypatch: pytest.MonkeyPatch):
    def at(name: str) -> None:
        monkeypatch.setenv("TZ", name)
        time.tzset()

    yield at
    monkeypatch.undo()
    time.tzset()


def test_the_day_is_the_one_where_the_user_is(zone) -> None:
    # Wednesday evening in New York is Thursday morning in Kolkata.
    row = {"created_at": "2026-12-24T01:00:00+00:00", "duration_seconds": 600}
    zone("Asia/Kolkata")
    assert due.of("Call Priya back tomorrow", row, {})[0] == due.Due(date(2026, 12, 25))
    assert due.of("Send it by Thursday", row, {})[0] == due.Due(date(2026, 12, 31))
    zone("America/New_York")
    assert due.of("Call Priya back tomorrow", row, {})[0] == due.Due(date(2026, 12, 24))
    assert due.of("Send it by Thursday", row, {})[0] == due.Due(date(2026, 12, 24))


def test_what_the_user_said_goes_before_the_words() -> None:
    row = {"created_at": TUE.astimezone().isoformat(), "duration_seconds": 600}
    text = "Send it by Thursday"
    assert due.of(text, row, {}) == (due.Due(date(2026, 12, 24)), False)
    assert due.of(text, row, {"due": {text: "2026-12-30"}}) == (due.Due(date(2026, 12, 30)), True)
    assert due.of(text, row, {"due": {text: ""}}) == (None, True)
    assert due.of(text, row, {"due": "nonsense"})[0] == due.Due(date(2026, 12, 24))
    assert due.of(text, {"created_at": "nonsense"}, {}) == (None, False)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Anna: die Zahlen bis Donnerstag schicken", "12-24"),
        ("Die Zahlen bis spätestens Freitag schicken", "12-25"),
        ("Die Zahlen bis morgen schicken", "12-23"),
        ("Die Zahlen bis Ende der Woche schicken", "12-25"),
        ("Die Zahlen bis Ende des Monats schicken", "12-31"),
        ("Die Zahlen bis zum 28. schicken", "12-28"),
        ("Die Zahlen vor Freitag schicken", "12-24"),
        ("Die Zahlen bis zum 12. Januar schicken", None),
        ("Klären, ob die Zahlen bis Freitag kommen", None),
        ("Die Zahlen bis Montag oder Dienstag schicken", None),
        ("Die Zahlen vom Donnerstag schicken", None),
        ("Morgen telefonieren", None),
    ],
)
def test_the_plain_forms_of_german(text: str, expected: str | None) -> None:
    assert day(text, TUE) == expected
