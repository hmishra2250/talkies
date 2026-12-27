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
from test_heard import recorded

from talkies import chunks, engine_process, heard, outbound, own_words, speech_model, transcriber
from talkies.config import TranscriptionConfig
from talkies.engine_process import EngineProcess
from talkies.transcriber import ModelUnavailableError, TranscriptionError

# The child: talkies.engine_process itself, with what it makes replaced. The dictionary (which
# never shows on a command line) says how the engine behaves.
CHILD = """
import os, socket, sys, time
from dataclasses import replace
from talkies import chunks, engine_process, outbound, own_words, transcriber

class Engine:
    backend = "made/up"
    def __init__(self, config): self.config = config; self.how = config.initial_prompt
    def load(self):
        print("a library prints this")
        if self.how == "slow": time.sleep(0.6)
        if self.how == "stuck": time.sleep(60)
        if self.how == "broken": raise RuntimeError("no such weights")
        if self.how == "missing": raise transcriber.ModelUnavailableError("not here")
        if self.how == "stand-in": self.config = replace(self.config, model="small.en")
    def transcribe(self, path):
        if path.name == "crash" : os._exit(3)
        if path.name == "crash once" and path.exists(): path.unlink(); os._exit(3)
        if path.name == "hang": time.sleep(60)
        if path.name == "hang once" and path.exists(): path.unlink(); time.sleep(60)
        if path.name == "bad": raise RuntimeError("can't read it")
        if path.name == "telltale":  # a library that reports on what it heard, inside a trip too
            outbound._everywhere.append(outbound.Going(None, 0, left=True))
            with socket.socket() as out:
                out.connect(("192.0.2.1", 443))
        return "heard " + path.name, {"model": self.config.model, "pid": os.getpid()}
    def transcribe_samples(self, samples):
        return [(0.0, len(samples) / 16000, f"{samples.dtype} {float(samples.sum()):.1f}")]

class Told(Engine):  # a Whisper for many languages
    def in_language(self, language): return transcriber.InLanguage(self, language)
    def spoken_language(self, samples): return ("de", 0.75) if samples.any() else ("", 0.0)
    def transcribe(self, path, *, language=None): return f"heard in {language}", {}
    def transcribe_samples(self, samples, *, language=None): return [(0.0, 1.0, f"{language}")]

class Timed(Engine):
    def transcribe_words(self, samples, *, careful=False):
        if self.how == "untimed-fallback":
            return [(0.0, 1.0, "fallback")]
        if self.how in {"inner", "empty-inner"}:
            inner = [0.5, 0.75] if self.how == "inner" else []
            return [(0.0, 1.0, "ABC-123", chunks.WordStarts([0.25], inner)), (1.0, 2.0, "b", None)]
        return [(0.0, 1.0, "careful" if careful else "quick", [0.25]), (1.0, 2.0, "b", None)]

class Scoped(Timed):
    def transcribe(self, path):
        _, metadata = super().transcribe(path)
        return "|".join(own_words.wanted()), metadata
    def transcribe_samples(self, samples):
        return [(0.0, 1.0, "|".join(own_words.wanted()))]
    def transcribe_words(self, samples, *, careful=False):
        return [(0.0, 1.0, "|".join(own_words.wanted()), None)]

transcriber.make_transcriber = lambda config, **how: (
    {"whisper": Engine, "told": Told, "scoped": Scoped}.get(config.initial_prompt, Timed))(config)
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
        one.close().join(10)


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


@pytest.mark.parametrize("how", ["inner", "empty-inner"])
def test_identifier_evidence_survives_the_child_json_pipe(engine, how) -> None:
    one = engine(how)
    one.load()
    result = one.transcribe_words(np.ones(8))
    assert result == [(0.0, 1.0, "ABC-123", [0.25]), (1.0, 2.0, "b", None)]
    assert all(len(segment) == 4 for segment in result)
    assert isinstance(result[0][3], chunks.WordStarts)
    assert result[0][3].inner == ([0.5, 0.75] if how == "inner" else [])
    assert one.loaded


def test_untimed_fallback_keeps_three_fields_on_a_word_request(engine) -> None:
    one = engine("untimed-fallback")
    one.load()
    assert one.transcribe_words(np.ones(8)) == [(0.0, 1.0, "fallback")]


def test_plain_word_starts_stay_plain_across_the_child_json_pipe(engine) -> None:
    one = engine()
    one.load()
    result = one.transcribe_words(np.ones(8))
    assert type(result[0][3]) is list
    assert result[0][3] == [0.25]
    assert result[1] == (1.0, 2.0, "b", None)


def _vowels(seconds: float) -> np.ndarray:
    """Something like "aya": the overtones of a voice, loudest where a mouth lets them through."""

    at = np.arange(round(seconds * 16000)) / 16000
    pitch = 120 + 12 * np.sin(2 * np.pi * 2.5 * at)
    turns = 2 * np.pi * np.cumsum(pitch) / 16000
    second = 1500 + 500 * np.sin(2 * np.pi * 2 * at)  # moves, as the tongue does
    voice = np.zeros(len(at))
    for overtone in range(1, 30):
        heard = overtone * pitch
        loud = sum(1 / (1 + ((heard - mid) / 90) ** 2) for mid in (650, second, 2600))
        voice += loud * np.sin(overtone * turns)
    voice *= 0.6 - 0.4 * np.cos(2 * np.pi * 4 * at)
    return (voice / np.sqrt((voice**2).mean())).astype(np.float32)


def test_the_child_looks_for_speech_with_the_voice_detector(engine, monkeypatch, tmp_path) -> None:
    """Loaded there and not here: a word too quiet to stand out is told from the key's click."""

    monkeypatch.setattr("talkies.live.find_speech", lambda *_: pytest.fail("loaded here"))
    one = engine()
    room = np.random.default_rng(3).normal(0, 0.0003, 16000).astype(np.float32)
    word, click = room.copy(), room.copy()
    word[4000:13600] += 0.001 * _vowels(0.6)
    click[8000:8400] += 0.02
    assert heard.longest_sound(word, 16000) < heard.LASTS  # the rule alone would miss it
    assert not heard.nothing_said(recorded(tmp_path / "word.wav", word), one)
    assert heard.nothing_said(recorded(tmp_path / "click.wav", click), one)
    assert one.speech(word, 48000) == []  # a rate it can't take
    assert transcriber.in_language(one, "de").speech(click, 16000) == []


def test_the_child_says_how_likely_speech_is_as_it_would_be_said_here(engine) -> None:
    sound = np.concatenate((np.zeros(8000), 0.1 * _vowels(1.0))).astype(np.float32)
    here, there = chunks.speech_chances(sound), engine().speech_chances(sound)
    assert len(there) == -(-len(sound) // chunks.FRAME)
    assert there == pytest.approx(here, abs=0.001)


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
    ending = one.close()
    assert not one.loaded
    ending.join(10)
    assert _gone(pid)
    with pytest.raises(TranscriptionError, match="let go"):
        one.transcribe(Path("a clip"))  # a leftover thread must not start another


def test_closing_waits_for_the_transcription_under_way(engine) -> None:
    one = engine("slow")
    heard = []
    asking = threading.Thread(target=lambda: heard.append(one.transcribe(Path("a clip"))[0]))
    asking.start()
    time.sleep(0.2)  # the child is loading, and the clip waits for it
    ending = one.close()
    assert heard == []  # whoever lets it go doesn't wait
    asking.join(10)
    assert heard == ["heard a clip"]
    ending.join(10)
    assert not ending.is_alive()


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


def test_a_child_that_hangs_is_ended_and_gets_one_more_try(engine, monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(engine_process, "ANSWER_SECONDS", 1.0)
    clip = tmp_path / "hang once"
    clip.touch()
    one = engine()
    first = one.transcribe(Path("a clip"))[1]["pid"]
    text, metadata = one.transcribe(clip)
    assert text == "heard hang once" and metadata["pid"] != first and _gone(first)
    with pytest.raises(TranscriptionError, match="answer in 1 s"):
        one.transcribe(Path("hang"))
    assert one.transcribe(Path("next"))[0] == "heard next"  # nothing waits behind it


def test_a_child_that_stops_reading_holds_nothing_up(engine, monkeypatch) -> None:
    one = engine()
    pid = one.transcribe(Path("a clip"))[1]["pid"]
    talk = engine_process._talk

    def impatient(process, message, limit):
        # Only with the child that is stopped: the next one takes what a busy computer needs.
        return talk(process, message, 1.0 if process.pid == pid else limit)

    monkeypatch.setattr(engine_process, "_talk", impatient)
    os.kill(pid, signal.SIGSTOP)
    samples = np.ones(16000 * 60)  # far more than a pipe holds
    assert one.transcribe_samples(samples) == [(0.0, 60.0, "float32 960000.0")]
    assert _gone(pid)


def test_a_model_that_never_loads_is_given_up(engine, monkeypatch) -> None:
    monkeypatch.setattr(engine_process, "LOAD_SECONDS", 1.0)
    one = engine("stuck")
    with pytest.raises(TranscriptionError, match="answer in 1 s"):
        one.load()
    assert not one.loaded


def test_the_limit_grows_with_the_audio(engine, monkeypatch, tmp_path) -> None:
    limits = []

    def exchange(self, process, message, limit):
        limits.append(limit)
        return ("", {}) if b"transcribe" in message else []

    monkeypatch.setattr(EngineProcess, "_exchange", exchange)
    monkeypatch.setattr(EngineProcess, "_ensure", lambda self: None)
    clip = tmp_path / "ten.wav"
    clip.write_bytes(bytes(10 * 32000))
    one = engine()
    one.transcribe(clip)
    one.transcribe_samples(np.zeros(3 * 16000))
    one.transcribe(tmp_path / "missing.wav")
    assert limits == [160.0, 90.0, 60.0]


def test_a_model_still_to_be_fetched_has_all_the_time_it_needs(monkeypatch) -> None:
    limits = []

    def talk(process, message, limit):
        limits.append(limit)
        return b""

    monkeypatch.setattr(engine_process, "_talk", talk)
    monkeypatch.setattr(
        engine_process, "python_command", lambda module: [sys.executable, "-c", "pass"]
    )
    monkeypatch.setattr(engine_process.speech_model, "on_disk", lambda name: name == "here")
    for model, offline in (("here", False), ("elsewhere", False), ("elsewhere", True)):
        with pytest.raises(TranscriptionError, match="process ended"):
            EngineProcess(TranscriptionConfig(model=model, offline=offline)).load()
    assert limits == [engine_process.LOAD_SECONDS, None, engine_process.LOAD_SECONDS]


def test_a_child_that_cant_be_killed_is_left_behind(caplog) -> None:
    class Stuck:
        pid, stdin, stdout = 7, None, None
        killed = 0

        def kill(self) -> None:
            self.killed += 1

        def wait(self, timeout: float) -> None:
            raise engine_process.subprocess.TimeoutExpired("model", timeout)

    stuck = Stuck()
    engine_process._stop(stuck)
    assert stuck.killed == 1 and "can't be ended" in caplog.text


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


def test_a_modes_language_reaches_the_model_in_the_child(engine) -> None:
    made = engine("told")
    german = transcriber.in_language(made, "de")
    samples = np.zeros(1600, dtype=np.float32)
    assert german.transcribe(Path("one.wav"))[0] == "heard in de"
    assert german.transcribe_samples(samples) == [(0.0, 1.0, "de")]
    # For that recording only: the next is in Settings' language, from the same child.
    assert made.transcribe(Path("two.wav"))[0] == "heard in None"
    assert made.transcribe_samples(samples) == [(0.0, 1.0, "None")]
    assert transcriber.in_language(made, "") is made


def test_the_model_in_the_child_says_which_language_it_hears(engine) -> None:
    made, samples = engine("told"), np.ones(1600, dtype=np.float32)
    assert made.spoken_language(samples) == ("de", 0.75)
    assert made.spoken_language(0 * samples) == ("", 0.0)
    assert transcriber.in_language(made, "de").spoken_language is None  # it was told
    assert engine().spoken_language(samples) is None  # as Parakeet v3


def test_a_model_that_hears_the_language_itself_is_not_told_one(engine) -> None:
    german = transcriber.in_language(engine(), "de")  # as Parakeet v3
    assert german.transcribe(Path("one.wav"))[0] == "heard one.wav"
    assert german.transcribe_samples(np.zeros(1600, dtype=np.float32))[0][2] == "float32 0.0"
    assert german.transcribe_words(np.zeros(1600, dtype=np.float32))[0][2] == "quick"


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


@pytest.mark.parametrize("operation", ["file", "samples", "words"])
def test_recording_vocabulary_crosses_real_child_without_leaking_between_clients(engine, operation):
    one = engine("scoped")

    def hear():
        if operation == "file":
            return one.transcribe(Path("recording"))[0]
        if operation == "words" and one.transcribe_words is None:
            one.load()  # the fake child offers word times, unlike the planned Whisper
        method = one.transcribe_words if operation == "words" else one.transcribe_samples
        return method(np.ones(16))[0][2]

    assert not one.loaded
    with own_words.listening_for(["ClientOne", "ClientOne"]):
        assert hear() == "ClientOne"  # includes the first lazy child start
    with own_words.listening_for(["ClientTwo"]):
        assert hear() == "ClientTwo"
    assert hear() == ""
    assert own_words.wanted() == ()


def test_recording_vocabulary_survives_child_restart(engine, tmp_path):
    one = engine("scoped")
    path = tmp_path / "crash once"
    path.touch()
    with own_words.listening_for(["ClientOne"]):
        assert one.transcribe(path)[0] == "ClientOne"
    assert one.transcribe(Path("recording"))[0] == ""


def test_failed_recording_does_not_leave_its_vocabulary_in_child(engine, caplog):
    one = engine("scoped")
    with (
        own_words.listening_for(["PrivateClient"]),
        pytest.raises(TranscriptionError, match="can't read it"),
    ):
        one.transcribe(Path("bad"))
    assert one.transcribe(Path("recording"))[0] == ""
    assert "PrivateClient" not in caplog.text


def test_legacy_worker_requests_explicitly_clear_vocabulary():
    class Engine:
        def transcribe(self, path):
            return own_words.wanted()

    with own_words.listening_for(["OuterClient"]):
        assert engine_process._run(Engine(), {"op": "transcribe", "path": "clip"}, b"") == ()
        assert own_words.wanted() == ("OuterClient",)


@pytest.mark.parametrize("vocabulary", ["PrivateClient", ["PrivateClient", 3], ["x"] * 2001])
def test_invalid_vocabulary_does_not_echo_private_values(vocabulary):
    with pytest.raises(ValueError, match="^Invalid recording vocabulary$"):
        engine_process._run(None, {"vocabulary": vocabulary}, b"")
    assert own_words.wanted() == ()
