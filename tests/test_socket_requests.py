"""What several ask over the socket at once (the command line, the menu, assistants): the end of a
recording never waits for anything else, nor does what the service's loop sees to itself."""

from __future__ import annotations

import concurrent.futures
import datetime
import json
import socket
import threading
import time
from typing import Any

import pytest
from mac_keyboard import eventually
from test_overlapping import talkies  # noqa: F401 - the fixture

from talkies import daemon as daemon_module
from talkies.daemon import Daemon
from talkies.store import read_sidecar

TOGGLE = {"command": "toggle", "mode": "dictation"}
LONG = 60  # seconds; only where nobody answers any more


class Running:
    """The service's loop on a thread, and clients that ask it things."""

    def __init__(self, service) -> None:
        self.daemon, self.service = Daemon(service), service
        self.daemon.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.daemon.server.bind("talkies.sock")  # in the test's folder: a socket's path is short
        self.daemon.server.listen(64)
        self.daemon.server.settimeout(0.02)
        self.clients: list[socket.socket] = []
        self.thread = threading.Thread(target=self.daemon._serve_requests, daemon=True)
        self.thread.start()

    def connect(self) -> socket.socket:
        client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.clients.append(client)
        client.settimeout(LONG)
        client.connect("talkies.sock")
        return client

    def ask(self, **request: Any) -> socket.socket:
        client = self.connect()
        client.sendall((json.dumps(request) + "\n").encode())
        return client

    def toggle(self, at: float) -> socket.socket:
        return self.ask(**TOGGLE, request_time=at)


def answer(client: socket.socket) -> dict[str, Any]:
    with client.makefile("r", encoding="utf-8") as lines:
        return json.loads(lines.readline())


class Slow:
    """Something that takes until the test lets it go on."""

    def __init__(self) -> None:
        self.began, self.go = threading.Semaphore(0), threading.Event()

    def __call__(self, *_args: Any, **_options: Any) -> dict[str, Any]:
        self.began.release()
        self.go.wait(LONG)
        return {"ok": True, "slow": True}


@pytest.fixture
def slow():
    slow = Slow()
    yield slow
    slow.go.set()


@pytest.fixture
def loop(talkies, slow, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.chdir(tmp_path)
    loop = Running(talkies)
    yield loop
    talkies.transcriber.go.set()
    slow.go.set()
    loop.daemon.running = False
    loop.thread.join(LONG)
    loop.daemon.server.close()
    for client in loop.clients:
        client.close()
    assert not loop.thread.is_alive()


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
    loop, slow, monkeypatch, command: str, method: str
) -> None:
    monkeypatch.setattr(loop.service, method, slow)
    assert answer(loop.toggle(1.0))["state"] == "recording"
    asked = loop.ask(command=command, transcript_id=1)
    assert slow.began.acquire(timeout=LONG)
    ended = loop.toggle(2.0)
    loop.service.transcriber.go.set()
    assert answer(ended)["text"] == "old words 1"
    assert loop.service.active is None and not slow.go.is_set()
    slow.go.set()
    assert answer(asked)["slow"]


def test_the_loop_goes_on_with_its_own_work_while_models_are_asked(loop, slow, monkeypatch) -> None:
    """As many as there is room for. Only the loop looks whether the microphone is silent, and how
    long a dictation has run."""

    monkeypatch.setattr(daemon_module, "ANSWERS_AT_ONCE", 2)
    monkeypatch.setattr(loop.service, "write_up_meeting", slow)
    monkeypatch.setattr(loop.service, "chat_turn", slow)
    asked = [loop.ask(command=what, transcript_id=1) for what in ("write_up", "chat_turn")]
    for _ in asked:
        assert slow.began.acquire(timeout=LONG)
    assert answer(loop.ask(command="status"))["error"] == "Talkies is busy"

    assert answer(loop.toggle(1.0))["state"] == "recording"
    active, notices = loop.service.active, loop.service.notices
    active.started_at -= datetime.timedelta(seconds=30)  # and only 0.2 s of sound were written
    assert eventually(lambda: active.warning == "Microphone is silent", LONG)
    minutes = loop.service.config.behavior.max_dictation_minutes
    assert minutes > 0
    active.started_at -= datetime.timedelta(minutes=minutes)
    assert eventually(lambda: any("Dictation stopped" in notice for notice in notices), LONG)
    assert loop.service.active is None

    loop.service.transcriber.go.set()
    assert answer(loop.toggle(2.0))["state"] == "recording"
    assert answer(loop.toggle(3.0))["text"] == "old words 2"
    assert not slow.go.is_set()
    slow.go.set()
    assert all(answer(client)["slow"] for client in asked)


def test_a_client_that_says_nothing_keeps_nobody_waiting(loop, monkeypatch) -> None:
    monkeypatch.setattr(daemon_module, "AT_ONCE_SECONDS", 0.05)
    monkeypatch.setattr(daemon_module, "REQUEST_SECONDS", 1.0)
    silent = loop.connect()
    assert answer(loop.ask(command="status"))["ok"]
    assert "within its time" in answer(silent)["error"]


def test_a_request_that_comes_slowly_is_done_all_the_same(loop, monkeypatch) -> None:
    monkeypatch.setattr(daemon_module, "AT_ONCE_SECONDS", 0.05)
    monkeypatch.setattr(daemon_module, "REQUEST_SECONDS", LONG)
    slowly = loop.connect()
    slowly.sendall(b'{"command": "start", ')
    assert answer(loop.ask(command="status"))["state"] == "idle"
    slowly.sendall(b'"mode": "dictation"}\n')
    assert answer(slowly)["state"] == "recording"


def test_a_recording_is_ended_whoever_else_is_busy(loop, slow, monkeypatch) -> None:
    """Neither models at work, nor clients that say nothing, nor texts still waited for take the
    place of a toggle, even of one that is slow to come."""

    monkeypatch.setattr(daemon_module, "ANSWERS_AT_ONCE", 2)
    monkeypatch.setattr(daemon_module, "AT_ONCE_SECONDS", 0.05)
    monkeypatch.setattr(daemon_module, "REQUEST_SECONDS", LONG)
    monkeypatch.setattr(loop.service, "chat_turn", slow)
    asked = [loop.ask(command="chat_turn", transcript_id=1) for _ in range(2)]
    for _ in asked:
        assert slow.began.acquire(timeout=LONG)
    late = loop.connect()
    late.sendall(b'{"command": "toggle", "mode": "dictation", ')
    late.sendall(b'"request_time": 1.0')
    assert eventually(lambda: "reading" in loop.daemon._answering.values(), LONG)
    late.sendall(b"}\n")
    assert answer(late)["state"] == "recording"
    silent = [loop.connect() for _ in range(2)]
    assert eventually(
        lambda: list(loop.daemon._answering.values()).count("reading") == len(silent), LONG
    )
    first = loop.toggle(2.0)
    assert eventually(lambda: "ending" in loop.daemon._answering.values(), LONG)
    slow.go.set()
    assert all(answer(client)["slow"] for client in asked)
    assert eventually(lambda: "answering" not in loop.daemon._answering.values(), LONG)
    assert answer(loop.ask(command="status"))["ok"]  # silent clients take no answer's place
    loop.service.transcriber.go.set()
    assert answer(first)["text"] == "old words 1"


def test_a_client_that_does_not_read_its_answer_keeps_nobody_waiting(loop, monkeypatch) -> None:
    long = "x" * 4_000_000  # more than a socket holds for it
    monkeypatch.setattr(loop.service, "live_transcript", lambda *_, **__: {"ok": True, "t": long})
    later = loop.ask(command="live_transcript")
    assert answer(loop.ask(command="status"))["ok"]
    assert answer(later)["t"] == long  # whole, once it does


def test_one_that_never_reads_it_is_let_go_of(loop, monkeypatch) -> None:
    monkeypatch.setattr(daemon_module, "ANSWER_SECONDS", 0.1)
    long = {"ok": True, "t": "x" * 4_000_000}
    monkeypatch.setattr(loop.service, "live_transcript", lambda *_, **__: long)
    never = loop.ask(command="live_transcript")
    assert never.recv(1)  # it is being answered
    assert eventually(lambda: not loop.daemon._answering, LONG)


def test_a_script_gone_wild_is_told_that_talkies_is_busy(loop, slow, monkeypatch) -> None:
    """A recording can be begun and ended even so, and its text is waited for."""

    monkeypatch.setattr(daemon_module, "ANSWERS_AT_ONCE", 3)
    monkeypatch.setattr(loop.service, "chat_turn", slow)
    asked = [loop.ask(command="chat_turn", transcript_id=1) for _ in range(3)]
    for _ in asked:
        assert slow.began.acquire(timeout=LONG)
    assert answer(loop.ask(command="status")) == {"ok": False, "error": "Talkies is busy"}
    assert answer(loop.toggle(1.0))["state"] == "recording"
    loop.service.transcriber.go.set()
    assert answer(loop.toggle(2.0))["text"] == "old words 1"
    slow.go.set()
    assert all(answer(client)["slow"] for client in asked)
    assert eventually(lambda: not loop.daemon._answering, LONG)
    assert answer(loop.ask(command="status"))["ok"]


def test_no_request_goes_unanswered_when_there_are_no_threads(loop, monkeypatch) -> None:
    start = threading.Thread.start

    def full(thread: threading.Thread) -> None:
        if thread.name == "talkies-reply":
            raise RuntimeError("can't start new thread")
        start(thread)

    monkeypatch.setattr(threading.Thread, "start", full)
    assert answer(loop.ask(command="status")) == {"ok": False, "error": "Talkies is busy"}
    loop.service.transcriber.go.set()
    assert answer(loop.toggle(1.0))["state"] == "recording"
    assert answer(loop.toggle(2.0))["text"] == "old words 1"


def test_what_is_no_request_is_said_to_be_none(loop) -> None:
    for sent in (b"[1]\n", b"{\n", b'{"command": ["stop"]}\n'):
        client = loop.connect()
        client.sendall(sent)
        assert not answer(client)["ok"]
    assert answer(loop.ask(command="status"))["ok"]


def test_shutdown_gives_what_is_nearly_answered_a_moment(loop, slow, monkeypatch) -> None:
    monkeypatch.setattr(loop.service, "chat_turn", slow)
    asked = loop.ask(command="chat_turn", transcript_id=1)
    assert slow.began.acquire(timeout=LONG)
    assert answer(loop.ask(command="shutdown"))["shutdown"]
    loop.thread.join(LONG)
    assert not loop.thread.is_alive()  # though the model is still at work
    monkeypatch.setattr(daemon_module, "LAST_ANSWERS_SECONDS", 0.05)
    loop.daemon._let_answers_go()  # doesn't wait for it for long
    assert loop.daemon._answering
    monkeypatch.setattr(daemon_module, "LAST_ANSWERS_SECONDS", LONG)
    slow.go.set()
    loop.daemon._let_answers_go()
    assert not loop.daemon._answering and answer(asked)["slow"]


def test_the_users_sound_is_back_before_an_answer_is_waited_for(loop, slow, monkeypatch) -> None:
    """The Mac's app ends a service that takes longer than five seconds to."""

    done: list[str] = []
    back: concurrent.futures.Future = concurrent.futures.Future()
    back.set_result(None)
    service = loop.service

    def note(what: str, answer: Any = None) -> Any:
        return lambda *_: (done.append(what), answer)[1]

    monkeypatch.setattr(loop.daemon, "_finish_active_recording", note("recording"))
    monkeypatch.setattr(service.speakers, "restore", note("sound", back))
    monkeypatch.setattr(loop.daemon, "_let_answers_go", note("answers"))
    monkeypatch.setattr(service.injector, "settle", note("clipboard"), raising=False)
    monkeypatch.setattr(loop.daemon, "_stop_companions", note("companions"))
    loop.daemon._wind_up()
    assert done == ["recording", "sound", "answers", "clipboard", "companions"]


def test_shutdown_is_refused_while_something_is_being_done(loop) -> None:
    """At once: words may be on their way into History. Nothing waits for it meanwhile."""

    with loop.service._operation_lock:
        refused = answer(loop.ask(command="shutdown"))
        assert refused == {"ok": False, "error": "Talkies is busy"}
        assert answer(loop.ask(command="status"))["ok"] and loop.daemon.running
    assert answer(loop.ask(command="shutdown"))["shutdown"]


@pytest.mark.parametrize("saved", [False, True])
def test_notes_added_by_two_assistants_at_once_are_all_kept(
    talkies,  # noqa: F811
    monkeypatch,
    saved: bool,
) -> None:
    monkeypatch.setattr(talkies, "_assistant_refusal", lambda *_: "")
    which = {}
    if saved:
        row = {"audio_path": None, "note_path": None, "metadata": {}}
        which = {"transcript_id": talkies.store.save(text="We agreed.", mode="meeting", **row)}
    else:
        assert talkies.handle({"command": "record_meeting"})["ok"]

    class Limit(int):
        def __lt__(self, length: int) -> bool:  # looked at between reading the notes and writing
            time.sleep(0.002)
            return int(self) < length

    monkeypatch.setattr(daemon_module, "MEETING_NOTES_CHARS", Limit(20_000))

    def add(who: int) -> None:
        for number in range(5):
            note = {"command": "add_meeting_note", "text": f"note {who}.{number}", **which}
            assert talkies.handle(note)["ok"]

    adding = [threading.Thread(target=add, args=(who,), daemon=True) for who in range(4)]
    for thread in adding:
        thread.start()
    for thread in adding:
        thread.join(LONG)
    if saved:
        metadata = json.loads(talkies.store.get(which["transcript_id"])["metadata_json"])
        notes = metadata["notes"]
    else:
        notes = talkies.active.notes
    expected = sorted(f"note {who}.{number}" for who in range(4) for number in range(5))
    assert sorted(notes.split("\n\n")) == expected


def test_a_note_added_as_a_meeting_is_made_private_does_not_undo_it(
    talkies,  # noqa: F811
    monkeypatch,
) -> None:
    """Beside the recording, from where the meeting comes back should Talkies end before it is
    saved: with both, whichever was written last."""

    write, inside, together = daemon_module.write_sidecar, threading.Lock(), []

    def slowly(path, **kept: Any) -> None:
        if not inside.acquire(blocking=False):
            together.append(kept)
            return
        try:
            time.sleep(0.02)  # for the other to come in, if it can
            write(path, **kept)
        finally:
            inside.release()

    monkeypatch.setattr(daemon_module, "write_sidecar", slowly)
    assert talkies.handle({"command": "record_meeting"})["ok"]
    asked = (
        {"command": "set_private", "private": True},
        {"command": "meeting_notes", "text": "the offer"},
    )
    both = [threading.Thread(target=talkies.handle, args=(one,), daemon=True) for one in asked]
    for thread in both:
        thread.start()
    for thread in both:
        thread.join(LONG)
    kept = read_sidecar(talkies.active.path)
    assert not together and kept["private"] is True and kept["notes"] == "the offer"


def test_the_model_compared_with_is_let_go_of_without_waiting(talkies) -> None:  # noqa: F811
    """A comparison may begin at the moment the loop looks whether the last one was long ago."""

    talkies._alternate = ("small.en", talkies.transcriber)
    with talkies._compare_lock:
        looking = threading.Thread(
            target=talkies.release_alternate_if_idle, args=(1e12,), daemon=True
        )
        looking.start()
        looking.join(LONG)
        assert not looking.is_alive() and talkies._alternate is not None
    talkies.release_alternate_if_idle(1e12)
    assert talkies._alternate is None and talkies.transcriber.closed
