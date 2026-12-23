"""The speech model in a process of its own, with an engine made up here in place of a model."""

import io
import json
import os
import signal
import sys
import threading
import time
from dataclasses import asdict
from pathlib import Path

import numpy as np
import pytest

from talkies import engine_process, outbound, speech_model, transcriber
from talkies.config import TranscriptionConfig
from talkies.engine_process import EngineProcess
from talkies.transcriber import ModelUnavailableError, TranscriptionError

# The child: talkies.engine_process itself, with what it makes replaced. The dictionary (which
# never shows on a command line) says how the engine behaves.
CHILD = """
import os, socket, sys, time
from dataclasses import replace
from talkies import engine_process, outbound, transcriber

class Engine:
    backend = "made/up"
    def __init__(self, config): self.config = config; self.how = config.initial_prompt
    def load(self):
        print("a library prints this")
        if self.how == "slow": time.sleep(0.6)
        if self.how == "broken": raise RuntimeError("no such weights")
        if self.how == "missing": raise transcriber.ModelUnavailableError("not here")
        if self.how == "stand-in": self.config = replace(self.config, model="small.en")
    def transcribe(self, path):
        if path.name == "crash" : os._exit(3)
        if path.name == "crash once" and path.exists(): path.unlink(); os._exit(3)
        if path.name == "bad": raise RuntimeError("can't read it")
        if path.name == "telltale":  # a library that reports on what it heard, inside a trip too
            outbound._everywhere.append(outbound.Going(None, 0, left=True))
            with socket.socket() as out:
                out.connect(("192.0.2.1", 443))
        return "heard " + path.name, {"model": self.config.model, "pid": os.getpid()}
    def transcribe_samples(self, samples):
        return [(0.0, len(samples) / 16000, f"{samples.dtype} {float(samples.sum()):.1f}")]

class Timed(Engine):
    def transcribe_words(self, samples, *, careful=False):
        return [(0.0, 1.0, "careful" if careful else "quick", [0.25]), (1.0, 2.0, "b", None)]

transcriber.make_transcriber = lambda config, **how: (
    Engine if config.initial_prompt == "whisper" else Timed)(config)
raise SystemExit(engine_process.main())
"""


@pytest.fixture
def engine(monkeypatch):
    """Makes EngineProcess objects whose child runs CHILD, and ends them after the test."""

    made = []
    monkeypatch.setattr(
        engine_process, "python_command", lambda module: [sys.executable, "-c", CHILD]
    )
    monkeypatch.setenv("PYTHONPATH", str(Path(engine_process.__file__).parents[1]))

    def make(how: str = "") -> EngineProcess:
        made.append(EngineProcess(TranscriptionConfig(model="large-v3", initial_prompt=how)))
        return made[-1]

    yield make
    for one in made:
        one.close()


def _gone(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


def test_it_answers_as_the_engine_in_the_child_does(engine) -> None:
    one = engine()
    assert not one.loaded  # nothing starts before it is needed
    text, metadata = one.transcribe(Path("a clip"))
    assert text == "heard a clip" and metadata["pid"] != os.getpid()
    assert one.loaded and one.backend == "made/up"
    assert one.transcribe_samples(np.ones(8000)) == [(0.0, 0.5, "float32 8000.0")]
    assert one.transcribe_words(np.ones(8)) == [(0.0, 1.0, "quick", [0.25]), (1.0, 2.0, "b", None)]
    assert one.transcribe_words(np.ones(8), careful=True)[0][2] == "careful"


def test_an_engine_without_word_times_has_none(engine) -> None:
    one = engine("whisper")
    assert one.transcribe_words is None  # as planned, before it loads
    one.load()
    assert one.transcribe_words is None


def test_it_says_which_model_stood_in(engine) -> None:
    one = engine("stand-in")
    assert one.config.model == "large-v3"
    one.load()
    assert one.config.model == "small.en"


def test_closing_it_ends_the_child_and_is_for_good(engine) -> None:
    one = engine()
    pid = one.transcribe(Path("a clip"))[1]["pid"]
    one.close()
    assert _gone(pid) and not one.loaded
    with pytest.raises(TranscriptionError, match="let go"):
        one.transcribe(Path("a clip"))  # a leftover thread must not start another


def test_closing_waits_for_the_transcription_under_way(engine) -> None:
    one = engine("slow")
    heard = []
    asking = threading.Thread(target=lambda: heard.append(one.transcribe(Path("a clip"))[0]))
    asking.start()
    time.sleep(0.2)  # the child is loading, and the clip waits for it
    one.close()
    asking.join(5)
    assert heard == ["heard a clip"]


def test_failures_are_raised_here_as_what_they_were(engine) -> None:
    with pytest.raises(TranscriptionError, match="no such weights"):
        engine("broken").load()
    with pytest.raises(ModelUnavailableError, match="not here"):
        engine("missing").load()
    one = engine()
    with pytest.raises(TranscriptionError, match="can't read it"):
        one.transcribe(Path("bad"))
    assert one.transcribe(Path("next"))[0] == "heard next"  # the same child goes on


def test_the_child_that_hears_everything_has_no_network(engine) -> None:
    one = engine()
    with pytest.raises(TranscriptionError, match="stopped a connection"):
        one.transcribe(Path("telltale"))
    assert one.transcribe(Path("a clip"))[0] == "heard a clip"  # and goes on


@pytest.mark.parametrize(
    ("offline", "here", "stays"),
    [(True, False, True), (True, True, True), (False, True, True), (False, False, False)],
)
def test_the_network_is_only_for_a_model_that_isnt_here_yet(
    monkeypatch, offline, here, stays
) -> None:
    stayed: list[bool] = []
    monkeypatch.setattr(outbound, "stay_here", lambda: stayed.append(True))
    monkeypatch.setattr(speech_model, "on_disk", lambda name: here and name == "large-v3")
    monkeypatch.setattr(
        transcriber, "make_transcriber", lambda *_a, **_k: stayed.append(False) or 1 / 0
    )
    config = asdict(TranscriptionConfig(model="large-v3", offline=offline))
    asked = json.dumps({"config": config, "fallback": True, "strict": False}).encode() + b"\n"
    engine_process.serve(io.BytesIO(asked), io.BytesIO())
    assert stayed == ([True, False] if stays else [False])  # before anything is made


def test_a_model_that_stands_in_from_the_disk_needs_no_network_either(monkeypatch) -> None:
    v2, v3 = "parakeet-tdt-0.6b-v2", "parakeet-tdt-0.6b-v3"
    stayed: list[bool] = []
    monkeypatch.setattr(outbound, "stay_here", lambda: stayed.append(True))
    monkeypatch.setattr(transcriber, "candidates", lambda _config: [v3, v2, "small.en"])
    monkeypatch.setattr(transcriber, "model_available", lambda name: name == v2)
    monkeypatch.setattr(speech_model, "on_disk", lambda name: name == v2)
    monkeypatch.setattr(transcriber, "make_transcriber", lambda *_a, **_k: 1 / 0)
    config = asdict(TranscriptionConfig(model="auto", offline=False))
    asked = json.dumps({"config": config, "fallback": True, "strict": False}).encode() + b"\n"
    engine_process.serve(io.BytesIO(asked), io.BytesIO())
    assert stayed == [True]


def test_a_model_that_cannot_run_here_is_said_before_anything_loads(monkeypatch) -> None:
    def refuse(_config: TranscriptionConfig, *, strict: bool) -> str:
        assert strict
        raise ModelUnavailableError("its runtime is not installed")

    monkeypatch.setattr(outbound, "stay_here", lambda: None)
    monkeypatch.setattr(transcriber, "resolve_model", refuse)
    replies = io.BytesIO()
    config = asdict(TranscriptionConfig(model="parakeet-tdt-0.6b-v3"))
    asked = json.dumps({"config": config, "fallback": False, "strict": True}).encode() + b"\n"
    engine_process.serve(io.BytesIO(asked), replies)
    answer = json.loads(replies.getvalue())
    assert answer["unavailable"] and "runtime is not installed" in answer["error"]


def test_a_child_killed_while_idle_is_started_again(engine) -> None:
    one = engine()
    pid = one.transcribe(Path("a clip"))[1]["pid"]
    os.kill(pid, signal.SIGKILL)
    for _ in range(200):
        if not one.loaded:
            break
        time.sleep(0.01)
    assert not one.loaded
    assert one.transcribe(Path("a clip"))[1]["pid"] != pid


def test_a_child_that_dies_transcribing_gets_one_more_try(engine, tmp_path) -> None:
    clip = tmp_path / "crash once"
    clip.touch()
    assert engine().transcribe(clip)[0] == "heard crash once"
    with pytest.raises(TranscriptionError, match="process ended"):
        engine().transcribe(Path("crash"))


def test_the_dictionary_is_not_on_the_command_line(monkeypatch) -> None:
    started = []

    def popen(command, **_kwargs):
        started.append(command)
        raise OSError("enough")

    monkeypatch.setattr(engine_process.subprocess, "Popen", popen)
    one = EngineProcess(TranscriptionConfig(model="large-v3", initial_prompt="Zanzibar"))
    with pytest.raises(OSError):
        one.load()
    assert started and "Zanzibar" not in " ".join(started[0])


def test_the_child_ends_when_the_service_does() -> None:
    replies = io.BytesIO()
    engine_process.serve(io.BytesIO(b""), replies)  # gone before it asked for anything
    assert replies.getvalue() == b""


def test_only_mlx_stays_in_the_services_own_process(monkeypatch) -> None:
    config = TranscriptionConfig(model="large-v3")
    monkeypatch.setattr("talkies.parakeet.use_mlx", lambda: False)
    assert isinstance(engine_process.make_transcriber(config), EngineProcess)
    monkeypatch.setattr("talkies.parakeet.use_mlx", lambda: True)
    assert isinstance(engine_process.make_transcriber(config), transcriber.Transcriber)


def test_it_offers_whatever_the_engines_it_stands_for_offer() -> None:
    """A method added to them and not here would quietly do nothing in the service on Linux."""

    def public(kind: type) -> set[str]:
        return {name for name in vars(kind) if not name.startswith("_")}

    # engine: a detail of the two; the counts are Nano's, which runs with MLX only.
    known = {"engine", "reset_stats", "take_stats"}
    for kind in (transcriber.ParakeetOrWhisper, transcriber.WhisperOnGpu):
        assert public(kind) - known <= public(EngineProcess), kind.__name__


def test_numbers_from_numpy_pass() -> None:
    class Engine:
        config = TranscriptionConfig()
        backend = "made/up"

    replies = io.BytesIO()
    engine_process._answer(replies, Engine(), ("hello", {"probability": np.float32(0.5)}))
    assert json.loads(replies.getvalue())["result"] == ["hello", {"probability": 0.5}]
