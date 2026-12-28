"""The panel over any app, the service's side (panel.py): what it lists, what it keeps to itself,
and where what is chosen goes. The desktop is the fake one of test_landing.py."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from test_landing import Desk
from test_service import service

from talkies import panel, window_home
from talkies.ics import Event


@pytest.fixture
def desk(tmp_path, monkeypatch):
    monkeypatch.setattr(panel, "IS_MACOS", True)
    monkeypatch.setattr(panel, "secure", lambda _found: False)
    copied: list[str] = []
    monkeypatch.setattr(
        panel.macos_pasteboard, "copy_this_mac_only", lambda text: not copied.append(text)
    )
    instance = service(tmp_path, monkeypatch)
    instance.injector = Desk()
    instance.this_mac_only = copied
    instance.said = []
    monkeypatch.setattr(instance, "_say_now", instance.said.append)
    return instance


def say(instance, text: str, **more) -> int:
    more = {"mode": "dictation", "audio_path": None, "note_path": None, "metadata": {}, **more}
    return instance.store.save(text=text, **more)


def test_snippet_listing_is_names_only_and_copy_reads_the_current_value(desk):
    desk.config.snippets = {"my sign off": "Old confidential text"}
    listed = window_home.run(desk, {"command": "panel_snippets"})
    assert listed == {"ok": True, "triggers": ["my sign off"]}
    assert "confidential" not in repr(desk.panel.view())
    desk.config.snippets = {"my sign off": "  Updated confidential text\n"}
    copied = window_home.run(desk, {"command": "panel_copy_snippet", "trigger": "MY SIGN OFF"})
    assert copied == {"ok": True, "copied": True}
    assert desk.this_mac_only == ["  Updated confidential text\n"]
    assert not desk.injector.text and "confidential" not in repr(copied)
    desk.config.snippets = {}
    with pytest.raises(ValueError, match="no longer there"):
        desk.panel.copy_snippet("my sign off")
    assert desk.this_mac_only == ["  Updated confidential text\n"]


def test_snippets_do_not_fall_back_to_a_shared_clipboard_on_copy_failure(desk, monkeypatch):
    desk.config.snippets = {"my phrase": "Confidential"}
    monkeypatch.setattr(panel.macos_pasteboard, "copy_this_mac_only", lambda _text: False)
    with pytest.raises(ValueError, match="Mac alone"):
        desk.panel.copy_snippet("my phrase")
    assert not desk.injector.text and not desk.this_mac_only


def test_snippet_copy_works_on_linux_without_pasting(desk, monkeypatch):
    monkeypatch.setattr(panel, "IS_MACOS", False)
    desk.config.snippets = {"my greeting": "Hello from Linux"}
    assert desk.panel.copy_snippet("my greeting") == {"ok": True, "copied": True}
    assert desk.injector.clipboard == "Hello from Linux"
    assert not desk.injector.text and not desk.this_mac_only


def test_snippet_routes_do_not_return_expansions_or_accept_replacement_text(desk):
    from test_dashboard import TOKEN, _read_json, _send_json

    from talkies.dashboard import start_dashboard

    desk.config.snippets = {"my greeting": "The saved confidential wording"}
    handle = start_dashboard(desk, port=0, token=TOKEN)
    try:
        names = _read_json(f"{handle.url}api/panel/snippets")
        assert names == {"ok": True, "triggers": ["my greeting"]}
        result = _send_json(
            f"{handle.url}api/panel/snippets/copy",
            "POST",
            {"trigger": "my greeting", "expansion": "Injected text", "paste": True},
        )
        assert result == {"ok": True, "copied": True}
        assert desk.this_mac_only == ["The saved confidential wording"]
        assert not desk.injector.text
    finally:
        handle.shutdown()


def test_the_last_nine_dictations_are_listed_and_nothing_discarded(desk) -> None:
    ids = [say(desk, f"Number {n}") for n in range(11)]
    say(desk, "Taken back", status="cancelled")
    say(desk, "", status="failed")
    say(desk, "A whole meeting", mode="meeting")
    view = desk.panel.view()
    assert [row["id"] for row in view["items"]] == ids[:1:-1]
    assert view["items"][0]["begins"] == "Number 10"
    assert view["next"] is None and view["refused"] == ""


def test_a_private_item_is_there_without_its_words(desk) -> None:
    say(desk, "The offer is ninety thousand", metadata={"private": True})
    (row,) = desk.panel.view()["items"]
    assert row["private"] is True and "ninety" not in repr(row)
    found = desk.panel.find("ninety")
    assert [one["id"] for one in found["said"]] == [row["id"]]
    assert "ninety" not in repr(found["said"])


def test_what_is_chosen_goes_into_the_field_the_panel_was_opened_over(desk) -> None:
    chosen = say(desk, "See you at four.", raw_text="see you at for")
    desk.panel.came_from()
    desk.panel._place.result(2)
    assert desk.panel.paste({"transcript_id": chosen}) == {"ok": True, "pasted": True}
    assert desk.injector.text[("42", "one", "body")].strip() == "See you at four."
    desk.panel.came_from()
    desk.panel._place.result(2)
    assert desk.panel.paste({"transcript_id": chosen, "what": "heard"})["pasted"]
    assert "see you at for" in desk.injector.text[("42", "one", "body")]


def test_it_is_copied_and_said_where_nothing_can_be_pasted(desk) -> None:
    chosen = say(desk, "See you at four.")
    answer = desk.panel.paste({"transcript_id": chosen})  # no app was in front
    assert (answer["copied"], answer["why"]) == (True, panel.NOWHERE)
    desk.injector.at = ("42", "one", "list")  # a list takes no text
    desk.panel.came_from()
    desk.panel._place.result(2)
    assert desk.panel.paste({"transcript_id": chosen})["copied"]
    assert [pill["message"] for pill in desk.said] == ["Copied, not pasted"] * 2
    assert not desk.injector.text


@pytest.mark.parametrize("when", ["as it opened", "by now"])
def test_a_password_field_never_gets_it(desk, monkeypatch, when) -> None:
    chosen = say(desk, "See you at four.")
    desk.panel.came_from()
    start = desk.panel._place.result(2)
    if when == "as it opened":
        monkeypatch.setattr(panel, "secure", lambda found: found is start)
        assert desk.panel.view()["refused"] == panel.PASSWORD
    else:
        monkeypatch.setattr(panel, "secure", lambda found: found is not start)
    answer = desk.panel.paste({"transcript_id": chosen})
    assert (answer["copied"], answer["why"]) == (True, panel.PASSWORD)
    assert not desk.injector.text


def test_a_private_item_is_copied_for_this_mac_alone(desk) -> None:
    chosen = say(desk, "Ninety thousand", metadata={"private": True})
    assert desk.panel.paste({"transcript_id": chosen, "copy": True})["copied"]
    assert desk.this_mac_only == ["Ninety thousand"]


def test_what_was_discarded_is_not_pasted(desk) -> None:
    gone = say(desk, "Taken back", status="cancelled")
    assert desk.panel.paste({"transcript_id": gone, "copy": True})["ok"] is False


def test_an_answer_is_pasted_without_the_marks_of_its_sources(desk) -> None:
    desk.panel.keep_answer({"answer": "**Maya** has it [L3]. By Friday [no source]."})
    desk.panel.came_from()
    desk.panel._place.result(2)
    assert desk.panel.paste({"what": "answer", "text": "not this"})["pasted"]
    assert desk.injector.text[("42", "one", "body")].strip() == "Maya has it. By Friday."


def test_the_key_leaves_alone_what_has_its_keys_already(desk) -> None:
    assert desk.panel.key == "k"
    assert desk.panel.checked_key("B") == "b" and desk.panel.checked_key("") == ""
    for taken in panel.TAKEN:
        with pytest.raises(ValueError, match="already"):
            desk.panel.checked_key(taken)
    with pytest.raises(ValueError, match="letter or a digit"):
        desk.panel.checked_key("!")
    with pytest.raises(ValueError, match="⌃⌘P already pauses a recording"):
        desk.panel.checked_key("p")
    with pytest.raises(ValueError, match="⌃⌘J already goes to a waiting agent"):
        desk.panel.checked_key("j")
    # A transform had these keys before there was a panel: they stay its own.
    desk.config.transform_keys["polish"] = "Control+Super+k"
    assert desk.panel.key == ""
    with pytest.raises(ValueError, match="already has"):
        desk.panel.checked_key("k")


def test_what_is_next_is_the_meeting_of_the_hour(desk, monkeypatch) -> None:
    start = (datetime.now().astimezone() + timedelta(minutes=12)).replace(microsecond=0)
    call = "https://meet.google.com/abc-defg-hij"
    event = Event("1", "Design review", start, start + timedelta(minutes=30), url=call)
    monkeypatch.setattr(desk.calendar, "cached_events", lambda: (event,))
    desk.config.behavior.calendar_names = False
    assert desk.panel.view()["next"] is None  # the calendar isn't read
    desk.config.behavior.calendar_names = True
    shown = desk.panel.view()["next"]
    assert shown == {"title": "Design review", "start": start.isoformat(), "link": True}
    joined = []
    monkeypatch.setattr(desk, "join_meeting", lambda: joined.append(desk._offer) or {"ok": True})
    assert desk.panel.join(shown["start"])["ok"] and joined[0].event is event
    assert desk.panel.join("2026-01-01T10:00:00+00:00")["ok"] is False


def test_the_page_reaches_it_and_ubuntu_has_none(desk, monkeypatch) -> None:
    assert window_home.READS["/api/panel"] == "panel_view"
    assert window_home.READS["/api/panel/find"] == "panel_find"
    monkeypatch.setattr(panel, "IS_MACOS", False)
    assert desk.panel.key == "" and desk.panel.toggle()["ok"] is False


def test_a_question_asked_in_the_window_doesnt_change_what_the_panel_pastes(desk) -> None:
    answers = iter([{"answer": "Maya has it."}, {"answer": "Something else."}])
    desk.ask_meetings = lambda *_args, **_how: next(answers)
    ask = {"command": "ask_meetings", "question": "Who has the draft?"}
    desk.handle({**ask, "panel": True})
    assert desk.handle(ask)["answer"] == "Something else."
    desk.panel.came_from()
    desk.panel._place.result(2)
    assert desk.panel.paste({"what": "answer"})["pasted"]
    assert desk.injector.text[("42", "one", "body")].strip() == "Maya has it."


def test_adapt_snippet_copies_only_the_draft_and_does_not_save_it(desk):
    original = "Hi {{name}},\n\nHere are the notes."
    desk.config.snippets = {"my reply": original}
    draft = "Hi Alex,\n\nHere are the notes.\n"
    request = {
        "command": "panel_adapt_snippet",
        "trigger": "MY REPLY",
        "shown": original,
        "text": draft,
    }
    result = window_home.run(desk, request)
    assert result == {"ok": True, "copied": True}
    assert desk.this_mac_only == [draft] and not desk.injector.text
    assert desk.config.snippets == {"my reply": original}
    assert not desk.store.recent(1)
    desk.config.snippets["my reply"] = "New wording"
    assert not window_home.run(desk, request)["ok"]
    desk.config.snippets.clear()
    assert not window_home.run(desk, request)["ok"]
    assert desk.this_mac_only == [draft]


@pytest.mark.parametrize("value", [" ", "\0", "x" * 4001, False, [], None])
def test_bad_draft_never_reaches_the_clipboard(desk, value):
    desk.config.snippets = {"my reply": "original"}
    result = window_home.run(
        desk,
        {
            "command": "panel_adapt_snippet",
            "trigger": "my reply",
            "shown": "original",
            "text": value,
        },
    )
    assert not result["ok"]
    assert not desk.this_mac_only and not desk.injector.text


def test_adapt_route_cannot_submit_or_overwrite_the_saved_snippet(desk, monkeypatch):
    from test_dashboard import TOKEN, _send_json

    from talkies.dashboard import start_dashboard

    monkeypatch.setattr(panel, "IS_MACOS", False)
    desk.config.snippets = {"my reply": "Hi"}
    handle = start_dashboard(desk, port=0, token=TOKEN)
    try:
        result = _send_json(
            f"{handle.url}api/panel/snippets/adapt",
            "POST",
            {"trigger": "my reply", "shown": "Hi", "text": "Hi Jo", "paste": True, "submit": True},
        )
        assert result == {"ok": True, "copied": True}
        assert desk.injector.clipboard == "Hi Jo" and not desk.injector.text
        assert desk.config.snippets == {"my reply": "Hi"}
    finally:
        handle.shutdown()


def test_pin_route_copies_only_current_transcript_and_never_pastes(desk):
    from test_dashboard import TOKEN, _send_json

    from talkies.dashboard import start_dashboard

    text = "Release checks\nVerify the flag, then contact Sam."
    chosen = say(desk, text, status="saved", mode="meeting", metadata={"title": "Review"})
    (pin,) = desk.store.set_home_pin(chosen, True)
    body = {"id": chosen, "shown": pin["label"], "created_at": pin["created_at"]}
    handle = start_dashboard(desk, port=0, token=TOKEN)
    try:
        result = _send_json(
            f"{handle.url}api/panel/pins/copy",
            "POST",
            {**body, "text": "An override", "paste": True, "submit": True},
        )
        assert result == {"ok": True, "copied": True}
        assert desk.this_mac_only == [text] and not desk.injector.text
        desk.store.set_home_pin(chosen, False)
        assert not window_home.run(desk, {"command": "panel_copy_pin", **body})["ok"]
        assert desk.this_mac_only == [text] and not desk.injector.text
    finally:
        handle.shutdown()
