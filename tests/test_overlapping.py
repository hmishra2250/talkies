"""A key pressed while the dictation before is still being finished: both are recorded, and
pasted in the order they were spoken."""

from __future__ import annotations

import contextlib
import json
import queue
import socket
import threading
import time
from pathlib import Path

import pytest
from mac_keyboard import eventually
from test_hearing import sound
from test_service import FakeRecorder, FakeTranscriber, service

from talkies import finishing, hearing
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
    assert eventually(lambda: old.closed) and not new.closed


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


def test_a_key_touched_before_does_not_take_the_pill_from_the_next(talkies, monkeypatch) -> None:
    def touched(_path, _engine) -> bool:
        assert talkies.transcriber.go.wait(10)
        return True

    monkeypatch.setattr("talkies.heard.nothing_said", touched)
    dictate(talkies)
    talkies.handle(START)
    talkies.transcriber.go.set()
    assert eventually(lambda: not talkies._finishing)
    assert said(talkies)[-1] == "Listening" and "Didn’t hear anything" not in said(talkies)
    [row] = talkies.store.recent(5)  # where it says so
    assert json.loads(row["metadata_json"])["error"] == "Didn’t hear anything"


def test_words_that_may_be_missing_are_told_while_the_next_one_records(
    talkies, monkeypatch
) -> None:
    monkeypatch.setattr("talkies.daemon.PILL_BACK_SECONDS", 0.1)
    talkies.config.behavior.press_enter_command = True
    engine = talkies.transcriber

    def with_a_hole(_path):
        assert engine.go.wait(10)
        return "On my way, press enter", {"language": "en", "words_missing": 2.0}

    engine.transcribe = with_a_hole
    dictate(talkies)
    talkies.handle(START)
    engine.go.set()
    assert eventually(lambda: "Not sent: press Return" in [p.get("detail") for p in talkies.pills])
    [told] = [pill for pill in talkies.pills if pill.get("detail") == "Not sent: press Return"]
    assert "action" not in told  # Undo has to wait for the recording under way
    assert talkies.pasted == ["On my way"] and talkies.injector.submitted == 0
    assert eventually(lambda: said(talkies)[-1] == "Listening")  # it still is


def test_nothing_that_needs_an_idle_talkies_runs_while_one_waits(talkies) -> None:
    dictate(talkies)
    dictate(talkies)
    assert not talkies.idle
    assert talkies.handle({"command": "hold_for_update"}).get("held") is not True
    assert not talkies.release_idle_model(time.monotonic() + 1e6)
    assert not talkies.transcriber.closed
    refused = talkies.handle({"command": "set_option", "key": "paste", "value": False})
    assert refused["error"] == "Talkies is busy"


CLOUD = {"command": "set_option", "key": "edit_provider", "value": "claude-cli"}


def test_no_words_already_spoken_go_to_a_model_chosen_after_them(talkies, monkeypatch) -> None:
    talkies.config.behavior.edit_provider = "local"
    turn, letting_go = threading.Event(), threading.Event()
    gate, last_word = talkies._turns._gate, hearing.last_word

    @contextlib.contextmanager
    def later():  # the worker is slow to begin: nothing holds the operation lock
        assert turn.wait(10)
        with gate():
            yield

    def slow(*asked):
        letting_go.set()
        assert turn.wait(10)
        return last_word(*asked)

    monkeypatch.setattr(talkies._turns, "_gate", later)
    dictate(talkies)
    assert not talkies._operation_lock.locked()
    for asked in (CLOUD, {"command": "undo_paste"}, {"command": "paste_last"}):
        assert talkies.handle(asked) == {"ok": False, "error": "Talkies is busy"}
    turn.set()
    talkies.transcriber.go.set()
    assert eventually(lambda: talkies.idle)
    # Nor while a recording is being ended: the last word can take a third of a second.
    turn.clear()
    monkeypatch.setattr(hearing, "last_word", slow)
    talkies.handle(START)
    stopping = threading.Thread(target=talkies.begin, args=(STOP,))
    stopping.start()
    assert letting_go.wait(5)
    assert talkies.handle(CLOUD) == {"ok": False, "error": "Talkies is busy"}
    turn.set()
    stopping.join(10)
    assert eventually(lambda: talkies.idle) and len(talkies.pasted) == 2
    assert talkies.config.behavior.edit_provider == "local"
    assert talkies.handle({"command": "set_option", "key": "paste", "value": False})["ok"]


def test_a_key_pressed_just_after_the_paste_is_no_fault(talkies, monkeypatch) -> None:
    talkies.config.behavior.keep_dictation_audio = False
    remember = finishing.remember_paste

    def remembered(*pasted, **how):
        kept = remember(*pasted, **how)
        talkies._last_paste = None  # as the start of the next recording does
        return kept

    monkeypatch.setattr(finishing, "remember_paste", remembered)
    talkies.transcriber.go.set()
    dictate(talkies)
    assert eventually(lambda: talkies.idle)
    assert "Something went wrong" not in [notice[0] for notice in talkies.notices]
    row = talkies.store.recent(1)[0]
    assert row["status"] == "pasted" and row["audio_path"] is None


def test_a_meeting_model_changed_as_a_meeting_starts_is_not_closed_under_it(
    talkies, monkeypatch
) -> None:
    using, chosen = Engine("meetings"), threading.Event()
    using.go.set()
    talkies._meeting = ("its key", using)

    def engine():
        choosing.start()  # Settings, as the meeting has its model and isn't the active one yet
        chosen.wait(0.3)
        return using, None

    def choose():
        talkies.handle({"command": "set_option", "key": "meeting_model", "value": ""})
        chosen.set()

    choosing = threading.Thread(target=choose)
    monkeypatch.setattr(talkies, "_meeting_engine", engine)
    assert talkies.handle({"command": "record_meeting"})["ok"]
    choosing.join(10)
    assert talkies.active.transcriber is using and not using.closed
    talkies.begin(STOP)
    assert eventually(lambda: talkies.idle)


def test_what_is_meant_for_the_meeting_just_stopped_reaches_it(talkies) -> None:
    assert talkies.handle({"command": "record_meeting"})["ok"]
    meeting = talkies.active
    named = {"started_at": meeting.started_at.isoformat()}
    talkies.begin(STOP)
    assert eventually(lambda: talkies.transcriber.heard)
    assert talkies.handle({"command": "record_note"})["ok"]
    note = talkies.active
    assert talkies.handle({"command": "meeting_notes", "text": "ask Tom", **named})["ok"]
    assert talkies.handle({"command": "set_private", "private": True, **named})["ok"]
    assert talkies._chat_target(None, started_at=named["started_at"]) is meeting
    assert (meeting.notes, meeting.private) == ("ask Tom", True)
    assert (note.notes, note.private) == ("", False)
    assert talkies.handle({"command": "meeting_notes", "text": "milk"})["ok"]  # none named
    assert note.notes == "milk" and meeting.notes == "ask Tom"
    gone = {"started_at": "2026-01-01T09:00:00+00:00"}
    refused = talkies.handle({"command": "meeting_notes", "text": "late", **gone})
    assert "has ended" in refused["error"]
    talkies.begin(STOP)
    talkies.transcriber.go.set()
    assert eventually(lambda: talkies.idle)


def test_a_time_limit_ends_only_the_recording_that_reached_it(talkies, monkeypatch) -> None:
    talkies.config.behavior.max_dictation_minutes = 1
    talkies.handle(START)
    first = talkies.active
    level = threading.Event()
    begin = talkies.begin

    def slower(request):
        if request.get("source") == "limit" and not level.is_set():
            level.set()  # the key goes up and down before the limit's own stop gets in
            begin(STOP)
            assert begin(START)["ok"]
        return begin(request)

    monkeypatch.setattr(talkies, "begin", slower)
    talkies.check_recording(now=first.started_at.timestamp() + 61)
    assert level.is_set() and talkies.active is not None and talkies.active is not first
    assert "Dictation stopped" not in [notice[0] for notice in talkies.notices]
    talkies.check_recording(now=talkies.active.started_at.timestamp() + 61)
    assert talkies.active is None
    assert "Dictation stopped" in [notice[0] for notice in talkies.notices]
    talkies.transcriber.go.set()


def test_a_command_that_ends_badly_does_not_keep_talkies_busy(talkies, monkeypatch) -> None:
    talkies.transcriber.go.set()
    talkies.injector.copy_selection = lambda: "some words"
    assert talkies.handle({"command": "start", "mode": "command"})["ok"]
    monkeypatch.setattr(talkies, "_stop_speakers", lambda _active: 1 / 0)
    assert not talkies.handle(STOP)["ok"]
    assert talkies.idle and talkies.active is None


def test_a_dictation_that_finds_no_thread_is_kept(talkies, monkeypatch) -> None:
    def none_left(_thread):
        raise RuntimeError("can't start new thread")

    talkies.handle(START)
    path = talkies.active.path
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("talkies.turns.threading.Thread.start", none_left)
        assert not talkies.handle(STOP)["ok"]
    assert talkies.idle and path.is_file()
    assert talkies.store.recent(1)[0]["status"] == "failed"
    talkies.transcriber.go.set()
    dictate(talkies)
    assert eventually(lambda: len(talkies.pasted) == 1)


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


class Loop:
    """The part of the service's loop that takes requests: one after another, on one thread."""

    def __init__(self, service) -> None:
        self.daemon = Daemon.__new__(Daemon)
        self.daemon.service, self.daemon.running = service, True
        self.come: queue.SimpleQueue[socket.socket | None] = queue.SimpleQueue()
        self.clients: list[socket.socket] = []
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        for server in iter(self.come.get, None):
            with server:
                self.daemon._serve_connection(server)

    def connect(self, **request) -> socket.socket:
        client, server = socket.socketpair()
        client.settimeout(60)  # only where nobody answers any more
        self.clients.append(client)
        if request:
            client.sendall((json.dumps(request) + "\n").encode())
        self.come.put(server)
        return client


def answer(client: socket.socket) -> dict:
    with client.makefile("r", encoding="utf-8") as lines:
        return json.loads(lines.readline())


@pytest.fixture
def loop(talkies):
    loop = Loop(talkies)
    yield loop
    talkies.transcriber.go.set()
    loop.come.put(None)
    for client in loop.clients:
        client.close()


@pytest.mark.parametrize(
    ("command", "method"),
    [
        ("chat_turn", "chat_turn"),  # `talkies chat`: until the model has answered
        ("ask_meetings", "ask_meetings"),
        ("send_to", "send_to"),
        ("transform_transcript", "transform_transcript"),
        ("compare_transcript", "compare_transcript"),
        ("people", "_handle_unlocked"),  # any that isn't about a recording: there is no list
    ],
)
def test_a_recording_can_be_ended_while_a_model_is_asked(
    talkies, loop, monkeypatch, command: str, method: str
) -> None:
    began, go = threading.Event(), threading.Event()

    def slow(*_args, **_options) -> dict:
        began.set()
        go.wait(60)
        return {"ok": True, "slow": True}

    monkeypatch.setattr(talkies, method, slow)
    toggle = {"command": "toggle", "mode": "dictation"}
    assert answer(loop.connect(**toggle, request_time=1.0))["state"] == "recording"
    asked = loop.connect(command=command, transcript_id=1)
    assert began.wait(60)
    ended = loop.connect(**toggle, request_time=2.0)
    assert eventually(lambda: talkies.active is None, 30)
    assert not go.is_set()
    talkies.transcriber.go.set()
    assert answer(ended)["text"] == "old words 1"
    go.set()
    assert answer(asked)["slow"]


def test_a_client_that_says_nothing_does_not_keep_the_next_waiting(loop, monkeypatch) -> None:
    monkeypatch.setattr("talkies.daemon.REQUEST_SECONDS", 0.2)
    silent = loop.connect()
    assert answer(loop.connect(command="status"))["ok"]
    assert silent.recv(1) == b""  # let go of, unanswered


def test_a_client_that_does_not_read_its_answer_keeps_only_that(talkies, loop, monkeypatch) -> None:
    long = "x" * 4_000_000  # more than a socket holds for it
    monkeypatch.setattr(talkies, "live_transcript", lambda *_a, **_k: {"ok": True, "text": long})
    later = loop.connect(command="live_transcript")
    assert answer(loop.connect(command="status"))["ok"]
    assert answer(later)["text"] == long  # whole, once it does


def test_a_request_is_answered_when_no_thread_can_be(talkies, loop, monkeypatch) -> None:
    start = threading.Thread.start

    def full(thread: threading.Thread) -> None:
        if thread.name == "talkies-reply":
            raise RuntimeError("can't start new thread")
        start(thread)

    monkeypatch.setattr(threading.Thread, "start", full)
    assert answer(loop.connect(command="status"))["ok"]
    talkies.transcriber.go.set()
    toggle = {"command": "toggle", "mode": "dictation"}
    assert answer(loop.connect(**toggle, request_time=1.0))["state"] == "recording"
    assert answer(loop.connect(**toggle, request_time=2.0))["text"] == "old words 1"


def test_the_loop_is_told_of_the_end_of_talkies(talkies) -> None:
    daemon = Daemon.__new__(Daemon)
    daemon.service, daemon.running = talkies, True
    client, server = socket.socketpair()
    with client, server:
        client.sendall(b'{"command": "shutdown"}\n')
        assert daemon._serve_connection(server) == {"ok": True, "shutdown": True}
        assert answer(client)["shutdown"]


def test_the_model_compared_with_is_let_go_of_without_waiting(talkies) -> None:
    """A comparison may begin at the moment the loop looks whether the last one was long ago."""

    talkies._alternate = ("small.en", talkies.transcriber)
    with talkies._compare_lock:
        looking = threading.Thread(
            target=talkies.release_alternate_if_idle, args=(1e12,), daemon=True
        )
        looking.start()
        looking.join(60)
        assert not looking.is_alive() and talkies._alternate is not None
    talkies.release_alternate_if_idle(1e12)
    assert talkies._alternate is None and talkies.transcriber.closed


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
