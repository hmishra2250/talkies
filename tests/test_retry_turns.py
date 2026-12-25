"""A recording transcribed again takes turns with the talk key (model_turns.py), and what the user
did to the item meanwhile stays."""

from __future__ import annotations

import contextlib
import json
import queue
import socket
import threading
import time
import wave
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from test_service import service

from talkies import (
    chunks,
    daemon,
    engine_process,
    files,
    model_turns,
    nano,
    own_words,
    parakeet,
    qwen,
    window_home,
)
from talkies.config import TranscriptionConfig
from talkies.live import find_speech, speech_finder
from talkies.transcriber import InLanguage, Transcriber, in_language

RATE = 16000


class Engine:
    """A model that hears one sentence in every piece of a saved recording, and another in a
    dictation (a file it is given whole). ``before`` runs as a piece is asked for."""

    backend = "fake"
    loaded = True
    config = SimpleNamespace(model="fake", language="en")

    def __init__(self) -> None:
        self.pieces: list[float] = []  # seconds of sound in each
        self.before: Any = lambda: None

    def close(self) -> None: ...

    def transcribe(self, _path: Path) -> tuple[str, dict[str, Any]]:
        return "Said with the key.", {"model": "fake"}

    def transcribe_samples(self, samples: Any) -> list[tuple[Any, ...]]:
        self.pieces.append(len(samples) / RATE)
        self.before()
        return [(0.0, len(samples) / RATE, f"Piece {len(self.pieces)}.")]


@pytest.fixture
def talkies(tmp_path: Path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    instance.transcriber = Engine()
    monkeypatch.setattr(instance, "model_ready", lambda: True)
    return instance


def saved(instance: Any, tmp_path: Path, *, seconds: float = 60.0, **kept: Any) -> int:
    path = tmp_path / f"{len(instance.store.search(limit=50))}-kept.wav"
    noise = np.random.default_rng(1).normal(0, 3000, int(seconds * RATE)).astype("<i2")
    with wave.open(str(path), "wb") as out:
        out.setparams((1, 2, RATE, 0, "NONE", ""))
        out.writeframes(noise.tobytes())
    row = {"mode": "dictation", "text": "As it was.", "note_path": None, "metadata": {}, **kept}
    return instance.store.save(audio_path=path, **row)


def again(instance: Any, key: int) -> dict[str, Any]:
    return instance.handle({"command": "retry_transcript", "transcript_id": key})


class Running:
    """A retry on a thread of its own, held inside the first piece it asks for."""

    def __init__(self, instance: Any, key: int) -> None:
        self.asked, self.go = threading.Event(), threading.Event()
        self.answer: dict[str, Any] = {}

        def hold() -> None:
            self.asked.set()
            assert self.go.wait(60)

        instance.transcriber.before = hold
        self.thread = threading.Thread(target=lambda: self.answer.update(again(instance, key)))
        self.thread.start()
        assert self.asked.wait(60)

    def finish(self) -> dict[str, Any]:
        self.go.set()
        self.thread.join(60)
        assert not self.thread.is_alive()
        return self.answer


@pytest.fixture
def waiting(monkeypatch) -> threading.Event:
    """Set each time somebody looked whether it is their turn at the model, and it wasn't."""

    looked = threading.Event()

    def sleep(seconds: float) -> None:
        looked.set()
        time.sleep(seconds)

    clock = SimpleNamespace(monotonic=time.monotonic, sleep=sleep)
    monkeypatch.setattr(model_turns, "time", clock)
    return looked


def test_the_talk_key_pressed_during_a_retry_records_at_once(
    talkies, tmp_path: Path, waiting
) -> None:
    key = saved(talkies, tmp_path)
    retry = Running(talkies, key)

    started = talkies.handle({"command": "start", "mode": "dictation"})
    assert started["ok"] and started["state"] == "recording"
    assert talkies.recorder.path is not None and talkies.recorder.path.exists()

    retry.go.set()  # the piece under way ends; no other is asked for while the key is down
    assert waiting.wait(60)
    assert len(talkies.transcriber.pieces) == 1
    stopped = talkies.handle({"command": "stop"})
    assert stopped["ok"] and talkies.injector.value == "Said with the key."

    answer = retry.finish()
    assert answer["ok"], answer
    pieces = talkies.transcriber.pieces
    assert len(pieces) > 2 and max(pieces) <= 25.0 and sum(pieces) == pytest.approx(60, abs=0.1)
    text = " ".join(f"Piece {number}." for number in range(1, len(pieces) + 1))
    assert talkies.store.get(key)["text"] == text


def test_a_retry_asked_over_the_socket_does_not_keep_out_the_stop(talkies, tmp_path: Path) -> None:
    """One thread answers the socket. The retry waits for the dictation to end, and on Wayland the
    `talkies toggle` that ends it comes in there too."""

    loop = daemon.Daemon(talkies)
    asked: queue.SimpleQueue[socket.socket] = queue.SimpleQueue()

    def serve() -> None:
        for connection in iter(asked.get, None):
            with connection:
                loop._serve_connection(connection)

    threading.Thread(target=serve, daemon=True).start()

    def ask(**request: Any) -> Any:
        client, server = socket.socketpair()
        client.settimeout(60)  # only where nobody answers any more
        client.sendall((json.dumps(request) + "\n").encode())
        asked.put(server)
        return client.makefile("r", encoding="utf-8")

    key = saved(talkies, tmp_path)
    toggle = {"command": "toggle", "mode": "dictation"}
    assert json.loads(ask(**toggle, request_time=1.0).readline())["state"] == "recording"
    retry = ask(command="retry_transcript", transcript_id=key)
    stopped = json.loads(ask(**toggle, request_time=2.0).readline())
    assert stopped["ok"] and stopped["text"] == "Said with the key."
    answer = json.loads(retry.readline())
    assert answer["ok"] and answer["transcript_id"] == key and "Piece" in answer["text"]
    asked.put(None)


@pytest.mark.parametrize("name", ["whisper", "parakeet", "qwen", "nano", "a child process"])
def test_each_model_takes_one_piece_at_a_time(monkeypatch, name) -> None:
    """The service only sees to it that one recording's words are waited for at a time. A piece of
    a retry may still be with the model as a dictation ends, which the model has to put after it."""

    inside, first, together = threading.Lock(), threading.Event(), []

    def one_piece(*_args: Any, **_options: Any) -> Any:
        if not inside.acquire(blocking=False):
            together.append(name)
            return answer
        try:
            first.set()
            time.sleep(0.05)  # for the other to come in, if it can
            return answer
        finally:
            inside.release()

    config = TranscriptionConfig(model="small.en", language="en")
    running = SimpleNamespace(poll=lambda: None)
    if name == "whisper":
        engine, answer = Transcriber(config), ([], None)
        engine._model = SimpleNamespace(transcribe=one_piece)
    elif name == "parakeet":
        engine, answer = parakeet.ParakeetTranscriber(replace(config, model=parakeet.DEFAULT)), []
        engine._model = object()
        monkeypatch.setattr(engine, "_recognise_all", one_piece)
        monkeypatch.setattr(parakeet, "_release_memory", lambda: None)
    elif name == "a child process":
        engine, answer = engine_process.EngineProcess(config), []
        engine._process = running
        monkeypatch.setattr(engine, "_exchange", one_piece)
    else:
        kind = qwen.QwenTranscriber if name == "qwen" else nano.NanoTranscriber
        engine, answer = kind(config), {"text": ""}
        engine._process = running
        monkeypatch.setattr(engine, "_reply", one_piece)
    sound = np.zeros(RATE, dtype=np.float32)
    asking = [threading.Thread(target=engine.transcribe_samples, args=(sound,)) for _ in range(4)]
    for thread in asking:
        thread.start()
    for thread in asking:
        thread.join(60)
        assert not thread.is_alive()
    assert first.is_set() and together == []


@pytest.mark.parametrize("meanwhile", ["", "note"])
@pytest.mark.parametrize("spoken", ["waits its turn", "is being ended"])
def test_no_piece_is_asked_for_while_words_already_spoken_wait(
    talkies, tmp_path: Path, waiting, spoken: str, meanwhile: str
) -> None:
    """From a key going up until its words are pasted the operation lock is free for moments,
    and a note begun meanwhile leaves the dictation before it still to be pasted."""

    key = saved(talkies, tmp_path)
    if meanwhile:
        talkies.active = SimpleNamespace(mode=meanwhile, pauses=SimpleNamespace(since=1.0))
    if spoken == "is being ended":
        talkies._ending = True
    else:
        talkies._finishing.append(SimpleNamespace(mode="dictation", transcriber=None))
    answer: dict[str, Any] = {}
    retry = threading.Thread(target=lambda: answer.update(again(talkies, key)))
    retry.start()
    try:
        assert waiting.wait(60)
        assert talkies.transcriber.pieces == [] and not talkies._operation_lock.locked()
    finally:
        talkies._ending = False
        talkies._finishing.clear()
        retry.join(60)
        talkies.active = None
    assert answer["ok"] and len(talkies.transcriber.pieces) > 2


def test_a_file_and_a_retry_take_turns_and_never_have_two_pieces_out(
    talkies, tmp_path: Path, waiting
) -> None:
    retry = Running(talkies, saved(talkies, tmp_path))
    file = files.Job("a", "a.mp3", 1, Path("a"))
    seen: list[int] = []

    def a_piece_of_the_file() -> None:
        with talkies.files.turn(file):
            seen.append(len(talkies.transcriber.pieces))
            waiting.clear()
            assert waiting.wait(60)  # the retry wants its next piece, and doesn't get it
            seen.append(len(talkies.transcriber.pieces))

    other = threading.Thread(target=a_piece_of_the_file)
    other.start()
    assert waiting.wait(60)  # the file wants one while the retry's is out
    assert seen == []
    assert retry.finish()["ok"]
    other.join(60)
    # The file had come before the retry asked again, so the retry's second piece came after it.
    assert seen == [1, 1] and len(talkies.transcriber.pieces) > 2
    assert talkies.model_turns._line == []


def test_a_file_no_longer_wanted_leaves_the_line(talkies, tmp_path: Path, waiting) -> None:
    file = files.Job("a", "a.mp3", 1, Path("a"))
    file.cancelled.set()
    with pytest.raises(files._Cancelled), talkies.files.turn(file):
        pass
    assert talkies.model_turns._line == []
    assert again(talkies, saved(talkies, tmp_path))["ok"]


def test_a_file_cancelled_at_the_head_of_the_line_lets_the_retry_go_on(
    talkies, tmp_path: Path
) -> None:
    file = files.Job("a", "a.mp3", 1, Path("a"))
    line, ends = talkies.model_turns._line, []

    def a_piece_of_the_file() -> None:
        try:
            with talkies.files.turn(file):
                ends.append("had its turn")
        except files._Cancelled:
            ends.append("cancelled")

    def until(there: Any) -> None:
        end = time.monotonic() + 60
        while not there():
            assert time.monotonic() < end
            time.sleep(0.01)

    key, answer = saved(talkies, tmp_path), {}
    first = threading.Thread(target=a_piece_of_the_file)
    retry = threading.Thread(target=lambda: answer.update(again(talkies, key)))
    with talkies._operation_lock:  # a dictation is being pasted
        first.start()
        until(lambda: len(line) == 1)
        retry.start()
        until(lambda: len(line) == 2)
        file.cancelled.set()
        first.join(60)
        assert ends == ["cancelled"] and len(line) == 1 and talkies.transcriber.pieces == []
    retry.join(60)
    assert answer["ok"] and len(talkies.transcriber.pieces) > 2 and line == []


def test_after_a_piece_a_meeting_has_the_model_as_long_whoever_asked(talkies) -> None:
    turns = talkies.model_turns
    turns._rest_until = time.monotonic() + 3600
    talkies.active = SimpleNamespace(mode="meeting", pauses=SimpleNamespace(since=None))
    try:
        assert not turns._free()
        turns._rest_until = 0.0
        with turns.turn():
            began = time.monotonic()
            time.sleep(0.02)
        assert turns._rest_until >= began + 0.04
    finally:
        talkies.active = None


@pytest.mark.parametrize("channels", [1, 2])
def test_a_long_recording_is_mixed_to_one_channel_a_part_at_a_time(
    tmp_path: Path, monkeypatch, channels: int
) -> None:
    monkeypatch.setattr(model_turns, "READ_FRAMES", 7 * RATE)
    frames = int(30.5 * RATE)
    sound = np.random.default_rng(1).integers(-32768, 32768, (frames, channels), dtype="<i2")
    path = tmp_path / "long.wav"
    with wave.open(str(path), "wb") as out:
        out.setparams((channels, 2, RATE, 0, "NONE", ""))
        out.writeframes(sound.tobytes())
    with path.open("ab") as out:
        out.write(b"\x01")  # cut off within a sample
    mixed = model_turns._more_than_a_piece(path)
    whole = (sound.astype(np.float32) / 32768.0).mean(axis=1)
    assert mixed.dtype == np.float32 and np.array_equal(mixed, whole)


def test_a_retry_shows_nothing_on_the_pill(talkies, tmp_path: Path, monkeypatch) -> None:
    states: list[dict[str, Any]] = []
    monkeypatch.setattr(daemon, "publish", states.append)
    assert again(talkies, saved(talkies, tmp_path, seconds=2))["ok"]
    talkies.transcriber.transcribe = lambda _path: ("", {})
    assert not again(talkies, saved(talkies, tmp_path, seconds=2))["ok"]
    assert states == []


@pytest.mark.parametrize("mode", ["dictation", "note"])
def test_an_item_discarded_during_a_retry_stays_discarded(talkies, tmp_path: Path, mode) -> None:
    key = saved(talkies, tmp_path, mode=mode)
    retry = Running(talkies, key)
    talkies.store.set_status(key, "cancelled")
    before = talkies.store.get(key)
    answer = retry.finish()
    assert answer["ok"] is False and "discarded meanwhile" in answer["error"]
    assert talkies.store.get(key) == before  # no note was written for it either


def test_a_discarded_item_is_restored_before_it_is_transcribed_again(
    talkies, tmp_path: Path
) -> None:
    key = saved(talkies, tmp_path, status="cancelled")
    answer = again(talkies, key)
    assert answer["ok"] is False and "restore it" in answer["error"]
    assert talkies.transcriber.pieces == [] and talkies.store.get(key)["status"] == "cancelled"


def test_a_correction_made_during_a_retry_stays(talkies, tmp_path: Path) -> None:
    key = saved(talkies, tmp_path)
    retry = Running(talkies, key)
    talkies.correct_text(key, "As I corrected it.")
    answer = retry.finish()
    assert answer["ok"] is False and "changed meanwhile" in answer["error"]
    row = talkies.store.get(key)
    assert row["text"] == "As I corrected it." and row["edited_at"]


def test_the_store_looks_again_as_it_saves(talkies, tmp_path: Path) -> None:
    """Between the service's look and the save there is a moment too."""

    store = talkies.store
    key = saved(talkies, tmp_path)
    was = store.get(key)
    new = {"text": "New.", "raw_text": "New.", "metadata": {}, "note_path": None}
    store.update_text(key, "Corrected.")
    assert store.update_transcription(key, status="saved", was=was, **new) is None
    was = store.get(key)
    store.set_status(key, "cancelled")
    assert store.update_transcription(key, status="saved", was=was, **new) is None
    assert store.get(key)["text"] == "Corrected." and store.get(key)["status"] == "cancelled"
    # Without ``was`` and with no status given, it stays discarded (a rewrite put back, say).
    assert store.update_transcription(key, status=None, **new)["status"] == "cancelled"


def test_one_recording_is_transcribed_again_at_a_time(talkies, tmp_path: Path) -> None:
    first, second = saved(talkies, tmp_path), saved(talkies, tmp_path, seconds=2)
    retry = Running(talkies, first)
    twice = again(talkies, first)
    assert twice["ok"] is False and "still working on it" in twice["error"]

    answer: dict[str, Any] = {}
    other = threading.Thread(target=lambda: answer.update(again(talkies, second)))
    other.start()
    assert talkies._retry_lock.locked()
    talkies.transcriber.transcribe = lambda _path: (
        f"After {len(talkies.transcriber.pieces)} pieces.",
        {},
    )
    assert retry.finish()["ok"]
    other.join(60)
    assert answer["ok"]
    assert talkies.store.get(second)["text"] == f"After {len(talkies.transcriber.pieces)} pieces."


def test_the_model_and_talkies_stay_while_a_retry_runs(talkies, tmp_path: Path) -> None:
    talkies.config.transcription.model_idle_timeout_seconds = 1
    much_later = time.monotonic() + 3600
    engine = talkies.transcriber
    retry = Running(talkies, saved(talkies, tmp_path))
    assert not talkies._model_idle() and not talkies.should_release_model(much_later)
    assert talkies.handle({"command": "hold_for_update"})["held"] is False
    assert "transcribing a recording again" in window_home.busy_with(talkies)  # setup's restart
    # One that began after the model was found idle, too.
    talkies.should_release_model = lambda _now=None: True
    assert talkies.release_idle_model() is False and talkies.transcriber is engine
    del talkies.should_release_model
    assert retry.finish()["ok"]
    assert talkies._model_idle() and talkies.should_release_model(much_later)
    assert window_home.busy_with(talkies) == ""


@pytest.mark.parametrize("gives", ["word times", "no word times later on", "the same line"])
def test_in_turn_a_long_recording_gives_what_the_model_gives_at_once(monkeypatch, gives) -> None:
    """The same loop (chunks.hear), so the same words at the same times: with a stretch that is
    only heard when it is asked about again, and one that is silence."""

    samples = (0.05 * np.random.default_rng(1).standard_normal(110 * RATE)).astype(np.float32)
    samples[60 * RATE : 95 * RATE] = 0.0
    model = parakeet.ParakeetTranscriber(TranscriptionConfig(model="parakeet-tdt-0.6b-v3"))
    model._model = object()

    listened: list[tuple[str, ...]] = []

    def recognise(
        piece: Any, *, words: bool, careful: bool, listed: tuple[str, ...]
    ) -> list[tuple[Any, ...]]:
        listened.append(listed)
        at = lambda audio: audio.__array_interface__["data"][0]  # noqa: E731
        offset = (at(piece) - at(samples)) / 4 / RATE
        seconds = len(piece) / RATE
        if gives == "the same line":
            return [(0.0, seconds, "We go on.", [0.1, 0.4, 0.7])]
        if gives == "no word times later on" and offset > 40:
            model._untimed = True
        said = [n for n in range(110) if offset <= n + 0.5 < offset + seconds]
        said = [n for n in said if not 60 <= n < 95 and (careful or not 30 <= n < 40)]
        times = [n + 0.5 - offset for n in said]
        line = " ".join(f"w{n}" for n in said)
        return [(times[0], seconds, line, None if model._untimed else times)] if said else []

    monkeypatch.setattr(parakeet, "use_mlx", lambda: True)
    monkeypatch.setattr(parakeet, "_release_memory", lambda: None)
    monkeypatch.setattr(model, "_recognise", recognise)
    asked: list[int] = []

    @contextlib.contextmanager
    def turn():
        asked.append(1)
        yield

    in_turns = model_turns.InTurns(model, turn)
    for hear in ("transcribe_words", "transcribe_samples"):
        model._untimed = False
        at_once = getattr(model, hear)(samples)
        model._untimed = False
        assert set(listened) == {()}
        listened.clear()
        with own_words.listening_for(["Kestrevo"]):  # the user's words go with every piece
            assert getattr(in_turns, hear)(samples) == at_once
        assert len(listened) >= 2 and set(listened) == {("Kestrevo",)}
        listened.clear()
    assert len(asked) >= 4
    heard = " ".join(str(result[2]) for result in at_once).split()
    if gives == "word times":
        assert heard == [f"w{n}" for n in range(110) if not 60 <= n < 95]


def test_a_model_without_word_times_is_asked_in_pieces_too() -> None:
    """A Whisper would take a recording whole, and a dictation begun meanwhile would wait."""

    class Whisper:
        lengths: list[float] = []

        def transcribe_samples(self, samples: Any) -> list[tuple[float, float, str]]:
            self.lengths.append(len(samples) / RATE)
            return [(0.5, 1.0, f" Line {len(self.lengths)}. ")]

    samples = (0.05 * np.random.default_rng(1).standard_normal(60 * RATE)).astype(np.float32)
    in_turns = model_turns.InTurns(Whisper(), contextlib.nullcontext)
    assert in_turns.transcribe_words is None
    found = in_turns.transcribe_samples(samples)
    assert sum(Whisper.lengths) == pytest.approx(60) and max(Whisper.lengths) <= 25.0
    assert [text for _start, _end, text in found] == [
        f"Line {number}." for number in range(1, len(Whisper.lengths) + 1)
    ]
    assert [start for start, _end, _text in found] == sorted(start for start, _e, _t in found)


class Asked(Engine):
    """A model in a process of its own, which has the voice detector too (engine_process.py)."""

    def __init__(self) -> None:
        super().__init__()
        self.turns = 0  # held now
        self.questions: list[tuple[str, float, int]] = []  # which, seconds of sound, turns held
        self.spans = iter([[(20.0, 25.0)], [(0.0, 3.0), (10.0, 12.0)], [(1.0, 2.0)]])

    @contextlib.contextmanager
    def turn(self):
        self.turns += 1
        yield
        self.turns -= 1

    def speech_chances(self, samples: Any) -> Any:
        self.questions.append(("chances", len(samples) / RATE, self.turns))
        return np.zeros(-(-len(samples) // chunks.FRAME))

    def speech(self, samples: Any, _rate: int) -> list[tuple[float, float]]:
        self.questions.append(("speech", len(samples) / RATE, self.turns))
        return next(self.spans)


@pytest.mark.parametrize("for_meetings", [False, True])
def test_the_voice_detector_is_asked_in_the_models_process_and_in_turn(
    monkeypatch, for_meetings
) -> None:
    for here in ("talkies.chunks.speech_chances", "talkies.live.find_speech"):
        monkeypatch.setattr(here, lambda *_: pytest.fail("the service loaded one of its own"))
    model = Asked()
    engine = daemon.MeetingEngine(model, lambda: None) if for_meetings else model
    if for_meetings:
        model.load = lambda: None
    sound = np.random.default_rng(1).normal(0, 0.1, 60 * RATE).astype(np.float32)
    in_turns = model_turns.InTurns(engine, model.turn)
    assert in_turns.transcribe_samples(sound)
    assert len(model.questions) >= 2 and {held for _q, _s, held in model.questions} == {1}
    assert max(seconds for _q, seconds, _held in model.questions) < 10
    # Where a meeting has no words: a piece at a time, and speech over a cut is one stretch.
    model.questions.clear()
    found = speech_finder(in_turns)(sound, RATE)
    assert found == [(20.0, 28.0), (35.0, 37.0), (51.0, 52.0)]
    assert model.questions == [("speech", 25.0, 1), ("speech", 25.0, 1), ("speech", 10.0, 1)]


def test_a_model_without_a_voice_detector_leaves_it_to_the_service() -> None:
    in_turns = model_turns.InTurns(Engine(), contextlib.nullcontext)
    assert in_turns.speech is None and speech_finder(in_turns) is find_speech


class ManyLanguages:
    """A Whisper left to hear the language: German, but for the third piece it is given, where it
    hears English. ``hears``: what it says of the stretches it is asked about, in turn."""

    backend = "fake"
    transcribe_words = None

    def __init__(self, language: str = "auto", hears: Any = (("de", 0.9),)) -> None:
        self.config = SimpleNamespace(language=language, model="small")
        self.hears = list(hears)
        self.told: list[str | None] = []

    def in_language(self, language: str) -> Any:
        return InLanguage(self, language)

    def spoken_language(self, _samples: Any) -> tuple[str, float] | None:
        return self.hears.pop(0)

    def transcribe_samples(self, _samples: Any, *, language: str | None = None) -> list[Any]:
        self.told.append(language)
        heard = language or ("en" if len(self.told) == 3 else "de")
        return [(0.0, 1.0, f"{heard} {len(self.told)}")]


def long_wav(tmp_path: Path, seconds: float = 90, silent: float = 0) -> Path:
    path = tmp_path / "long.wav"
    sound = np.random.default_rng(1).normal(0, 3000, int(seconds * RATE)).astype("<i2")
    sound[: int(silent * RATE)] = 0
    with wave.open(str(path), "wb") as out:
        out.setparams((1, 2, RATE, 0, "NONE", ""))
        out.writeframes(sound.tobytes())
    return path


@pytest.mark.parametrize(
    ("hears", "language"),
    [
        ([("de", 0.9)], ("de", 0.9)),
        ([("", 0.0), ("de", 0.9)], ("de", 0.9)),  # no speech in the first stretch
        ([("nl", 0.4), ("de", 0.45)], ("de", 0.45)),  # not sure: the next one too, and no more
        ([("de", 0.45), ("nl", 0.4)], ("de", 0.45)),
    ],
)
def test_a_recording_heard_in_pieces_has_one_language(tmp_path: Path, hears, language) -> None:
    """As one given whole: left to itself the model would write the third piece in English."""

    model = ManyLanguages(hears=hears)
    in_turns = model_turns.InTurns(model, contextlib.nullcontext)
    text, metadata = in_turns.transcribe(long_wav(tmp_path))
    assert model.hears == [] and len(model.told) >= 4 and set(model.told) == {"de"}
    assert text == " ".join(f"de {n}" for n in range(1, len(model.told) + 1))
    assert (metadata["language"], metadata["language_probability"]) == language


def test_silence_is_not_asked_about_for_its_language(tmp_path: Path) -> None:
    model = ManyLanguages()
    path = long_wav(tmp_path, silent=30)  # the first stretch is all silence
    model_turns.InTurns(model, contextlib.nullcontext).transcribe(path)
    assert model.hears == [] and set(model.told) == {"de"}


def test_a_language_that_is_known_is_not_looked_for(tmp_path: Path) -> None:
    path = long_wav(tmp_path)
    named = ManyLanguages("fr")  # in Settings: the model has it already
    _text, metadata = model_turns.InTurns(named, contextlib.nullcontext).transcribe(path)
    assert len(named.hears) == 1 and set(named.told) == {None} and metadata["language"] == "fr"
    mode = ManyLanguages()  # by the mode it was dictated in
    told = in_language(mode, "it")
    _text, metadata = model_turns.InTurns(told, contextlib.nullcontext).transcribe(path)
    assert len(mode.hears) == 1 and set(mode.told) == {"it"} and metadata["language"] == "it"
    english = ManyLanguages(hears=[None])  # it knows only one
    _text, metadata = model_turns.InTurns(english, contextlib.nullcontext).transcribe(path)
    assert set(english.told) == {None} and metadata["language"] == "auto"


def test_a_model_chosen_for_meetings_has_one_language_too(tmp_path: Path) -> None:
    """MeetingEngine says it gives word times, and passes on what the Whisper in it hears."""

    model = ManyLanguages()
    model.load = lambda: None
    engine = daemon.MeetingEngine(model, lambda: None)
    samples = model_turns._more_than_a_piece(long_wav(tmp_path))
    found = model_turns.InTurns(engine, contextlib.nullcontext).transcribe_words(samples)
    assert set(model.told) == {"de"} and {text[:2] for _s, _e, text, _w in found} == {"de"}


def test_whisper_says_which_language_it_hears(monkeypatch) -> None:
    from faster_whisper import vad

    asked: list[int] = []

    def detect(samples: Any) -> tuple[str, float, list[Any]]:
        asked.append(len(samples))
        return "de", 0.75, [("de", 0.75)]

    def whisper(language: str, *, many: bool = True) -> Transcriber:
        made = Transcriber(TranscriptionConfig(model="small", language=language))
        inner = SimpleNamespace(is_multilingual=many)
        made._model = SimpleNamespace(model=inner, detect_language=detect)
        return made

    sound = np.ones(2 * RATE, dtype=np.float32)
    speech = [{"start": RATE, "end": RATE + 800}]
    monkeypatch.setattr(vad, "get_speech_timestamps", lambda _samples: speech)
    assert whisper("auto").spoken_language(sound) == ("de", 0.75) and asked == [800]
    assert whisper("").spoken_language(sound) == ("de", 0.75)
    assert whisper("en").spoken_language(sound) is None
    assert whisper("auto", many=False).spoken_language(sound) is None
    speech.clear()
    assert whisper("auto").spoken_language(sound) == ("", 0.0) and len(asked) == 2

    # Let go before it is asked: it is loaded again, and can't be let go until it has answered.
    speech.append({"start": 0, "end": 800})
    let_go, loaded = whisper("auto"), whisper("auto")._model
    let_go.close()

    def load() -> None:
        assert let_go._inference_lock.locked()
        let_go._model = loaded

    let_go.load = load
    assert let_go.spoken_language(sound) == ("de", 0.75)
