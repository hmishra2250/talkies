"""Audio and video files added in the window (files.py): taken in, transcribed politely, kept."""

from __future__ import annotations

import io
import json
import threading
import time
import wave
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from test_service import service

from talkies import daemon, decode, files
from talkies.meeting_time import dated_title

RATE = 16000


class Engine:
    """A model that hears one sentence in every piece, and notes when it was asked."""

    backend = "fake"
    loaded = True
    config = SimpleNamespace(model="parakeet-tdt-0.6b-v3", language="en")

    def __init__(self) -> None:
        self.asked: list[float] = []  # seconds of sound in each piece
        self.before: Any = lambda: None

    def load(self) -> None: ...

    def close(self) -> None: ...

    def transcribe_samples(self, samples: Any) -> list[tuple[Any, ...]]:
        self.before()
        self.asked.append(len(samples) / RATE)
        text = f"This is piece {len(self.asked)}."
        return [(0.0, len(samples) / RATE, text)]


def write_wav(path: Path, seconds: float) -> None:
    noise = np.random.default_rng(1).normal(0, 3000, int(seconds * RATE)).astype("<i2")
    with wave.open(str(path), "wb") as out:
        out.setparams((1, 2, RATE, 0, "NONE", ""))
        out.writeframes(noise.tobytes())


@pytest.fixture
def talkies(tmp_path: Path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    instance.transcriber = Engine()
    monkeypatch.setattr(instance, "model_ready", lambda: True)
    instance.length = 50.0

    def to_wav(
        source: Path, target: Path, *, max_seconds, progress, started, recorded=None
    ) -> float:
        assert source.read_bytes().startswith(b"sound")
        started(lambda: None)
        progress(1.0, 2.0)
        write_wav(target, instance.length)
        return instance.length

    monkeypatch.setattr(files.decode, "to_wav", to_wav)
    yield instance
    instance.files.close()


def add(instance: Any, name: str = "Interview.mp4", data: bytes = b"sound of voices") -> str:
    key = instance.files.add(name, len(data))["file"]["id"]
    instance.files.receive(key, io.BytesIO(data), len(data))
    return key


def job(instance: Any, key: str) -> dict[str, Any] | None:
    listed = instance.files.listing()["files"]
    return next((item for item in listed if item["id"] == key), None)


def wait(found: Any, seconds: float = 60.0) -> Any:
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        if value := found():
            return value
        time.sleep(0.01)
    raise AssertionError("It never happened")


def finished(instance: Any, key: str) -> dict[str, Any]:
    return wait(
        lambda: (item := job(instance, key)) and item["state"] in ("done", "failed") and item
    )


def test_a_file_joins_history_under_its_name(talkies) -> None:
    key = add(talkies, "Interview with Asha.mp4")
    done = finished(talkies, key)
    assert (done["state"], done["error"]) == ("done", "")
    row = talkies.store.get(done["transcript_id"])
    metadata = json.loads(row["metadata_json"])
    assert row["mode"] == "meeting"
    assert row["duration_seconds"] == 50.0
    assert row["text"].startswith("This is piece 1. This is piece 2.")
    assert metadata["title"] == "Interview with Asha"
    assert metadata["file"] == {"name": "Interview with Asha.mp4", "bytes": 15}
    # Nobody's side of a call.
    assert {line["speaker"] for line in metadata["segments"]} == {None}
    note = Path(row["note_path"]).read_text()
    heading = dated_title("Interview with Asha", row["created_at"])
    assert note.startswith(f"# {heading}\n\n- Added: ")
    assert "- File: Interview with Asha.mp4\n" in note
    assert "[00:00] This is piece 1." in note
    # Pieces of at most 25 s, together the whole file.
    assert max(talkies.transcriber.asked) <= 25.0
    assert sum(talkies.transcriber.asked) == pytest.approx(50.0, abs=0.1)
    # Its sound is kept with it, as a meeting's; nothing is left of the copy sent.
    assert Path(row["audio_path"]).exists()
    assert list(talkies.files.folder.iterdir()) == []
    assert not talkies.files.busy


def test_the_sound_goes_when_meetings_keep_none(talkies) -> None:
    talkies.config.behavior.keep_meeting_audio = False
    row = talkies.store.get(finished(talkies, add(talkies))["transcript_id"])
    assert row["audio_path"] is None
    assert "Audio:" not in Path(row["note_path"]).read_text()
    assert list((talkies.files.folder.parent / "recordings").glob("*.wav")) == []


@pytest.mark.parametrize("voices", [False, True])
def test_file_analysis_is_queued_once_after_its_speakers_finish(
    talkies, monkeypatch, voices
) -> None:
    monkeypatch.setattr(talkies, "_can_separate_voices", lambda _segments: voices)
    events = []

    def separate(_service, key, _sound):
        events.append(("voices", key))

    def analyze(key):
        assert job(talkies, added)["state"] == "done"
        assert key not in talkies._separating
        events.append(("analysis", key))

    monkeypatch.setattr(files, "_tell_voices_apart", separate)
    monkeypatch.setattr(talkies, "_auto_analyze_meeting", analyze, raising=False)
    # _run starts before add returns, so keep it behind this event until the job is known.
    ready = threading.Event()
    talkies.transcriber.before = lambda: ready.wait(5)
    added = add(talkies)
    ready.set()
    done = finished(talkies, added)
    key = done["transcript_id"]
    wait(lambda: events and events[-1] == ("analysis", key))
    assert events == ([("voices", key)] if voices else []) + [("analysis", key)]


def test_failed_file_import_never_queues_analysis(talkies, monkeypatch) -> None:
    queued = []
    monkeypatch.setattr(talkies, "_auto_analyze_meeting", queued.append, raising=False)

    def fails():
        raise RuntimeError("No transcription")

    talkies.transcriber.before = fails
    assert finished(talkies, add(talkies))["state"] == "failed"
    assert queued == []


def test_failed_analysis_enqueue_keeps_the_completed_file(talkies, monkeypatch) -> None:
    def fails(_key):
        raise RuntimeError("Queue unavailable")

    monkeypatch.setattr(talkies, "_auto_analyze_meeting", fails, raising=False)
    done = finished(talkies, add(talkies))
    assert done["state"] == "done" and not done["error"]
    assert talkies.store.get(done["transcript_id"])["status"] == "saved"


@pytest.mark.parametrize("keep", [True, False])
def test_the_people_speaking_are_told_apart(talkies, monkeypatch, keep) -> None:
    talkies.config.behavior.keep_meeting_audio = keep
    monkeypatch.setattr("talkies.daemon.diarize.available", lambda **_: True)
    states = []

    def run_channels(path: Path, channels: tuple[int, ...], *, progress) -> dict[int, Any]:
        assert path.exists()
        assert channels == (1,)  # one track, and nobody's microphone
        states.append(next(iter(talkies.files.listing()["files"]))["state"])
        turns = [[0.0, 22.0, 1], [22.0, 60.0, 2]]
        voice = {"seconds": 24.0, "embedding": [1.0, 0.0]}
        other = {"seconds": 26.0, "embedding": [0.0, 1.0]}
        return {1: {"turns": turns, "voices": {"1": voice, "2": other}}}

    monkeypatch.setattr("talkies.daemon.diarize.run_channels", run_channels)
    done = finished(talkies, add(talkies))
    assert states == ["voices"]
    row = talkies.store.get(done["transcript_id"])
    metadata = json.loads(row["metadata_json"])
    assert metadata["voices_status"] == "done"
    assert "voices_audio" not in metadata
    lines = metadata["segments"]
    assert {line["speaker"] for line in lines} == {None}
    assert lines[0]["voice"] == "them-1" and lines[-1]["voice"] == "them-2"
    note = Path(row["note_path"]).read_text()
    assert "[00:00] Speaker 1: This is piece 1." in note
    assert "Speaker 2: " in note and "Them" not in note
    kept = list((talkies.files.folder.parent / "recordings").glob("*.wav"))
    assert [str(path) for path in kept] == ([row["audio_path"]] if keep else [])

    if keep:  # Transcribe again keeps who said what, the file and its title
        talkies.retry_transcript(int(row["id"]))
        again = json.loads(talkies.store.get(int(row["id"]))["metadata_json"])
        assert again["file"] == metadata["file"] and again["title"] == metadata["title"]
        assert {line["speaker"] for line in again["segments"]} == {None}
        assert "voices" in again


def test_a_dictation_comes_first(talkies) -> None:
    """No piece is asked for from its start until its words are pasted."""

    started = threading.Event()

    def second_piece() -> None:
        if len(talkies.transcriber.asked) == 1:
            talkies.active = SimpleNamespace(mode="dictation")
            started.set()

    talkies.transcriber.before = second_piece
    key = add(talkies)
    assert started.wait(60)
    wait(lambda: len(talkies.transcriber.asked) == 2)  # the piece in front of it
    time.sleep(0.3)
    assert len(talkies.transcriber.asked) == 2
    talkies._operation_lock.acquire()  # the key is up: transcribing and pasting it
    talkies.active = None
    time.sleep(0.3)
    assert len(talkies.transcriber.asked) == 2
    assert job(talkies, key)["state"] == "transcribing"
    talkies._operation_lock.release()
    assert finished(talkies, key)["state"] == "done"


def test_a_meeting_gets_half_of_the_time(talkies) -> None:
    class Pauses:
        since = None

    talkies.active = SimpleNamespace(mode="meeting", pauses=Pauses())
    try:
        item = files.Job("a", "a.mp3", 1, Path("a"))
        turns = talkies.model_turns
        turns._rest_until = rested = time.monotonic() + 0.3  # the last piece took that long
        with talkies.files.turn(item):
            began = time.monotonic()
            assert began >= rested
            time.sleep(0.02)
        assert turns._rest_until >= began + 0.04  # as long again as this piece took
        turns._rest_until = time.monotonic() + 3600
        Pauses.since = 1.0  # paused: nothing to transcribe meanwhile
        with talkies.files.turn(item) as waited:
            assert waited < 60
    finally:
        talkies.active = None


def test_pieces_are_long_only_where_the_model_is_quick(talkies, monkeypatch) -> None:
    monkeypatch.setattr(files, "SLOW_SECONDS", 30.0)
    finished(talkies, add(talkies))
    assert talkies.transcriber.asked[0] <= 12.0 < max(talkies.transcriber.asked)
    talkies.transcriber.asked.clear()
    monkeypatch.setattr(files, "SLOW_SECONDS", 0.0)
    finished(talkies, add(talkies))
    assert max(talkies.transcriber.asked) <= 12.0


def test_a_file_has_one_language(talkies) -> None:
    """Its pieces are given to a Whisper one by one: each would be heard in one of its own."""

    from talkies.transcriber import InLanguage

    told: list[str | None] = []

    class ManyLanguages(Engine):
        config = SimpleNamespace(model="small", language="auto")

        def spoken_language(self, _samples: Any) -> tuple[str, float]:
            return "de", 0.9

        def in_language(self, language: str) -> Any:
            return InLanguage(self, language)

        def transcribe_samples(self, samples: Any, *, language: str | None = None) -> list[Any]:
            told.append(language)
            return super().transcribe_samples(samples)

    talkies.transcriber = ManyLanguages()
    done = finished(talkies, add(talkies))
    assert len(told) >= 3 and set(told) == {"de"}
    metadata = json.loads(talkies.store.get(done["transcript_id"])["metadata_json"])
    assert metadata["language"] == "de"


def test_speech_without_words_is_looked_for_in_the_models_own_process(talkies, monkeypatch) -> None:
    """Where it has one: the service then loads no voice detector for a file."""

    here, there = [], []
    monkeypatch.setattr("talkies.live.find_speech", lambda *given: here.append(given) or [])

    class WithHoles(Engine):
        def transcribe_words(self, _samples: Any, *, careful: bool = False) -> list[Any]:
            return [(0.0, 1.0, "Good morning", [0.2, 0.6])]  # and nothing after it

        def speech(self, _samples: Any, rate: int) -> list[Any]:
            there.append(rate)
            return []

    talkies.transcriber = WithHoles()
    assert finished(talkies, add(talkies))["state"] == "done"
    assert there and set(there) == {RATE} and not here


def test_cancelling_leaves_nothing(talkies) -> None:
    going, on = threading.Event(), threading.Event()

    def before() -> None:
        going.set()
        on.wait(60)

    talkies.transcriber.before = before
    key = add(talkies)
    assert going.wait(60)
    talkies.files.cancel(key)
    assert job(talkies, key) is None
    on.set()
    wait(lambda: talkies.files._thread is None)
    assert talkies.store.search(limit=5) == []
    assert list(talkies.files.folder.iterdir()) == []


@pytest.mark.parametrize("stop", ["cancel", "close"])
def test_a_file_cancelled_as_its_last_block_arrives_leaves_no_copy(talkies, stop) -> None:
    """After the last check, and before the file counts as received."""

    data = b"sound of voices"
    key = talkies.files.add("Interview.mp4", len(data))["file"]["id"]
    path = talkies.files._jobs[key].path

    class Stream(io.BytesIO):
        def read(self, size: int = -1) -> bytes:
            block = super().read(size)
            assert self.tell() == len(data) and path.exists()  # the last one
            talkies.files.cancel(key) if stop == "cancel" else talkies.files.close()
            return block

    with pytest.raises(files.FileError, match="Cancelled"):
        talkies.files.receive(key, Stream(data), len(data))
    assert not path.exists()
    assert job(talkies, key) is None
    assert talkies.files._thread is None  # nothing was handed on
    assert talkies.store.search(limit=5) == []


def test_a_cancelled_file_makes_way_for_the_next(talkies) -> None:
    on = threading.Event()
    talkies.transcriber.before = lambda: on.wait(60)
    first, second = add(talkies, "one.mp3"), add(talkies, "two.mp3")
    assert job(talkies, second)["state"] == "waiting"
    talkies.files.cancel(first)
    on.set()
    assert finished(talkies, second)["state"] == "done"
    assert len(talkies.store.search(limit=5)) == 1


def test_a_file_that_cannot_be_read_says_why(talkies, monkeypatch) -> None:
    def to_wav(*_args: Any, **_options: Any) -> float:
        raise decode.DecodeError(decode.SILENT)

    monkeypatch.setattr(files.decode, "to_wav", to_wav)
    key = add(talkies)
    assert finished(talkies, key)["error"] == decode.SILENT
    assert talkies.store.search(limit=5) == []
    assert list(talkies.files.folder.iterdir()) == []
    talkies.files.cancel(key)  # dismissed
    assert talkies.files.listing()["files"] == []


def test_a_model_that_fails_saves_no_half_transcript(talkies) -> None:
    def broken() -> None:
        if talkies.transcriber.asked:
            raise RuntimeError("the model went away")

    talkies.transcriber.before = broken
    assert finished(talkies, add(talkies))["error"] == "the model went away"
    assert talkies.store.search(limit=5) == []


def test_silence_is_not_saved(talkies, monkeypatch) -> None:
    monkeypatch.setattr(talkies.transcriber, "transcribe_samples", lambda _samples: [])
    assert "No speech" in finished(talkies, add(talkies))["error"]
    assert talkies.store.search(limit=5) == []


@pytest.mark.parametrize("size", [0, -1, None, "12", True, files.MAX_BYTES + 1])
def test_sizes_that_cannot_come(talkies, size) -> None:
    with pytest.raises(files.FileError):
        talkies.files.add("a.mp4", size)
    assert talkies.files.listing()["files"] == []


def test_a_full_disk_and_a_missing_model_are_said_first(talkies, monkeypatch) -> None:
    usage = SimpleNamespace(free=files.SPARE_BYTES + 10)
    monkeypatch.setattr(files.shutil, "disk_usage", lambda _path: usage)
    with pytest.raises(files.FileError, match="free space"):
        talkies.files.add("a.mp4", 1000)
    talkies.files.add("a.mp4", 5)
    monkeypatch.setattr(talkies, "model_ready", lambda: False)
    with pytest.raises(files.FileError, match="speech model"):
        talkies.files.add("a.mp4", 5)


def test_a_file_that_stops_half_way(talkies) -> None:
    key = talkies.files.add("a.mp4", 100)["file"]["id"]
    with pytest.raises(files.FileError, match="didn’t arrive"):
        talkies.files.receive(key, io.BytesIO(b"sound"), 100)
    assert job(talkies, key)["state"] == "failed"
    assert list(talkies.files.folder.iterdir()) == []
    with pytest.raises(files.FileError):  # and it isn't taken twice
        talkies.files.receive(key, io.BytesIO(b"x" * 100), 100)


def test_only_the_file_announced_is_taken(talkies) -> None:
    key = talkies.files.add("a.mp4", 100)["file"]["id"]
    with pytest.raises(files.FileError, match="changed"):
        talkies.files.receive(key, io.BytesIO(b"x" * 200), 200)
    with pytest.raises(files.FileError):
        talkies.files.receive("../../elsewhere", io.BytesIO(b"x" * 100), 100)


def test_one_never_sent_is_forgotten(talkies, monkeypatch) -> None:
    talkies.files.add("a.mp4", 100)
    assert talkies.files.busy
    monkeypatch.setattr(files, "STALL_SECONDS", -1.0)
    assert not talkies.files.busy
    assert talkies.files.listing()["files"] == []


def test_the_name_never_becomes_a_path(talkies) -> None:
    added = talkies.files.add("../../.ssh/con\nfig.mp4", 5)["file"]
    assert "/" not in added["name"] and "\n" not in added["name"]
    path = talkies.files._jobs[added["id"]].path
    assert path.parent == talkies.files.folder
    assert path.name == f"{added['id']}.mp4"


def test_what_a_crash_left_is_deleted_before_the_window_can_add_more(talkies, monkeypatch) -> None:
    talkies.files.folder.mkdir(parents=True, exist_ok=True)
    (talkies.files.folder / "left.mp4").write_bytes(b"sound")

    def start_dashboard(*_args, **_options):
        assert not talkies.files.folder.exists()
        return SimpleNamespace(url="", server=SimpleNamespace(server_address=("127.0.0.1", 1)))

    monkeypatch.setattr(daemon, "start_dashboard", start_dashboard)
    for name in ("write_dashboard_token", "write_dashboard_port"):
        monkeypatch.setattr(daemon, name, lambda _: None)
    served = daemon.Daemon(service=talkies)
    served._open_dashboard()
    assert served.dashboard is not None


def test_a_second_talkies_leaves_the_files_of_the_first(talkies) -> None:
    talkies.files.folder.mkdir(parents=True, exist_ok=True)
    mine = talkies.files.folder / "mine.mp4"
    mine.write_bytes(b"sound")
    second = daemon.TalkiesService(talkies.config)
    assert second.files.folder == talkies.files.folder
    assert mine.exists()


def test_the_model_stays_and_an_update_waits_while_a_file_is_transcribed(talkies) -> None:
    talkies.files.add("a.mp4", 100)
    talkies.transcriber.loaded = True
    talkies._last_model_activity = float("-inf")
    assert not talkies.should_release_model()
    held = talkies.handle({"command": "hold_for_update"})
    assert held["held"] is False


def test_no_file_is_taken_just_before_an_update_quits_talkies(talkies) -> None:
    assert talkies.handle({"command": "hold_for_update"})["held"] is True
    with pytest.raises(files.FileError, match="updated"):
        talkies.files.add("a.mp4", 100)


@pytest.mark.parametrize(
    "name",
    [
        "Talkies_20260305T111000Z_e3494821-df91-4c8b-bb58-e0b05a9f8310.wav",
        "Talkies_20260305T111000Z_E3494821-DF91-4C8B-BB58-E0B05A9F8310.wav",
        "Talkies_20260305T111000Z_e3494821-df91-4c8b-bb58-e0b05a9f8310 (1).wav",
        "Talkies_20260305T111000Z_e3494821-df91-4c8b-bb58-e0b05a9f8310 2.wav",
    ],
)
def test_phone_upload_preserves_start_and_is_private(talkies, name):
    from datetime import datetime

    from talkies.store import is_private

    done = finished(talkies, add(talkies, name))
    assert done["state"] == "done", done
    assert done["name"] == name
    row = talkies.store.get(done["transcript_id"])
    metadata = json.loads(row["metadata_json"])
    assert is_private(row)
    assert metadata["title"] == "This is piece 1"  # how it begins
    assert metadata["file"]["name"] == name
    assert datetime.fromisoformat(row["created_at"]) == datetime.fromisoformat(
        "2026-03-05T11:10:00+00:00"
    )
    assert (
        Path(row["note_path"])
        .read_text()
        .startswith("# This is piece 1 · Mar 5, 2026, 6:10 AM EST\n\n- Recorded: ")
    )


@pytest.mark.parametrize(
    "name",
    [
        "Talkies_20990305T111000Z_e3494821-df91-4c8b-bb58-e0b05a9f8310.wav",
        "Talkies_19990305T111000Z_e3494821-df91-4c8b-bb58-e0b05a9f8310.wav",
        "Talkies_20260230T111000Z_e3494821-df91-4c8b-bb58-e0b05a9f8310.wav",
        "Talkies_20260305T251000Z_e3494821-df91-4c8b-bb58-e0b05a9f8310.wav",
        "Talkies_20260305T111000Z_3494821-df91-4c8b-bb58-e0b05a9f8310.wav",
        "Talkies_20260305T111000Z_e3494821-df91-4c8b-bb58-e0b05a9f8310.wav.exe",
        "My Talkies_20260305T111000Z_e3494821-df91-4c8b-bb58-e0b05a9f8310.wav",
        "Talkies_20260305T111000Z_e3494821-df91-4c8b-bb58-e0b05a9f8310.mp3",
    ],
)
def test_only_valid_native_phone_export_times_override_the_clock(name):
    assert files.phone_recording_time(name) is None


@pytest.mark.parametrize(
    "name",
    [
        "Talkies_20260305T111000Z_e3494821-df91-4c8b-bb58-e0b05a9f8310 copy.wav",
        "Talkies_20260305T111000Z_e3494821-df91-4c8b-bb58-e0b05a9f8310 (copy).wav",
        "Talkies_20260305T111000Z_e3494821-df91-4c8b-bb58-e0b05a9f8310-1.wav",
        "Talkies_20260305T111000Z_e3494821-df91-4c8b-bb58-e0b05a9f8310.WAV",
        "Talkies_20260305T111000Z_e3494821-df91-4c8b-bb58-e0b05a9f8310.m4a",
        "Copy of Talkies_20260305T111000Z_e3494821-df91-4c8b-bb58-e0b05a9f8310.wav",
    ],
)
def test_a_copied_or_converted_phone_recording_stays_private(talkies, name):
    from talkies.store import is_private

    done = finished(talkies, add(talkies, name))
    assert done["state"] == "done" and done["private"]
    assert is_private(talkies.store.get(done["transcript_id"]))
    other = finished(talkies, add(talkies, "Talkies_notes.wav"))
    assert not other["private"] and not is_private(talkies.store.get(other["transcript_id"]))


def test_phone_upload_prefers_valid_embedded_time(talkies, monkeypatch):
    from datetime import datetime

    decode = files.decode.to_wav
    made = datetime.fromisoformat("2026-03-05T11:00:00+00:00")

    def dated(source, target, **kwargs):
        kwargs["recorded"](made)
        return decode(source, target, **kwargs)

    monkeypatch.setattr(files.decode, "to_wav", dated)
    name = "Talkies_20260305T111000Z_e3494821-df91-4c8b-bb58-e0b05a9f8310.wav"
    done = finished(talkies, add(talkies, name))
    assert done["state"] == "done", done
    row = talkies.store.get(done["transcript_id"])
    assert datetime.fromisoformat(row["created_at"]) == made


def test_phone_clock_skew_cannot_make_the_recording_public(talkies):
    from talkies.store import is_private

    name = "Talkies_20990305T111000Z_e3494821-df91-4c8b-bb58-e0b05a9f8310.wav"
    done = finished(talkies, add(talkies, name))
    row = talkies.store.get(done["transcript_id"])
    assert is_private(row)
    assert not row["created_at"].startswith("2099")
