"""A recording that can't go on just after its start: the microphone is let go and the next one
records; what a recording can do without is left out instead. No real microphone."""

from __future__ import annotations

import inspect
import linecache
import sys
import threading
import wave
from pathlib import Path

import pytest
from mac_keyboard import eventually
from test_service import service

from talkies.audio import AudioError
from talkies.daemon import TalkiesService
from talkies.injector import Destination

CANT = {"kind": "error", "message": "Can’t record", "detail": ""}
THREADS = {"talkies-clock", "talkies-live", "talkies-words", "talkies-level"}


class Microphone:
    """As strict as the real recorders: one recording at a time, and only that one is stopped."""

    def __init__(self) -> None:
        self.process = None
        self.seconds, self.stuck, self.refuse_once = 0.1, False, False
        self.begun = 0

    def start(self, path: Path, *, include_system_audio: bool = False) -> None:
        if self.process is not None:
            raise AudioError("A recording is already in progress")
        if self.refuse_once:
            self.refuse_once = False
            raise AudioError("not connected")
        path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(path), "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(16000)
            out.writeframes(b"\1\0" * round(16000 * self.seconds))
        self.process, self.path = object(), path
        self.begun += 1

    def stop(self) -> Path:
        if self.process is None:
            raise AudioError("No recording is in progress")
        if self.stuck:
            raise OSError("the device is stuck")
        self.process = None
        return self.path

    def abandon(self) -> None:
        self.process = None


@pytest.fixture
def talkies(tmp_path, monkeypatch) -> TalkiesService:
    instance = service(tmp_path, monkeypatch)
    instance.recorder = Microphone()
    instance.shown, instance.said = [], []
    monkeypatch.setattr("talkies.daemon.publish", instance.shown.append)
    monkeypatch.setattr("talkies.daemon.notify", lambda *said, **_how: instance.said.append(said))
    monkeypatch.setattr(instance, "model_ready", lambda: True)
    # Command Mode's selection, without a keyboard to copy it with.
    monkeypatch.setattr(instance, "_edit_destination", lambda target: Destination(target))
    monkeypatch.setattr(instance, "_copy_where", lambda _destination: "some words")
    return instance


def _start(talkies, mode: str = "dictation") -> dict:
    return talkies.handle({"command": "start", "mode": mode, "source": "hotkey"})


def _recordings(tmp_path) -> list[Path]:
    return list((tmp_path / "data").rglob("*.wav*"))


def _nothing_is_left(talkies) -> bool:
    return talkies.recorder.process is None and talkies.active is None and not talkies._finishing


def _listening() -> set[threading.Thread]:
    """What follows a recording: also those of the tests before, which may not have ended."""

    return {thread for thread in threading.enumerate() if thread.name in THREADS}


def _raising_at(nth: int):
    """A trace that raises as the ``nth`` line of what follows the recorder's start is reached.
    Not at a ``with``, which is reached again as its lock is given back."""

    code, left = TalkiesService._go_on.__code__, [nth]

    def line(frame, what, _arg):
        source = linecache.getline(code.co_filename, frame.f_lineno).strip()
        if what == "line" and not source.startswith("with "):
            left[0] -= 1
            if not left[0]:
                raise RuntimeError(f"broken at: {source}")
        return line

    return lambda frame, _what, _arg: line if frame.f_code is code else None


@pytest.mark.parametrize("mode", ["dictation", "command", "note", "meeting"])
def test_wherever_a_start_fails_the_microphone_is_let_go(talkies, tmp_path, mode) -> None:
    """Between the recorder's start and the pill some hundred lines run. An error in any of them
    left the microphone on with nothing to show it, and every start after it was refused."""

    talkies.transcriber.transcribe_samples = lambda _samples: []
    talkies.modes.picked = picked = list(talkies.modes.all().values())[-1].name
    before, others = sys.gettrace(), _listening()
    lines = len(inspect.getsource(TalkiesService._go_on).splitlines())
    for nth in range(1, lines):
        talkies.shown.clear()
        sys.settrace(_raising_at(nth))
        try:
            answer = _start(talkies, mode)
        finally:
            sys.settrace(before)
        if answer["ok"]:
            break
        assert answer["error"].startswith("broken at: ")  # not "already in progress"
        assert _nothing_is_left(talkies), answer["error"]
        assert talkies.shown[-1] == CANT, answer["error"]
        assert talkies.modes.picked == picked, answer["error"]
        assert _recordings(tmp_path) == [], answer["error"]
    assert answer["ok"] and nth > 30 and talkies.recorder.begun == nth
    assert talkies.active.mode == mode
    talkies.handle({"command": "cancel"})
    assert eventually(lambda: _listening() <= others)


@pytest.mark.parametrize(
    ("mode", "broken"),
    [
        ("dictation", "shortfall.CaptureClock.start"),
        ("dictation", "daemon.TalkiesService._live_dictation"),
        ("dictation", "daemon.context.capture"),
        ("dictation", "daemon.landing.note_start"),
        ("dictation", "project_words.ProjectWords.capture"),
        ("dictation", "daemon.TalkiesService._start_level_meter"),
        ("dictation", "daemon.TalkiesService._start_words"),
        ("dictation", "daemon.TalkiesService.warm_model_in_background"),
        ("note", "daemon.LiveTranscript"),
        ("note", "daemon.TalkiesService._write_sidecar"),
        ("meeting", "daemon.TalkiesService._meeting_engine"),
        ("meeting", "daemon.LiveTranscript"),
        ("meeting", "callwatch.CallWatch.began"),
        ("dictation", "daemon.TalkiesService.status"),
        ("meeting", "daemon.TalkiesService.status"),
    ],
)
def test_what_a_recording_can_do_without_does_not_end_it(
    talkies, monkeypatch, caplog, mode, broken
) -> None:
    behavior = talkies.config.behavior
    behavior.context_awareness, behavior.paste_where = True, "return"
    talkies.recorder.seconds = 2.0
    monkeypatch.setattr(talkies.injector, "inject", lambda _text, **_how: False)
    if "ive" in broken:
        talkies.transcriber.transcribe_samples = lambda _samples: []
    tried = []

    def fail(*_args, **_kwargs) -> None:
        tried.append(broken)
        raise RuntimeError("broken")

    with monkeypatch.context() as patch:
        patch.setattr(f"talkies.{broken}", fail)
        assert _start(talkies, mode)["ok"]
    assert tried and talkies.active.mode == mode and talkies.recorder.process is not None
    assert "Went wrong, and left out" in caplog.text
    done = talkies.handle({"command": "stop"})
    assert "hello" in done["text"]  # from the whole file, where it wasn't followed live
    assert _nothing_is_left(talkies)


def test_words_said_before_the_start_failed_are_in_history(talkies, monkeypatch) -> None:
    def broken(_hearing) -> None:
        raise RuntimeError("no pill")

    talkies.recorder.seconds = 1.0
    with monkeypatch.context() as patch:
        patch.setattr("talkies.hearing.Hearing.begin", broken)
        assert not _start(talkies)["ok"]
    assert _nothing_is_left(talkies)
    (row,) = talkies.store.recent(limit=5)
    assert row["status"] == "failed" and Path(row["audio_path"]).is_file()
    assert talkies.shown[-1] == {**CANT, "detail": "Audio saved"}
    assert talkies.said[-1][1] == "no pill. What was recorded is in History."
    assert _start(talkies)["ok"]


def test_the_next_press_records_while_the_model_is_still_busy_with_the_last(
    talkies, monkeypatch
) -> None:
    """A start that failed waited for its live transcript, up to a minute as the model loads,
    and every press meanwhile waited with it."""

    under_way, let_go, ended = threading.Event(), threading.Event(), []

    def step(_live, *, final: bool = False) -> None:
        under_way.set()
        let_go.wait(30)  # less than the minute a start waited: then this fails, and ends
        ended.append(final)

    def broken(_hearing) -> None:
        assert under_way.wait(30)
        raise RuntimeError("no pill")

    others = _listening()
    talkies.transcriber.transcribe_samples = lambda _samples: []
    monkeypatch.setattr("talkies.live.LiveTranscript.step", step)
    try:
        with monkeypatch.context() as patch:
            patch.setattr("talkies.hearing.Hearing.begin", broken)
            assert not _start(talkies)["ok"]
        assert _nothing_is_left(talkies) and not ended
        assert _start(talkies)["ok"] and talkies.recorder.begun == 2 and not ended
    finally:
        let_go.set()
    talkies.handle({"command": "cancel"})
    assert eventually(lambda: _listening() <= others)


def test_a_recorder_that_will_not_stop_is_ended(talkies, monkeypatch) -> None:
    talkies.recorder.stuck = True
    with monkeypatch.context() as patch:
        patch.setattr(talkies.injector, "capture_target", lambda: 1 / 0)
        assert not _start(talkies)["ok"]
    assert _nothing_is_left(talkies)
    talkies.recorder.stuck = False
    assert _start(talkies)["ok"]


def test_the_systems_microphone_is_let_go_too(talkies, monkeypatch) -> None:
    """It takes the place of one that isn't connected, and saying so can go wrong."""

    def started_and_broken(path, mode, _microphone=None) -> None:
        talkies._start_recorder(path, mode, "default")
        raise RuntimeError("broken")

    talkies.recorder.refuse_once = True
    with monkeypatch.context() as patch:
        patch.setattr(talkies, "_microphone_gone", lambda _microphone: True)
        patch.setattr(talkies, "_record_with_default_microphone", started_and_broken)
        assert not _start(talkies)["ok"]
    assert talkies.recorder.begun == 1 and _nothing_is_left(talkies)
    assert _start(talkies)["ok"]


def test_a_dictation_that_does_not_stop_at_its_limit_is_told_once(talkies) -> None:
    """It asked for the stop, and told the user that it failed, once a second."""

    clock = [0.0]
    talkies._limit_stops.clock = lambda: clock[0]
    talkies.config.behavior.max_dictation_minutes = 1
    talkies.recorder.seconds = 2.0
    assert _start(talkies)["ok"]
    late = talkies.active.started_at.timestamp() + 61
    talkies.recorder.stuck = True
    for second in range(120):
        clock[0] = float(second)
        talkies.check_recording(now=late + second)
    assert talkies.active is not None  # it still records, and says so
    assert [said[0] for said in talkies.said].count("Something went wrong") == 1
    talkies.recorder.stuck = False
    clock[0] += 15
    talkies.check_recording(now=late + 135)
    assert talkies.active is None and talkies.recorder.process is None
    assert eventually(lambda: talkies.idle)
