from __future__ import annotations

import logging
import os
import shutil
from dataclasses import replace
from functools import cache
from pathlib import Path
from threading import Lock
from typing import Any

from . import chunks
from .config import TranscriptionConfig
from .text import collapse_repeats, is_hallucination

LOG = logging.getLogger(__name__)


WHISPER_FALLBACK = "small.en"
# transcription.language for "hear which language is spoken" (Settings, Language, Auto): Parakeet
# v3 among its 25 languages, Whisper among all of its own. An empty language stays what it was:
# any language, which only Whisper covers.
AUTO_LANGUAGE = "auto"
# The Whisper repositories pinned to the commit Talkies was tested with (see parakeet.REVISIONS);
# the others faster-whisper knows fetch their main branch.
WHISPER_REVISIONS: dict[str, str] = {
    "Systran/faster-whisper-small.en": "d1d751a5f8271d482d14ca55d9e2deeebbae577f",
    "Systran/faster-distil-whisper-large-v3": "c3058b475261292e64a0412df1d2681c06260fab",
    "mobiuslabsgmbh/faster-whisper-large-v3-turbo": "0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf",
}


def whisper_repo(name: str) -> str:
    from faster_whisper.utils import _MODELS

    return name if "/" in name else _MODELS.get(name, name)


def whisper_path(name: str, *, offline: bool = True) -> str:
    """The Whisper model's local folder, downloading it (at its pinned commit) unless
    ``offline``. Offline, a copy downloaded before the pin, from another commit, still loads."""

    from faster_whisper.utils import download_model

    if os.path.isdir(name):
        return name
    revision = WHISPER_REVISIONS.get(whisper_repo(name))
    if revision:
        try:
            return download_model(name, local_files_only=offline, revision=revision)
        except Exception:
            if not offline:
                raise
    return download_model(name, local_files_only=offline)


def whisper_stand_in(config: TranscriptionConfig) -> str:
    """The Whisper model used where Parakeet can't run: small.en for English, else small."""

    english = (config.language or "").lower().startswith("en")
    return WHISPER_FALLBACK if english else "small"


def whisper_language(language: str | None) -> str | None:
    """The language to hand Whisper: None for any (it hears which), else the code."""

    return None if not language or language == AUTO_LANGUAGE else language


def nvidia_gpu(config: TranscriptionConfig) -> bool:
    """Whisper would run on an NVIDIA GPU: asked for, or found with what it needs."""

    if config.device == "cuda":
        return True
    return config.device == "auto" and shutil.which("nvidia-smi") is not None and _cuda_runs()


@cache
def _cuda_runs() -> bool:
    """CTranslate2 sees a GPU and cuBLAS for CUDA 12 loads. With only the driver installed,
    Whisper would end up on the CPU, slower than Parakeet there. cuDNN is not asked for:
    Whisper small.en transcribed on an RTX laptop GPU (int8_float16) with no cuDNN installed,
    and a GPU that does fail when transcribing hands over to the CPU (``WhisperOnGpu``).
    Asked once: about 0.1 s."""

    try:
        import ctypes

        import ctranslate2

        if ctranslate2.get_cuda_device_count() < 1:
            return False
        ctypes.CDLL("libcublas.so.12")
    except (ImportError, OSError, RuntimeError):
        return False
    return True


def candidates(config: TranscriptionConfig) -> list[str]:
    """The models dictation may use for ``transcription.model``, best first.

    "auto" is Parakeet v3 for its 25 languages, then v2 (the default before v3, English only)
    for an install that has it, then Whisper. With an NVIDIA GPU, English goes to Whisper
    small.en first: measured on an RTX 4070 laptop against v3 int8 on the CPU (ONNX Runtime
    has no GPU there), it made as few mistakes on 36 dictations (9.8% against 9.9%, fillers
    left out) in half the time or less (0.17 s against 0.34 s for 5 s of speech, 1.1 s
    against 3.5 s for a minute). A Parakeet model by name has Whisper behind it.
    """

    from . import parakeet

    model = config.model
    whisper = whisper_stand_in(config)
    if model.startswith("whisper:"):
        return [model.removeprefix("whisper:")]
    if model != "auto":
        return [model, whisper] if parakeet.is_parakeet(model) else [model]
    hears = config.language == AUTO_LANGUAGE  # v3 hears which of its languages is spoken
    if not hears and not parakeet.speaks(parakeet.DEFAULT, config.language):
        return [whisper]  # a language Parakeet doesn't know, or any language
    names = [parakeet.DEFAULT]
    if parakeet.speaks(parakeet.PREVIOUS, config.language):
        names.append(parakeet.PREVIOUS)
    english = whisper == WHISPER_FALLBACK
    return [whisper, *names] if english and nvidia_gpu(config) else [*names, whisper]


def resolve_model(config: TranscriptionConfig, *, strict: bool = False) -> str:
    """The model to load for ``transcription.model``: the first of its candidates that is
    installed and downloaded, else the Whisper model that stands in (which may need fetching).
    A Whisper model by name is used as it is.

    With ``strict`` (a benchmark or comparison), a model asked for by name is that model or an
    error: nothing stands in, because the results would carry the name of a model that never
    ran. Offline it must already be downloaded; online, loading fetches it.
    """

    from . import parakeet

    names = candidates(config)
    if config.model != "auto" and not parakeet.is_parakeet(config.model):
        return names[0]  # Whisper by choice, even where Parakeet runs
    if strict and config.model != "auto":
        if not parakeet.runtime_installed():
            raise ModelUnavailableError(
                f"{config.model} cannot run here: its runtime is not installed"
            )
        if config.offline and not parakeet.available(config.model):
            raise ModelUnavailableError(
                f"{config.model} is not downloaded; run talkies download-model "
                f"{config.model}, or benchmark with --online to fetch it"
            )
        return config.model
    for name in names:
        here = parakeet.available(name) if parakeet.is_parakeet(name) else whisper_installed(name)
        if here:
            return name
    if config.model != "auto":
        LOG.warning("%s is not installed or downloaded; using Whisper", config.model)
    return whisper_stand_in(config)


def make_transcriber(
    config: TranscriptionConfig, *, fallback: bool = False, strict: bool = False
) -> Any:
    """A transcriber for the configured model: Parakeet or Whisper.

    With ``fallback``, a Parakeet that fails to load (Metal unavailable, a broken runtime)
    hands over to an installed Whisper, and a Whisper whose GPU fails hands over to the
    model chosen for the CPU (WhisperOnGpu). A model asked for by name, to compare or benchmark,
    goes without and with ``strict`` (see resolve_model), so its results are never another
    model's under its name.
    """

    from . import parakeet

    resolved = replace(config, model=resolve_model(config, strict=strict))
    if parakeet.is_parakeet(resolved.model):
        engine = parakeet.ParakeetTranscriber(resolved)
        if not fallback or strict:
            return engine
        return ParakeetOrWhisper(engine, replace(resolved, model=whisper_stand_in(config)))
    if fallback and not strict and Transcriber(resolved).preferred_backend()[0] == "cuda":
        gpu = Transcriber(resolved, cpu_fallback=False)
        return WhisperOnGpu(gpu, on_cpu(config))
    return Transcriber(resolved)


def whisper_installed(name: str) -> bool:
    """A Whisper model already downloaded, so it loads without the network."""

    try:
        from faster_whisper.utils import _MODELS
        from huggingface_hub import try_to_load_from_cache
    except ImportError:
        return False
    repo = _MODELS.get(name)
    if not repo:
        return False
    revision = WHISPER_REVISIONS.get(repo)
    if revision and isinstance(try_to_load_from_cache(repo, "model.bin", revision=revision), str):
        return True
    return isinstance(try_to_load_from_cache(repo, "model.bin"), str)


def snapshot_revision(path: str | Path | None) -> str | None:
    """The commit of a model folder in the Hugging Face cache, which keeps each download under
    snapshots/<commit>; None for a folder elsewhere, whose commit is not known."""

    if not path:
        return None
    folder = Path(path)
    return folder.name if folder.parent.name == "snapshots" else None


class ParakeetOrWhisper:
    """Parakeet, with Whisper standing in once Parakeet fails to load.

    resolve_model picks Parakeet before it has loaded, so a failure that only shows on loading
    is caught here; without it every dictation would retry the same failing load.
    """

    def __init__(self, parakeet: Any, whisper: TranscriptionConfig) -> None:
        self._engine = parakeet
        self._whisper = whisper
        self._lock = Lock()

    @property
    def engine(self) -> Any:
        return self._engine

    @property
    def config(self) -> Any:
        return self._engine.config

    @property
    def loaded(self) -> bool:
        return bool(self._engine.loaded)

    @property
    def backend(self) -> str:
        return str(self._engine.backend)

    def load(self) -> None:
        engine = self._engine
        try:
            engine.load()
            return
        except Exception:
            if isinstance(engine, Transcriber) or not whisper_installed(self._whisper.model):
                raise
            LOG.exception(
                "%s could not load; using Whisper %s instead",
                engine.config.model,
                self._whisper.model,
            )
        with self._lock:
            if self._engine is engine:
                self._engine = Transcriber(self._whisper)
                try:
                    engine.close()
                except Exception:  # noqa: BLE001 - only letting go of what never loaded
                    LOG.debug("Closing the failed Parakeet", exc_info=True)
        self._engine.load()

    def transcribe(self, audio_path: Path) -> tuple[str, dict[str, object]]:
        try:
            self.load()
        except Exception as exc:
            raise TranscriptionError(f"Transcription failed: {exc}") from exc
        return self._engine.transcribe(audio_path)

    def transcribe_samples(self, samples: Any) -> list[tuple[float, float, str]]:
        self.load()
        return self._engine.transcribe_samples(samples)

    def transcribe_words(self, samples: Any, *, careful: bool = False) -> list[tuple[Any, ...]]:
        """Parakeet's segments with word times; Whisper's, without, once it stands in."""

        self.load()
        words = getattr(self._engine, "transcribe_words", None)
        return (
            words(samples, careful=careful) if words else self._engine.transcribe_samples(samples)
        )

    def close(self) -> None:
        self._engine.close()


class WhisperOnGpu:
    """Whisper on an NVIDIA GPU, with the CPU's own choice taking over once the GPU fails.

    A GPU that fails to load the model, or fails at inference (cuDNN missing, out of memory),
    hands dictation to what resolve_model picks for the CPU: Parakeet when it is downloaded,
    which is faster there than Whisper, else Whisper on the CPU. It stays there until the
    transcriber is built again.
    """

    def __init__(self, whisper: Transcriber, cpu: TranscriptionConfig) -> None:
        self._gpu = whisper
        self._engine: Any = whisper
        self._cpu = cpu
        self._lock = Lock()

    @property
    def engine(self) -> Any:
        return self._engine

    @property
    def config(self) -> Any:
        return self._engine.config

    @property
    def loaded(self) -> bool:
        return bool(self._engine.loaded)

    @property
    def backend(self) -> str:
        return str(self._engine.backend)

    def load(self) -> None:
        self._run(lambda engine: engine.load())

    def transcribe(self, audio_path: Path) -> tuple[str, dict[str, object]]:
        return self._run(lambda engine: engine.transcribe(audio_path))

    def transcribe_samples(self, samples: Any) -> list[tuple[float, float, str]]:
        return self._run(lambda engine: engine.transcribe_samples(samples))

    @property
    def transcribe_words(self) -> Any:
        """Parakeet's segments with word times, once it has taken over. None while Whisper
        runs, as for a plain Whisper: a meeting then takes the segments without word times,
        and no careful second pass."""

        if getattr(self._engine, "transcribe_words", None) is None:
            return None
        return self._words

    def _words(self, samples: Any, *, careful: bool = False) -> list[tuple[Any, ...]]:
        return self._run(lambda engine: engine.transcribe_words(samples, careful=careful))

    def close(self) -> None:
        self._engine.close()

    def _run(self, call: Any) -> Any:
        engine = self._engine
        try:
            return call(engine)
        except Exception:
            if engine is not self._gpu:
                raise
            LOG.exception("The GPU failed; handing over to the CPU's choice of model")
        with self._lock:
            if self._engine is engine:
                self._engine = make_transcriber(self._cpu, fallback=True)
                try:
                    engine.close()
                except Exception:  # noqa: BLE001 - only letting go of the failed GPU model
                    LOG.debug("Closing the failed GPU model", exc_info=True)
        return call(self._engine)


# Whisper models worth offering to compare with, in order; others still work by name.
COMPARE_WHISPER = ("small.en", "small", "distil-large-v3", "large-v3-turbo", "medium.en")


def installed_models() -> list[str]:
    """Speech models that load without the network: Parakeet's, then Whisper's."""

    from . import parakeet

    names = [name for name in parakeet.MODELS if parakeet.available(name)]
    return names + [f"whisper:{name}" for name in COMPARE_WHISPER if whisper_installed(name)]


def whisper_device(config: TranscriptionConfig) -> str:
    """cpu | cuda: where Whisper loads for ``transcription.device`` ("auto": CUDA where there is
    an NVIDIA driver)."""

    if config.device == "auto":
        return "cuda" if shutil.which("nvidia-smi") else "cpu"
    return config.device


# Whisper's compute types by device (CTranslate2 has no 16-bit arithmetic on the CPU, and
# refuses to load with it there). "auto" is int8 on the CPU, int8_float16 on CUDA.
CPU_COMPUTE_TYPES = ("auto", "int8", "float32")
CUDA_COMPUTE_TYPES = ("auto", "int8", "int8_float16", "float16", "float32")


def on_cpu(config: TranscriptionConfig) -> TranscriptionConfig:
    """``config`` moved to the CPU, as a failed GPU hands over: a 16-bit compute type, which
    the CPU can't load, becomes Automatic (int8)."""

    compute = config.compute_type if config.compute_type in CPU_COMPUTE_TYPES else "auto"
    return replace(config, device="cpu", compute_type=compute)


def device_choices() -> list[str]:
    """Where Settings lets Whisper run here: "auto" alone without an NVIDIA driver (always so
    on a Mac, where Parakeet runs on the GPU with MLX and Whisper on the CPU), else "auto",
    the CPU, or CUDA."""

    return ["auto", "cpu", "cuda"] if shutil.which("nvidia-smi") else ["auto"]


def compute_type_choices(config: TranscriptionConfig) -> list[str]:
    """The compute types Whisper loads with on the device ``config`` has it run on."""

    cuda = whisper_device(config) == "cuda"
    return list(CUDA_COMPUTE_TYPES if cuda else CPU_COMPUTE_TYPES)


def cpu_threads(configured: int = 0) -> int:
    """Threads for CPU inference. CTranslate2 uses 4 by default; on a machine with more cores,
    up to 8 is faster (measured on a 10-core Apple Silicon Mac: 0.97 -> 0.86 s for 4 s of
    speech), and leaving two cores free keeps the rest of the computer responsive."""

    if configured > 0:
        return configured
    return max(4, min(8, (os.cpu_count() or 4) - 2))


class TranscriptionError(RuntimeError):
    pass


class ModelUnavailableError(TranscriptionError):
    """A model asked for by name that cannot run here, where nothing may stand in for it."""


class Transcriber:
    def __init__(self, config: TranscriptionConfig, *, cpu_fallback: bool = True) -> None:
        self.config = config
        # Off under WhisperOnGpu, which hands a GPU failure to the CPU's choice of model
        # (often Parakeet) instead of Whisper moving itself to the CPU.
        self._cpu_fallback = cpu_fallback
        self._model = None
        self._device = "cpu"
        self._compute_type = "int8"
        self._source: str | None = None
        self._lock = Lock()
        # One inference at a time: live meeting chunks and a retry may otherwise overlap.
        self._inference_lock = Lock()

    @property
    def loaded(self) -> bool:
        return self._model is not None

    @property
    def backend(self) -> str:
        return f"{self._device}/{self._compute_type}"

    def runtime_identity(self) -> dict[str, Any]:
        """What actually ran, for a benchmark to record: the device and compute type it loaded
        with (CUDA may have given way to the CPU) and the commit of the weights."""

        return {
            "runtime": "ctranslate2",
            "device": self._device,
            "precision": self._compute_type,
            "repository": whisper_repo(self.config.model),
            "revision": snapshot_revision(self._source),
        }

    def preferred_backend(self) -> tuple[str, str]:
        device = whisper_device(self.config)
        compute_type = self.config.compute_type
        if compute_type == "auto":
            compute_type = "int8_float16" if device == "cuda" else "int8"
        return device, compute_type

    def load(self) -> None:
        if self._model is not None:
            return
        with self._lock:
            if self._model is not None:
                return
            try:
                from faster_whisper import WhisperModel
            except ImportError as exc:
                raise TranscriptionError(
                    "faster-whisper is not installed; run the Talkies installer again"
                ) from exc
            device, compute_type = self.preferred_backend()
            # The folder, found (or fetched, when not offline) at the pinned commit.
            source = whisper_path(self.config.model, offline=self.config.offline)
            self._source = source
            try:
                self._model = WhisperModel(
                    source,
                    device=device,
                    compute_type=compute_type,
                    cpu_threads=cpu_threads(self.config.cpu_threads),
                    local_files_only=self.config.offline,
                )
                self._device, self._compute_type = device, compute_type
            except Exception:
                if device == "cpu" or not self._cpu_fallback:
                    raise
                LOG.exception("CUDA model load failed; falling back to CPU")
                self._model = WhisperModel(
                    source,
                    device="cpu",
                    compute_type="int8",
                    cpu_threads=cpu_threads(self.config.cpu_threads),
                    local_files_only=self.config.offline,
                )
                self._device, self._compute_type = "cpu", "int8"

    def transcribe(self, audio_path: Path) -> tuple[str, dict[str, object]]:
        self.load()
        assert self._model is not None
        try:
            return self._transcribe(audio_path)
        except Exception as exc:
            if self._device != "cuda" or not self._cpu_fallback:
                raise TranscriptionError(f"Transcription failed: {exc}") from exc
            LOG.exception("CUDA inference failed; retrying on CPU")
            self._model = None
            self.config = on_cpu(self.config)
            self.load()
            try:
                return self._transcribe(audio_path)
            except Exception as retry_exc:
                raise TranscriptionError(f"Transcription failed: {retry_exc}") from retry_exc

    def close(self) -> None:
        """Let go of the model, so its memory can be freed."""

        with self._inference_lock:
            self._model = None

    def transcribe_samples(self, samples: Any) -> list[tuple[float, float, str]]:
        """Transcribe mono float32 samples at 16 kHz into (start, end, text) segments.

        Used for live transcription while a meeting or note is still recording.
        """

        self.load()
        assert self._model is not None
        prepared = whisper_audio(samples, self.config.vad_filter)
        if prepared is None:  # silence throughout
            return []
        audio, parts = prepared
        with self._inference_lock:
            segments, _info = self._model.transcribe(
                audio,
                language=whisper_language(self.config.language),
                beam_size=self.config.beam_size,
                initial_prompt=self.config.initial_prompt or None,
                condition_on_previous_text=False,
                word_timestamps=False,
                vad_filter=False,
            )
            heard, _dropped = keep_heard(list(_restore(segments, parts)))
            return [
                (float(segment.start), float(segment.end), segment.text.strip())
                for segment in heard
            ]

    def _transcribe(self, audio_path: Path) -> tuple[str, dict[str, object]]:
        assert self._model is not None
        with self._inference_lock:
            return self._transcribe_locked(audio_path)

    def _transcribe_locked(self, audio_path: Path) -> tuple[str, dict[str, object]]:
        from faster_whisper.audio import decode_audio

        assert self._model is not None
        samples = decode_audio(str(audio_path), sampling_rate=chunks.SAMPLE_RATE)
        prepared = whisper_audio(samples, self.config.vad_filter)
        if prepared is None:  # silence throughout
            return "", {
                "language": self.config.language,
                "duration": round(len(samples) / chunks.SAMPLE_RATE, 2),
                "model": self.config.model,
                "backend": self.backend,
            }
        audio, parts = prepared
        segments, info = self._model.transcribe(
            audio,
            language=whisper_language(self.config.language),
            beam_size=self.config.beam_size,
            initial_prompt=self.config.initial_prompt or None,
            condition_on_previous_text=False,
            word_timestamps=False,
            # Not without_timestamps=True: it is faster, but on audio over 30 s Whisper then
            # skips ahead a whole window at a time and drops words (116 of 208 in a test minute).
            vad_filter=False,
        )
        heard, dropped = keep_heard(list(_restore(segments, parts)))
        text = " ".join(segment.text.strip() for segment in heard)
        metadata = {
            "language": getattr(info, "language", self.config.language),
            "language_probability": getattr(info, "language_probability", None),
            "duration": round(len(samples) / chunks.SAMPLE_RATE, 2)
            if parts
            else getattr(info, "duration", None),
            "model": self.config.model,
            "backend": self.backend,
        }
        if dropped:
            metadata["dropped"] = dropped
        return text.strip(), metadata


def whisper_audio(
    samples: Any, skip_silence: bool
) -> tuple[Any, list[dict[str, int]] | None] | None:
    """The audio to give Whisper, and where its parts come from (start and end in samples, for
    ``restore_speech_timestamps``) when silence was left out of it; None when it is all silence
    and ``skip_silence`` (``transcription.vad_filter``) is on.

    Only silence is left out, judged by loudness: stretches of 2 s or more where no quarter
    second rises above it. Whisper's own voice-detector filter left out whatever Silero didn't
    hear as speech, and Silero hears almost nothing in a whisper: on 16 whispered dictations it
    kept a median 8% of the audio, so Whisper transcribed next to nothing of them. The parts
    are joined, as that filter joined them, rather than marked with ``clip_timestamps``: with
    those Whisper still works out its features for the whole audio, about 60 MB a minute.
    """

    import numpy as np

    if not skip_silence:
        return samples, None
    spans = chunks.loud_spans(samples)
    if not spans:
        return None
    duration = len(samples) / chunks.SAMPLE_RATE
    if len(spans) == 1 and spans[0][0] <= 0.0 and spans[0][1] >= duration:
        return samples, None
    parts = [
        {
            "start": max(0, round(start * chunks.SAMPLE_RATE)),
            "end": min(len(samples), round(end * chunks.SAMPLE_RATE)),
        }
        for start, end in spans
    ]
    audio = np.concatenate([samples[part["start"] : part["end"]] for part in parts])
    return audio, parts


def _restore(segments: Any, parts: list[dict[str, int]] | None) -> Any:
    """Whisper's segments timed in the whole audio again, when silence was left out of it: a
    segment that starts where two parts were joined starts in the second."""

    if not parts:
        yield from segments
        return
    rate = chunks.SAMPLE_RATE
    ends, silence, total, previous = [], [], 0, 0
    for part in parts:
        total += part["start"] - previous
        previous = part["end"]
        ends.append((part["end"] - total) / rate)
        silence.append(total / rate)

    def restored(time: float, end: bool) -> float:
        # Times are in hundredths: within half of one of a join is at the join.
        index = next(
            (
                k
                for k, last in enumerate(ends)
                if time < last - 0.005 or (end and time <= last + 0.005)
            ),
            len(ends) - 1,
        )
        return round(time + silence[index], 2)

    for segment in segments:
        segment.start = restored(float(segment.start), False)
        segment.end = max(segment.start, restored(float(segment.end), True))
        yield segment


def keep_heard(segments: list[Any]) -> tuple[list[Any], list[str]]:
    """The segments Whisper heard, and the text of those it made up (credits from silence,
    sound tags, punctuation alone, the same line looping)."""

    heard = []
    dropped = []
    for segment in segments:
        text = segment.text.strip()
        if not text:
            continue
        if is_hallucination(
            text,
            no_speech_prob=float(getattr(segment, "no_speech_prob", 0.0) or 0.0),
            avg_logprob=float(getattr(segment, "avg_logprob", 0.0) or 0.0),
        ):
            dropped.append(text)
        else:
            heard.append(segment)
    keep = set(collapse_repeats([segment.text for segment in heard]))
    dropped += [segment.text.strip() for index, segment in enumerate(heard) if index not in keep]
    heard = [segment for index, segment in enumerate(heard) if index in keep]
    if dropped:
        LOG.info("Dropped %d segment(s) Whisper made up", len(dropped))
    return heard, dropped
