"""A day as it was said, and the update made of it (day.py, day.js)."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from test_web_app import run_page

from talkies import day, window_home
from talkies.store import TranscriptStore

DAY = date(2026, 12, 22)
SUMMARY = """## Weekly planning
**Decisions**
- Launch stays on January 20
**Action items**
- [ ] You: send Leo the release list
- [x] You: fix the export
- [ ] Priya: book the room
"""


@pytest.fixture
def store(tmp_path: Path) -> TranscriptStore:
    return TranscriptStore(tmp_path / "history.sqlite3")


def _at(hour: int, minute: int = 0, *, on: date = DAY) -> datetime:
    return datetime(on.year, on.month, on.day, hour, minute).astimezone()


# What the window adds to the service's day: what was left out, added and opened.
CHOSEN = "out: new Set(), added: new Set(), open: new Set()"


def _keep(store: TranscriptStore, text: str, at: datetime, **more) -> int:
    kept = {"mode": "dictation", "metadata": {}, "audio_path": None, "note_path": None, **more}
    kept.setdefault("app_name", "Slack" if kept["mode"] == "dictation" else None)
    return store.save(text=text, created_at=at, **kept)


def _meeting(store: TranscriptStore, at: datetime, title: str, summary: str = "", **more) -> int:
    metadata = {"title": title, "summary": summary, **more}
    return _keep(store, "Said", at, mode="meeting", duration_seconds=1500, metadata=metadata)


class _Service:
    def __init__(self, store: TranscriptStore) -> None:
        self.store = store


def _day(store: TranscriptStore, first: date = DAY, days: int = 1) -> dict:
    asked = {"command": "home_day", "first": first.isoformat(), "days": str(days)}
    return window_home.run(_Service(store), asked)


def test_dictations_close_together_in_one_app_are_one_stretch(store: TranscriptStore) -> None:
    _keep(store, "One two.", _at(9))
    _keep(store, "Three.", _at(9, 25))
    _keep(store, "Four.", _at(9, 50))  # within half an hour of the last, not of the first
    _keep(store, "Elsewhere.", _at(9, 55), app_name="Mail")
    _keep(store, "Much later.", _at(11))
    _keep(store, "The day before.", _at(23, 59, on=DAY - timedelta(days=1)))
    _keep(store, "The day after.", _at(0, on=DAY + timedelta(days=1)))
    answer = _day(store)
    assert [(item["app"], len(item["lines"])) for item in answer["items"]] == [
        ("Slack", 3),
        ("Mail", 1),
        ("Slack", 1),
    ]
    assert answer["items"][0]["words"] == 4
    assert (answer["before"], answer["after"]) == ("2026-12-21", "2026-12-23")


def test_the_update_has_what_was_decided_done_and_is_still_yours_to_do(
    store: TranscriptStore,
) -> None:
    fixed = _at(16).isoformat()
    _meeting(store, _at(10), "Weekly planning", SUMMARY, ticked={"You: fix the export": fixed})
    _meeting(store, _at(14), "Coffee with Noor")
    update = _day(store)["update"]
    assert [(line["text"], line["from"]) for line in update["did"]] == [
        ("Launch stays on January 20", "Weekly planning"),
        ("Fix the export", "Weekly planning"),
        ("Met: Coffee with Noor", ""),
    ]
    assert [line["text"] for line in update["todo"]] == ["Send Leo the release list"]
    assert "due" not in update["todo"][0]
    # Ticked that day, not the next.
    after = _day(store, DAY + timedelta(days=1))["update"]
    assert after["did"] == [] and len(after["todo"]) == 1


def test_what_is_from_notes_out_of_date_says_so_as_it_is_pasted(
    store: TranscriptStore, tmp_path: Path
) -> None:
    """The meeting was corrected after its write-up: what that says stays, marked as on Home."""

    fixed = {"You: fix the export": _at(16).isoformat()}
    _meeting(
        store, _at(10), "Weekly planning", SUMMARY, ticked=fixed, summary_basis="an older text"
    )
    _meeting(store, _at(14), "Coffee with Noor", "**Decisions**\n- Tea next time.\n")
    answer = _day(store)
    text = run_page(tmp_path, f"return dayText({{ ...{json.dumps(answer)}, {CHOSEN} }});")
    old = "(Weekly planning, notes out of date)"
    assert [line for line in text.splitlines() if line.startswith("- ")] == [
        f"- Launch stays on January 20 {old}",
        "- Tea next time (Coffee with Noor)",
        f"- Fix the export {old}",
        f"- Send Leo the release list {old}",
    ]
    page = run_page(
        tmp_path,
        f"const day = {{ ...{json.dumps(answer)}, {CHOSEN} }};"
        "return [dayUpdate(day), ...day.items.map((item) => dayItem(item, day))]"
        '.map((html) => html.split("notes out of date").length - 1);',
    )
    assert page == [3, 1, 0]


def test_one_ticked_before_the_time_was_kept_is_not_said_to_be_done_that_day(
    store: TranscriptStore,
) -> None:
    _meeting(store, _at(10), "Weekly planning", SUMMARY)
    assert [line["text"] for line in _day(store)["update"]["did"]] == ["Launch stays on January 20"]


def test_what_is_private_is_counted_and_never_quoted(store: TranscriptStore) -> None:
    _keep(store, "Secret words", _at(9), metadata={"private": True})
    _meeting(store, _at(10), "Secret title", SUMMARY, private=True)
    _keep(store, "Thrown away", _at(11), status="cancelled")
    answer = _day(store)
    assert answer["private"] == 2 and answer["items"] == []
    assert answer["update"] == {"did": [], "todo": [], "more": 0}
    for hidden in ("Secret", "Thrown", "Launch", "Leo"):
        assert hidden not in str(answer)


def test_a_week_and_a_day_that_is_none(store: TranscriptStore) -> None:
    for back in range(9):
        _keep(store, f"Day {back}", _at(12, on=DAY - timedelta(days=back)))
    assert len(_day(store, DAY - timedelta(days=6), 7)["items"]) == 7
    refused = window_home.run(_Service(store), {"command": "home_day", "first": "soon"})
    assert refused == {"ok": False, "error": "That is no day Talkies can read"}


def test_a_long_dictation_is_cut_at_a_sentence_or_a_word() -> None:
    assert day.brief_line("Short. Also short.") == "Short. Also short."
    assert day.brief_line("One sentence. " + "word " * 60) == "One sentence."
    cut = day.brief_line("word " * 60)
    assert cut.endswith("word…") and len(cut) <= day.LINE_CHARS + 1


PAGE = """
const line = (id, text) => ({ id, at: "2026-12-23T09:00:00+05:30", text });
const answer = { ok: true, today: "2026-12-24", first: "2026-12-23", days: 1, before: "2026-12-22",
  after: "", words: 9, private: 1,
  items: [{ kind: "said", app: "Slack", at: "2026-12-23T09:00:00+05:30",
    until: "2026-12-23T09:20:00+05:30", words: 4, lines: [line(1, "Pushed the fix."),
    line(2, "<b>")] }],
  update: { more: 0, did: [{ text: "Launch stays", from: "Weekly", id: 9 }],
    todo: [{ text: "Send the list.", from: "Weekly", id: 9 }] } };
H.routes["/api/day"] = () => answer;
H.routes["/api/day/copy"] = () => ({ ok: true });
const click = (dataset) => onClick({
  target: { closest: (sel) => (sel === "[data-action]" ? { dataset } : null) } });
go("day");
await H.advance(0);
"""


def test_the_page_copies_the_lines_left_in_and_those_added(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
const items = () => nodes.page.querySelector('[data-region="day-items"]').innerHTML;
const folded = items();
await click({ action: "day-fold", key: "1" });
const opened = items();
await click({ action: "day-add", id: "1" });
await onChange({ target: { dataset: { input: "day-line", key: "9 Launch stays", id: "" },
  value: "", checked: false } });
await click({ action: "day-copy" });
const sent = H.requests.filter((r) => r.path === "/api/day/copy").map((r) => r.body);
return { folded, opened, sent, title: headerTitle() };
""",
    )
    assert "2 dictations" in result["folded"] and "&lt;b&gt;" not in result["folded"]
    assert "&lt;b&gt;" in result["opened"] and "1 private item left out" in result["opened"]
    text = result["sent"][0]["text"]
    assert text.endswith("\n- Pushed the fix\n\nStill to do\n- Send the list (Weekly)")
    assert "Launch" not in text
