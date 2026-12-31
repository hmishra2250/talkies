"""Passage bounds, physical channel selection and safe model failure handling."""

import json
import wave
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest
from test_service import service

from talkies import earlier_text, meeting_joins, meeting_review
from talkies.config import TranscriptionConfig


def _audio(path, *, rate=16000, sound=True):
    with wave.open(str(path), "wb") as f:
        f.setframerate(rate)
        f.setnchannels(2)
        f.setsampwidth(2)
        frames = np.zeros((16000, 2), dtype="<i2")
        if sound:
            frames[4000:8000:2] = [1234, -2345]
        f.writeframes(frames.tobytes())


@pytest.mark.parametrize(
    "side,level", [("them", -2345), ("mic", 1234), ("you", 1234), (None, -555.5)]
)
def test_clip_bounds_and_mix(tmp_path, side, level):
    path = tmp_path / "sound.wav"
    _audio(path)
    heard = meeting_review._samples(path, 0.25, 0.5, side)
    assert heard.shape == (4000,)
    assert heard.flags.c_contiguous and heard.dtype == np.float32
    assert np.all(heard[::2] * 32768 == level)
    assert not np.any(heard[1::2])


@pytest.mark.parametrize("start,end", [(-1, 1), (0, 0), (2, 1), (0, 25.01), (0, 1.1), (0, 0.00001)])
def test_only_real_bounded_windows(tmp_path, start, end):
    path = tmp_path / "sound.wav"
    _audio(path)
    with pytest.raises(ValueError):
        meeting_review._samples(path, start, end, "mic")


def test_no_silence_missing_files_or_symlinks(tmp_path):
    path = tmp_path / "sound.wav"
    _audio(path, sound=False)
    with pytest.raises(ValueError, match="no sound"):
        meeting_review._samples(path, 0, 1, "mic")
    _audio(path, rate=44100)
    with pytest.raises(ValueError, match="16 kHz"):
        meeting_review._samples(path, 0, 0.25, "mic")
    _audio(path)
    link = tmp_path / "link.wav"
    link.symlink_to(path)
    assert meeting_review._identity(link) is None
    with pytest.raises(ValueError, match="No recording"):
        meeting_review._samples(link, 0, 1, "mic")
    path.unlink()
    with pytest.raises(ValueError, match="No recording"):
        meeting_review._samples(path, 0, 1, "mic")


def test_no_online_engine_offered_even_for_punctuation():
    config = replace(TranscriptionConfig(), offline=False)
    options = meeting_review._models(config, True, 2, True)
    for index in (0, 2):
        assert not options[index]["available"]
        assert "offline" in options[index]["why"]


def _record(instance, path):
    _audio(path)
    lines = [
        {"speaker": "them", "heard": "mic", "start": 0, "end": 0.5, "text": "In May."},
        {"speaker": "them", "start": 0.5, "end": 1, "text": "We agree.", "attribution": "overlap"},
    ]
    number = instance.store.save(
        mode="meeting",
        status="saved",
        text="In May. We agree.",
        note_path=None,
        audio_path=path,
        metadata={"segments": lines},
    )
    shown = earlier_text.shown(instance.store.get(number))
    choice = {"do": "options", "index": 0, "shown": shown}
    options = meeting_review.review(instance, number, choice)
    return number, {**choice, "do": "suggest", "review": options["review"], "model": "current"}


def test_call_voice_heard_through_microphone_uses_mic_and_cannot_join_call(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    number, request = _record(instance, tmp_path / "test.wav")

    def listen(samples):
        assert max(samples) * 32768 == 1234 and min(samples) == 0
        return [(0, 0.5, "In June.")]

    engine = SimpleNamespace(transcribe_samples=listen)
    monkeypatch.setattr(instance, "_engine_for", lambda _: (engine, None))
    assert meeting_review.review(instance, number, request)["text"] == "In June."
    lines = earlier_text.metadata_of(instance.store.get(number))["segments"]
    lines[1].pop("attribution")
    assert not meeting_joins.candidates(lines, [1])
    lines[1]["heard"] = "mic"
    assert meeting_joins.candidates(lines, [1])


def test_all_call_naming_never_claims_the_overlap(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    number, _ = _record(instance, tmp_path / "test.wav")
    instance._name_voice("them", "Priya", number)
    first, mixed = json.loads(instance.store.get(number)["metadata_json"])["segments"]
    assert first["voice"] == "them-1"
    assert "voice" not in mixed and mixed["attribution"] == "overlap"


@pytest.mark.parametrize("how", ["changed", "failure", "repeat", "busy", "offline"])
def test_review_releases_model_and_never_applies_during_failure(tmp_path, monkeypatch, caplog, how):
    instance = service(tmp_path, monkeypatch)
    path = tmp_path / "test.wav"
    number, request = _record(instance, path)
    before = instance.store.get(number)

    def listen(samples):
        if how == "failure":
            raise OSError("text-and-path-must-stay-private")
        if how == "repeat":
            return [(0, 1, "hello " * 180)]
        assert how == "changed"
        _audio(path, sound=False)
        return [(0, 0.5, "In June.")]

    engine = SimpleNamespace(transcribe_samples=listen)
    monkeypatch.setattr(instance, "_engine_for", lambda _: (engine, None))
    if how == "busy":
        instance._finishing = True
    if how == "offline":
        instance.config.transcription.offline = False
    with pytest.raises(ValueError) as error:
        meeting_review.review(instance, number, request)
    if how == "failure":
        assert "OSError" in caplog.text
        assert "text-and-path-must-stay-private" not in str(error.value) + caplog.text
    assert number not in instance._retrying
    assert instance.store.get(number) == before
