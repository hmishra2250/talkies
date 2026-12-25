import json
import time
from pathlib import Path

import pytest
from test_service import FakeRecorder, SilentTranscriber, _write_wav, service

from talkies import shortfall
from talkies.shortfall import CaptureClock


class Time:
    def __init__(self) -> None:
        self.at = 100.0

    def __call__(self) -> float:
        return self.at


@pytest.fixture
def clock(tmp_path: Path, monkeypatch):
    """A clock on a recording whose file and time the test moves by hand."""

    monkeypatch.setattr(CaptureClock, "_watch", lambda self, part: None)
    now = Time()
    made = CaptureClock(tmp_path / "a.wav", sample_rate=16000, channels=1, now=now)

    def go(seconds: float, *, written: float | None = None) -> None:
        now.at += seconds
        if written is not None:
            made.path.write_bytes(bytes(shortfall._HEADER_BYTES + int(written * 32000)))
        if made._part is not None:
            made._look(made._part)

    made.go = go
    return made


def test_the_opening_does_not_count(clock) -> None:
    clock.start()
    clock.go(3.0)  # a headset being switched on
    clock.go(0.1, written=0.1)
    clock.go(10.0, written=10.1)
    clock.stop()
    assert clock.seconds == pytest.approx(10.1, abs=0.01)
    assert shortfall.missing(clock.seconds, 10.1) is None


def test_a_recorder_that_drops_a_tenth_is_found_out(clock) -> None:
    clock.start()
    clock.go(0.1, written=0.1)
    clock.go(59.9, written=53.4)
    clock.stop()
    short = shortfall.missing(clock.seconds, 53.4)
    assert short == {"recorded_seconds": 60.0, "missing_seconds": 6.6, "missing_percent": 11.0}


def test_a_recording_begun_again_with_another_microphone_counts_from_there(clock) -> None:
    clock.start()
    clock.go(0.1, written=0.1)  # the silence of a headset that didn't open
    clock.go(4.0, written=4.1)
    clock.path.write_bytes(b"")  # the file begins again
    clock.restart()
    clock.go(2.0)
    assert clock._part.seen is None
    clock.go(0.1, written=0.1)
    clock.go(10.0, written=10.1)
    clock.stop()
    assert clock.seconds == pytest.approx(10.1, abs=0.01)


def test_time_paused_does_not_count(clock) -> None:
    clock.start()
    clock.go(0.1, written=0.1)
    clock.go(20.0, written=20.1)
    clock.pause()
    clock.go(600.0)
    clock.resume()
    clock.go(0.5, written=20.1)  # opening again
    clock.go(0.1, written=20.2)
    clock.go(30.0, written=50.2)
    clock.stop()
    assert clock.seconds == pytest.approx(50.2, abs=0.05)
    clock.stop()  # again, or while it is paused: nothing more
    assert clock.seconds == pytest.approx(50.2, abs=0.05)


def test_a_recording_that_never_had_audio_has_its_own_message(clock) -> None:
    clock.start()
    clock.go(30.0)
    clock.stop()
    assert clock.seconds is None
    assert shortfall.missing(clock.seconds, 0.0) is None


def test_small_differences_and_ended_inputs_are_left_alone() -> None:
    assert shortfall.missing(5.0, 4.6) is None  # under half a second, though 8%
    assert shortfall.missing(3600.0, 3530.0) is None  # under 2%
    assert shortfall.missing(3600.0, 3520.0) is not None
    assert shortfall.missing(60.0, 20.0, endings=[{"input": "microphone"}]) is None
    assert shortfall.missing(60.0, None) is None
    assert shortfall.missing(60.0, 61.0) is None  # longer is never short


def test_sound_written_as_silence_counts_as_missing() -> None:
    short = shortfall.missing(60.0, 60.0, lost=4.0)
    assert short is not None and short["missing_seconds"] == 4.0


def test_the_words_say_what_happened_and_what_to_do() -> None:
    short = {"recorded_seconds": 60.0, "missing_seconds": 6.6, "missing_percent": 11.0}
    title, text = shortfall.words(short, ffmpeg_on_mac=True)
    assert "missing" in title and "53 of 60 seconds" in text and "Automatic" in text
    assert "ffmpeg" not in shortfall.words(short, ffmpeg_on_mac=False)[1]


def test_audio_already_there_when_the_clock_starts_counts(clock) -> None:
    clock.go(0.3, written=0.3)  # before the service got round to starting the clock
    clock.start()
    clock.go(0.0)
    clock.go(10.0, written=10.3)
    clock.stop()
    assert clock.seconds == pytest.approx(10.3, abs=0.01)


def test_the_clock_sees_audio_arrive_by_itself(tmp_path: Path) -> None:
    clock = CaptureClock(tmp_path / "a.wav", sample_rate=16000, channels=1)
    clock.start()
    time.sleep(0.2)
    arrived = time.monotonic()
    clock.path.write_bytes(bytes(shortfall._HEADER_BYTES + 3200))  # a tenth of a second of it
    while clock._part.seen is None and time.monotonic() < arrived + 20:
        time.sleep(0.01)  # its own thread sees it, on a busy computer a moment late
    time.sleep(0.4)
    clock.stop()
    # From when it arrived, however long the computer took: not from the clock's start.
    assert 0.5 <= clock.seconds <= time.monotonic() - arrived + 0.15


# ---- through the service ------------------------------------------------------------------------


class Leaky(FakeRecorder):
    """Ten seconds go by on the clock; ``kept`` of them are in the file."""

    kept = 8.9

    def stop(self) -> Path:
        _write_wav(self.path, seconds=self.kept)
        return self.path


def _record(instance, monkeypatch, mode: str = "dictation", how: str = "stop") -> dict:
    monkeypatch.setattr(CaptureClock, "seconds", property(lambda _self: 10.0))
    instance.handle({"command": "start", "mode": mode})
    finished = instance.handle({"command": how})
    return json.loads(instance.store.get(finished["transcript_id"])["metadata_json"])


@pytest.fixture
def leaky(tmp_path: Path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    instance.recorder = Leaky()
    instance.told = []
    monkeypatch.setattr(
        "talkies.daemon.notify", lambda title, body="", **_k: instance.told.append((title, body))
    )
    return instance


def _missing(instance) -> list[str]:
    return [body for title, body in instance.told if title == "Part of that recording is missing"]


def test_a_short_recording_is_logged_kept_and_told_of_once(leaky, monkeypatch, caplog) -> None:
    metadata = _record(leaky, monkeypatch)
    assert metadata["audio_missing"] == {
        "recorded_seconds": 10.0,
        "missing_seconds": 1.1,
        "missing_percent": 11.0,
    }
    [body] = _missing(leaky)
    assert "9 of 10 seconds" in body
    assert "Audio missing id=" in caplog.text and "missing_pct=11.0" in caplog.text
    # The next one is marked too, and the user isn't told again.
    assert "audio_missing" in _record(leaky, monkeypatch, mode="note")
    assert len(_missing(leaky)) == 1


def test_a_whole_recording_says_nothing(leaky, monkeypatch) -> None:
    leaky.recorder.kept = 9.95
    assert "audio_missing" not in _record(leaky, monkeypatch)
    assert _missing(leaky) == []


def test_a_recording_that_was_cancelled_is_marked_but_not_told_of(leaky, monkeypatch) -> None:
    assert "audio_missing" in _record(leaky, monkeypatch, how="cancel")
    assert _missing(leaky) == []


def test_an_unplugged_microphone_keeps_its_own_message(leaky, monkeypatch) -> None:
    leaky.recorder.endings = [{"input": "microphone", "at": "2026-12-07T12:04:00+00:00"}]
    assert "audio_missing" not in _record(leaky, monkeypatch, mode="meeting")
    assert _missing(leaky) == []


def test_silence_written_for_lost_sound_is_found_though_the_length_is_right(
    leaky, monkeypatch
) -> None:
    leaky.recorder.kept, leaky.recorder.lost_seconds = 10.0, 2.0
    assert _record(leaky, monkeypatch)["audio_missing"]["missing_seconds"] == 2.0


@pytest.mark.parametrize("kind", ["PyAVRecorder", "NativeRecorder"])
def test_what_pyav_lost_and_filled_with_silence_is_told(tmp_path, monkeypatch, kind) -> None:
    from talkies import capture, mic
    from talkies.config import AudioConfig

    class Leaking:
        def __init__(self, *_what, **_how) -> None:
            self.lost_seconds = 0.0

        def read(self) -> bytes:
            self.lost_seconds = 2.0
            time.sleep(0.005)
            return bytes(320)

        flush = read

        def close(self) -> None: ...

    monkeypatch.setattr(capture, "DeviceSource", Leaking)
    monkeypatch.setattr(mic, "ready", lambda: None)
    monkeypatch.setattr(mic, "available", lambda **_how: None)
    recorder = {"PyAVRecorder": capture.PyAVRecorder, "NativeRecorder": mic.NativeRecorder}[kind](
        AudioConfig(microphone="mic")
    )
    for name in ("one", "two"):
        recorder.start(tmp_path / f"{name}.wav")
        time.sleep(0.05)
        recorder.stop()
        assert recorder.lost_seconds == 2.0  # of this recording, not of both


def test_transcribing_again_keeps_what_was_missing(leaky, monkeypatch) -> None:
    _record(leaky, monkeypatch)
    [row] = leaky.store.search()
    leaky.handle({"command": "retry_transcript", "transcript_id": row["id"]})
    assert "audio_missing" in json.loads(leaky.store.get(row["id"])["metadata_json"])


def test_a_short_command_is_told_of_too(leaky, monkeypatch, caplog) -> None:
    monkeypatch.setattr(CaptureClock, "seconds", property(lambda _self: 10.0))
    monkeypatch.setattr("talkies.daemon.publish", lambda _event: None)
    leaky.transcriber = SilentTranscriber()  # no instruction heard: nothing goes to a model
    leaky.handle({"command": "start", "mode": "command"})
    leaky.handle({"command": "stop"})
    assert len(_missing(leaky)) == 1 and "mode=command" in caplog.text
