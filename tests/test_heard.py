"""A talk key touched and let go: the sound of it is no word."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from test_live import RATE, append, silence, tone, wav_header
from test_service import FakeRecorder, FakeTranscriber, service

from talkies import heard, second_try, unheard

rng = np.random.default_rng(7)


def room(seconds: float, level: float = 0.001) -> np.ndarray:
    return rng.normal(0, level, int(seconds * RATE)).astype(np.float32)


def click(audio: np.ndarray, at: float, level: float = 0.3, seconds: float = 0.02) -> np.ndarray:
    count = int(seconds * RATE)
    first = int(at * RATE)
    fades = np.exp(-np.arange(count) / (count / 4)) * level
    audio[first : first + count] += (rng.normal(0, 1, count) * fades).astype(np.float32)
    return audio


def recorded(path: Path, *parts: np.ndarray) -> Path:
    path.write_bytes(wav_header(1))
    append(path, np.concatenate(parts))
    return path


@pytest.mark.parametrize("level", [0.0, 0.001, 0.003])
def test_the_key_and_the_room_are_nothing(tmp_path, level) -> None:
    path = tmp_path / "tap.wav"
    assert heard.nothing_said(recorded(path, room(0.6, level)))
    assert heard.nothing_said(recorded(path, click(click(room(0.6, level), 0.05), 0.4)))


@pytest.mark.parametrize("level", [0.3, 0.02, 0.005])
def test_a_word_however_short_or_quiet_is_heard(tmp_path, level) -> None:
    word = tone(0.15, level) + room(0.15)
    path = recorded(tmp_path / "no.wav", click(room(0.2), 0.05), word, room(0.1))
    assert not heard.nothing_said(path)
    # A word from the first sample to the last leaves no quiet to compare it with.
    assert not heard.nothing_said(recorded(path, tone(0.3, max(level, 0.02))))


def test_a_quiet_word_the_rule_misses_is_left_to_the_voice_detector(tmp_path, monkeypatch) -> None:
    """The detector is given it as loud as speech usually is, without the microphone's offset."""

    given: list[np.ndarray] = []

    def hears(mono: np.ndarray, rate: int) -> list[tuple[float, float]]:
        given.append(mono)
        return [(0.2, 0.5)]

    monkeypatch.setattr("talkies.live.find_speech", hears)
    word = np.concatenate((room(0.2, 0.002), tone(0.3, 0.003) + room(0.3, 0.002), room(0.2, 0.002)))
    assert heard.longest_sound(word, RATE) < heard.LASTS  # by the rule alone, nothing
    assert not heard.nothing_said(recorded(tmp_path / "a.wav", word + 0.1))
    loud = heard.levels(given[0], RATE)
    assert np.percentile(loud, 95) == pytest.approx(heard.SPOKEN, rel=0.05)
    assert abs(float(given[0].mean())) < 0.001


def test_without_a_voice_detector_the_rule_decides(tmp_path, monkeypatch) -> None:
    def broken(_mono, _rate):
        raise RuntimeError("no detector")

    monkeypatch.setattr("talkies.live.find_speech", broken)
    assert heard.nothing_said(recorded(tmp_path / "tap.wav", click(room(0.6), 0.05)))
    assert heard.nothing_said(recorded(tmp_path / "none.wav", silence(0.005)))
    assert not heard.nothing_said(recorded(tmp_path / "word.wav", silence(0.2), tone(0.3)))


def test_the_speech_models_own_process_is_asked_when_it_has_one(tmp_path, monkeypatch) -> None:
    """For all three: a quiet word, speech that gave no words, a command after such speech."""

    monkeypatch.setattr("talkies.live.find_speech", lambda *_: pytest.fail("loaded in the service"))
    monkeypatch.setitem(sys.modules, "faster_whisper.audio", None)
    asked = []

    class Engine:
        config = SimpleNamespace(model="parakeet-tdt-0.6b-v3")

        def speech(self, mono, rate):
            asked.append((round(len(mono) / rate, 1), rate))
            return [(0.0, len(mono) / rate)]

        def transcribe_samples(self, _mono):
            return []

    engine = Engine()
    assert not heard.nothing_said(recorded(tmp_path / "tap.wav", room(0.6)), engine)
    path = recorded(tmp_path / "a.wav", tone(2.0))
    found = second_try.Tries(engine).whole_file(path)
    assert found == ("", {"speech_without_words": True})
    assert unheard.missing(path, "", engine)
    assert set(asked) == {(0.6, 16000), (2.0, 16000)}


def test_a_short_dip_does_not_end_a_word(tmp_path) -> None:
    halves = (tone(0.06), silence(0.02), tone(0.06))
    assert not heard.nothing_said(recorded(tmp_path / "it.wav", silence(0.2), *halves))


def test_longer_recordings_and_files_it_cannot_read_are_left_to_the_model(tmp_path) -> None:
    path = tmp_path / "long.wav"
    assert not heard.nothing_said(recorded(path, silence(heard.SHORT + 0.1)))
    path.write_bytes(b"RIFF" + b"0" * 100)
    assert not heard.nothing_said(path)
    assert not heard.nothing_said(tmp_path / "gone.wav")
    assert not heard.nothing_said(recorded(path, silence(0)))


def test_the_end_of_a_file_is_read_with_its_channels_mixed(tmp_path) -> None:
    path = tmp_path / "both.wav"
    path.write_bytes(wav_header(2))
    append(path, np.concatenate((silence(1), tone(0.5))), silence(1.5))
    mono, rate, seconds = heard.tail(path, 0.5)
    assert (len(mono), rate, seconds) == (RATE // 2, RATE, 1.5)
    assert np.abs(mono).max() == pytest.approx(0.15, abs=0.01)


def test_the_quiet_after_the_last_word_is_measured() -> None:
    said = np.concatenate((tone(1), silence(0.42)))
    assert heard.quiet_after(said, RATE) == pytest.approx(0.42, abs=0.02)
    assert heard.quiet_after(tone(1), RATE) == pytest.approx(0, abs=0.02)
    assert heard.quiet_after(silence(1), RATE) is None
    assert heard.quiet_after(silence(0), RATE) is None


def test_the_click_of_the_key_is_not_the_last_word() -> None:
    click = np.concatenate((tone(1), silence(0.4), tone(0.03), silence(0.05)))
    assert heard.quiet_after(click, RATE) == pytest.approx(0.48, abs=0.03)
    word = np.concatenate((tone(1), silence(0.4), tone(0.1), silence(0.06)))
    assert heard.quiet_after(word, RATE) == pytest.approx(0.06, abs=0.03)


def test_what_was_recorded_after_the_release_is_not_counted(tmp_path) -> None:
    path = recorded(tmp_path / "a.wav", np.concatenate((tone(1), silence(0.3))))
    assert heard.quiet_at_end(path) == pytest.approx(0.3, abs=0.02)
    assert heard.quiet_at_end(path, 0.1) == pytest.approx(0.2, abs=0.02)
    assert heard.quiet_at_end(path, 0.35) == 0.0  # still speaking as the key came up


def test_a_missing_voice_detector_is_no_failure_while_getting_ready(monkeypatch) -> None:
    given = []

    def broken(mono, rate):
        given.append((len(mono), rate))
        raise RuntimeError("no detector")

    monkeypatch.setattr("talkies.live.find_speech", broken)
    heard.get_ready()
    assert given == [(8000, 16000)]


# ---- through the service ---------------------------------------------------------------------


class Records(FakeRecorder):
    sound = room(0.5)

    def start(self, path: Path, **_options) -> None:
        super().start(path)
        recorded(path, self.sound)


class Invents(FakeTranscriber):
    """Makes a word of anything it is given, as a speech model can."""

    calls = 0

    def transcribe(self, _path: Path):
        self.calls += 1
        return "Yeah.", {"model": "fake"}


def _tapped(tmp_path, monkeypatch, sound, mode="dictation"):
    states: list[dict] = []
    instance = service(tmp_path, monkeypatch)
    monkeypatch.setattr("talkies.daemon.publish", states.append)
    told: list[str] = []
    monkeypatch.setattr("talkies.daemon.notify", lambda title, *_a, **_k: told.append(title))
    instance.recorder, instance.transcriber = Records(), Invents()
    instance.recorder.sound = sound
    instance.handle({"command": "start", "mode": mode})
    told.clear()
    return instance, instance.handle({"command": "stop"}), states, told


def test_a_tapped_key_pastes_nothing_and_says_so_quietly(tmp_path, monkeypatch) -> None:
    instance, finished, states, told = _tapped(tmp_path, monkeypatch, click(room(0.5), 0.1))
    assert instance.transcriber.calls == 0 and instance.injector.value == ""
    assert finished["status"] == "failed" and finished["text"] == ""
    assert states[-1] == {
        "kind": "quiet",
        "message": "Didn’t hear anything",
        "detail": "Audio saved",
    }
    assert told == []  # nothing went wrong: no notification
    row = instance.store.get(finished["transcript_id"])  # kept, in case it was a word after all
    assert Path(row["audio_path"]).exists()
    assert json.loads(row["metadata_json"])["error"] == "Didn’t hear anything"


def test_a_real_yes_is_transcribed_and_pasted(tmp_path, monkeypatch) -> None:
    sound = np.concatenate((room(0.15), tone(0.25, 0.05), room(0.1)))
    instance, finished, _states, _told = _tapped(tmp_path, monkeypatch, sound)
    assert finished["ok"] and instance.injector.value == "Yeah."


def test_a_note_is_not_judged(tmp_path, monkeypatch) -> None:
    instance, finished, _states, _told = _tapped(tmp_path, monkeypatch, room(0.5), "note")
    assert finished["ok"] and instance.transcriber.calls == 1


def test_how_long_after_the_last_word_the_key_was_let_go_is_kept(
    tmp_path, monkeypatch, caplog
) -> None:
    class Said(FakeRecorder):
        def start(self, path: Path, **_options) -> None:
            super().start(path)
            path.write_bytes(wav_header(1))
            append(path, np.concatenate((tone(12), silence(0.6))))  # more than is looked at

    caplog.set_level("INFO", logger="talkies.daemon")
    instance = service(tmp_path, monkeypatch)
    instance.recorder = Said()
    instance.handle({"command": "start", "mode": "dictation"})
    finished = instance.handle({"command": "stop"})
    metadata = json.loads(instance.store.get(finished["transcript_id"])["metadata_json"])
    timing = metadata["timing"]
    assert timing["quiet"] == pytest.approx(0.6, abs=0.02)
    parts = sum(value for key, value in timing.items() if key not in {"total", "quiet"})
    assert timing["total"] >= parts - 0.01  # it is no part of the wait
    assert "let go 0.60 s after the last word" in caplog.text


@pytest.mark.parametrize(
    ("loads", "recording", "rate", "own", "times"),
    [
        (True, False, 16000, False, 1),
        (False, False, 16000, False, 0),  # no speech model: nothing to dictate with
        (True, True, 16000, False, 0),  # a key is down
        (True, False, 48000, False, 0),  # the detector is never asked
        (True, False, 16000, True, 0),  # the model's own process is
    ],
)
def test_the_voice_detector_is_loaded_with_the_speech_model(
    tmp_path, monkeypatch, loads, recording, rate, own, times
) -> None:
    class Cold(FakeTranscriber):
        loaded = False

        def load(self) -> None:
            self.loaded = loads

    ready = []
    monkeypatch.setattr(heard, "get_ready", lambda: ready.append(True))
    instance = service(tmp_path, monkeypatch)
    monkeypatch.setattr(instance, "model_ready", lambda: True)
    instance.transcriber = Cold()
    if own:
        instance.transcriber.speech = lambda _mono, _rate: []
    instance.config.audio.sample_rate = rate
    instance.active = object() if recording else None
    instance._warm()
    assert len(ready) == times
