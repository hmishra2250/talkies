"""A recording transcribed again takes turns with the talk key (model_turns.py), and what the user
did to the item meanwhile stays."""

from __future__ import annotations

import contextlib
import threading
import time
import wave
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from test_service import service

from talkies import daemon, files, model_turns, parakeet
from talkies.config import TranscriptionConfig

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
    # One that began after the model was found idle, too.
    talkies.should_release_model = lambda _now=None: True
    assert talkies.release_idle_model() is False and talkies.transcriber is engine
    del talkies.should_release_model
    assert retry.finish()["ok"]
    assert talkies._model_idle() and talkies.should_release_model(much_later)


@pytest.mark.parametrize("gives", ["word times", "no word times later on", "the same line"])
def test_in_turn_a_long_recording_gives_what_the_model_gives_at_once(monkeypatch, gives) -> None:
    """The same loop (chunks.hear), so the same words at the same times: with a stretch that is
    only heard when it is asked about again, and one that is silence."""

    samples = (0.05 * np.random.default_rng(1).standard_normal(110 * RATE)).astype(np.float32)
    samples[60 * RATE : 95 * RATE] = 0.0
    model = parakeet.ParakeetTranscriber(TranscriptionConfig(model="parakeet-tdt-0.6b-v3"))
    model._model = object()

    def recognise(piece: Any, *, words: bool, careful: bool) -> list[tuple[Any, ...]]:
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
        assert getattr(in_turns, hear)(samples) == at_once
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
