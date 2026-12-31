"""An added file's sound, decoded to the WAV Talkies transcribes (decode.py)."""

from __future__ import annotations

import sys
import wave
from datetime import datetime
from pathlib import Path

import numpy as np
import pytest

from talkies import decode

av = pytest.importorskip("av")


def tone(seconds: float, rate: int = 48000) -> np.ndarray:
    return (np.sin(2 * np.pi * 440 * np.arange(int(seconds * rate)) / rate) * 12000).astype("<i2")


def media(
    path: Path,
    seconds: float = 2.0,
    *,
    late: float = 0.0,
    picture: bool = False,
    metadata: dict[str, str] | None = None,
) -> Path:
    """A made-up file with a tone in it; ``late``: its sound starts that much after its picture."""

    with av.open(str(path), "w") as out:
        out.metadata.update(metadata or {})
        video = None
        if picture:
            video = out.add_stream("mpeg4", rate=10)
            video.width = video.height = 64
            video.pix_fmt = "yuv420p"
        sound = out.add_stream({".mp3": "libmp3lame", ".wav": "pcm_s16le"}.get(path.suffix, "aac"))
        sound.rate = 48000
        if video is not None:
            for _ in range(int((late + seconds) * 10)):
                image = av.VideoFrame.from_ndarray(np.zeros((64, 64, 3), np.uint8), format="rgb24")
                out.mux(video.encode(image))
            out.mux(video.encode(None))
        samples = tone(seconds)
        for start in range(0, len(samples), 1024):
            block = samples[start : start + 1024][None, :]
            frame = av.AudioFrame.from_ndarray(block, format="s16", layout="mono")
            frame.sample_rate = 48000
            frame.pts = start + int(late * 48000)
            out.mux(sound.encode(frame))
        out.mux(sound.encode(None))
    return path


def heard(path: Path) -> tuple[float, float, float]:
    """(seconds, where its sound starts, where it ends)"""

    with wave.open(str(path)) as wav:
        assert (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) == (16000, 1, 2)
        samples = np.frombuffer(wav.readframes(wav.getnframes()), "<i2")
    loud = np.flatnonzero(np.abs(samples.astype(int)) > 1000)
    return len(samples) / 16000, loud[0] / 16000, loud[-1] / 16000


@pytest.mark.parametrize("name", ["talk.mp3", "talk.m4a", "talk.wav"])
def test_sound_becomes_16_khz_mono(tmp_path: Path, name: str) -> None:
    seconds = decode.write_wav(media(tmp_path / name), tmp_path / "out.wav", max_seconds=60)
    length, start, end = heard(tmp_path / "out.wav")
    assert seconds == pytest.approx(length, abs=0.001)
    assert length == pytest.approx(2.0, abs=0.1)
    assert start < 0.1 and end > 1.9


def test_sound_that_starts_after_the_picture_keeps_its_place(tmp_path: Path) -> None:
    source = media(tmp_path / "late.mp4", late=1.5, picture=True)
    decode.write_wav(source, tmp_path / "out.wav", max_seconds=60)
    _length, start, end = heard(tmp_path / "out.wav")
    assert start == pytest.approx(1.5, abs=0.1)
    assert end == pytest.approx(3.5, abs=0.1)


@pytest.fixture
def child(monkeypatch) -> None:
    """The child from the code under test, where another checkout is the one installed."""

    monkeypatch.setattr(decode, "python_command", lambda *args: [sys.executable, "-m", *args])


def test_the_child_process_reports_and_finishes(tmp_path: Path, child) -> None:
    said: list[tuple[float, float | None]] = []
    kills = []
    seconds = decode.to_wav(
        media(tmp_path / "talk.m4a", 3.0),
        tmp_path / "out.wav",
        max_seconds=60,
        progress=lambda done, total: said.append((done, total)),
        started=kills.append,
    )
    assert seconds == pytest.approx(3.0, abs=0.1)
    assert said and said[0][1] == pytest.approx(3.0, abs=0.1)
    assert len(kills) == 1


def test_stopping_the_child_process_fails_the_read(tmp_path: Path, child) -> None:
    with pytest.raises(decode.DecodeError):
        decode.to_wav(
            media(tmp_path / "talk.m4a"),
            tmp_path / "out.wav",
            max_seconds=60,
            started=lambda kill: kill(),
        )


def test_a_longer_file_than_allowed_is_refused(tmp_path: Path) -> None:
    with pytest.raises(decode.DecodeError, match="longer than"):
        decode.write_wav(media(tmp_path / "talk.mp3"), tmp_path / "out.wav", max_seconds=1)


def test_a_picture_without_sound_says_so(tmp_path: Path) -> None:
    source = tmp_path / "silent.mp4"
    with av.open(str(source), "w") as out:
        video = out.add_stream("mpeg4", rate=10)
        video.width = video.height = 64
        video.pix_fmt = "yuv420p"
        image = av.VideoFrame.from_ndarray(np.zeros((64, 64, 3), np.uint8), format="rgb24")
        out.mux(video.encode(image))
        out.mux(video.encode(None))
    with pytest.raises(decode.DecodeError, match="no sound"):
        decode.write_wav(source, tmp_path / "out.wav", max_seconds=60)


def test_something_else_is_refused(tmp_path: Path) -> None:
    (tmp_path / "letter.mp3").write_text("Dear Asha, " * 200)
    with pytest.raises(decode.DecodeError, match="can’t read"):
        decode.write_wav(tmp_path / "letter.mp3", tmp_path / "out.wav", max_seconds=60)


@pytest.mark.parametrize("name", ["list.m3u8", "list.mp3", "list.ts"])
def test_a_playlist_never_opens_the_files_it_names(tmp_path: Path, name: str) -> None:
    """FFmpeg would follow one, to other files on the computer or to addresses on the network."""

    media(tmp_path / "other.mp4")
    lines = ["#EXTM3U", "#EXT-X-VERSION:3", "#EXT-X-TARGETDURATION:5", "#EXTINF:2,", "other.mp4"]
    (tmp_path / name).write_text("\n".join([*lines, "#EXT-X-ENDLIST", ""]))
    with pytest.raises(decode.DecodeError, match="can’t read"):
        decode.write_wav(tmp_path / name, tmp_path / "out.wav", max_seconds=60)
    (tmp_path / "list.txt").write_text("ffconcat version 1.0\nfile other.mp4\n")
    with pytest.raises(decode.DecodeError, match="can’t read"):
        decode.write_wav(tmp_path / "list.txt", tmp_path / "out.wav", max_seconds=60)


def test_a_damaged_file_gives_what_can_be_read(tmp_path: Path) -> None:
    source = media(tmp_path / "talk.mp3", 4.0)
    data = bytearray(source.read_bytes())
    middle = len(data) // 2
    data[middle : middle + 2000] = bytes(2000)
    source.write_bytes(data)
    assert decode.write_wav(source, tmp_path / "out.wav", max_seconds=60) > 3.0


def test_child_reports_embedded_recording_time(tmp_path: Path, child) -> None:
    made = []
    source = media(tmp_path / "memo.m4a", metadata={"creation_time": "2026-03-05T11:10:00Z"})
    decode.to_wav(source, tmp_path / "memo.wav", max_seconds=60, recorded=made.append)
    assert made == [datetime.fromisoformat("2026-03-05T11:10:00+00:00")]


@pytest.mark.parametrize(
    "stamp",
    [
        None,
        "",
        "garbage",
        "2026-03-05",
        "2026-03-05T11:10:00",
        "1999-12-31T23:59:59Z",
        "2999-01-01T00:00:00Z",
    ],
)
def test_recording_time_rejects_unreliable_dates(stamp: object) -> None:
    assert decode.recording_time(stamp) is None


@pytest.mark.parametrize(
    "stamp", ["2026-03-05T11:10:00Z", "2026-03-05T16:40:00+05:30", "2026-03-05T06:10:00-0500"]
)
def test_recording_time_preserves_explicit_offsets(stamp: str) -> None:
    assert decode.recording_time(stamp) == datetime.fromisoformat("2026-03-05T11:10:00Z")
