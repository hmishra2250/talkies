"""Speech engines behind one small interface.

The benchmark and the live service both describe a model as a ``ModelSpec`` and get an
``Engine`` from ``create_engine``. Engines never fall back silently: a CUDA failure is
raised to the caller, which decides whether to step down a tier (live service) or record
the failure (benchmark).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Protocol

FASTER_WHISPER = "faster-whisper"
SHERPA_ONNX = "sherpa-onnx"
ENGINES = {FASTER_WHISPER, SHERPA_ONNX}


@dataclass(frozen=True, slots=True)
class ModelSpec:
    model: str = "small.en"
    engine: str = FASTER_WHISPER
    device: str = "cpu"
    compute_type: str = "int8"
    beam_size: int = 1

    def __post_init__(self) -> None:
        if self.engine not in ENGINES:
            raise ValueError(f"Unknown speech engine: {self.engine}")
        if self.device not in {"cpu", "cuda"}:
            raise ValueError(f"Unknown device: {self.device}")

    @property
    def key(self) -> str:
        return f"{self.engine}:{self.model}@{self.device}/{self.compute_type}/beam{self.beam_size}"

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class DecodeOptions:
    language: str | None = "en"
    vad_filter: bool = True
    initial_prompt: str = ""
    offline: bool = True


class Engine(Protocol):
    spec: ModelSpec

    def load(self) -> None: ...

    def transcribe(self, audio_path: Path) -> tuple[str, dict[str, object]]: ...

    def unload(self) -> None: ...

    def provenance(self) -> dict[str, Any]: ...


def create_engine(spec: ModelSpec, options: DecodeOptions | None = None) -> Engine:
    options = options or DecodeOptions()
    if spec.engine == FASTER_WHISPER:
        from .faster_whisper_engine import FasterWhisperEngine

        return FasterWhisperEngine(spec, options)
    from .sherpa_engine import SherpaOnnxEngine

    return SherpaOnnxEngine(spec, options)


def is_out_of_memory(error: BaseException) -> bool:
    text = str(error).lower()
    return "out of memory" in text or "cuda_error_out_of_memory" in text
