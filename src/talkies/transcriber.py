from __future__ import annotations

import logging
import os
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import replace
from functools import cache
from pathlib import Path
from threading import Lock
from typing import Any

from . import chunks, outbound
from .config import TranscriptionConfig
from .text import collapse_repeats, is_hallucination

LOG = logging.getLogger(__name__)


WHISPER_FALLBACK = "small.en"
# The Whisper that mishears least, for an NVIDIA GPU with room for it: it takes 1.4 GB there, and
# the screen and other programs need theirs. On a CPU it is far too slow to wait for.
ACCURATE_WHISPER = "large-v3-turbo"
ACCURATE_NEEDS = 6000  # MB of memory, on the GPU in all
# transcription.language for "hear which language is spoken" (Settings, Speech, Language): Parakeet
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
    with outbound.download(f"the speech model Whisper {name}", offline=offline):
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


def room_for_accurate() -> bool:
    """Whether the GPU is one that ACCURATE_WHISPER fits on, beside everything else."""

    return _gpu_memory() >= ACCURATE_NEEDS


@cache
def _gpu_memory() -> int:
    """The memory of the first NVIDIA GPU, in MB; 0 when it can't be told. Asked once."""

    try:
        asked = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )
        return int(asked.stdout.split()[0])
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return 0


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
    against 3.5 s for a minute). Where the GPU has room for it, large-v3-turbo comes before that:
    in a comparison on real dictations, transcribed in pieces as they are while someone speaks,
    it misheard clearly fewer words (counted against other models' transcripts, not a person's).
    It takes a little longer for a few seconds of speech, and no longer for twenty. A Parakeet or
    Qwen3-ASR model by name has Whisper behind it.

    "auto" never picks Qwen3-ASR: it is chosen by name (Settings suggests it for Hindi).

    Nor a Cohere model, but for Nano in English on a new install on a Mac (nano.automatic). Like
    one chosen by name, it has Parakeet v3 then Whisper behind it. English is supported by every
    variant, and native Nano's seven additional languages require an explicit beta opt-in. Other
    languages use Auto.
    """

    from . import nano, parakeet, qwen

    model = config.model
    whisper = whisper_stand_in(config)
    if model.startswith("whisper:"):
        return [model.removeprefix("whisper:")]
    if nano.is_nano(model):
        if not nano.speaks(
            config.language, config.model, native_language_beta=config.native_language_beta
        ):
            return candidates(replace(config, model="auto"))
        return [model, parakeet.DEFAULT, whisper]
    if nano.automatic(config):
        return [nano.AUTOMATIC, parakeet.DEFAULT, whisper]
    if model != "auto":
        return [model, whisper] if parakeet.is_parakeet(model) or qwen.is_qwen(model) else [model]
    hears = config.language == AUTO_LANGUAGE  # v3 hears which of its languages is spoken
    if not hears and not parakeet.speaks(parakeet.DEFAULT, config.language):
        return [whisper]  # a language Parakeet doesn't know, or any language
    names = [parakeet.DEFAULT]
    if parakeet.speaks(parakeet.PREVIOUS, config.language):
        names.append(parakeet.PREVIOUS)
    if whisper != WHISPER_FALLBACK or not nvidia_gpu(config):
        return [*names, whisper]
    accurate = [ACCURATE_WHISPER] if room_for_accurate() else []
    return [*accurate, whisper, *names]


def resolve_model(config: TranscriptionConfig, *, strict: bool = False) -> str:
    """The model to load for ``transcription.model``: the first of its candidates that is
    installed and downloaded, else the Whisper model that stands in (which may need fetching).
    A Whisper model by name is used as it is.

    With ``strict`` (a benchmark or comparison), a model asked for by name is that model or an
    error: nothing stands in, because the results would carry the name of a model that never
    ran. Offline it must already be downloaded; online, loading fetches it.
    """

    from . import nano, parakeet, qwen

    names = candidates(config)
    if config.model != "auto" and not (
        parakeet.is_parakeet(config.model)
        or qwen.is_qwen(config.model)
        or nano.is_nano(config.model)
    ):
        return names[0]  # Whisper by choice, even where Parakeet runs
    if strict and nano.is_nano(config.model):
        if not nano.speaks(
            config.language, config.model, native_language_beta=config.native_language_beta
        ):
            if config.model == nano.NATIVE:
                raise ModelUnavailableError(
                    f"Unsupported Native Nano language ({config.language or 'any'}). "
                    "Choose English or explicitly enable a supported beta language."
                )
            raise ModelUnavailableError(f"{config.model} is used for English only")
        runtime = nano.runtime_for(config.model)
        if reason := runtime.unsupported():
            raise ModelUnavailableError(f"{config.model} cannot run here: {reason}")
        if not runtime.runtime_installed():
            raise ModelUnavailableError(
                f"{config.model} cannot run here: its runtime is not installed; run "
                f"talkies download-model {config.model}"
            )
        if not nano.weights_here(config.model):
            raise ModelUnavailableError(
                f"{config.model} is not downloaded; run talkies download-model {config.model}"
            )
        return config.model
    if strict and qwen.is_qwen(config.model):
        if reason := qwen.unsupported():
            raise ModelUnavailableError(f"{config.model} cannot run here: {reason}")
        if not qwen.runtime_installed():
            raise ModelUnavailableError(
                f"{config.model} cannot run here: its runtime is not installed; run "
                f"talkies download-model {config.model}"
            )
        if config.offline and not qwen.weights_here():
            raise ModelUnavailableError(
                f"{config.model} is not downloaded; run talkies download-model {config.model}"
            )
        return config.model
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
        if model_available(name):
            if nano.is_nano(config.model) and name != config.model:
                _nano_not_used(config, name)
            return name
    if nano.is_nano(config.model):
        _nano_not_used(config, whisper_stand_in(config))
    if config.model != "auto":
        LOG.warning("%s is not installed or downloaded; using Whisper", config.model)
    return whisper_stand_in(config)


_NANO_LOGGED: set[tuple[str, str]] = set()


def _nano_not_used(config: TranscriptionConfig, instead: str) -> None:
    """Say once (per reason) why Nano, chosen by name, isn't what dictation uses."""

    from . import nano

    if not nano.speaks(
        config.language, config.model, native_language_beta=config.native_language_beta
    ):
        reason = (
            "this language is not enabled for it "
            f"({config.language or 'any'}; native language beta "
            f"{'on' if config.native_language_beta else 'off'})"
        )
    else:
        reason = nano.why_unavailable(config.model) or "it isn't available"
    if (reason, instead) not in _NANO_LOGGED:
        _NANO_LOGGED.add((reason, instead))
        LOG.warning("%s isn't used: %s; using %s", config.model, reason, instead)


def model_available(name: str) -> bool:
    """Installed and downloaded, so it loads without the network."""

    from . import nano, parakeet, qwen

    if parakeet.is_parakeet(name):
        return parakeet.available(name)
    if qwen.is_qwen(name):
        return qwen.available(name)
    if nano.is_nano(name):
        return nano.available(name)
    return whisper_installed(name)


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

    from . import nano, parakeet, qwen

    if config.local_model and config.model.removeprefix("whisper:") == config.local_model:
        config = replace(config, offline=True)
    resolved = replace(config, model=resolve_model(config, strict=strict))
    if nano.is_nano(resolved.model):
        engine = nano.NanoTranscriber(resolved)
        if not fallback or strict:
            return engine
        # Nano failing to load hands over to Parakeet v3, then Whisper.
        return ParakeetOrWhisper(
            engine,
            replace(resolved, model=whisper_stand_in(config)),
            stand_in=replace(resolved, model=parakeet.DEFAULT),
        )
    if parakeet.is_parakeet(resolved.model) or qwen.is_qwen(resolved.model):
        engine = (
            qwen.QwenTranscriber(resolved)
            if qwen.is_qwen(resolved.model)
            else parakeet.ParakeetTranscriber(resolved)
        )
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

    def here(revision: str | None) -> bool:
        # The tokenizer too: without it faster-whisper would fetch one as it loads, even
        # offline (see whisper_tokenizer).
        return all(
            isinstance(try_to_load_from_cache(repo, name, revision=revision), str)
            for name in ("model.bin", "tokenizer.json")
        )

    revision = WHISPER_REVISIONS.get(repo)
    return bool(revision and here(revision)) or here(None)


def whisper_tokenizer(folder: str, *, offline: bool) -> None:
    """Refuse, offline, a Whisper folder without its tokenizer: faster-whisper would fetch one
    from the Hugging Face Hub as it loads, whatever ``local_files_only`` says."""

    if offline and os.path.isdir(folder) and not os.path.isfile(f"{folder}/tokenizer.json"):
        raise TranscriptionError(
            f"The Whisper model in {folder} has no tokenizer.json. Download it again, or add the "
            "file: Talkies doesn’t go online to transcribe"
        )


def snapshot_revision(path: str | Path | None) -> str | None:
    """The commit of a model folder in the Hugging Face cache, which keeps each download under
    snapshots/<commit>; None for a folder elsewhere, whose commit is not known."""

    if not path:
        return None
    folder = Path(path)
    return folder.name if folder.parent.name == "snapshots" else None


class ParakeetOrWhisper:
    """Parakeet (or Qwen3-ASR), with Whisper standing in once it fails to load.

    resolve_model picks Parakeet before it has loaded, so a failure that only shows on loading
    is caught here; without it every dictation would retry the same failing load.

    ``stand_in`` (Parakeet v3, behind the experimental Nano) comes first when it is downloaded:
    the engine failing to load hands over to it, and it failing too to Whisper.
    """

    def __init__(
        self,
        parakeet: Any,
        whisper: TranscriptionConfig,
        *,
        stand_in: TranscriptionConfig | None = None,
    ) -> None:
        self._engine = parakeet
        self._whisper = whisper
        self._stand_in = stand_in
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
        stand_in = None
        try:
            engine.load()
            return
        except Exception:
            if self._stand_in is not None and model_available(self._stand_in.model):
                stand_in = self._stand_in
            elif isinstance(engine, Transcriber) or not whisper_installed(self._whisper.model):
                raise
            LOG.exception(
                "%s could not load; using %s instead",
                engine.config.model,
                stand_in.model if stand_in else f"Whisper {self._whisper.model}",
            )
        with self._lock:
            if self._engine is engine:
                if stand_in is not None:
                    from . import parakeet

                    self._engine = parakeet.ParakeetTranscriber(stand_in)
                    self._stand_in = None  # should it fail too: Whisper
                else:
                    self._engine = Transcriber(self._whisper)
                try:
                    engine.close()
                except Exception:  # noqa: BLE001 - only letting go of what never loaded
                    LOG.debug("Closing the failed Parakeet", exc_info=True)
        if stand_in is not None:
            self.load()  # v3, then Whisper should it fail too
            return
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

    def reset_stats(self) -> None:
        """The engine's counts start afresh for a dictation (Nano keeps some; others none)."""

        reset = getattr(self._engine, "reset_stats", None)
        if reset is not None:
            reset()

    def take_stats(self) -> dict[str, Any] | None:
        """What the engine counted since reset_stats; None from an engine that counts none."""

        take = getattr(self._engine, "take_stats", None)
        return take() if take is not None else None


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

    def in_language(self, language: str) -> Any:
        """See the function: the model that took over, if one did, may not be told a language."""

        return InLanguage(self, language, self._run)

    def spoken_language(self, samples: Any) -> tuple[str, float] | None:
        """As Transcriber's; None once a model that hears it for itself has taken over."""

        return self._run(lambda engine: spoken_language(engine, samples))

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
    """Speech models that load without the network: Parakeet's, Qwen3-ASR, Nano (experimental),
    then Whisper's."""

    from . import nano, parakeet, qwen

    names = [name for name in parakeet.MODELS if parakeet.available(name)]
    if qwen.available():
        names.append(qwen.MODEL)
    names.extend(name for name in nano.MODELS if nano.available(name))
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


SAMPLE_RATE = 16000
_Lines = list[tuple[float, float, str]]


def _recover_sparse(samples: Any, lines: _Lines, retry: Callable[[Any], _Lines]) -> _Lines:
    """Whisper can timestamp a handful of words as a full 30 s decoder window.

    Keep the first pass unless the detector confirms sustained speech and an independent
    decode continues the original phrase. Decode each retained interval separately so a long
    pause doesn't shift later words into a different window. Never retry a retry.
    """

    from faster_whisper.vad import get_speech_timestamps

    # Bound inference even for an hours-long file full of suspicious timestamps.
    budget = min(8, 1 + len(samples) // (120 * SAMPLE_RATE))
    fixed = []
    for i, line in enumerate(lines):
        start, end, text = line
        words = text.split()
        fixed.append(line)
        if (
            not budget
            or len(words) < 2
            or end - start < max(12, 2 * len(words))
            or end - start > 90
            or (i and lines[i - 1][1] > start)
            or (i + 1 < len(lines) and lines[i + 1][0] < end)
        ):
            continue
        part = samples[round(start * SAMPLE_RATE) : round(end * SAMPLE_RATE)]
        phase = "speech detection"
        try:
            spans = get_speech_timestamps(part)
            speech = sum(s["end"] - s["start"] for s in spans) / SAMPLE_RATE
            if len(spans) > budget or speech < max(8, 2 * len(words)):
                continue
            budget -= len(spans)
            phase = "recognition"
            found = []
            for span in spans:
                first, last = span["start"], span["end"]
                offset = start + first / SAMPLE_RATE
                for a, b, phrase in retry(part[first:last]):
                    found.append((offset + a, min(end, offset + b), phrase))
        except Exception as exc:  # preserve the first pass without logging private text
            LOG.warning("Whisper retry failed during %s (%s)", phase, type(exc).__name__)
            continue
        new = " ".join(t for _, _, t in found).split()
        if (
            len(new) >= len(words) + 4
            and [w.casefold() for w in new[: len(words)]] == [w.casefold() for w in words]
            and not is_hallucination(" ".join(new[len(words) :]), retry=True)
            and all(
                a[1] <= b[0] and a[2].casefold() != b[2].casefold()
                for a, b in zip(found, found[1:], strict=False)
            )
        ):
            fixed[-1:] = found
    return fixed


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
            source, offline = outbound.or_here(
                lambda offline: whisper_path(self.config.model, offline=offline),
                self.config.offline,
            )
            self._source = source
            whisper_tokenizer(source, offline=offline)
            try:
                model = WhisperModel(
                    source,
                    device=device,
                    compute_type=compute_type,
                    cpu_threads=cpu_threads(self.config.cpu_threads),
                    local_files_only=offline,
                )
                self._first_run(model, device)
                self._model, self._device, self._compute_type = model, device, compute_type
            except Exception:
                if device == "cpu" or not self._cpu_fallback:
                    raise
                LOG.exception("CUDA model load failed; falling back to CPU")
                self._model = WhisperModel(
                    source,
                    device="cpu",
                    compute_type="int8",
                    cpu_threads=cpu_threads(self.config.cpu_threads),
                    local_files_only=offline,
                )
                self._device, self._compute_type = "cpu", "int8"

    def _first_run(self, model: Any, device: str) -> None:
        """Transcribe a second of silence, as Parakeet does on loading. The first run is slow
        (a GPU sets its kernels up, the voice detector loads): better while the user is still
        speaking than once they let go. A GPU that loads the model but can't run it (no cuDNN)
        fails here, in time for the CPU to take over."""

        import numpy as np

        # With the detector on, no silence is transcribed (with the language on automatic, the
        # encoder still runs once, to say which it is). On a CPU the model's own first run is no
        # slower than the next, and would only make loading longer.
        runs = [False] if device == "cuda" else []
        for detector in [*runs, *([True] if self.config.vad_filter else [])]:
            segments, _info = model.transcribe(
                np.zeros(SAMPLE_RATE, dtype=np.float32),
                language=whisper_language(self.config.language),
                beam_size=self.config.beam_size,
                vad_filter=detector,
            )
            for _segment in segments:
                pass

    def in_language(self, language: str) -> Any:
        return InLanguage(self, language)

    def transcribe(
        self, audio_path: Path, *, language: str | None = None
    ) -> tuple[str, dict[str, object]]:
        """``language``: this recording's, in place of the one in Settings."""

        self.load()
        assert self._model is not None
        asked = (audio_path, language) if language else (audio_path,)
        try:
            return self._transcribe(*asked)
        except Exception as exc:
            if self._device != "cuda" or not self._cpu_fallback:
                raise TranscriptionError(f"Transcription failed: {exc}") from exc
            LOG.exception("CUDA inference failed; retrying on CPU")
            self._model = None
            self.config = on_cpu(self.config)
            self.load()
            try:
                return self._transcribe(*asked)
            except Exception as retry_exc:
                raise TranscriptionError(f"Transcription failed: {retry_exc}") from retry_exc

    def close(self) -> None:
        """Let go of the model, so its memory can be freed."""

        with self._inference_lock:
            self._model = None

    def transcribe_samples(
        self, samples: Any, *, language: str | None = None
    ) -> list[tuple[float, float, str]]:
        """Transcribe a 16 kHz mono chunk, or a complete file from the CLI."""

        self.load()
        assert self._model is not None
        with self._inference_lock:
            spoken = whisper_language(language or self.config.language)

            def decode(audio: Any, *, detect: bool) -> _Lines:
                segments, _info = self._model.transcribe(
                    audio,
                    language=spoken,
                    beam_size=self.config.beam_size,
                    vad_filter=detect,
                    initial_prompt=self.config.initial_prompt or None,
                    condition_on_previous_text=False,
                    word_timestamps=False,
                )
                heard, _dropped = keep_heard(list(segments))
                duration = len(audio) / SAMPLE_RATE
                return [
                    (*chunks.within_audio(float(s.start), float(s.end), duration), s.text.strip())
                    for s in heard
                ]

            lines = decode(samples, detect=self.config.vad_filter)
            # English word density is not a safe assumption for other languages. Skip
            # short inputs including the live chunks and provisional captions.
            if spoken == "en" and self.config.vad_filter and len(samples) > 30 * SAMPLE_RATE:
                # The retry already runs on each Silero-confirmed slice individually.
                return _recover_sparse(samples, lines, lambda part: decode(part, detect=False))
            return lines

    def spoken_language(self, samples: Any) -> tuple[str, float] | None:
        """Which language is spoken in ``samples``, and how sure the model is of it (0 to 1): "" if
        no speech is heard. None if that is no question: Settings name one, or it knows only one.

        For a recording given to it in pieces, which each would be heard in a language of their
        own (model_turns.one_language). Given one whole, it hears it from the first 30 seconds."""

        if whisper_language(self.config.language):
            return None
        with self._inference_lock:
            self.load()  # in the lock: close() can't let the model go before it is asked
            assert self._model is not None
            if not self._model.model.is_multilingual:
                return None
            if self.config.vad_filter:  # as when it transcribes: only what is speech to it
                import numpy as np
                from faster_whisper.vad import collect_chunks, get_speech_timestamps

                speech, _where = collect_chunks(samples, get_speech_timestamps(samples))
                samples = np.concatenate(speech) if speech else samples[:0]
            if not len(samples):
                return "", 0.0
            language, sure, _all = self._model.detect_language(samples)
        return str(language), float(sure)

    def _transcribe(
        self, audio_path: Path, language: str | None = None
    ) -> tuple[str, dict[str, object]]:
        assert self._model is not None
        with self._inference_lock:
            return self._transcribe_locked(audio_path, language)

    def _transcribe_locked(
        self, audio_path: Path, language: str | None
    ) -> tuple[str, dict[str, object]]:
        assert self._model is not None
        segments, info = self._model.transcribe(
            str(audio_path),
            language=whisper_language(language or self.config.language),
            beam_size=self.config.beam_size,
            vad_filter=self.config.vad_filter,
            initial_prompt=self.config.initial_prompt or None,
            condition_on_previous_text=False,
            word_timestamps=False,
            # Not without_timestamps=True: it is faster, but on audio over 30 s Whisper then
            # skips ahead a whole window at a time and drops words (116 of 208 in a test minute).
        )
        heard, dropped = keep_heard(list(segments))
        text = " ".join(segment.text.strip() for segment in heard)
        metadata = {
            "language": getattr(info, "language", self.config.language),
            "language_probability": getattr(info, "language_probability", None),
            "duration": getattr(info, "duration", None),
            "model": self.config.model,
            "backend": self.backend,
        }
        if dropped:
            metadata["dropped"] = dropped
        return text.strip(), metadata


def in_language(engine: Any, language: str) -> Any:
    """``engine``, for one recording in ``language`` whatever Settings says; as it is for a model
    that hears the language itself (Parakeet v3, Qwen3-ASR) or knows only one."""

    told = getattr(engine, "in_language", None)
    return told(language) if language and told is not None else engine


def spoken_language(engine: Any, samples: Any) -> tuple[str, float] | None:
    """Transcriber.spoken_language of an engine that may not have it (Parakeet: None)."""

    ask = getattr(engine, "spoken_language", None)
    return ask(samples) if ask is not None else None


class InLanguage:
    """A Whisper with one recording's language. Everything else (loaded, config, ...) is the
    Whisper's own; ``run`` calls it as its owner would (WhisperOnGpu, which may hand over)."""

    spoken_language = None  # no question any more

    def __init__(self, engine: Any, language: str, run: Any = None) -> None:
        self._engine = engine
        self.language = language
        self._run = run or (lambda call: call(engine))

    def __getattr__(self, name: str) -> Any:
        return getattr(self._engine, name)

    def transcribe(self, audio_path: Path) -> tuple[str, dict[str, object]]:
        return self._run(lambda engine: engine.transcribe(audio_path, **self._told(engine)))

    def transcribe_samples(self, samples: Any) -> list[tuple[float, float, str]]:
        return self._run(lambda engine: engine.transcribe_samples(samples, **self._told(engine)))

    def _told(self, engine: Any) -> dict[str, str]:
        return {"language": self.language} if hasattr(engine, "in_language") else {}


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
