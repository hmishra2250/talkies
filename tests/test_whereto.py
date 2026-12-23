"""The icon on the listening pill of the app the words will go to (whereto.py)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from test_service import service

from talkies import context, whereto
from talkies.injector import Destination
from talkies.overlay import _normalise_state, pill_content

NOTES, SLACK, FINDER = ("7", "Notes"), ("8", "Slack"), ("9", "Finder")


@pytest.fixture
def going(tmp_path, monkeypatch):
    """A dictation begun in Notes; ``going.to(app)`` is one look with that app in front."""

    said: list[dict] = []
    monkeypatch.setattr("talkies.daemon.publish", said.append)
    monkeypatch.setattr("talkies.daemon.overlay_running", lambda: True)
    monkeypatch.setattr("talkies.daemon.window_app_name", lambda _target: "Notes")
    monkeypatch.setattr("talkies.daemon.TalkiesService._start_level_meter", lambda *_: None)
    monkeypatch.setattr(whereto.Whereto, "start", lambda _self: None)
    icons = {name: Path(f"/icons/{name}.png") for name in ("Notes", "Slack", "Finder")}
    monkeypatch.setattr(whereto.app_icons, "icon", icons.get)
    front = [NOTES]
    monkeypatch.setattr(whereto, "in_front", lambda _service: front[0])
    no_text: set[str] = set()
    monkeypatch.setattr(whereto, "takes_no_text", lambda _found, app: app in no_text)
    monkeypatch.setattr(whereto, "IS_MACOS", True)
    instance = service(tmp_path, monkeypatch)
    instance.injector.capture_target = lambda: "7"
    instance.injector.capture_destination = lambda target: Destination(target)

    def begin(**start) -> None:
        assert instance.handle({"command": "start", "mode": "dictation", **start})["ok"]
        said.clear()

    def to(app) -> tuple[str, str]:
        front[0] = app
        assert instance.active.whereto.look()
        target = instance._recording_state().get("target", {})
        return target.get("name", ""), target.get("note", "")

    return SimpleNamespace(begin=begin, to=to, said=said, service=instance, no_text=no_text)


def test_the_icon_follows_the_app_in_front(going) -> None:
    going.begin()
    assert going.to(NOTES) == ("Notes", "")
    assert going.said[-1]["target"]["icon"] == "/icons/Notes.png"
    told = len(going.said)
    assert going.to(NOTES) == ("Notes", "") and len(going.said) == told  # told once
    assert going.to(SLACK) == ("Slack", "") and len(going.said) == told + 1
    assert going.to((None, None)) == ("Slack", "")  # between two apps
    assert going.to(("5", "Odd")) == ("", "")  # no icon: no wrong one either


def test_it_stays_when_the_words_go_back_and_says_when_they_will_ask(going) -> None:
    going.service.config.behavior.paste_where = "return"
    going.begin()
    going.to(NOTES)
    assert going.to(SLACK) == ("Notes", "")
    going.service.handle({"command": "cancel"})
    going.service.config.behavior.paste_where = "ask"
    going.begin()
    assert going.to(NOTES) == ("Notes", "")
    assert going.to(SLACK) == ("Notes", "Will ask")
    assert going.to(NOTES) == ("Notes", "")


def test_a_place_without_text_is_read_again_until_there_is_a_field(going) -> None:
    going.begin()
    going.no_text.add("Finder")
    assert going.to(FINDER) == ("Finder", "No text field")
    going.no_text.clear()  # the user clicked into the search field
    seen = [going.to(FINDER)[1] for _ in range(whereto.LOOKS_BEFORE_THE_FIELD)]
    assert seen[-1] == ""


def test_not_for_what_isnt_pasted_there(going) -> None:
    active = going.service
    going.begin(mode="note")
    assert active.active.whereto is None
    active.handle({"command": "cancel"})
    active.config.behavior.paste = False
    going.begin()
    assert active.active.whereto is None
    active.handle({"command": "cancel"})
    active.config.behavior.paste = True
    going.begin(hands_free=True)
    going.to(NOTES)
    active.active.question = object()
    assert not active.active.whereto.look()
    active.active.question = None
    active.record_note(from_keys=True)  # becomes a voice note: it goes to Voice notes
    assert "target" not in active._recording_state()
    assert not active.active.whereto.look()


def test_nothing_is_looked_at_while_paused_or_once_it_is_over(going, monkeypatch) -> None:
    going.begin(hands_free=True)
    looks = going.service.active.whereto
    going.service.active.pauses.begin(1.0)
    monkeypatch.setattr(whereto, "in_front", lambda _service: pytest.fail("looked"))
    assert looks.look()
    going.service.handle({"command": "cancel"})
    assert not looks.look()


# ---- "No text field" -----------------------------------------------------------------------------


def _field(*roles: str) -> dict:
    """A control in others, from the inside out."""

    element = None
    for role in reversed(roles):
        element = {"AXRole": role, "AXParent": element}
    return element


@pytest.mark.parametrize(
    ("roles", "app", "sure"),
    [
        (("AXOutline", "AXScrollArea", "AXWindow"), "Finder", True),
        (("AXButton", "AXGroup", "AXSheet"), "Pages", True),
        (("AXList", "AXGroup", "AXWebArea", "AXWindow"), "Google Chrome", False),  # a page's own
        (("AXButton", "AXWindow"), "Slack", False),  # a chat app types into its box from anywhere
        (("AXTable", "AXWindow"), "Numbers", False),  # a cell takes text
        (("AXGroup", "AXWindow"), "Blender", False),
        (("AXOutline",), "Odd", False),  # it doesn't say what it is in
    ],
)
def test_no_text_field_is_said_only_when_it_is_certain(monkeypatch, roles, app, sure) -> None:
    monkeypatch.setattr(whereto, "IS_MACOS", True)
    monkeypatch.setattr(context, "_get", lambda element, name: element.get(name))
    assert whereto.takes_no_text(Destination("1", field=_field(*roles)), app) is sure
    assert not whereto.takes_no_text(Destination("1", field=_field(*roles), writable=True), app)
    assert not whereto.takes_no_text(Destination("1"), app)
    monkeypatch.setattr(whereto, "IS_MACOS", False)
    assert not whereto.takes_no_text(Destination("1", field=_field(*roles)), app)


# ---- the pill ------------------------------------------------------------------------------------


def test_only_a_recording_pill_shows_it() -> None:
    target = {"name": "Slack", "icon": "/icons/Slack.png", "note": ""}
    for kind, shown in (("live", True), ("handsfree", True), ("work", False), ("done", False)):
        content = pill_content(_normalise_state({"kind": kind, "message": "x", "target": target}))
        assert bool(content.target) is shown
    assert _normalise_state({"kind": "live", "target": "?"}).get("target") is None
