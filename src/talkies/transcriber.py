from __future__ import annotations

import logging
import shutil
import time
from pathlib import Path
from threading import RLock

from .config import TranscriptionConfig
from .engines import DecodeOptions, Engine, ModelSpec, create_engine, is_out_of_memory

LOG = logging.getLogger(__name__)
# After a CUDA failure the fixed profile uses the CPU for this long, then tries CUDA again.
CUDA_RETRY_SECONDS = 600.0


class TranscriptionError(RuntimeError):
    pass


class AttemptFailed(RuntimeError):
    """One model in a fallback chain failed; ``out_of_memory`` says whether it was VRAM."""

    def __init__(self, spec: ModelSpec, error: BaseException) -> None:
        super().__init__(f"{spec.key}: {error}")
        self.spec = spec
        self.out_of_memory = is_out_of_memory(error)


class Transcriber:
    def __init__(self, config: TranscriptionConfig) -> None:
        self.config = config
        self._engine: Engine | None = None
        self._lock = RLock()
        self._cuda_blocked_until = 0.0
        self.failures: list[AttemptFailed] = []

    @property
    def loaded(self) -> bool:
        return self._engine is not None and getattr(self._engine, "loaded", True)

    @property
    def spec(self) -> ModelSpec | None:
        return self._engine.spec if self._engine else None

    @property
    def backend(self) -> str:
        spec = self.spec or self.default_spec()
        return f"{spec.device}/{spec.compute_type}"

    def default_spec(self, *, now: float | None = None) -> ModelSpec:
        """The model the ``fixed`` profile runs, from the [transcription] settings."""

        device = self.config.device
        if device == "auto":
            device = "cuda" if shutil.which("nvidia-smi") else "cpu"
        current = now if now is not None else time.monotonic()
        if device == "cuda" and current < self._cuda_blocked_until:
            device = "cpu"
        compute_type = self.config.compute_type
        if compute_type == "auto" or (device == "cpu" and "float16" in compute_type):
            compute_type = "int8_float16" if device == "cuda" else "int8"
        return ModelSpec(
            model=self.config.model,
            device=device,
            compute_type=compute_type,
            beam_size=self.config.beam_size,
        )

    def options(self) -> DecodeOptions:
        return DecodeOptions(
            language=self.config.language,
            vad_filter=self.config.vad_filter,
            initial_prompt=self.config.initial_prompt,
            offline=self.config.offline,
        )

    def load(self, spec: ModelSpec | None = None, *, cpu_fallback: bool = True) -> None:
        with self._lock:
            spec = spec or (self._engine.spec if self._engine else self.default_spec())
            if self._engine is not None and self._engine.spec == spec:
                return
            self.unload()
            try:
                engine = create_engine(spec, self.options())
                engine.load()
            except ImportError as exc:
                raise TranscriptionError(
                    "faster-whisper is not installed; run the Talkies installer again"
                ) from exc
            except Exception as exc:
                if spec.device != "cuda" or not cpu_fallback:
                    raise
                # Fixed profile: keep today's behaviour of running on CPU when CUDA fails,
                # but only for a while instead of until the daemon restarts.
                LOG.exception("CUDA model load failed; using CPU for %ss", CUDA_RETRY_SECONDS)
                self._cuda_blocked_until = time.monotonic() + CUDA_RETRY_SECONDS
                self.failures.append(AttemptFailed(spec, exc))
                engine = create_engine(self.default_spec(), self.options())
                engine.load()
            self._engine = engine

    def unload(self) -> None:
        with self._lock:
            if self._engine is not None:
                self._engine.unload()
                self._engine = None

    def transcribe(
        self, audio_path: Path, specs: list[ModelSpec] | None = None
    ) -> tuple[str, dict[str, object]]:
        """Transcribe with the first spec that works.

        Without ``specs`` this is the fixed profile: the configured model, retried once on
        CPU if CUDA fails. With ``specs`` (automatic profiles) each spec is tried in order
        and every failure is kept in ``self.failures`` for the caller to act on.
        """

        with self._lock:
            self.failures = []
            chain = specs or [self.default_spec()]
            if not specs and chain[0].device == "cuda":
                chain = [chain[0], ModelSpec(chain[0].model, beam_size=chain[0].beam_size)]
            last_error: BaseException | None = None
            for index, spec in enumerate(chain):
                try:
                    self.load(spec, cpu_fallback=False)
                    assert self._engine is not None
                    text, metadata = self._engine.transcribe(audio_path)
                except Exception as exc:
                    last_error = exc
                    self.failures.append(AttemptFailed(spec, exc))
                    if index + 1 < len(chain):
                        LOG.exception("%s failed; trying %s", spec.key, chain[index + 1].key)
                    self.unload()
                    if not specs and spec.device == "cuda":
                        self._cuda_blocked_until = time.monotonic() + CUDA_RETRY_SECONDS
                    continue
                if self.failures:
                    metadata["fallback_from"] = [str(item) for item in self.failures]
                return text, metadata
            raise TranscriptionError(f"Transcription failed: {last_error}") from last_error
