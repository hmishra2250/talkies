"""Where a finished dictation lands (landing.py, and finishing.deliver): in the field it started
in, in an app it names, or held until the user says. The desktop is a fake one that keeps what
each field holds; nothing real is pasted into or brought forward."""

from __future__ import annotations

import json
import random
import time

import pytest
from test_ai_editing import _local
from test_macos import ESCAPE, drain_all
from test_overlapping import eventually
from test_service import FakeInjector, service

from talkies import apps, landing, macos, place
from talkies.daemon import Daemon
from talkies.dashboard import _DashboardContext
from talkies.injector import (
    CopiedMeanwhile,
    Destination,
    NewerBeganThere,
    NotWhereStarted,
    PartlyPasted,
)
from talkies.voice_route import Ambiguous

SAID = "Could you send me the quarterly plan before lunch please"


class Desk(FakeInjector):
    """A desktop of fields, by (app, tab, field). Some apps show no field to Talkies."""

    def __init__(self, *, blind: tuple[str, ...] = (), stuck: tuple[str, ...] = ()) -> None:
        super().__init__()
        self.at = ("42", "one", "body")
        self.text: dict[tuple[str, str, str], str] = {}
        self.returns: list[tuple[str, str, str]] = []
        self.blind, self.stuck = blind, stuck  # stuck: comes forward on its last tab only
        self.fail: Exception | None = None
        self.around: tuple[str, str] | None = None
        self.went_back = 0

    def capture_target(self) -> str:
        return self.at[0]

    def capture_place(self, target: str | None) -> Destination:
        app, tab, name = self.at
        if target != app:
            return Destination(target)
        if app in self.blind:
            return Destination(app, window="w", title=tab)
        return Destination(app, window="w", field=(tab, name), title=tab, writable=name != "list")

    def same_place(self, start: Destination, now: Destination) -> str:
        return place.compare(start, now)

    def whereabouts(self, start: Destination | None) -> str:
        if start is None or not start.target:
            return place.UNKNOWN
        if self.at[0] != start.target:
            return place.MOVED
        return self.same_place(start, self.capture_place(start.target))

    def go_back(self, start: Destination | None) -> str:
        self.went_back += 1
        if start and start.target and start.target not in self.stuck:
            tab, name = start.field or (self.at[1], self.at[2])
            self.at = (start.target, tab, name)
        return self.whereabouts(start)

    def around_cursor(self, target: str | None) -> tuple[str, str] | None:
        return self.around

    clipboard = ""

    def inject(
        self,
        text,
        *,
        paste=True,
        only_in=None,
        submit=False,
        target_window_id=None,
        not_into=None,
        **how,
    ) -> bool:
        if not paste:
            self.clipboard = text
            return False
        if not_into is not None and not_into(self.at[0]):
            raise NewerBeganThere
        if only_in is not None and (found := self.whereabouts(only_in)) != place.SAME:
            raise NotWhereStarted(found)
        if self.fail is not None:
            raise self.fail
        self.text[self.at] = self.text.get(self.at, "") + text
        pressed = submit and self.at[0] == target_window_id
        if pressed:
            self.returns.append(self.at)
        return pressed

    def press_return(self, target=None, *, field=None, strict=False) -> bool:
        found = self.whereabouts(field) if field is not None else place.SAME
        if self.at[0] != target or found == place.MOVED or (strict and found != place.SAME):
            return False
        self.returns.append(self.at)
        return True


def _desk(tmp_path, monkeypatch, where: str = "ask", said: str = SAID, **how):
    instance = service(tmp_path, monkeypatch)
    instance.injector = desk = Desk(**how)
    instance.config.behavior.paste_where = where
    instance.transcriber.transcribe = lambda _path: (said, {"model": "fake"})
    pills: list[dict] = []
    monkeypatch.setattr("talkies.daemon.publish", pills.append)
    monkeypatch.setattr("talkies.daemon.window_app_name", lambda target: {"42": "Mail"}.get(target))
    monkeypatch.setattr(instance, "_watch_edits", lambda *_args: None)
    monkeypatch.setattr(apps, "available", lambda: True)

    def forward(target, _front, **_how) -> bool:
        if target not in desk.stuck:
            desk.at = (target, "one", "body")
        return desk.at[0] == target

    monkeypatch.setattr(apps, "bring_forward", forward)
    return instance, desk, pills


def _dictate(instance, move=None) -> dict:
    instance.handle({"command": "start", "mode": "dictation"})
    if instance.active.place is not None:
        instance.active.place.result(timeout=5)
    if move is not None:
        instance.injector.at = move
    return instance.handle({"command": "stop"})


def _metadata(instance, done) -> dict:
    return json.loads(instance.store.get(done["transcript_id"])["metadata_json"])


# ---- a slip of the finger: Esc, then Undo -------------------------------------------------------


def _cancel(instance, move=None, seconds: float = 5.0) -> dict:
    instance.handle({"command": "start", "mode": "dictation"})
    if instance.active.place is not None:
        instance.active.place.result(timeout=5)
    done = instance.handle({"command": "cancel"})
    if move is not None:
        instance.injector.at = move
    return done


@pytest.mark.parametrize("where", ["follow", "ask"])
@pytest.mark.parametrize("move", [None, ("77", "one", "body"), ("42", "two", "body")])
def test_a_cancelled_dictation_is_brought_back_where_it_began(
    tmp_path, monkeypatch, move, where
) -> None:
    instance, desk, pills = _desk(tmp_path, monkeypatch, where=where)
    done = _cancel(instance, move)
    assert desk.text == {}
    assert pills[-1] == {
        "kind": "quiet",
        "message": "Cancelled",
        "action": "bring_back",
        "auto_hide_ms": landing.CANCELLED_PILL_MS,
    }
    assert instance.store.get(done["transcript_id"])["status"] == "cancelled"
    assert instance.handle({"command": "bring_back"})["status"] == "pasted"
    # By default Talkies knows the app only: another tab of it is as good as the first.
    tab = "two" if where == "follow" and move == ("42", "two", "body") else "one"
    assert desk.text == {("42", tab, "body"): SAID}
    assert instance.store.get(done["transcript_id"])["status"] == "pasted"
    assert pills[-1]["action"] == "undo_paste"
    assert not instance.handle({"command": "bring_back"})["ok"]  # only once


def test_undo_asks_when_it_cant_get_back_to_where_it_began(tmp_path, monkeypatch) -> None:
    instance, desk, pills = _desk(tmp_path, monkeypatch, stuck=("42",))
    done = _cancel(instance, ("77", "one", "body"))
    assert instance.handle({"command": "bring_back"})["status"] == "held"
    assert desk.text == {} and pills[-1]["action"] == "paste_here"
    assert instance.store.get(done["transcript_id"])["status"] == "saved"
    assert instance.handle({"command": "paste_here"})["ok"]


def test_a_cancelled_one_deleted_meanwhile_or_followed_by_another_stays_gone(
    tmp_path, monkeypatch
) -> None:
    instance, desk, _pills = _desk(tmp_path, monkeypatch)
    done = _cancel(instance)
    assert not instance.handle({"command": "paste_here"})["ok"]  # only Undo is offered for it
    done = _cancel(instance)
    assert instance.store.delete_discarded(done["transcript_id"])
    assert not instance.handle({"command": "bring_back"})["ok"]
    _cancel(instance)
    instance.handle({"command": "start", "mode": "dictation"})
    assert not instance.handle({"command": "bring_back"})["ok"]
    instance.handle({"command": "cancel"})
    assert desk.text == {}


def test_undo_copies_when_dictations_are_only_copied(tmp_path, monkeypatch) -> None:
    instance, desk, pills = _desk(tmp_path, monkeypatch)
    instance.config.behavior.paste = False
    _cancel(instance)
    assert instance.handle({"command": "bring_back"})["ok"]
    assert desk.clipboard == SAID and desk.text == {} and pills[-1]["detail"] == "Copied"


def test_nothing_said_offers_no_undo_and_a_long_one_offers_it_longer(tmp_path, monkeypatch) -> None:
    instance, _desk_, pills = _desk(tmp_path, monkeypatch, said="")
    _cancel(instance)
    assert "action" not in pills[-1]
    assert landing.cancelled_pill(31)["auto_hide_ms"] == landing.CANCELLED_LONG_PILL_MS


# ---- only where it started ----------------------------------------------------------------------


def test_a_dictation_that_stayed_put_is_pasted_as_ever(tmp_path, monkeypatch) -> None:
    instance, desk, pills = _desk(tmp_path, monkeypatch)
    done = _dictate(instance)
    assert done["status"] == "pasted" and desk.text == {("42", "one", "body"): SAID}
    assert pills[-1]["action"] == "undo_paste" and instance._held is None


@pytest.mark.parametrize(
    "move", [("77", "one", "body"), ("42", "two", "body"), ("42", "one", "subject")]
)
def test_one_that_moved_is_held_and_says_its_first_words(tmp_path, monkeypatch, move) -> None:
    instance, desk, pills = _desk(tmp_path, monkeypatch)
    done = _dictate(instance, move)
    assert done["status"] == "held" and done["ok"] and desk.text == {}
    assert pills[-1] == {
        "kind": "held",
        "message": "“Could you send me the quarterly plan…”",
        "detail": "You moved",
        "action": "paste_here",
        "second_action": "paste_back",
        "auto_hide_ms": landing.HELD_PILL_MS,
    }
    row = instance.store.get(done["transcript_id"])
    assert row["text"] == SAID and row["status"] == "saved"
    assert _metadata(instance, done)["held"] == place.MOVED


def test_a_field_that_cant_be_read_is_never_called_a_match(tmp_path, monkeypatch) -> None:
    instance, desk, pills = _desk(tmp_path, monkeypatch, blind=("42",))
    assert _dictate(instance)["status"] == "held"  # not moved, but nothing shows that
    assert desk.text == {} and pills[-1]["detail"] == "Couldn’t check the field"


def test_by_default_a_dictation_follows_the_keyboard(tmp_path, monkeypatch) -> None:
    instance, desk, _pills = _desk(tmp_path, monkeypatch, where="follow")
    assert _dictate(instance, ("77", "one", "body"))["status"] == "pasted"
    assert desk.text == {("77", "one", "body"): SAID}


def test_paste_here_goes_where_the_keyboard_is_and_only_once(tmp_path, monkeypatch) -> None:
    instance, desk, pills = _desk(tmp_path, monkeypatch)
    done = _dictate(instance, ("77", "one", "body"))
    assert instance.handle({"command": "paste_here"})["status"] == "pasted"
    assert not instance.handle({"command": "paste_here"})["ok"]
    assert not instance.handle({"command": "paste_back"})["ok"]
    assert desk.text == {("77", "one", "body"): SAID} and desk.returns == []
    assert instance.store.get(done["transcript_id"])["status"] == "pasted"
    assert pills[-1]["action"] == "undo_paste"


def test_go_back_and_paste_goes_to_the_field_it_started_in(tmp_path, monkeypatch) -> None:
    instance, desk, _pills = _desk(tmp_path, monkeypatch)
    _dictate(instance, ("42", "two", "subject"))
    assert instance.handle({"command": "paste_back"})["ok"]
    assert desk.text == {("42", "one", "body"): SAID}


def test_going_back_to_something_else_pastes_nothing_and_asks_again(tmp_path, monkeypatch) -> None:
    instance, desk, pills = _desk(tmp_path, monkeypatch, stuck=("42",))
    _dictate(instance, ("77", "one", "body"))
    assert instance.handle({"command": "paste_back"})["status"] == "held"
    assert desk.text == {} and pills[-1]["second_action"] == ""  # only Paste here is left
    assert instance.handle({"command": "paste_here"})["ok"]
    assert desk.text == {("77", "one", "body"): SAID}


def test_leaving_it_keeps_it_in_history_alone(tmp_path, monkeypatch) -> None:
    instance, desk, pills = _desk(tmp_path, monkeypatch)
    done = _dictate(instance, ("77", "one", "body"))
    assert instance.handle({"command": "leave_held"})["ok"]
    assert not instance.handle({"command": "paste_here"})["ok"] and desk.text == {}
    assert pills[-1]["message"] == "Not pasted"
    assert instance.store.get(done["transcript_id"])["text"] == SAID


def test_the_next_dictation_replaces_a_held_one(tmp_path, monkeypatch) -> None:
    instance, desk, _pills = _desk(tmp_path, monkeypatch)
    _dictate(instance, ("77", "one", "body"))
    instance.handle({"command": "start", "mode": "dictation"})
    assert instance._held is None


@pytest.mark.parametrize("failure", [PartlyPasted("some of it"), CopiedMeanwhile()])
def test_a_held_paste_that_failed_is_never_tried_twice(tmp_path, monkeypatch, failure) -> None:
    instance, desk, _pills = _desk(tmp_path, monkeypatch)
    done = _dictate(instance, ("77", "one", "body"))
    desk.fail = failure
    assert instance.handle({"command": "paste_here"})["status"] == "failed"
    desk.fail = None
    assert not instance.handle({"command": "paste_here"})["ok"] and desk.text == {}
    assert instance.store.get(done["transcript_id"])["status"] == "failed"


@pytest.fixture
def held(tmp_path, monkeypatch):
    """A dictation the pill asks about: the service, the desk, the pills, its id, the page."""

    instance, desk, pills = _desk(tmp_path, monkeypatch)
    monkeypatch.setattr("talkies.daemon.pill_kind", lambda: pills[-1].get("kind", ""))
    done = _dictate(instance, ("77", "one", "body"))
    assert done["status"] == "held"
    return instance, desk, pills, done["transcript_id"], _DashboardContext(instance, instance.store)


def _status(instance, transcript_id: int) -> str | None:
    row = instance.store.get(transcript_id)
    return row and row["status"]


@pytest.mark.parametrize("deleted", [False, True])
def test_one_thrown_away_in_history_is_asked_about_no_more(held, deleted) -> None:
    instance, desk, pills, number, page = held
    page.set_status(number, "cancelled")
    assert instance._held is None and pills[-1] == {"status": "hidden"}
    if deleted:
        assert instance.handle({"command": "delete_permanently", "transcript_id": number})["ok"]
    for command in ("paste_here", "paste_back"):
        assert not instance.handle({"command": command})["ok"]
    assert desk.text == {} and _status(instance, number) == (None if deleted else "cancelled")


def test_throwing_another_away_or_restoring_leaves_the_pill_asking(held) -> None:
    instance, desk, pills, number, page = held
    other = instance.store.save(
        mode="dictation", text="Another", audio_path=None, note_path=None, metadata={}
    )
    page.set_status(other, "cancelled")
    page.set_status(number, "saved")
    assert instance._held.transcript_id == number and pills[-1]["kind"] == "held"
    assert instance.handle({"command": "paste_here"})["ok"]


def test_a_pill_that_shows_something_else_by_now_stays(held) -> None:
    instance, _desk_, pills, number, page = held
    pills.append({"kind": "question", "message": "Keep both?"})
    page.set_status(number, "cancelled")
    assert instance._held is None and pills[-1]["kind"] == "question"


@pytest.mark.parametrize("deleted", [False, True])
def test_the_row_is_looked_at_before_a_held_paste(held, deleted) -> None:
    """Discarded some other way than on the History page, which says so."""

    instance, desk, pills, number, _page = held
    instance.store.set_status(number, "cancelled")
    if deleted:
        instance.store.delete_discarded(number)
    answer = instance.handle({"command": "paste_here"})
    assert not answer["ok"] and answer["error"] == "It was discarded"
    assert desk.text == {} and _status(instance, number) == (None if deleted else "cancelled")
    assert pills[-1]["detail"] == "It was discarded" and instance._held is None


@pytest.mark.parametrize("outcome", ["pasted", "failed", "held"])
def test_one_discarded_as_it_is_pasted_stays_discarded(held, monkeypatch, outcome) -> None:
    instance, desk, _pills, number, page = held

    def meanwhile(_injector, _held, *, back: bool) -> None:
        page.set_status(number, "cancelled")
        if outcome == "failed":
            raise CopiedMeanwhile
        if outcome == "held":
            raise NotWhereStarted(place.MOVED)

    monkeypatch.setattr(landing, "paste_held", meanwhile)
    instance.handle({"command": "paste_back"})
    assert _status(instance, number) == "cancelled" and instance._held is None


# ---- going back by itself -----------------------------------------------------------------------


def test_escape_on_a_mac_leaves_a_held_dictation_in_history(held, monkeypatch) -> None:
    """From the key to the service, with the listener that Talkies itself makes."""

    instance, desk, pills, number, _page = held
    monkeypatch.setattr("talkies.daemon.IS_MACOS", True)
    monkeypatch.setattr(macos, "permissions", lambda **_how: {})
    monkeypatch.setattr(macos.MacHotkeyListener, "start", lambda _self: None)
    talkies = Daemon(service=instance)
    talkies._hold_hotkey_changed(True)
    # The app in front hears it too: the user may be in the middle of something there.
    assert talkies.hotkeys._on_event(macos._KEY_DOWN, ESCAPE, 0, False) is False
    talkies.hotkeys._on_event(macos._KEY_UP, ESCAPE, 0, False)
    drain_all(talkies.hotkeys)
    assert instance._held is None and pills[-1]["detail"] == "Saved in history"
    assert desk.text == {} and _status(instance, number) == "saved"
    # The pill has something else to say now: Esc is the app's alone.
    monkeypatch.setattr(instance, "handle", lambda request: pytest.fail(str(request)))
    monkeypatch.setattr(instance, "begin", lambda request: pytest.fail(str(request)))
    talkies.hotkeys._on_event(macos._KEY_DOWN, ESCAPE, 0, False)
    drain_all(talkies.hotkeys)


@pytest.mark.parametrize("outcome", ["pasted", "failed", "held"])
def test_a_recording_begun_during_a_held_paste_keeps_the_pill(held, monkeypatch, outcome) -> None:
    instance, _desk_, pills, number, _page = held
    monkeypatch.setattr("talkies.daemon.PILL_BACK_SECONDS", 0)
    shown: list[dict] = []

    def meanwhile(_injector, _held, *, back: bool) -> None:
        assert instance.handle({"command": "start", "mode": "dictation"})["ok"]
        shown.append(instance._recording_state())
        if outcome == "failed":
            raise CopiedMeanwhile
        if outcome == "held":
            raise NotWhereStarted(place.MOVED)

    monkeypatch.setattr(landing, "paste_held", meanwhile)
    done = instance.handle({"command": "paste_back"})
    assert done["status"] == ("saved" if outcome == "held" else outcome)
    assert _status(instance, number) == done["status"] and instance._held is None
    assert eventually(lambda: pills[-1].get("kind") == shown[0]["kind"], 10)
    instance.handle({"command": "cancel"})


def test_it_goes_back_by_itself_when_the_field_can_be_seen(tmp_path, monkeypatch) -> None:
    instance, desk, _pills = _desk(tmp_path, monkeypatch, where="return")
    assert _dictate(instance, ("77", "one", "body"))["status"] == "pasted"
    assert desk.text == {("42", "one", "body"): SAID}


def test_the_keyboard_stays_put_when_going_back_couldnt_be_checked(tmp_path, monkeypatch) -> None:
    instance, desk, _pills = _desk(tmp_path, monkeypatch, where="return", blind=("42",))
    assert _dictate(instance, ("77", "one", "body"))["status"] == "held"
    assert desk.went_back == 0 and desk.at[0] == "77" and desk.text == {}


def test_a_return_that_fails_gives_the_keyboard_back(tmp_path, monkeypatch) -> None:
    instance, desk, _pills = _desk(tmp_path, monkeypatch, where="return")

    def lands_elsewhere(start) -> str:
        desk.at = ("42", "two", "subject")
        return desk.whereabouts(start)

    monkeypatch.setattr(desk, "go_back", lands_elsewhere)
    assert _dictate(instance, ("77", "one", "body"))["status"] == "held"
    assert desk.at[0] == "77" and desk.text == {}


# ---- Return -------------------------------------------------------------------------------------


def test_a_held_message_is_never_sent(tmp_path, monkeypatch) -> None:
    instance, desk, _pills = _desk(tmp_path, monkeypatch, said="On my way, press enter")
    done = _dictate(instance, ("77", "one", "body"))
    assert _metadata(instance, done)["submitted"] is False
    instance.handle({"command": "paste_here"})
    assert desk.text == {("77", "one", "body"): "On my way"} and desk.returns == []


@pytest.mark.parametrize(
    ("where", "move", "pressed"),
    [
        ("ask", None, True),
        ("ask", ("42", "one", "subject"), False),
        ("ask", ("77", "one", "body"), False),
    ],
)
def test_press_enter_alone_needs_the_field_it_was_said_in(
    tmp_path, monkeypatch, where, move, pressed
) -> None:
    instance, desk, _pills = _desk(tmp_path, monkeypatch, where=where, said="Press enter.")
    _dictate(instance, move)
    assert bool(desk.returns) is pressed and desk.text == {}


def _press_enter_alone(instance, where: str, move=None) -> None:
    """Said into a field, with the setting changed to ``where`` before it was finished."""

    instance.handle({"command": "start", "mode": "dictation"})
    instance.config.behavior.paste_where = where
    if move is not None:
        instance.injector.at = move
    instance.handle({"command": "stop"})


@pytest.mark.parametrize(
    ("where", "pressed"), [("follow", True), ("ask", False), ("return", False)]
)
def test_press_enter_alone_after_the_look_at_its_field_failed(
    tmp_path, monkeypatch, where, pressed
) -> None:
    """The field isn't known then, which isn't the same as nobody having looked."""

    instance, desk, _pills = _desk(tmp_path, monkeypatch, said="Press enter.")
    monkeypatch.setattr(landing, "note_start", lambda *_args: 1 / 0)
    _press_enter_alone(instance, where)
    assert bool(desk.returns) is pressed and desk.text == {}


@pytest.mark.parametrize("where", ["follow", "ask", "return"])
def test_press_enter_alone_with_a_field_nobody_looked_at(tmp_path, monkeypatch, where) -> None:
    """With "follow" it isn't read, on Linux, and the setting may change before the end."""

    instance, desk, _pills = _desk(tmp_path, monkeypatch, where="follow", said="Press enter.")
    _press_enter_alone(instance, where)
    assert desk.returns == [("42", "one", "body")]
    _press_enter_alone(instance, where, ("77", "one", "body"))
    assert len(desk.returns) == 1  # another window is in front by then


# ---- "Type in Slack, ..." -----------------------------------------------------------------------


def _routes(tmp_path, monkeypatch, said: str, *, running=None, on: bool = True, **how):
    instance, desk, pills = _desk(tmp_path, monkeypatch, how.pop("where", "follow"), said, **how)
    instance.config.behavior.voice_routing = on
    monkeypatch.setattr(apps, "running", lambda: running or {"Slack": "88", "Mail": "42"})
    return instance, desk, pills


def test_a_dictation_goes_to_the_app_it_names(tmp_path, monkeypatch) -> None:
    instance, desk, pills = _routes(tmp_path, monkeypatch, "Type in Slack, running late.")
    done = _dictate(instance)
    assert desk.text == {("88", "one", "body"): done["text"]}
    assert "slack" not in done["text"].casefold() and "running late" in done["text"].casefold()
    row = instance.store.get(done["transcript_id"])
    assert row["app_name"] == "Slack" and row["raw_text"] == "Type in Slack, running late."
    assert pills[-1]["detail"] == "→ Slack"


@pytest.mark.parametrize(("front", "pressed"), [("88", True), ("77", False)])
def test_press_enter_in_an_app_it_names_only_needs_that_app(
    tmp_path, monkeypatch, front, pressed
) -> None:
    """Not the field it was said in, which is another app's."""

    said = "Type in Slack, press enter."
    instance, desk, _pills = _routes(tmp_path, monkeypatch, said, where="ask")
    instance.config.behavior.voice_routing_return = True
    _press_enter_alone(instance, "ask", (front, "one", "body"))
    assert bool(desk.returns) is pressed and desk.text == {}


@pytest.mark.parametrize(
    ("said", "running", "on"),
    [
        ("Type in Slack, running late.", None, False),  # the setting is off
        ("Type in Zulip, running late.", None, True),  # it isn't running
        ("Type in Code, running late.", {"Code": "1", "code": "2"}, True),
    ],
)
def test_a_name_that_isnt_one_running_app_is_typed_as_said(
    tmp_path, monkeypatch, said, running, on
) -> None:
    instance, desk, _pills = _routes(tmp_path, monkeypatch, said, running=running, on=on)
    if running:
        monkeypatch.setattr(
            landing.voice_route, "route", lambda *_a: Ambiguous("Code", ("Code", "code"))
        )
    _dictate(instance)
    assert desk.text == {("42", "one", "body"): said}


@pytest.mark.parametrize(
    ("allowed", "said", "sent"),
    [
        (False, "Type in Slack, on my way, press enter", []),
        (True, "Type in Slack, on my way, press enter", [("88", "one", "body")]),
        # Not running: the words stay here, and so does nothing that would send them.
        (True, "Type in Zulip, on my way, press enter", []),
        (False, "Type in Zulip, on my way, press enter", []),
        (False, "On my way, press enter", [("42", "one", "body")]),
    ],
)
def test_a_named_app_is_sent_nothing_unless_that_is_on(
    tmp_path, monkeypatch, allowed, said, sent
) -> None:
    instance, desk, _pills = _routes(tmp_path, monkeypatch, said)
    instance.config.behavior.voice_routing_return = allowed
    _dictate(instance)
    assert desk.returns == sent and len(desk.text) == 1


def test_an_app_that_doesnt_come_or_isnt_in_a_field_is_asked_about(tmp_path, monkeypatch) -> None:
    said = "Type in Slack, running late."
    instance, desk, pills = _routes(tmp_path, monkeypatch, said, stuck=("88",))
    assert _dictate(instance)["status"] == "held" and desk.text == {}
    desk.stuck = ()
    assert instance.handle({"command": "paste_back"})["ok"]  # the app it was for, not this one
    assert list(desk.text) == [("88", "one", "body")]


def test_a_named_app_with_the_keyboard_in_a_list_is_not_pasted_into(tmp_path, monkeypatch) -> None:
    instance, desk, _pills = _routes(tmp_path, monkeypatch, "Type in Slack, running late.")
    forward = apps.bring_forward

    def to_a_list(target, front) -> bool:
        done = forward(target, front)
        desk.at = (target, "one", "list")
        return done

    monkeypatch.setattr(apps, "bring_forward", to_a_list)
    assert _dictate(instance)["status"] == "held" and desk.text == {}


def test_your_own_names_for_apps() -> None:
    line = "editor = Visual Studio Code, chat=Slack; , broken, = x"
    assert landing.aliases(line) == {"editor": "Visual Studio Code", "chat": "Slack"}


# ---- fitting the words around the cursor --------------------------------------------------------


def test_the_words_fit_the_cursor_and_history_keeps_the_dictation(tmp_path, monkeypatch) -> None:
    instance, desk, _pills = _desk(tmp_path, monkeypatch, "follow", "The plan is ready.")
    instance.config.behavior.fit_cursor = True
    desk.around = ("I think", "")
    done = _dictate(instance)
    assert desk.text == {("42", "one", "body"): " the plan is ready."}
    assert instance.store.get(done["transcript_id"])["text"] == "The plan is ready."


@pytest.mark.parametrize(("on", "around"), [(False, ("I think", "")), (True, None)])
def test_off_or_unread_the_words_go_in_as_they_are(tmp_path, monkeypatch, on, around) -> None:
    instance, desk, _pills = _desk(tmp_path, monkeypatch, "follow", "The plan is ready.")
    instance.config.behavior.fit_cursor = on
    desk.around = around
    _dictate(instance)
    assert desk.text == {("42", "one", "body"): "The plan is ready."}


def test_exact_mode_leaves_the_words_as_they_were_spoken(tmp_path, monkeypatch) -> None:
    instance, desk, _pills = _desk(tmp_path, monkeypatch, "follow", "The plan is ready.")
    instance.config.behavior.fit_cursor = True
    desk.around = ("I think", "")
    instance.handle({"command": "start", "mode": "dictation", "dictation_mode": "Exact"})
    assert instance.active.chosen.mode.level == "exact"
    assert instance.handle({"command": "stop"})["status"] == "pasted"
    assert desk.text == {("42", "one", "body"): "The plan is ready."}


# ---- many moves at random -----------------------------------------------------------------------


@pytest.mark.parametrize("where", ["ask", "return"])
def test_moving_about_at_random_never_misplaces_sends_or_loses_a_dictation(
    tmp_path, monkeypatch, where
) -> None:
    chance = random.Random(2612)
    instance, desk, pills = _desk(tmp_path, monkeypatch, where, blind=("99",))
    places = [
        (app, tab, name)
        for app in ("42", "77", "99")
        for tab in ("one", "two")
        for name in ("body", "subject")
    ]
    for turn in range(150):
        said = f"Message number {turn} for the field it began in"
        sends = chance.random() < 0.3
        spoken = f"{said}, press enter" if sends else said
        instance.transcriber.transcribe = lambda _path, text=spoken: (text, {"model": "fake"})
        desk.at = began = chance.choice(places)
        desk.stuck = tuple(app for app in ("42", "77") if chance.random() < 0.2)
        done = _dictate(instance, chance.choice(places) if chance.random() < 0.7 else None)
        landed = [spot for spot, text in desk.text.items() if said in text]
        assert landed in ([], [began]) and bool(landed) is (done["status"] == "pasted")
        assert set(desk.returns) <= {began} and len(desk.returns) <= int(sends)
        assert instance.store.get(done["transcript_id"])["text"].startswith(said)
        if done["status"] == "held":
            assert pills[-1]["kind"] == "held"
            chosen = chance.choice(["paste_here", "paste_back", "leave_held"])
            here = desk.at
            instance.handle({"command": chosen})
            landed = [spot for spot, text in desk.text.items() if said in text]
            assert landed in ([], [here] if chosen == "paste_here" else [began])
            assert desk.returns == []
        assert sum(text.count(said) for text in desk.text.values()) <= 1
        desk.text.clear()
        desk.returns.clear()


# ---- words no app took (X11 says so) ------------------------------------------------------------


@pytest.mark.parametrize(
    ("there", "why"),
    [(True, "The words are on the clipboard"), (False, "Something else was copied just then")],
)
def test_a_paste_no_app_asked_for_is_not_called_pasted(tmp_path, monkeypatch, there, why) -> None:
    instance, _desk_, pills = _desk(tmp_path, monkeypatch, "follow")
    notes: list[tuple] = []
    monkeypatch.setattr("talkies.daemon.notify", lambda *text, **_how: notes.append(text))
    before = time.monotonic()
    done = _dictate(instance)
    assert done["status"] == "pasted"
    monkeypatch.setattr(instance, "_say", pills.append)  # which knows when to show it
    shown = len(pills)
    instance._paste_unasked(before, there)
    assert instance.store.get(done["transcript_id"])["status"] == "failed"
    assert notes[-1] == ("Couldn’t paste", f"Saved in History. {why}")
    said = {
        "kind": "error",
        "message": "Couldn’t paste",
        "detail": why,
    }
    assert pills[shown:] == [said]
    # Undo would take back something else, and a spoken edit would change it.
    assert instance._typed is None and not instance.undo_paste()["ok"]


@pytest.mark.parametrize("outcome", ["pasted", "failed", "aside"])
def test_one_discarded_during_its_first_paste_stays_discarded(
    tmp_path, monkeypatch, outcome
) -> None:
    """In History from before the paste, which can take seconds: so it can be discarded there."""

    instance, desk, _pills = _desk(tmp_path, monkeypatch, "follow")
    page, inject = _DashboardContext(instance, instance.store), desk.inject

    def meanwhile(text, *, paste=True, **how) -> bool:
        for row in instance.store.search(limit=5):
            page.set_status(row["id"], "cancelled")
        if outcome == "aside" and paste:
            raise NewerBeganThere  # it is copied instead, and that fails as well
        if outcome != "pasted":
            raise CopiedMeanwhile
        return inject(text, paste=paste, **how)

    monkeypatch.setattr(desk, "inject", meanwhile)
    done = _dictate(instance)
    assert _status(instance, done["transcript_id"]) == "cancelled"
    assert (desk.text == {}) == (outcome != "pasted")


@pytest.mark.parametrize("by_voice", [False, True], ids=["transform", "voice command"])
def test_an_edit_discarded_while_it_is_being_pasted_stays_discarded(
    tmp_path, monkeypatch, by_voice
) -> None:
    instance = service(tmp_path, monkeypatch)
    page, inject = _DashboardContext(instance, instance.store), instance.injector.inject
    _local(monkeypatch, "Please send the report.")
    instance.injector.copy_selection = lambda: "send report pls"
    instance.transcriber.transcribe = lambda _path: ("Make this more formal.", {})

    def meanwhile(text, **how) -> bool:
        for row in instance.store.search(limit=5):
            page.set_status(row["id"], "cancelled")
        return inject(text, **how)

    monkeypatch.setattr(instance.injector, "inject", meanwhile)
    if by_voice:
        instance.handle({"command": "start", "mode": "command"})
        done = instance.handle({"command": "stop"})
    else:
        done = instance.handle({"command": "transform", "name": "Make it formal"})
    assert done["ok"] and instance.injector.value == "Please send the report."
    assert _status(instance, done["transcript_id"]) == "cancelled"


def test_one_discarded_before_a_paste_is_found_to_have_failed_stays_discarded(
    tmp_path, monkeypatch
) -> None:
    instance, _desk_, _pills = _desk(tmp_path, monkeypatch, "follow")
    before = time.monotonic()
    number = _dictate(instance)["transcript_id"]
    _DashboardContext(instance, instance.store).set_status(number, "cancelled")
    instance._paste_unasked(before, True)
    assert _status(instance, number) == "cancelled"


def test_a_later_paste_no_app_asked_for_leaves_the_dictation_before_it(
    tmp_path, monkeypatch
) -> None:
    instance, _desk_, _pills = _desk(tmp_path, monkeypatch, "follow")
    done = _dictate(instance)
    instance._paste_unasked(time.monotonic(), True)  # an AI edit's, say
    assert instance.store.get(done["transcript_id"])["status"] == "pasted"
    assert instance._last_paste is not None
