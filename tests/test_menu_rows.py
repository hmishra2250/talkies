"""The menu bar's live rows: the recording under way, the last words said, the next meeting."""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import time
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from test_linux_tray import READY, click, item_id, labels, make_tray
from test_service import service

from talkies import calendars, macos_app, menu_rows
from talkies.config import DEFAULT_CONFIG, SWITCHES
from talkies.ics import Event
from talkies.store import is_private

NOW = datetime(2026, 12, 24, 18, 50).astimezone()
TITLE = "Design review"


def _event(title: str = TITLE, minutes: float = 11, link: str = "https://meet.google.com/abc"):
    start = NOW + timedelta(minutes=minutes)
    return {"title": title, "start": start.isoformat(), "uid": f"{title}-1", "link": link}


def _said(number: int, text: str, **more) -> dict:
    return {"id": number, "text": text, "where": "Slack, 18:46", **more}


def _menu(rows: dict, *, now=NOW, **status):
    status = {**READY, **status, "menu": {"said": [], "recording": "", "next": None, **rows}}
    state = macos_app.menu_state(status, now=now)
    return macos_app.menu_items(state, status)


def _titles(items) -> list[str]:
    return ["-" if item.separator else item.title for item in items]


def _recording(mode: str = "meeting", **more) -> dict:
    began = (NOW - timedelta(minutes=24, seconds=10)).isoformat()
    return {"state": "recording", "mode": mode, "started_at": began, **more}


# ---- the menu ------------------------------------------------------------------------------------


def test_at_rest_the_last_words_and_the_next_meeting_come_first(monkeypatch) -> None:
    label = menu_rows.next_label
    monkeypatch.setattr(menu_rows, "next_label", lambda event: label(event, NOW))
    said = [_said(9, "“Hi Maya, here’s the…”"), _said(8, "“Yes.”"), _said(7, "Private dictation")]
    items = _menu({"said": said, "next": {**_event(), "join": True, "event": "that one"}})
    assert _titles(items)[:6] == [
        "Talkies is ready",
        "Hold Right Control to dictate, double-tap for hands-free",
        "Last: “Hi Maya, here’s the…”",
        "Next: Design review in 11 min",
        "-",
        "Start Dictation",
    ]
    last, coming = items[2], items[3]
    assert (last.action, last.represented, last.key, last.modifiers) == (
        *("pasteSaid:", "9", "v", "ctrl+cmd"),
    )
    assert [(item.title, item.action, item.represented) for item in coming.submenu] == [
        ("Join and Record", "joinNext:", "that one")
    ]
    assert "Paste Last Transcript" not in _titles(items)  # the last one's row is that
    recent = next(item for item in items if item.title == "Recent")
    assert [(item.title, item.trailing, item.represented) for item in recent.submenu] == [
        ("“Yes.”", "Slack, 18:46", "8"),
        ("Private dictation", "Slack, 18:46", "7"),
    ]


def test_without_a_link_there_is_nothing_to_join() -> None:
    row = next(
        item
        for item in _menu({"next": {**_event(), "join": False, "event": "x"}})
        if TITLE in item.title
    )
    assert not row.submenu and not row.enabled


def test_a_recording_names_its_meeting_and_holds_its_controls() -> None:
    items = _menu({"recording": "Weekly sync"}, **_recording(can_pause=True, pause_key="p"))
    first = items[0]
    assert (first.title, first.trailing, first.enabled) == (
        "● Recording Weekly sync",
        "24:10",
        True,
    )
    assert _titles(first.submenu) == ["Stop and Save", "Pause Recording", "Cancel Recording"]
    assert not {"Stop and Save", "Pause Recording", "Cancel Recording"} & set(_titles(items))
    assert "Stop Meeting Recording" in _titles(items)  # one click away, as before

    paused = _recording(can_pause=True, paused=True, recorded=1450)
    first = _menu({"recording": "Weekly sync"}, **paused)[0]
    assert (first.title, first.trailing) == ("Paused: Weekly sync", "24:10")
    assert _titles(first.submenu)[1] == "Resume Recording"
    assert _menu({}, **_recording())[0].title == "● Recording a meeting"
    first = _menu({}, **_recording("dictation"))[0]
    assert first.title == "● Listening"
    assert _titles(first.submenu) == ["Stop and Paste", "Cancel Recording"]


def test_while_a_meeting_records_the_next_can_be_joined_and_words_pasted() -> None:
    coming = {"next": {**_event(), "join": True, "event": "x"}}
    row = next(item for item in _menu(coming, **_recording()) if TITLE in item.title)
    assert (row.submenu[0].title, row.submenu[0].enabled) == ("Join", True)
    said = {"said": [_said(9, "“Hi”"), _said(8, "“Yes”")]}
    for mode, pastes in (("meeting", True), ("note", True), ("dictation", False)):
        by_title = {item.title: item for item in _menu(said, **_recording(mode))}
        assert by_title["Last: “Hi”"].enabled is by_title["Recent"].enabled is pastes
    row = next(item for item in _menu(coming, **_recording("note")) if TITLE in item.title)
    assert not row.submenu[0].enabled


@pytest.mark.parametrize(
    ("minutes", "said"),
    [
        (11, "Next: Design review in 11 min"),
        (0.5, "Next: Design review in 1 min"),
        (-3, "Now: Design review"),
    ],
)
def test_when_the_next_meeting_is(minutes, said) -> None:
    assert menu_rows.next_label(_event(minutes=minutes), NOW) == said


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        ("Short and whole.", "Short and whole."),
        ("Hi Maya, here’s the\n draft for tomorrow, have a look", "Hi Maya, here’s the draft for…"),
        ("a" * 50, "a" * 30 + "…"),
        ("The numbers for the quarter, — are in", "The numbers for the quarter…"),
    ],
)
def test_long_texts_are_cut_after_a_word(text, shown) -> None:
    assert menu_rows.cut(text) == shown


@pytest.mark.skipif(sys.platform != "darwin", reason="needs AppKit")
def test_a_rendered_menu_opens_the_recording_and_says_where_each_was_said() -> None:
    pytest.importorskip("AppKit")
    from AppKit import NSMenu
    from Foundation import NSObject

    said = [_said(9, "“Hi Maya…”"), _said(8, "“Yes.”")]
    menu = NSMenu.alloc().init()
    menu.setAutoenablesItems_(False)
    items = _menu({"said": said, "recording": "Weekly sync"}, **_recording(can_pause=True))
    first = macos_app.render_menu(menu, items, NSObject.alloc().init())
    assert str(first.attributedTitle().string()) == "● Recording Weekly sync  24:10"
    assert first.isEnabled() and first.submenu().numberOfItems() == 3
    said_before = menu.itemWithTitle_("Recent").submenu().itemAtIndex_(0)
    assert "Slack, 18:46" in {
        str(said_before.title()).removeprefix("“Yes.”  "),
        str(said_before.subtitle()) if said_before.respondsToSelector_("subtitle") else "",
    }
    assert str(said_before.representedObject()) == "8"


# ---- what the service says -----------------------------------------------------------------------


@pytest.fixture
def talkies(tmp_path, monkeypatch):
    pills: list[dict] = []
    monkeypatch.setattr("talkies.daemon.publish", pills.append)
    instance = service(tmp_path, monkeypatch)
    instance.pills = pills
    for text in ("first", "my salary is a secret", "Hi Maya, here’s the draft for tomorrow"):
        instance.store.save(
            **{"mode": "dictation", "text": text, "audio_path": None, "note_path": None},
            metadata={"private": True} if "secret" in text else {},
            status="pasted",
            app_name="Slack",
        )
    return instance


def _rows(instance) -> dict:
    return instance.handle({"command": "status", "menu": True})["menu"]


def test_only_a_menu_that_asks_gets_the_words(talkies) -> None:
    assert "Maya" not in json.dumps(talkies.handle({"command": "status"}))
    said = _rows(talkies)["said"]
    assert [row["text"] for row in said] == [
        *("“Hi Maya, here’s the draft for…”", "Private dictation", "“first”")
    ]
    assert said[0]["where"].startswith("Slack, ")
    assert "salary" not in json.dumps(_rows(talkies))


def test_with_the_words_hidden_it_says_how_many(talkies) -> None:
    assert "hide_words_in_menu" in SWITCHES and "hide_words_in_menu = false" in DEFAULT_CONFIG
    assert not talkies.config.behavior.hide_words_in_menu  # shown, as it comes
    _rows(talkies)
    assert talkies.handle({"command": "set_option", "key": "hide_words_in_menu", "value": True})[
        "ok"
    ]
    assert [row["text"] for row in _rows(talkies)["said"]] == [
        *("7 words", "Private dictation", "1 word")
    ]


def test_history_is_read_again_only_when_it_changed(talkies) -> None:
    rows, reads = talkies.menu_rows, []
    read = rows._read
    rows._read = lambda since, limit: reads.append(limit) or read(since, limit)
    for _ in range(5):
        _rows(talkies)
    assert reads == [10]
    talkies.store.save(
        **{"mode": "dictation", "text": "new", "audio_path": None, "note_path": None},
        metadata={},
        status="pasted",
    )
    assert _rows(talkies)["said"][0]["text"] == "“new”"
    with talkies.store._connect() as connection:
        connection.execute("DELETE FROM transcripts WHERE text = 'new'")
    assert "new" not in _rows(talkies)["said"][0]["text"]  # deleted, it is gone from the menu too


def test_while_another_program_writes_the_rows_stay_as_they_were(talkies) -> None:
    before = _rows(talkies)
    os.utime(talkies.store.database)
    holding = sqlite3.connect(talkies.store.database, isolation_level=None)
    holding.execute("BEGIN EXCLUSIVE")
    try:
        assert _rows(talkies) == before
    finally:
        holding.close()
    assert _rows(talkies) == before


def test_choosing_one_pastes_it_or_copies_where_nothing_takes_text(talkies, monkeypatch) -> None:
    injected: list[tuple[str, bool]] = []
    monkeypatch.setattr(
        talkies.injector, "inject", lambda text, paste=True: injected.append((text, paste))
    )
    place = SimpleNamespace(target="app", field=None, writable=False, terminal=False)
    monkeypatch.setattr(talkies.injector, "capture_target", lambda: "app")
    monkeypatch.setattr(talkies.injector, "capture_place", lambda _target: place, raising=False)
    request = menu_rows.paste_request(str(_rows(talkies)["said"][-1]["id"]))
    assert talkies.handle(request)["delivery"] == "paste"  # it can't be told: as ⌃⌘V does
    place.field, place.writable = "a text field", True
    assert talkies.handle(request)["delivery"] == "paste"
    place.writable = False  # a button, a list
    assert talkies.handle(request)["delivery"] == "clipboard"
    assert injected == [("first", True), ("first", True), ("first", False)]
    assert talkies.pills[-1]["message"] == "Copied"
    assert not talkies.handle(menu_rows.paste_request("999"))["ok"]


def test_a_private_meeting_isnt_named_and_the_one_recorded_isnt_next() -> None:
    rows = menu_rows.Rows(SimpleNamespace(stat=_gone), None, is_private=is_private)
    weekly = _event("Weekly sync", minutes=-2)
    shown = rows.now(NOW, hidden=False, recording=weekly, upcoming=weekly)
    assert shown == {"said": [], "recording": "Weekly sync", "next": None}
    shown = rows.now(NOW, hidden=False, recording=weekly, private=True, upcoming=_event())
    assert shown["recording"] == ""
    assert shown["next"]["title"] == TITLE and shown["next"]["join"]


def _gone():
    raise FileNotFoundError


def test_join_opens_that_meetings_call_and_records_it(talkies, monkeypatch) -> None:
    now = datetime.now().astimezone()
    review = Event(
        uid="r1",
        title=TITLE,
        start=now + timedelta(minutes=11),
        end=now + timedelta(minutes=41),
        url="https://meet.google.com/abc-defg-hij",
    )
    opened: list[str] = []
    monkeypatch.setattr("talkies.daemon.open_target", opened.append)
    monkeypatch.setattr(talkies.calendar, "cached_events", lambda: [review])
    talkies.config.behavior.calendar_names = True
    talkies._upcoming = {"event": calendars.as_meta(review, source="Calendar")}
    row = _rows(talkies)["next"]
    assert row["title"] == TITLE and row["join"]
    gone = talkies.handle(menu_rows.join_request("another"))
    assert not gone["ok"] and opened == []
    assert talkies.handle(menu_rows.join_request(row["event"]))["joined"]
    assert opened == ["https://meet.google.com/abc-defg-hij"]
    until = time.monotonic() + 20  # it is named on a thread of its own, once it records
    while talkies.active.calendar is None and time.monotonic() < until:
        time.sleep(0.01)
    assert talkies.active.mode == "meeting" and talkies.active.calendar["title"] == TITLE
    assert _rows(talkies)["recording"] == TITLE and _rows(talkies)["next"] is None
    talkies.handle({"command": "cancel"})


# ---- the Linux tray ------------------------------------------------------------------------------


def test_the_linux_tray_has_the_same_rows() -> None:
    rows = {
        "said": [_said(9, "“Hi Maya…”"), _said(8, "“Yes.”")],
        "recording": "",
        "next": {**_event(), "join": True, "event": "that one"},
    }
    _tray, bus, daemon, *_ = make_tray({**READY, "menu": rows})
    assert "Last: “Hi Maya…”" in labels(bus) and "Recent" in labels(bus)
    click(bus, "Last: “Hi Maya…”")
    assert daemon.requests[-1] == {"command": "paste_said", "transcript_id": 9, "or_copy": True}
    assert item_id(bus, "Join and Record")
    click(bus, "Join and Record")
    assert daemon.requests[-1] == {"command": "join_meeting", "event": "that one"}


def test_a_discarded_dictation_is_out_of_the_menu(tmp_path, monkeypatch) -> None:
    """Its words were thrown away: the menu bar, which anyone looking on can read, drops them."""

    instance = service(tmp_path, monkeypatch)
    kept, gone = (
        instance.store.save(
            mode="dictation",
            text=text,
            audio_path=None,
            note_path=None,
            metadata={},
            status="pasted",
        )
        for text in ("See you at noon", "I am going to resign on Monday")
    )
    instance.store.set_status(gone, "cancelled")
    said = instance.handle({"command": "status", "menu": True})["menu"]["said"]
    assert [row["id"] for row in said] == [kept]
