"""Notes written on this computer from nothing: what is opened, started and fetched, and that the
notes asked for are written by themselves (notes_here.py). Only fakes: nothing is fetched."""

from __future__ import annotations

import json
import threading
from types import SimpleNamespace

import pytest
from test_service import service

from talkies import answerers, notes_here, outbound
from talkies.notes_here import GB, MODELS, NotesHere, model_for

ABSENT = {"state": "absent", "do": "get"}
STOPPED = {"state": "stopped", "do": "open"}
EMPTY = {"state": "no_model", "do": "get"}
READY = {"state": "ready", "do": "use", "model": "mine"}
PULLED = [
    {"status": "pulling manifest"},
    {"digest": "a", "total": 100, "completed": 40},
    {"digest": "a", "total": 100, "completed": 100},
    {"digest": "b", "total": 5, "completed": 5},
    {"status": "success"},
]


@pytest.fixture
def way(tmp_path, monkeypatch):
    """The service with one meeting, and an Ollama that is as each look in ``looks`` says."""

    instance = service(tmp_path, monkeypatch)
    here = SimpleNamespace(
        service=instance, looks=[ABSENT], did=[], pulled=PULLED, never=False, seen=[]
    )
    here.meeting = instance.store.save(
        mode="meeting",
        text="hello there",
        status="saved",
        duration_seconds=60,
        metadata={},
        audio_path=None,
        note_path=None,
    )
    rest = {"state": "absent", "do": "get"}

    def runner(one, _asked_for):
        now = here.looks[0] if one.id == "ollama" else rest
        if one.id == "ollama" and len(here.looks) > 1:
            here.looks.pop(0)
        return {"id": one.id, "name": one.name, "leaves": False, **now}

    def lines(model, _opened):
        here.did.append(("fetch", model))
        for said in here.pulled:
            here.seen.append(instance.notes_here.view())
            yield said

    monkeypatch.setattr(answerers, "_runner", runner)
    monkeypatch.setattr(answerers, "get", lambda one: here.did.append(("open", one)))
    monkeypatch.setattr(answerers, "start", lambda one: here.did.append(("start", one)) or "")
    monkeypatch.setattr(notes_here, "_lines", lines)
    monkeypatch.setattr(notes_here, "_with_room", lambda model: f"{model}-talkies")
    monkeypatch.setattr(notes_here, "LOOK_EVERY", 0.001)
    monkeypatch.setattr(notes_here, "memory", lambda: 16 * GB)
    monkeypatch.setattr(outbound, "never", lambda: here.never)
    monkeypatch.setattr(
        instance,
        "write_up_meeting",
        lambda *, transcript_id, template: here.did.append(("write", transcript_id, template)),
    )
    instance.notes_here = NotesHere(instance)
    return here


def ask(way, **more):
    answer = way.service.handle(
        {"command": "notes_here_begin", "transcript_id": way.meeting, "template": "standup", **more}
    )
    if way.service.notes_here._thread:
        way.service.notes_here._thread.join(5)
    return answer


def test_from_nothing_to_the_notes_with_one_press(way) -> None:
    way.looks = [ABSENT, ABSENT, ABSENT, STOPPED, STOPPED, EMPTY]
    assert ask(way)["ok"]
    assert way.did == [
        ("open", "ollama"),  # once, however long it takes to install
        ("start", "ollama"),
        ("fetch", "gemma3:4b"),
        ("write", way.meeting, "standup"),
    ]
    assert way.service.config.behavior.notes_model == "gemma3:4b-talkies"
    assert way.service.handle({"command": "notes_here"})["phase"] == "done"
    # How far it is, all its parts together.
    last = way.seen[-1]
    assert (last["phase"], last["done"], last["total"]) == ("fetch", 105, 105)
    assert last["meetings"] == [way.meeting]


def test_a_model_that_is_here_is_used_and_nothing_is_fetched(way) -> None:
    way.looks = [STOPPED, STOPPED, READY]
    way.service.config.behavior.notes_model = "mine"
    ask(way)
    assert way.did == [("start", "ollama"), ("write", way.meeting, "standup")]
    assert way.service.config.behavior.notes_model == "mine"  # as it was chosen


@pytest.mark.parametrize(
    ("now", "said"), [(ABSENT, "Not opened"), (STOPPED, "Not started"), (EMPTY, "Not downloaded")]
)
def test_nothing_is_opened_started_or_fetched_while_nothing_may_leave(way, now, said) -> None:
    way.looks, way.never = [now], True
    answer = ask(way)
    assert not answer["ok"] and answer["error"].startswith(said)
    assert "“Never send anything” is on" in answer["error"]
    assert way.did == []


def test_a_model_already_here_writes_even_then(way) -> None:
    way.looks, way.never = [READY], True
    ask(way)
    assert way.did == [("write", way.meeting, "standup")]


def test_what_ollama_says_went_wrong_is_said(way) -> None:
    way.looks, way.pulled = [EMPTY], [{"error": "no space left on device"}]
    ask(way)
    now = way.service.handle({"command": "notes_here"})
    assert now["phase"] == "failed" and "no space left on device" in now["error"]
    # It can be tried again, and the meeting is still the one waiting.
    way.pulled = PULLED
    ask(way)
    assert way.did[-1] == ("write", way.meeting, "standup")


def test_turning_never_send_on_meanwhile_says_that_it_was_that(way) -> None:
    def pulled():
        yield PULLED[1]
        way.never = True

    way.looks, way.pulled = [EMPTY], pulled()
    ask(way)
    now = way.service.handle({"command": "notes_here"})
    assert now["error"].startswith("Not downloaded") and "Never send anything" in now["error"]


def test_a_full_disk_is_said_before_anything_is_fetched(way, monkeypatch) -> None:
    way.looks = [EMPTY]
    monkeypatch.setattr(
        notes_here.shutil, "disk_usage", lambda _path: SimpleNamespace(free=4 * 10**9)
    )
    ask(way)
    now = way.service.handle({"command": "notes_here"})
    assert "3.3 GB of disk" in now["error"] and way.did == []


def test_stopping_writes_nothing(way) -> None:
    way.looks = [ABSENT]
    way.service.handle({"command": "notes_here_begin", "transcript_id": way.meeting})
    stopped = way.service.handle({"command": "notes_here_begin", "stop": True})
    way.service.notes_here._thread.join(5)
    assert stopped["phase"] == "" and stopped["meetings"] == []
    assert not [each for each in way.did if each[0] == "write"]


def test_a_meeting_that_is_gone_asks_for_nothing(way) -> None:
    answer = way.service.handle({"command": "notes_here_begin", "transcript_id": 999})
    assert not answer["ok"] and way.did == []


@pytest.mark.parametrize(
    ("gigabytes", "model"),
    [(8, "llama3.2:3b"), (15.4, "gemma3:4b"), (16, "gemma3:4b"), (24, "gemma3:12b"), (0, None)],
)
def test_the_model_offered_leaves_room_for_the_rest(gigabytes, model) -> None:
    chosen = model_for(int(gigabytes * GB))
    assert chosen.id == (model or MODELS[-1].id)
    if gigabytes:
        assert chosen.size < gigabytes * GB / 2


class Server:
    """Ollama's answer to a pull, without a network."""

    asked: list = []
    status, reason = 200, "OK"

    def __init__(self, host, port, timeout):
        self.at, self.sock = (host, port), SimpleNamespace(shutdown=lambda _how: None)
        self.left = [json.dumps(said).encode() + b"\n" for said in PULLED]

    def connect(self):
        pass

    def request(self, method, path, body, _headers):
        Server.asked.append((self.at, method, path, json.loads(body)))

    def getresponse(self):
        return self

    def readline(self, _most):
        return self.left.pop(0) if self.left else b""

    def close(self):
        pass


def test_the_model_is_asked_for_on_this_computer_and_the_download_is_recorded(
    monkeypatch,
) -> None:
    trips = []
    add = outbound.ledger.add
    monkeypatch.setattr(outbound.ledger, "add", lambda **row: trips.append(row) or add(**row))
    monkeypatch.setattr(notes_here.http.client, "HTTPConnection", Server)
    monkeypatch.setattr(notes_here.port_owner, "owned_by_me", lambda *_args: True)
    Server.asked = []
    assert list(notes_here._lines("gemma3:4b", lambda _sock: None)) == PULLED
    wanted = {"model": "gemma3:4b", "stream": True}
    assert Server.asked == [(("127.0.0.1", 11434), "POST", "/api/pull", wanted)]
    assert [(trip["kind"], trip["who"], trip["what"]) for trip in trips] == [
        (outbound.FETCHED, "Ollama", "gemma3:4b")
    ]
    # Another account's Ollama is asked nothing.
    monkeypatch.setattr(notes_here.port_owner, "owned_by_me", lambda *_args: False)
    with pytest.raises(ValueError, match="another account"):
        list(notes_here._lines("gemma3:4b", lambda _sock: None))
    assert len(Server.asked) == 1


def test_the_model_is_given_room_to_read_half_an_hour(monkeypatch) -> None:
    asked = []

    def fetch(request, _seconds):
        asked.append((request.full_url, json.loads(request.data)))

    monkeypatch.setattr(notes_here.writeup, "_fetch_json", fetch)
    assert notes_here._with_room("gemma3:4b") == "gemma3:4b-talkies"
    url, body = asked[0]
    assert url == "http://127.0.0.1:11434/api/create" and body["from"] == "gemma3:4b"
    # A part of a meeting is 24,000 characters, about four to a token, and the notes after it.
    assert body["parameters"]["num_ctx"] > 24_000 / 4 + 1500

    def refuses(_request, _seconds):
        raise OSError("400")

    monkeypatch.setattr(notes_here.writeup, "_fetch_json", refuses)
    assert notes_here._with_room("gemma3:4b") == "gemma3:4b"


def test_one_meeting_deleted_meanwhile_does_not_lose_the_others_notes(way) -> None:
    store = way.service.store
    other = store.save(
        mode="meeting",
        text="hello again",
        status="saved",
        duration_seconds=60,
        metadata={},
        audio_path=None,
        note_path=None,
    )
    wrote = []

    def write(*, transcript_id, template):
        if store.get(transcript_id) is None:
            raise ValueError("That meeting is no longer in History")
        wrote.append(transcript_id)

    way.service.write_up_meeting = write
    here = way.service.notes_here
    here._wanted = {way.meeting: "general", other: "general"}
    store.set_status(way.meeting, "cancelled")
    store.delete_discarded(way.meeting)
    way.looks = [EMPTY]
    here._run(here._stop)
    assert wrote == [other] and here._now["phase"] == "done"


def test_given_up_and_asked_again_at_once_it_begins_again(way, monkeypatch) -> None:
    gate = threading.Event()
    monkeypatch.setattr(notes_here, "_with_room", lambda model: gate.wait(5) and model)
    way.looks = [EMPTY]
    begin = {"command": "notes_here_begin", "transcript_id": way.meeting, "template": "general"}
    way.service.handle(begin)
    first = way.service.notes_here._thread
    way.service.handle({"command": "notes_here_begin", "stop": True})
    way.service.handle(begin)
    gate.set()
    first.join(5)
    way.service.notes_here._thread.join(5)
    assert way.did.count(("write", way.meeting, "general")) == 1
