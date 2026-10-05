from __future__ import annotations

import gc
from pathlib import Path
from typing import Any

from . import DecodeOptions, ModelSpec
from .provenance import file_sha256, package_version


class FasterWhisperEngine:
    def __init__(self, spec: ModelSpec, options: DecodeOptions) -> None:
        self.spec = spec
        self.options = options
        self._model: Any = None
        self._model_dir: Path | None = None

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def load(self) -> None:
        if self._model is not None:
            return
        from faster_whisper import WhisperModel
        from faster_whisper.utils import download_model

        self._model_dir = Path(
            download_model(self.spec.model, local_files_only=self.options.offline)
        )
        self._model = WhisperModel(
            str(self._model_dir),
            device=self.spec.device,
            compute_type=self.spec.compute_type,
        )

    def transcribe(self, audio_path: Path) -> tuple[str, dict[str, object]]:
        self.load()
        segments, info = self._model.transcribe(
            str(audio_path),
            language=self.options.language or None,
            beam_size=self.spec.beam_size,
            vad_filter=self.options.vad_filter,
            initial_prompt=self.options.initial_prompt or None,
            condition_on_previous_text=False,
            word_timestamps=False,
        )
        text = " ".join(segment.text.strip() for segment in segments if segment.text.strip())
        return text.strip(), {
            "language": getattr(info, "language", self.options.language),
            "language_probability": getattr(info, "language_probability", None),
            "duration": getattr(info, "duration", None),
            "model": self.spec.model,
            "engine": self.spec.engine,
            "backend": f"{self.spec.device}/{self.spec.compute_type}",
        }

    def unload(self) -> None:
        self._model = None
        gc.collect()

    def provenance(self) -> dict[str, Any]:
        from faster_whisper.utils import _MODELS

        directory = self._model_dir
        weights = directory / "model.bin" if directory else None
        return {
            "engine": self.spec.engine,
            "engine_version": package_version("faster-whisper"),
            "runtime_version": package_version("ctranslate2"),
            "model": self.spec.model,
            "repository": _MODELS.get(self.spec.model, self.spec.model),
            # Hugging Face snapshots live in .../snapshots/<commit>/.
            "revision": directory.name if directory and directory.parent.name == "snapshots"
            else None,
            "weights_sha256": file_sha256(weights) if weights and weights.is_file() else None,
        }
