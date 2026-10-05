from pathlib import Path

import pytest

from talkies import transcriber as module
from talkies.config import TranscriptionConfig
from talkies.engines import ModelSpec
from talkies.transcriber import Transcriber, TranscriptionError


class FakeEngine:
    loads: list[str] = []
    broken: dict[str, str] = {}

    def __init__(self, spec, _options) -> None:
        self.spec = spec
        self.loaded = False

    def load(self) -> None:
        FakeEngine.loads.append(self.spec.key)
        self.loaded = True

    def transcribe(self, _path: Path):
        error = FakeEngine.broken.get(self.spec.key)
        if error:
            raise RuntimeError(error)
        return f"text from {self.spec.model}", {"model": self.spec.model}

    def unload(self) -> None:
        self.loaded = False


@pytest.fixture(autouse=True)
def fake_engines(monkeypatch):
    FakeEngine.loads, FakeEngine.broken = [], {}
    monkeypatch.setattr(module, "create_engine", FakeEngine)
    monkeypatch.setattr(module.shutil, "which", lambda _name: "/usr/bin/nvidia-smi")


def test_fixed_profile_retries_cuda_failure_on_cpu_for_ten_minutes(monkeypatch) -> None:
    transcriber = Transcriber(TranscriptionConfig(model="small.en"))
    cuda = transcriber.default_spec()
    assert cuda.device == "cuda" and cuda.compute_type == "int8_float16"
    FakeEngine.broken[cuda.key] = "CUDA failed with error out of memory"

    text, metadata = transcriber.transcribe(Path("clip.wav"))
    assert text == "text from small.en"
    assert transcriber.spec.device == "cpu"
    assert "fallback_from" in metadata
    assert transcriber.config.device == "auto"  # the setting is never rewritten
    assert transcriber.default_spec().device == "cpu"
    later = module.time.monotonic() + module.CUDA_RETRY_SECONDS + 1
    assert transcriber.default_spec(now=later).device == "cuda"


def test_spec_chain_records_out_of_memory_and_uses_next_spec() -> None:
    transcriber = Transcriber(TranscriptionConfig())
    best = ModelSpec("large-v3-turbo", device="cuda", compute_type="int8_float16")
    cheaper = ModelSpec("small.en", device="cuda", compute_type="int8_float16")
    FakeEngine.broken[best.key] = "CUDA failed with error out of memory"

    text, metadata = transcriber.transcribe(Path("clip.wav"), specs=[best, cheaper])
    assert text == "text from small.en"
    assert [failure.out_of_memory for failure in transcriber.failures] == [True]
    assert transcriber.failures[0].spec == best
    assert metadata["fallback_from"]


def test_spec_chain_raises_when_every_spec_fails() -> None:
    transcriber = Transcriber(TranscriptionConfig())
    only = ModelSpec("small.en")
    FakeEngine.broken[only.key] = "decoder exploded"
    with pytest.raises(TranscriptionError, match="decoder exploded"):
        transcriber.transcribe(Path("clip.wav"), specs=[only])
    assert transcriber.failures[0].out_of_memory is False


def test_loading_the_same_spec_twice_reuses_the_engine() -> None:
    transcriber = Transcriber(TranscriptionConfig())
    spec = ModelSpec("base.en")
    transcriber.load(spec)
    transcriber.load(spec)
    assert FakeEngine.loads == [spec.key]
