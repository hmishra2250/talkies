"""Speech that came back without a word is tried another way, and never ends in silence."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from test_heard import recorded
from test_live import RATE, silence, tone
from test_service import FakeRecorder, FakeTranscriber, service

from talkies import second_try

PARAKEET = "parakeet-tdt-0.6b-v3"


class Skips(FakeTranscriber):
    """Hears nothing in the audio as recorded, only in audio that ``works`` accepts."""

    def __init__(self, works=lambda _seconds: False, model=PARAKEET) -> None:
        self.config = SimpleNamespace(model=model, language="en")
        self.works = works
        self.given: list[float] = []

    def transcribe_samples(self, mono):
        self.given.append(round(len(mono) / RATE, 2))
        return [(0.6, 1.0, "found it")] if self.works(self.given[-1]) else []

    def transcribe(self, path):
        assert path.exists()
        return "", {"model": self.config.model}


@pytest.fixture(autouse=True)
def speech(monkeypatch):
    """Loud audio is speech; and Whisper is not on this computer."""

    def spans(mono, rate):
        return [(0.0, len(mono) / rate)] if np.abs(mono).max(initial=0) > 0.1 else []

    monkeypatch.setattr(second_try, "find_speech", spans)
    monkeypatch.setattr(second_try, "whisper_installed", lambda _name: False)


def test_a_piece_that_gave_words_is_left_alone() -> None:
    engine = Skips(lambda _seconds: True)
    hear = second_try.with_another_try(engine.transcribe_samples, engine)
    assert hear(tone(2)) == [(0.6, 1.0, "found it")]
    assert engine.given == [2.0]


def test_the_same_audio_is_given_differently_never_again_as_it_was() -> None:
    engine = Skips(lambda seconds: seconds == 4.5)  # after half a second of silence
    hear = second_try.with_another_try(engine.transcribe_samples, engine)
    [(start, end, text)] = hear(tone(4))
    assert (round(start, 2), round(end, 2), text) == (0.1, 0.5, "found it")
    assert engine.given == [4.0, 4.5]


def test_then_in_two_cut_where_it_is_quietest() -> None:
    engine = Skips(lambda seconds: seconds < 3)
    hear = second_try.with_another_try(engine.transcribe_samples, engine)
    found = hear(np.concatenate((tone(2.4), silence(0.2), tone(2.4))))
    assert engine.given[:2] == [5.0, 5.5]
    assert engine.given[2:] == pytest.approx([2.5, 2.5], abs=0.1)
    assert [round(start, 1) for start, _end, _text in found] == pytest.approx([0.6, 3.1], abs=0.1)


@pytest.mark.parametrize("model", ["small.en", "cohere-transcribe-2.0-nano"])
def test_other_models_are_not_asked_again(model) -> None:
    engine = Skips(model=model)
    assert second_try.with_another_try(engine.transcribe_samples, engine)(tone(4)) == []
    assert engine.given == [4.0]


def test_audio_without_speech_is_not_pressed_for_words() -> None:
    engine = Skips(lambda seconds: seconds != 4.0)
    assert second_try.with_another_try(engine.transcribe_samples, engine)(silence(4)) == []
    assert engine.given == [4.0]


# ---- through the service ---------------------------------------------------------------------


def _dictate(tmp_path, monkeypatch, engine, sound, live: bool = True):
    class Records(FakeRecorder):
        def start(self, path: Path, **_options) -> None:
            super().start(path)
            recorded(path, sound)

    states: list[dict] = []
    instance = service(tmp_path, monkeypatch)
    monkeypatch.setattr("talkies.daemon.publish", states.append)
    instance.config.behavior.live_transcription = live
    instance.recorder, instance.transcriber = Records(), engine
    instance.handle({"command": "start", "mode": "dictation"})
    return instance, instance.handle({"command": "stop"}), states


@pytest.mark.parametrize("live", [True, False])
def test_the_words_found_are_pasted(tmp_path, monkeypatch, live) -> None:
    engine = Skips(lambda seconds: seconds == 4.5)
    instance, finished, _states = _dictate(tmp_path, monkeypatch, engine, tone(4), live)
    assert finished["ok"] and instance.injector.value == "found it"


def test_speech_no_way_finds_words_in_is_kept_and_reported(tmp_path, monkeypatch) -> None:
    instance, finished, states = _dictate(tmp_path, monkeypatch, Skips(), tone(4))
    assert finished["status"] == "failed" and instance.injector.value == ""
    assert states[-1]["kind"] == "error" and states[-1]["detail"] == "Audio saved"
    row = instance.store.get(finished["transcript_id"])
    assert Path(row["audio_path"]).exists()
    error = json.loads(row["metadata_json"])["error"]
    assert error == "Speech was heard, but no words came back"


def test_a_silent_recording_is_not_said_to_hold_speech(tmp_path, monkeypatch) -> None:
    engine = Skips(lambda seconds: seconds == 4.5)
    instance, finished, _states = _dictate(tmp_path, monkeypatch, engine, silence(4))
    row = instance.store.get(finished["transcript_id"])
    assert json.loads(row["metadata_json"])["error"] == "No speech recognized"
    assert engine.given == []


def test_whisper_comes_last_and_is_let_go_of(tmp_path, monkeypatch) -> None:
    made: list = []

    class Whisper:
        closed = False

        def transcribe(self, _path):
            if len(made) == 2:
                raise RuntimeError("out of memory")
            return "said to whisper", {"model": "small.en"}

        def close(self) -> None:
            self.closed = True

    def make(config):
        assert config.model == "whisper:small.en" and config.offline
        made.append(Whisper())
        return made[-1]

    monkeypatch.setattr(second_try, "whisper_installed", lambda name: name == "small.en")
    monkeypatch.setattr(second_try, "make_transcriber", make)
    monkeypatch.setattr(second_try, "replace", lambda _config, **new: SimpleNamespace(**new))
    path = recorded(tmp_path / "a.wav", tone(4))
    text, metadata = second_try.whole_file(Skips(), path)
    assert (text, metadata) == ("said to whisper", {"model": "small.en", "second_try": "whisper"})
    assert second_try.whole_file(Skips(), path) == ("", {"speech_without_words": True})
    assert [whisper.closed for whisper in made] == [True, True]
