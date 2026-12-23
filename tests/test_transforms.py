"""Rewrite by app (transforms.py): the instruction for an app, and every way back to the text as
spoken."""

from __future__ import annotations

import http.client
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import URLError

import pytest

from talkies import transforms
from talkies.cleanup import POLISH_INSTRUCTION
from talkies.daemon import _strip_fences
from talkies.edit_guard import UNCHECKED
from talkies.transforms import instruction_for, rewrite, timeout_seconds
from talkies.writeup import LocalModel, chat, command_prompt, find_model

LOCAL = LocalModel("Ollama", "http://127.0.0.1:11434/v1", "qwen3")
SLACK = "Turn this into a short, friendly Slack message"


def found(*_args, **_kwargs) -> LocalModel:
    return LOCAL


def test_the_instruction_is_the_one_saved_for_that_app_in_any_case() -> None:
    saved = {"Slack": SLACK, "Mail": "Write it as a short email"}
    assert instruction_for("slack", saved) == ("Slack", SLACK)
    assert instruction_for(" Mail ", saved) == ("Mail", "Write it as a short email")
    assert instruction_for("Messages", saved) is None
    assert instruction_for(None, saved) is None
    assert instruction_for("", {"": "x"}) is None
    assert instruction_for("Slack", {"Slack": "  "}) is None  # an empty one is no rewrite


def test_the_timeout_is_a_positive_number_of_seconds() -> None:
    assert timeout_seconds(2) == 2.0
    assert timeout_seconds("1.5") == 1.5
    for odd in (0, -3, "soon", None):
        assert timeout_seconds(odd) == transforms.DEFAULT_TIMEOUT
    assert timeout_seconds(600) == 60.0


def test_a_rewrite_records_what_was_said_and_by_which_model() -> None:
    asked = []

    def ask(local, system, prompt, *, timeout):
        asked.append((local, system, prompt, timeout))
        return "```\nhey, the build is green 🎉\n```"

    result = rewrite(
        "The build is green.", "Slack", SLACK, timeout=3, find=found, ask=ask, clean=_strip_fences
    )
    assert result.text == "hey, the build is green 🎉"
    assert result.fallback is None
    assert result.metadata["original"] == "The build is green."
    assert {k: result.metadata[k] for k in ("app", "instruction", "model", "server")} == {
        "app": "Slack",
        "instruction": SLACK,
        "model": "qwen3",
        "server": "Ollama",
    }
    local, system, prompt, timeout = asked[0]
    assert system == transforms.TRANSFORM_SYSTEM
    assert prompt == command_prompt(SLACK, "The build is green.", tag="dictation")
    assert 0 < timeout <= 3  # what is left of the budget after finding the model


@pytest.mark.parametrize(
    ("find", "error", "reason"),
    [
        (lambda *_a, **_k: None, None, transforms.NO_MODEL),
        (None, ValueError("gpt-oss:120b-cloud is an Ollama cloud model"), transforms.NOT_LOCAL),
    ],
)
def test_without_a_local_model_the_dictation_goes_in_as_spoken(find, error, reason) -> None:
    def refuse(*_args, **_kwargs):
        raise error

    def never(*_args, **_kwargs):
        raise AssertionError("no model to ask")

    result = rewrite("As said.", "Slack", SLACK, find=find or refuse, ask=never)
    assert (result.text, result.fallback) == ("As said.", reason)
    assert result.metadata["fallback"] == reason and result.metadata["original"] == "As said."


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (TimeoutError("timed out"), transforms.TOO_SLOW),
        (URLError(TimeoutError("timed out")), transforms.TOO_SLOW),
        (URLError(ConnectionRefusedError(61, "Connection refused")), transforms.FAILED),
        (ValueError("The local model returned an empty reply"), transforms.NO_ANSWER),
    ],
)
def test_a_model_that_fails_leaves_the_dictation_as_spoken(error, reason) -> None:
    def ask(*_args, **_kwargs):
        raise error

    result = rewrite("As said.", "Slack", SLACK, find=found, ask=ask)
    assert (result.text, result.fallback) == ("As said.", reason)
    assert result.metadata["model"] == "qwen3" and result.metadata["error"]


def test_an_answer_that_is_only_a_fence_is_no_answer() -> None:
    result = rewrite(
        "As said.",
        "Slack",
        SLACK,
        find=found,
        ask=lambda *_a, **_k: "```\n```",
        clean=_strip_fences,
    )
    assert (result.text, result.fallback) == ("As said.", transforms.NO_ANSWER)


def test_a_long_dictation_is_not_sent() -> None:
    def never(*_args, **_kwargs):
        raise AssertionError("not asked")

    text = "word " * 2000
    result = rewrite(text, "Slack", SLACK, find=never, ask=never)
    assert (result.text, result.fallback) == (text, transforms.TOO_LONG)


def test_finding_the_model_counts_against_the_timeout() -> None:
    def slow_find(*_args, **_kwargs):
        time.sleep(0.2)
        return LOCAL

    def never(*_args, **_kwargs):
        raise AssertionError("no time left to ask")

    result = rewrite("As said.", "Slack", SLACK, timeout=0.2, find=slow_find, ask=never)
    assert result.fallback == transforms.TOO_SLOW


class _FakeServer(BaseHTTPRequestHandler):
    """An OpenAI-compatible server: answers at once, or after ``delay`` seconds."""

    delay = 0.0
    answer: object = "rewritten"
    trickle = False  # the answer's bytes one every 0.1 s, each read well within the timeout
    cut = False  # the answer cut short: fewer bytes than the length it promised

    def do_GET(self) -> None:
        self._json({"data": [{"id": "tiny"}]})

    def do_POST(self) -> None:
        self.rfile.read(int(self.headers["Content-Length"]))
        time.sleep(self.delay)
        self._json({"choices": [{"message": {"content": self.answer}}]})

    def _json(self, body: dict) -> None:
        data = json.dumps(body).encode()
        try:
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data) + (10 if self.cut else 0)))
            self.end_headers()
            if self.trickle:
                for byte in data:
                    self.wfile.write(bytes([byte]))
                    self.wfile.flush()
                    time.sleep(0.1)
            else:
                self.wfile.write(data)
        except OSError:
            pass  # the client gave up waiting

    def log_message(self, *_args) -> None:
        pass


@pytest.fixture
def model_server(monkeypatch):
    # Where a test says how long it waits, that alone decides: finding a model on this server can
    # take seconds on a busy computer.
    monkeypatch.setattr(transforms, "FIND_TIMEOUT", 30.0)
    server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeServer)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        _FakeServer.delay = 0.0
        _FakeServer.answer = "rewritten"
        _FakeServer.trickle = _FakeServer.cut = False
        server.shutdown()
        server.server_close()


def test_a_real_local_server_rewrites_and_a_slow_one_times_out(model_server) -> None:
    url = f"http://127.0.0.1:{model_server.server_address[1]}/v1"
    # This limit isn't what is tested: a busy computer took 2 s for a local request.
    done = rewrite("As said.", "Slack", SLACK, url=url, timeout=30, find=find_model, ask=chat)
    assert (done.text, done.fallback, done.metadata["model"]) == ("rewritten", None, "tiny")
    _FakeServer.delay = 1.0
    started = time.perf_counter()
    slow = rewrite("As said.", "Slack", SLACK, url=url, timeout=0.3, find=find_model, ask=chat)
    assert (slow.text, slow.fallback) == ("As said.", transforms.TOO_SLOW)
    assert time.perf_counter() - started < 0.9  # gave up at the timeout, not the answer


def test_a_server_that_is_not_on_this_computer_is_refused() -> None:
    result = rewrite(
        "As said.", "Slack", SLACK, url="http://example.com/v1", find=find_model, ask=chat
    )
    assert (result.text, result.fallback) == ("As said.", transforms.NOT_LOCAL)


def test_an_answer_cut_short_goes_in_as_spoken(model_server) -> None:
    # http.client's IncompleteRead is no OSError: it stopped the dictation before it was saved.
    url = f"http://127.0.0.1:{model_server.server_address[1]}/v1"
    _FakeServer.cut = True
    result = rewrite("As said.", "Slack", SLACK, url=url, timeout=30, find=find_model, ask=chat)
    assert (result.text, result.fallback) == ("As said.", transforms.FAILED)

    def cut(*_args, **_kwargs):
        raise http.client.IncompleteRead(b"{")

    for find, ask in ((found, cut), (cut, cut)):
        result = rewrite("As said.", "Slack", SLACK, find=find, ask=ask)
        assert (result.text, result.fallback) == ("As said.", transforms.FAILED)


def test_a_null_or_blank_answer_is_no_answer(model_server) -> None:
    url = f"http://127.0.0.1:{model_server.server_address[1]}/v1"
    _FakeServer.answer = None  # JSON null: not the word "None"
    result = rewrite("As said.", "Slack", SLACK, url=url, timeout=30, find=find_model, ask=chat)
    assert (result.text, result.fallback) == ("As said.", transforms.NO_ANSWER)
    for blank in ("```\n   \n```", "```text\n\t\n```"):
        result = rewrite(
            "As said.",
            "Slack",
            SLACK,
            find=found,
            ask=lambda *_a, b=blank, **_k: b,
            clean=_strip_fences,
        )
        assert (result.text, result.fallback) == ("As said.", transforms.NO_ANSWER)


def test_a_server_that_trickles_its_answer_is_given_up_on_at_the_timeout(model_server) -> None:
    # Each read comes within the socket timeout, so only a deadline for the whole call stops it.
    url = f"http://127.0.0.1:{model_server.server_address[1]}/v1"
    _FakeServer.trickle = True
    started = time.perf_counter()
    result = rewrite("As said.", "Slack", SLACK, url=url, timeout=0.5, find=find_model, ask=chat)
    assert (result.text, result.fallback) == ("As said.", transforms.TOO_SLOW)
    assert time.perf_counter() - started < 1.0


def _rewritten(said: str, answer: str, instruction: str = POLISH_INSTRUCTION, **extra):
    record = {"kind": "polish"} if instruction == POLISH_INSTRUCTION else {}
    return rewrite(
        said, "", instruction, find=found, ask=lambda *_a, **_k: answer, record=record, **extra
    )


def test_a_model_that_answers_the_dictation_is_not_pasted() -> None:
    said = "what's the capital of Peru"
    result = _rewritten(said, "The capital of Peru is Lima.")
    assert result.text == said and result.held
    assert result.fallback == "It answered instead of editing"
    assert result.metadata["guard"] == {"code": "question", "reason": result.fallback}
    assert result.metadata["proposed"] == "The capital of Peru is Lima."  # kept, to use anyway
    assert result.metadata["original"] == said and result.metadata["model"] == "qwen3"
    assert _rewritten(said, "What's the capital of Peru?").fallback is None


def test_polished_is_held_to_tidying_and_an_instruction_to_what_it_asks() -> None:
    said = "hey can you send me the 3 forms by Friday thanks"
    formal = "Could you please send me the three forms by Friday? Thank you."
    assert _rewritten(said, formal).held  # Polished may not reword
    assert _rewritten(said, formal, "Make it formal").text == formal
    assert _rewritten(said, formal.replace("three", "four"), "Make it formal").held


@pytest.mark.parametrize("broken", ["contract_for", "unmarked", "check"])
def test_a_check_that_fails_pastes_the_words_as_spoken(monkeypatch, caplog, broken) -> None:
    def fail(*_args, **_kwargs):
        raise RuntimeError("the words of a dictation")

    monkeypatch.setattr(transforms, broken, fail)
    ask = lambda *_a, **_k: "As it was said."  # noqa: E731
    result = rewrite("As said.", "Slack", SLACK, find=found, ask=ask)
    assert (result.text, result.fallback) == ("As said.", UNCHECKED.reason)
    # The model did answer: its version is in History to use, like any other held back.
    assert result.held and result.metadata["proposed"] == "As it was said."
    assert result.metadata["guard"]["code"] == "unchecked"
    assert "RuntimeError" in caplog.text and "the words of a dictation" not in caplog.text
    assert "the words of a dictation" not in json.dumps(result.metadata)
    # With the check off, nothing about it keeps an edit from being pasted.
    result = rewrite("As said.", "Slack", SLACK, find=found, ask=ask, guard=False)
    assert (result.text, result.fallback) == ("As it was said.", None)


def test_a_model_asked_for_an_answer_is_not_told_never_to_give_one() -> None:
    told: list[str] = []

    def ask(_local, system, _prompt, **_kwargs):
        told.append(system)
        return "Paris."

    said = "What is the capital of France?"
    assistant = "You are a helpful assistant. Carry out the request in my message."
    assert rewrite(said, "Notes", assistant, find=found, ask=ask).text == "Paris."
    assert rewrite(said, "Notes", "Fix the grammar", find=found, ask=ask).held
    polish = {"kind": "polish"}
    assert rewrite(said, "Notes", POLISH_INSTRUCTION, find=found, ask=ask, record=polish).held
    assert told == [
        transforms.EDIT_SYSTEM,
        transforms.TRANSFORM_SYSTEM,
        transforms.TRANSFORM_SYSTEM,
    ]


def test_an_instruction_given_back_is_not_pasted() -> None:
    assistant = "You are a helpful assistant. Answer my question in one short sentence."
    said = "What is the capital of France?"
    result = rewrite(said, "Notes", assistant, find=found, ask=lambda *_a, **_k: assistant)
    assert (result.text, result.fallback) == (said, "It repeated the instruction")
    assert result.held and result.metadata["proposed"] == assistant


def test_the_check_can_be_turned_off() -> None:
    result = _rewritten("is it ready", "Yes, it is ready.", guard=False)
    assert result.text == "Yes, it is ready." and not result.held


def test_the_tags_the_dictation_was_sent_in_are_not_pasted() -> None:
    result = _rewritten("is it ready", "<dictation>\nIs it ready?\n</dictation>")
    assert result.text == "Is it ready?" and result.fallback is None
    # Tags around nothing are no answer.
    assert _rewritten("is it ready", "<dictation></dictation>").fallback == transforms.NO_ANSWER
