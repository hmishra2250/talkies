"""The two ends of a recording, against a WAV written as a recorder writes it. The clock is the
test's, and speech is noise at speaking level."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import numpy as np
import pytest

from talkies import edges
from talkies.capture import WavWriter

RATE = 16000


def noise(seconds: float, level: float) -> bytes:
    rng = np.random.default_rng(3)
    return (rng.normal(0, level, int(seconds * RATE))).astype("<i2").tobytes()


SPEECH, ROOM = 3000.0, 20.0


class Room:
    """What is said, second by second, written to the WAV ``lag`` behind the clock."""

    def __init__(self, path: Path, said: bytes, *, lag: float = 0.06) -> None:
        self.now = 0.0
        self.lag = lag
        self.said = said
        self.path = path
        self.writer = WavWriter(path, sample_rate=RATE, channels=1)
        self.wav = edges.GrowingWav(path, sample_rate=RATE, channels=1)

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds
        due = int(max(0.0, self.now - self.lag) * RATE) * 2
        self.writer.write(self.said[self.writer.data_bytes : due])

    def let_go(self, at: float, **options) -> float:
        self.sleep(at)
        return edges.last_word(self.wav, clock=self.clock, sleep=self.sleep, **options)

    @property
    def recorded(self) -> float:
        return self.writer.data_bytes / 2 / RATE


@pytest.fixture
def room(tmp_path):
    return lambda said, **options: Room(tmp_path / "a.wav", said, **options)


def test_a_word_still_being_said_is_recorded_to_its_end(room) -> None:
    said = noise(1, ROOM) + noise(1.2, SPEECH) + noise(2, ROOM)  # over at 2.2 s
    here = room(said)
    waited = here.let_go(2.05)  # 150 ms of the last word to go
    assert here.recorded >= 2.2
    assert 0.15 <= waited <= 0.36


def test_a_speaker_who_had_stopped_waits_for_nothing(room) -> None:
    said = noise(1, ROOM) + noise(1.2, SPEECH) + noise(2, ROOM)
    assert room(said).let_go(2.6) == 0.0


def test_someone_who_goes_on_talking_is_cut_at_the_limit(room) -> None:
    said = noise(1, ROOM) + noise(5, SPEECH)
    assert room(said).let_go(3.0) == pytest.approx(edges.TAIL_SECONDS, abs=0.011)


def test_a_pause_in_what_had_arrived_is_not_taken_for_the_end(room) -> None:
    # The file is 60 ms behind: quiet in it, but the next word has begun at the microphone.
    said = noise(1, ROOM) + noise(1, SPEECH) + noise(0.12, ROOM) + noise(0.2, SPEECH)
    here = room(said + noise(1, ROOM))
    here.let_go(2.14)
    assert here.recorded >= 2.3


def test_the_next_press_does_not_wait_for_the_last_word(room) -> None:
    said = noise(1, ROOM) + noise(5, SPEECH)
    presses = iter([False, False, True])
    assert room(said).let_go(3.0, hurry=lambda: next(presses)) == pytest.approx(0.02)


def test_a_recording_with_nothing_in_it_waits_for_nothing(room, tmp_path) -> None:
    assert room(b"").let_go(1.0) == 0.0
    gone = edges.GrowingWav(tmp_path / "gone.wav", sample_rate=RATE, channels=1)
    assert edges.last_word(gone) == 0.0


def test_a_room_with_no_speech_waits_for_nothing(room) -> None:
    assert room(noise(5, ROOM)).let_go(3.0) == 0.0


# ---- the start -------------------------------------------------------------------------------


@pytest.fixture
def watch(tmp_path):
    calls: list[str] = []
    came = threading.Event()
    path = tmp_path / "a.wav"

    def heard(seconds: float) -> None:
        calls.append("heard")
        came.set()

    opening = edges.Opening(
        edges.GrowingWav(path, sample_rate=RATE, channels=1),
        heard=heard,
        slow=lambda: calls.append("slow"),
    )
    yield opening, calls, came, path
    opening.stop()


def test_zeros_are_not_sound(watch) -> None:
    opening, calls, came, path = watch
    opening.start()  # before the recorder has even made the file
    time.sleep(0.03)
    writer = WavWriter(path, sample_rate=RATE, channels=1)
    writer.write(bytes(3200))  # a headset switching its microphone on
    assert not came.wait(0.1) and "heard" not in calls  # "slow" may be, on a slow computer
    writer.write(noise(0.02, ROOM))
    assert came.wait(10) and calls.count("heard") == 1
    assert opening.took is not None and opening.took >= 0.1


def test_a_slow_microphone_is_said_once_and_then_heard(watch, monkeypatch) -> None:
    monkeypatch.setattr(edges, "SLOW_SECONDS", 0.05)
    opening, calls, came, path = watch
    opening.start()
    assert not came.wait(0.2) and calls == ["slow"]
    WavWriter(path, sample_rate=RATE, channels=1).write(noise(0.02, ROOM))
    assert came.wait(2) and calls == ["slow", "heard"]


def test_nothing_is_said_after_the_recording_stopped(watch) -> None:
    opening, calls, _came, path = watch
    opening.start()
    opening.stop()
    WavWriter(path, sample_rate=RATE, channels=1).write(noise(0.02, ROOM))
    time.sleep(0.05)
    assert calls == []
    assert opening.sounding()  # but the stop can still ask whether there was any
