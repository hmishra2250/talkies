"""A key pressed while the dictation before is still being finished: both are recorded, and
pasted in the order they were spoken."""

from __future__ import annotations

import json
import socket
import threading
import time
from pathlib import Path

import pytest
from mac_keyboard import eventually
from test_hearing import sound
from test_service import FakeRecorder, FakeTranscriber, service

from talkies.capture import WavWriter
from talkies.daemon import Daemon

KEY = {"source": "hotkey"}
COUNTS = {  # what the log line of a dictation reads besides
    "audio_seconds": 0.2,
    "pieces": 1,
    "nano_ms": 0.0,
    "fallbacks": 0,
    "fallback_ms": 0.0,
    "formatter": "none",
    "worker_cold": False,
}
START, STOP = {"command": "start", "mode": "dictation", **KEY}, {"command": "stop", **KEY}


class Recorder(FakeRecorder):
    """One recording at a time, as any microphone, into a WAV with some sound in it."""

    recording = False
    process = None

    def start(self, path: Path, *, include_system_audio: bool = False) -> None:
        assert not self.recording, "two recordings at once"
        path.parent.mkdir(parents=True, exist_ok=True)
        writer = WavWriter(path, sample_rate=16000, channels=2 if include_system_audio else 1)
        writer.write(sound(0.2))
        writer.close()
        self.path, self.recording = path, True

    def stop(self) -> Path:
        assert self.recording
        self.recording = False
        return self.path


class Engine(FakeTranscriber):
    """A speech model that takes until the test lets it go on, and one recording at a time."""

    def __init__(self, name: str = "old") -> None:
        super().__init__()
        self.name, self.closed = name, False
        self.go = threading.Event()
        self.heard: list[Path] = []
        self.fails: set[int] = set()
        self.counted = 0
        self.busy = threading.Lock()

    def transcribe(self, path: Path) -> tuple[str, dict]:
        assert self.busy.acquire(blocking=False), "two recordings transcribed at once"
        try:
            self.heard.append(path)
            number = len(self.heard)
            assert self.go.wait(10) and not self.closed
            self.counted += 1
            if number in self.fails:
                raise RuntimeError("out of memory")
            return f"{self.name} words {number}", {"language": "en"}
        finally:
            self.busy.release()

    def reset_stats(self) -> None:
        self.counted = 0

    def take_stats(self) -> dict:
        taken, self.counted = self.counted, 0
        return {"calls": taken, **COUNTS}

    def close(self) -> None:
        self.closed = True


@pytest.fixture
def talkies(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    instance.recorder, instance.transcriber = Recorder(), Engine()
    instance.pasted, instance.pills, instance.notices = [], [], []
    inject = instance.injector.inject

    def keep(text: str, **how):
        instance.pasted.append(text)
        return inject(text, **how)

    instance.injector.inject = keep
    monkeypatch.setattr("talkies.daemon.publish", instance.pills.append)
    monkeypatch.setattr("talkies.daemon.notify", lambda *said, **_: instance.notices.append(said))
    engine = instance.transcriber
    yield instance
    engine.go.set()
    if instance.active:
        instance.begin(STOP)
    assert eventually(lambda: instance.idle, 10)


def dictate(instance) -> None:
    """Key down, key up."""

    assert instance.begin(START)["ok"]
    instance.begin(STOP)


def said(instance) -> list[str]:
    return [pill["message"] for pill in instance.pills if pill.get("message")]


def test_a_key_pressed_while_the_last_words_are_transcribed_records(talkies) -> None:
    began = time.monotonic()
    dictate(talkies)  # the key's own thread is free again as soon as the recording has ended
    assert time.monotonic() - began < 5 and talkies.active is None
    dictate(talkies)
    assert talkies.handle(START)["ok"] and talkies.recorder.recording
    assert talkies.pasted == [] and talkies.status()["busy"]
    talkies.transcriber.go.set()
    assert eventually(lambda: len(talkies.pasted) == 2)
    assert talkies.pasted == ["old words 1", "old words 2"]  # in the order they were spoken
    assert talkies.active is not None  # and the third still records
    talkies.begin(STOP)
    assert eventually(lambda: talkies.idle) and talkies.pasted[-1] == "old words 3"
    rows = talkies.store.recent(10)
    assert [row["text"] for row in rows] == ["old words 3", "old words 2", "old words 1"]
    assert {row["status"] for row in rows} == {"pasted"}


def test_one_who_waits_for_the_words_gets_their_own(talkies) -> None:
    dictate(talkies)
    talkies.handle(START)
    answers = []
    waiting = threading.Thread(
        target=lambda: answers.append(talkies.handle({"command": "stop", "source": "dashboard"}))
    )
    waiting.start()
    assert eventually(lambda: talkies.active is None)
    talkies.transcriber.go.set()
    waiting.join(10)
    assert answers[0]["text"] == "old words 2"


def test_a_new_recording_does_not_swap_the_model_under_the_one_being_transcribed(
    talkies, monkeypatch
) -> None:
    old, new = talkies.transcriber, Engine("new")
    new.go.set()

    def use_new_model() -> None:
        talkies._retired.append(talkies.transcriber)
        talkies.transcriber = new

    monkeypatch.setattr(talkies, "_use_new_model", use_new_model)
    monkeypatch.setattr(talkies, "_speech_key", lambda: "chosen in Settings meanwhile")
    talkies.handle(START)
    talkies._speech_changed()
    talkies.begin(STOP)
    assert eventually(lambda: old.heard)
    talkies.handle(START)
    assert talkies.transcriber is old  # it waits until nothing is being transcribed
    talkies._use_new_model()  # and a download that ends now replaces it all the same
    talkies.switch_to_downloaded_model()
    talkies.release_idle_model(time.monotonic() + 1e6)
    assert not old.closed
    talkies.begin(STOP)
    old.go.set()
    assert eventually(lambda: len(talkies.pasted) == 2)
    assert talkies.pasted == ["old words 1", "new words 1"]
    assert eventually(lambda: talkies.idle)
    talkies.switch_to_downloaded_model()
    assert old.closed and not new.closed


def test_a_key_pressed_as_an_idle_model_is_let_go_records_with_the_new_one(
    talkies, monkeypatch
) -> None:
    old, new = talkies.transcriber, Engine("new")
    new.go.set()
    pressed = threading.Thread(target=talkies.begin, args=(START,))

    def replaced():
        pressed.start()  # after the look at what is under way, before the new one is in place
        time.sleep(0.1)
        talkies.transcriber = new
        return old

    monkeypatch.setattr(talkies, "should_release_model", lambda _now=None: True)
    monkeypatch.setattr(talkies, "_replace_transcriber", replaced)
    heard = []
    monkeypatch.setattr(talkies, "_start_words", lambda _active: heard.append(talkies.transcriber))
    assert talkies.release_idle_model()
    pressed.join(10)
    assert heard == [new] and talkies.active is not None
    talkies.begin(STOP)
    assert eventually(lambda: talkies.pasted == ["new words 1"])


def test_a_key_pressed_as_a_downloaded_model_is_put_to_use_does_not_hang(
    talkies, monkeypatch
) -> None:
    old, looking = talkies.transcriber, talkies.model_ready
    at_the_model = threading.Event()

    def replaced():  # Settings or the window looked whether the model is here, and it is
        pressed.start()
        assert at_the_model.wait(5)
        time.sleep(0.1)
        talkies.transcriber = Engine("new")
        return old

    def ready(*now):
        if threading.current_thread() is pressed:
            at_the_model.set()
        return looking(*now)

    pressed = threading.Thread(target=talkies.begin, args=(START,), daemon=True)
    monkeypatch.setattr(talkies, "model_ready", ready)
    monkeypatch.setattr(talkies, "_replace_transcriber", replaced)
    talkies._model_ready, talkies._model_checked = False, float("-inf")
    window = threading.Thread(target=ready, daemon=True)
    window.start()
    window.join(5)
    pressed.join(5)
    hung = window.is_alive() or pressed.is_alive()
    if hung:  # or the test itself would never end
        talkies._capture_lock, talkies.active = threading.RLock(), None
    assert not hung
    talkies.transcriber.go.set()


def test_the_wait_for_its_turn_is_not_counted_as_transcribing(talkies) -> None:
    dictate(talkies)
    dictate(talkies)
    time.sleep(0.4)
    talkies.transcriber.go.set()
    assert eventually(lambda: talkies.idle)
    second, first = (
        json.loads(talkies.store.get(row["id"])["metadata_json"])["timing"]
        for row in talkies.store.recent(2)
    )
    assert "queued" not in first
    assert second["queued"] >= 0.3 and second["queued"] > second["transcribe"]
    for timing in (first, second):
        parts = sum(seconds for part, seconds in timing.items() if part != "total")
        assert parts <= timing["total"] + 0.01  # each rounded by itself


def test_a_new_recording_leaves_the_counts_of_the_one_before(talkies) -> None:
    engine = talkies.transcriber
    talkies.handle(START)
    engine.counted = 5  # what was transcribed while it was spoken
    talkies.begin(STOP)
    talkies.handle(START)
    engine.go.set()
    assert eventually(lambda: talkies.pasted)
    talkies.begin(STOP)
    assert eventually(lambda: talkies.idle)
    dictate(talkies)
    assert eventually(lambda: talkies.idle)
    counts = [
        json.loads(talkies.store.get(row["id"])["metadata_json"])["nano"]
        for row in reversed(talkies.store.recent(10))
    ]
    # Counted together while they overlapped, which is said.
    assert [(one["calls"], one.get("overlapped")) for one in counts] == [
        (6, True),
        (1, True),
        (1, None),
    ]


def test_undo_takes_back_the_newest_dictation(talkies) -> None:
    dictate(talkies)
    dictate(talkies)
    talkies.transcriber.go.set()
    assert eventually(lambda: talkies.idle)
    newest = talkies.store.recent(1)[0]
    assert newest["text"] == "old words 2"
    assert talkies._last_paste.transcript_id == newest["id"]
    assert talkies._typed.transcript_id == newest["id"]


def test_settings_changed_before_its_turn_are_the_next_ones(talkies) -> None:
    talkies.handle(START)
    talkies.config.behavior.keep_dictation_audio = False
    with talkies._operation_lock:  # something else has the turn
        talkies.begin(STOP)
        talkies.config.behavior.paste = False
        talkies.config.behavior.keep_dictation_audio = True
        talkies.config.replacements = {"words": "sentences"}
    talkies.transcriber.go.set()
    assert eventually(lambda: talkies.idle)
    row = talkies.store.recent(1)[0]
    assert row["text"] == "old words 1" and row["status"] == "pasted"
    assert row["audio_path"] is None


def test_the_pill_is_the_running_recordings(talkies) -> None:
    dictate(talkies)
    assert eventually(lambda: said(talkies)[-1] == "Transcribing")
    talkies.handle(START)
    assert said(talkies)[-1] == "Listening"
    talkies.transcriber.go.set()
    assert eventually(lambda: talkies.pasted)
    assert eventually(lambda: not talkies._finishing)
    assert said(talkies)[-1] == "Listening"


def test_a_dictation_that_fails_is_told_and_does_not_stop_the_next(talkies, monkeypatch) -> None:
    monkeypatch.setattr("talkies.daemon.PILL_BACK_SECONDS", 0.1)
    talkies.transcriber.fails = {1}
    dictate(talkies)
    talkies.handle(START)
    talkies.transcriber.go.set()
    assert eventually(lambda: "Couldn’t transcribe" in said(talkies))
    assert eventually(lambda: said(talkies)[-1] == "Listening")  # it still is
    talkies.begin(STOP)
    assert eventually(lambda: talkies.idle)
    kept, failed = talkies.store.recent(2)
    assert kept["text"] == "old words 2"
    assert failed["status"] == "failed" and Path(failed["audio_path"]).is_file()


def test_nothing_that_needs_an_idle_talkies_runs_while_one_waits(talkies) -> None:
    dictate(talkies)
    dictate(talkies)
    assert not talkies.idle
    assert talkies.handle({"command": "hold_for_update"}).get("held") is not True
    assert not talkies.release_idle_model(time.monotonic() + 1e6)
    assert not talkies.transcriber.closed
    refused = talkies.handle({"command": "set_option", "key": "paste", "value": False})
    assert refused["error"] == "Talkies is busy"


def test_a_meeting_being_saved_still_takes_its_notes(talkies) -> None:
    assert talkies.handle({"command": "record_meeting"})["ok"]
    talkies.begin(STOP)
    assert eventually(lambda: talkies.transcriber.heard)
    assert talkies.handle(START)["ok"]  # a dictation meanwhile
    assert talkies.handle({"command": "meeting_notes", "text": "ask Tom"})["ok"]
    talkies.begin(STOP)
    talkies.transcriber.go.set()
    assert eventually(lambda: talkies.idle)
    meeting = next(row for row in talkies.store.recent(5) if row["mode"] == "meeting")
    assert json.loads(talkies.store.get(meeting["id"])["metadata_json"])["notes"] == "ask Tom"


def test_a_key_pressed_during_a_meeting_is_told_why_nothing_happens(talkies, monkeypatch) -> None:
    monkeypatch.setattr("talkies.daemon.PILL_BACK_SECONDS", 0.1)
    talkies.handle({"command": "record_meeting"})
    assert said(talkies)[-1] == "Meeting"
    assert not talkies.handle(START)["ok"]
    assert "Already recording a meeting" in said(talkies)
    assert eventually(lambda: said(talkies)[-1] == "Meeting")


def test_a_toggle_waiting_for_its_words_does_not_hold_up_the_next(talkies) -> None:
    daemon = Daemon.__new__(Daemon)
    daemon.service, daemon.running = talkies, True

    def ask(request: dict) -> socket.socket:
        client, server = socket.socketpair()
        client.sendall((json.dumps(request) + "\n").encode())
        with server:
            daemon._serve_connection(server)
        return client

    toggle = {"command": "toggle", "mode": "dictation"}
    first = ask({**toggle, "request_time": 1.0})
    assert json.loads(first.recv(65536))["state"] == "recording"
    waiting = ask({**toggle, "request_time": 2.0})  # back at once, though the words aren't here
    third = ask({**toggle, "request_time": 3.0})
    assert json.loads(third.recv(65536))["state"] == "recording"
    talkies.transcriber.go.set()
    waiting.settimeout(10)
    assert json.loads(waiting.recv(65536))["text"] == "old words 1"
    talkies.begin(STOP)
    for client in (first, waiting, third):
        client.close()


def test_a_paste_waits_until_the_talk_key_is_up(talkies) -> None:
    down = threading.Event()
    down.set()
    # What the daemon sets on X11 and Wayland, where a held modifier would join the paste's.
    talkies.injector.wait_for_keys = lambda: eventually(lambda: not down.is_set(), 10)
    inject = talkies.injector.inject

    def pressing(text: str, **how):
        talkies.injector.wait_for_keys()
        return inject(text, **how)

    talkies.injector.inject = pressing
    dictate(talkies)
    talkies.transcriber.go.set()
    talkies.handle(START)
    time.sleep(0.1)
    assert talkies.pasted == [] and talkies.active is not None
    down.clear()
    talkies.begin(STOP)
    assert eventually(lambda: talkies.pasted == ["old words 1", "old words 2"])


@pytest.mark.parametrize("command", ["stop", "cancel"])
def test_stopping_twice_is_no_fault(talkies, command) -> None:
    dictate(talkies)
    # A second click on Stop, or the time limit just after the key: its recording has ended.
    assert talkies.handle({"command": command}) == {
        "ok": False,
        "error": "Nothing is being recorded",
    }
    talkies.transcriber.go.set()
    assert eventually(lambda: talkies.idle)
    assert talkies.pasted == ["old words 1"]
    assert "Something went wrong" not in [notice[0] for notice in talkies.notices]


def test_one_who_waits_is_answered_even_if_telling_the_user_fails(talkies, monkeypatch) -> None:
    def broken(*_said, **_how) -> None:
        raise OSError("no notifications here")

    monkeypatch.setattr(talkies, "_finish_recording", lambda _run, _capture: 1 / 0)
    talkies.handle(START)
    active = talkies.active
    monkeypatch.setattr("talkies.daemon.notify", broken)
    answer = talkies.begin(STOP)
    waiting = threading.Thread(target=answer, daemon=True)
    waiting.start()
    waiting.join(5)
    assert not waiting.is_alive() and answer()["error"] == "division by zero"
    talkies._finishing.remove(active)


def test_many_quick_dictations_all_arrive_in_order(talkies) -> None:
    engine = talkies.transcriber
    transcribe = engine.transcribe

    def quick(path: Path):
        engine.go.set()
        time.sleep(0.002)
        return transcribe(path)

    engine.transcribe = quick
    for _ in range(40):
        dictate(talkies)
    assert eventually(lambda: talkies.idle, 30)
    assert talkies.pasted == [f"old words {n}" for n in range(1, 41)]
    assert len(talkies.store.recent(100)) == 40
