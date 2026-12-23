"""Return while a dictation records without a key held (return_key.py): what it ends and sends, when
it stays the app's, and the one time the pill mentions it."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from test_macos import drain_all
from test_service import service

from talkies import macos, return_key
from talkies.pauses import Pauses

RETURN, ENTER, TAB, KEY_A = 36, 76, 48, 0
SHIFT, COMMAND = macos._SHIFT_FLAG, macos._COMMAND_FLAG


# ---- the key -------------------------------------------------------------------------------------


@pytest.fixture
def keys():
    actions: list[str] = []
    listener = macos.MacHotkeyListener(actions.append)
    now = [100.0]
    listener._moment = lambda: now[0]
    listener.returns = lambda: keys.on

    def press(code: int, flags: int = 0, *, again: bool = False) -> bool:
        """Whether the app in front was kept from it."""
        kept = listener._on_event(macos._KEY_DOWN, code, flags, again)
        assert listener._on_event(macos._KEY_UP, code, flags, False) is kept
        drain_all(listener)
        return kept

    keys = SimpleNamespace(on=True, press=press, actions=actions, now=now, listener=listener)
    return keys


@pytest.mark.parametrize("code", [RETURN, ENTER])
def test_return_finishes_and_sends_and_shift_return_only_pastes(keys, code) -> None:
    assert keys.press(code) and keys.press(code, SHIFT)
    assert keys.actions == ["finish_send", "finish_paste"]


def test_return_is_the_apps_unless_it_can_mean_nothing_else(keys) -> None:
    keys.on = False
    assert not keys.press(RETURN)
    keys.on = True
    assert not keys.press(RETURN, COMMAND)  # another shortcut
    keys.now[0] += 5
    assert not keys.press(RETURN, again=True)  # held down since before
    keys.now[0] += 5
    assert not keys.press(KEY_A)
    keys.now[0] += 1
    assert not keys.press(RETURN)  # part of what is being typed
    keys.now[0] += 2.1
    assert keys.press(RETURN)
    assert keys.actions == ["finish_send"]


def test_changing_the_app_with_command_tab_is_not_typing(keys) -> None:
    assert not keys.press(TAB, COMMAND)
    assert keys.press(RETURN)
    keys.listener._tap_listen_only = True  # the app would be given it as well
    assert not keys.press(RETURN)


# ---- whose it is ---------------------------------------------------------------------------------


def test_it_is_taken_only_in_an_open_hands_free_dictation(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    assert not return_key.takes(instance)
    instance.handle({"command": "start", "mode": "dictation", "hands_free": True})
    active = instance.active
    active.hearing = SimpleNamespace(opened=True, stop=lambda **_: None)
    assert not return_key.takes(instance)  # not chosen
    instance.config.behavior.return_finishes = True
    assert return_key.takes(instance)
    active.hearing.opened = False
    assert not return_key.takes(instance)
    active.hearing.opened = True
    active.question = object()
    assert not return_key.takes(instance)
    active.question, active.hands_free = None, False
    assert not return_key.takes(instance)
    active.hands_free = True
    assert isinstance(active.pauses, Pauses)
    active.pauses.begin(1.0)
    assert not return_key.takes(instance)
    active.pauses.end()
    active.mode = "note"
    assert not return_key.takes(instance)


# ---- what it does --------------------------------------------------------------------------------


@pytest.fixture
def dictate(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.return_finishes = True

    def run(text: str, action: str, **info):
        instance.transcriber.transcribe = lambda _path: (text, {"model": "fake", **info})
        instance.handle({"command": "start", "mode": "dictation", "hands_free": True})
        return instance.handle(return_key.request(action))

    run.service = instance
    return run


def test_return_pastes_and_presses_return(dictate) -> None:
    finished = dictate("Running late.", "finish_send")
    assert finished["status"] == "pasted" and finished["metadata"]["submitted"] is True
    injector = dictate.service.injector
    assert injector.value == "Running late." and injector.submitted == 1
    # Said as well: once, and not in the text. And with the spoken one turned off.
    dictate("Running late. Press enter.", "finish_send")
    assert injector.value == "Running late." and injector.submitted == 2
    dictate.service.config.behavior.press_enter_command = False
    dictate("Running late again.", "finish_send")
    assert injector.submitted == 3


def test_shift_return_never_sends_whatever_was_said(dictate) -> None:
    finished = dictate("Running late. Press enter.", "finish_paste")
    assert dictate.service.injector.value == "Running late."
    assert dictate.service.injector.submitted == 0
    assert "submitted" not in finished["metadata"]


def test_with_no_words_nothing_is_sent(dictate) -> None:
    assert dictate("", "finish_send")["status"] != "pasted"
    injector = dictate.service.injector
    assert injector.returns == 0 and injector.submitted == 0


def test_with_words_missing_it_is_pasted_and_not_sent(dictate) -> None:
    finished = dictate("Running", "finish_send", words_missing=2.0)
    assert dictate.service.injector.value == "Running"
    assert dictate.service.injector.submitted == 0
    assert finished["metadata"]["submitted"] is False and finished["metadata"]["send_held"]


def test_only_the_key_can_ask_for_it(dictate) -> None:
    instance = dictate.service
    instance.transcriber.transcribe = lambda _path: ("Running late.", {"model": "fake"})
    instance.handle({"command": "start", "mode": "dictation", "hands_free": True})
    instance.handle({"command": "stop", "source": "menu", "send": True})
    assert instance.injector.submitted == 0


def test_a_recorder_that_cant_be_stopped_forgets_it(dictate, monkeypatch) -> None:
    instance = dictate.service
    instance.handle({"command": "start", "mode": "dictation", "hands_free": True})
    monkeypatch.setattr(instance, "_end", lambda **_: {"ok": False})
    instance.handle(return_key.request("finish_send"))
    assert instance.active.send is None


# ---- mentioned once ------------------------------------------------------------------------------


def test_it_is_mentioned_once_after_the_fifth_into_a_chat_app(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    said: list[dict] = []
    timers: list[tuple] = []

    class Timer:
        def __init__(self, after, call, args) -> None:
            timers.append((call, args))

        def start(self) -> None: ...

    monkeypatch.setattr(return_key.threading, "Timer", Timer)
    monkeypatch.setattr(return_key, "IS_MACOS", True)
    on_pill = [""]
    monkeypatch.setattr(return_key, "pill_kind", lambda: on_pill[0])
    chat = SimpleNamespace(app_name="Slack", mode="dictation", hands_free=True, question=None)

    def paste(**changes) -> None:
        timers.clear()
        active = SimpleNamespace(**{**vars(chat), **changes})
        return_key.pasted(instance, active, said.append)
        for call, args in timers:
            call(*args)

    for _ in range(4):
        paste()
    for other in ({"app_name": "Notes"}, {"hands_free": False}, {"mode": "note"}):
        paste(**other)
    assert said == []
    on_pill[0] = "done"  # something else is on the pill: after the next one
    paste()
    assert said == []
    on_pill[0] = ""
    paste()
    assert said == [return_key.MENTIONED]
    paste()
    assert len(said) == 1
    kept = json.loads((tmp_path / "state/talkies/return-key.json").read_text())
    assert kept == {"dictations": 6, "mentioned": True}


def test_the_button_turns_it_on_and_says_the_two_keys(tmp_path, monkeypatch) -> None:
    said: list[dict] = []
    monkeypatch.setattr("talkies.daemon.publish", said.append)
    instance = service(tmp_path, monkeypatch)
    assert instance.handle({"command": return_key.TURN_ON})["ok"]
    assert instance.config.behavior.return_finishes is True
    assert said[-1] == return_key.TURNED_ON
