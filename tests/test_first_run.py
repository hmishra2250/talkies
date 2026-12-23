"""Whisper's first run happens as it loads, not once the user has let go of the key."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from talkies import transcriber
from talkies.config import TranscriptionConfig


class FakeWhisper:
    made: list[FakeWhisper] = []
    breaks_on: str | None = None

    def __init__(self, _source, *, device, **_options) -> None:
        self.device = device
        self.runs: list[tuple[float, bool]] = []
        self.finished = 0
        FakeWhisper.made.append(self)

    def transcribe(self, audio, *, vad_filter, **_options):
        self.runs.append((len(audio) / 16000, vad_filter))

        def segments():
            if self.device == FakeWhisper.breaks_on:
                raise RuntimeError("cuDNN failed to initialize")
            self.finished += 1  # the work is done as the segments are read
            yield SimpleNamespace(start=0.0, end=1.0, text=" you")

        return segments(), SimpleNamespace()


@pytest.fixture
def whisper(monkeypatch):
    import faster_whisper

    FakeWhisper.made, FakeWhisper.breaks_on = [], None
    monkeypatch.setattr(faster_whisper, "WhisperModel", FakeWhisper)
    monkeypatch.setattr(transcriber, "whisper_path", lambda *_args, **_options: "folder")
    return FakeWhisper


def test_a_gpu_is_ready_to_run_once_it_has_loaded(whisper) -> None:
    engine = transcriber.Transcriber(TranscriptionConfig(model="small.en", device="cuda"))
    engine.load()
    engine.load()
    [model] = whisper.made
    # Without the detector the silence reaches the model; with it, the detector itself loads.
    assert model.runs == [(1.0, False), (1.0, True)]
    assert model.finished == 2


def test_on_a_cpu_only_the_voice_detector_is_run(whisper) -> None:
    transcriber.Transcriber(TranscriptionConfig(model="small.en", device="cpu")).load()
    assert whisper.made[0].runs == [(1.0, True)]
    config = TranscriptionConfig(model="small.en", device="cpu", vad_filter=False)
    transcriber.Transcriber(config).load()
    assert whisper.made[1].runs == []


def test_a_gpu_that_loads_but_cannot_run_gives_way_before_a_dictation_needs_it(whisper) -> None:
    whisper.breaks_on = "cuda"
    engine = transcriber.Transcriber(TranscriptionConfig(model="small.en", device="cuda"))
    engine.load()
    assert engine.backend == "cpu/int8"
    assert [model.device for model in whisper.made] == ["cuda", "cpu"]


def test_a_gpu_that_cannot_run_is_reported_where_nothing_may_stand_in(whisper) -> None:
    whisper.breaks_on = "cuda"
    config = TranscriptionConfig(model="small.en", device="cuda")
    engine = transcriber.Transcriber(config, cpu_fallback=False)
    with pytest.raises(RuntimeError, match="cuDNN"):
        engine.load()
    assert not engine.loaded
