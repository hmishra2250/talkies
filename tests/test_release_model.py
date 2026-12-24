"""An idle speech model's memory is freed in a service that goes on running, and listening."""

import inspect
import logging
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_service import FakeTranscriber, service

from talkies import daemon
from talkies.key_watch import KeyWatch

LATER = 10.0**9


class Engine(FakeTranscriber):
    """Counts what is done to it; ``closing`` holds a close up until it is set."""

    def __init__(self, loaded: bool = False) -> None:
        self.loaded = loaded
        self.closed = threading.Event()
        self.closing = threading.Event()
        self.closing.set()
        self.did_load = threading.Event()

    def load(self) -> None:
        self.loaded = True
        self.did_load.set()

    def close(self) -> None:
        self.loaded = False
        assert self.closing.wait(5)
        self.closed.set()


@pytest.fixture
def instance(tmp_path: Path, monkeypatch):
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    monkeypatch.setattr("talkies.daemon.make_transcriber", lambda *_args, **_kwargs: Engine())
    made = service(tmp_path, monkeypatch)
    made.transcriber = Engine(loaded=True)
    return made


def test_an_idle_model_is_let_go_and_the_next_recording_loads_it(instance) -> None:
    old = instance.transcriber
    assert instance.release_idle_model() is False  # used a moment ago
    assert instance.release_idle_model(now=LATER) is True
    assert old.closed.wait(5) and instance.transcriber is not old
    assert not instance.transcriber.loaded
    assert instance.release_idle_model(now=LATER) is False  # nothing left to let go
    assert instance.handle({"command": "start", "mode": "dictation"})["ok"]
    assert instance.transcriber.did_load.wait(5)
    assert instance.handle({"command": "stop"})["text"] == "hello\nworld"


def test_a_press_while_the_model_is_being_let_go_records_at_once(instance) -> None:
    old = instance.transcriber
    old.closing.clear()
    # The thread that answers commands calls this: a model slow to let go must not hold it up.
    assert instance.release_idle_model(now=LATER) is True
    assert not old.closed.is_set()
    started = instance.handle({"command": "start", "mode": "dictation"})
    assert started["state"] == "recording" and not old.closed.is_set()
    assert instance.transcriber.did_load.wait(5)  # the new one, without waiting for the old
    old.closing.set()
    assert old.closed.wait(5)
    assert instance.handle({"command": "stop"})["text"] == "hello\nworld"


def test_the_log_says_so_once_the_memory_is_back(instance, caplog) -> None:
    caplog.set_level(logging.INFO, logger="talkies.daemon")
    ended = threading.Event()

    class Ending(threading.Thread):
        def __init__(self) -> None:
            super().__init__(target=ended.wait, args=(5,), daemon=True)
            self.start()

    old = instance.transcriber
    old.close = Ending  # a model in a process of its own: the thread that ends it
    said = lambda: "Released the idle speech model's memory" in caplog.text  # noqa: E731
    assert instance.release_idle_model(now=LATER) is True
    time.sleep(0.1)
    assert not said()
    ended.set()
    for _ in range(500):
        if said():
            break
        time.sleep(0.01)
    assert said()


def test_a_press_just_before_keeps_the_model(instance, monkeypatch) -> None:
    old = instance.transcriber

    def decide(_now=None) -> bool:  # it said yes, and the key went down
        monkeypatch.undo()
        instance.active = object()
        return True

    monkeypatch.setattr(instance, "should_release_model", decide)
    assert instance.release_idle_model(now=LATER) is False
    assert instance.transcriber is old and not old.closed.is_set()


@pytest.mark.parametrize("busy", ["saving", "write-up", "voices", "request", "always"])
def test_nothing_is_let_go_under_work(instance, busy: str) -> None:
    old = instance.transcriber
    if busy == "saving":
        instance._finishing.append(SimpleNamespace(transcriber=None))
    elif busy == "write-up":
        instance._writing_up.add(7)
    elif busy == "voices":
        instance._separating.add(7)
    elif busy == "request":
        instance._operation_lock.acquire()
    else:
        instance.config.transcription.model_idle_timeout_seconds = 0
    assert instance.release_idle_model(now=LATER) is False
    assert instance.transcriber is old and not old.closed.is_set()


def test_a_meeting_model_goes_with_it(instance) -> None:
    engine = Engine(loaded=True)
    instance.transcriber.loaded = False
    instance._meeting = (("key",), daemon.MeetingEngine(engine, lambda: instance.transcriber))
    assert instance.release_idle_model(now=LATER) is True
    assert engine.closed.wait(5) and instance._meeting is None


def test_a_call_under_way_no_longer_keeps_the_model(instance) -> None:
    instance.meeting_watcher.current = object()  # a restart would have forgotten it
    assert instance.release_idle_model(now=LATER) is True
    assert instance.meeting_watcher.current is not None


def test_the_service_never_replaces_its_own_process() -> None:
    source = inspect.getsource(daemon)
    assert "exec" + "v" not in source and "RECYCLED" not in source


# ---- the log line for a talk key nobody hears ---------------------------------------------------


def _watch(states: list[tuple[float, bool | None]], caplog) -> list[str]:
    now = [0.0]
    caplog.set_level(logging.INFO, logger="talkies.key_watch")
    said = {}
    watch = KeyWatch(lambda: said[now[0]])
    for at, listening in states:
        said[at], now[0] = listening, at
        watch.look(at)
    return [record.getMessage() for record in caplog.records]


def test_a_listener_that_runs_says_nothing(caplog) -> None:
    assert _watch([(0, True), (1, True), (2.4, True), (3.4, True)], caplog) == []


def test_a_stretch_without_a_listener_is_logged(caplog) -> None:
    lines = _watch([(0, True), (1, False), (2, False), (3, False), (4, True), (5, True)], caplog)
    assert lines == [
        "Nothing is listening for the talk key",
        "Nothing listened for the talk key for up to 4 s",
    ]


def test_a_key_turned_off_in_settings_is_not_missed(caplog) -> None:
    assert _watch([(0, True), (1, None), (2, None), (3, True)], caplog) == []


def test_standing_still_is_logged_once_a_minute_at_most(caplog) -> None:
    lines = _watch([(0, True), (7, True), (11, True), (13, True), *_steady(14, 70)], caplog)
    assert [line.split(":")[0] for line in lines] == [
        "Talkies stood still for 6.0 s",
        "Talkies stood still for 3.0 s",
    ]


def _steady(first: int, last: int) -> list[tuple[float, bool]]:
    return [(float(at), True) for at in range(first, last)]


# ---- a model that another has replaced ----------------------------------------------------------


@pytest.fixture
def replaced(instance):
    """The model made for meetings, no longer wanted, and slow to let go of."""

    engine, go = Engine(loaded=True), threading.Event()

    def close() -> None:
        engine.began.set()
        go.wait(120)
        engine.closed.set()

    engine.began, engine.close, engine.go = threading.Event(), close, go
    meeting = daemon.MeetingEngine(engine, lambda: instance.transcriber)
    instance._meeting = (("the model chosen before",), meeting)
    yield engine
    go.set()
    assert engine.closed.wait(60)


def _at_once(ask) -> dict:
    """The answer, from a thread of its own: none if it waits for the model that is let go."""

    answers: list[dict] = []
    asking = threading.Thread(target=lambda: answers.append(ask()), daemon=True)
    asking.start()
    asking.join(40)
    assert answers, "it waited"
    return answers[0]


def test_a_press_while_a_replaced_meeting_model_is_let_go_records_at_once(
    instance, replaced
) -> None:
    change = {"command": "set_option", "key": "meeting_model", "value": ""}
    assert _at_once(lambda: instance.handle(change))["ok"]
    assert replaced.began.wait(60)
    assert _at_once(lambda: instance.handle({"command": "start", "mode": "dictation"}))["ok"]
    assert instance.active is not None and not replaced.closed.is_set()


def test_a_meeting_does_not_wait_for_the_model_it_no_longer_uses(instance, replaced) -> None:
    assert _at_once(lambda: instance.handle({"command": "record_meeting"}))["ok"]
    assert replaced.began.wait(60) and not replaced.closed.is_set()
    assert instance.active.transcriber is instance.transcriber


def test_commands_are_answered_while_a_replaced_model_is_let_go(instance, replaced) -> None:
    """The service's loop closes what a recording was still using when it was replaced, and is
    also what hears a desktop shortcut's `talkies start`."""

    instance._retired.append(instance._meeting[1])
    instance._meeting = None
    _at_once(lambda: instance.switch_to_downloaded_model(now=0.0) or {"ok": True})
    assert replaced.began.wait(60) and not replaced.closed.is_set()
    assert instance._retired == []


def test_a_meeting_starts_though_no_thread_is_left_to_let_a_model_go(
    instance, replaced, monkeypatch
) -> None:
    start = threading.Thread.start

    def none_left(thread) -> None:
        if thread.name == "talkies-release":
            raise RuntimeError("can't start new thread")
        start(thread)

    replaced.go.set()  # closed in place, then
    monkeypatch.setattr(threading.Thread, "start", none_left)
    assert _at_once(lambda: instance.handle({"command": "record_meeting"}))["ok"]
    assert replaced.closed.is_set() and instance.active is not None


def test_a_model_replaced_during_a_retry_is_let_go_after_it_and_nobody_waits(
    instance, replaced
) -> None:
    model = instance._meeting[1]
    instance._retrying.add(7)  # a recording being transcribed again, with that model perhaps
    change = {"command": "set_option", "key": "meeting_model", "value": ""}
    assert _at_once(lambda: instance.handle(change))["ok"]
    assert instance._retired == [model] and not replaced.began.is_set()
    instance._retrying.discard(7)
    _at_once(lambda: instance.switch_to_downloaded_model(now=0.0) or {"ok": True})
    assert replaced.began.wait(60) and not replaced.closed.is_set()
    assert instance._retired == []
