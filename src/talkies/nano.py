"""Cohere Transcribe 2 Nano: an EXPERIMENTAL English dictation engine, off by default.

Run 11 (candidate "nano-full-c1") measured Nano, with a loop check and a formatter after it, at
6.78% word errors on technical dictation against Parakeet v3's 8.92 on the same Mac, but it
failed the critical-token gate (hyphenated words such as on-call), so it is not the default. It
is here to be measured inside the real app: latency, memory, how often it falls back.

So it is never chosen by "auto": only ``transcription.model = "cohere-transcribe-2.0-nano"``
chooses it. English only: with any other language Talkies does what Automatic does (Parakeet v3
for its languages). Dictation only: meetings and voice notes keep Parakeet v3 (see
``meetings_model``). Apple silicon only, for now: it runs on the GPU with MLX (mlx-audio).

As Qwen3-ASR (qwen.py), it runs in a Python environment of its own, in Talkies' data folder,
installed with uv only when the user downloads the model, and in a process of its own
(nano_worker.py) fed samples over a pipe. ``TALKIES_NANO_PYTHON`` names another runtime's Python
(a development environment, say), and ``TALKIES_NANO_MODEL`` another folder of its weights.

Each piece of audio goes through the policy Run 11 froze (``nano_policy``, c1), with Run 11's
resource fixes ("c1-mem"):

1. Audio is cut as Run 11 cut it (``pieces``): Talkies' planner, at most 25 s, no overlap, and a
   silent piece of audio longer than 25 s dropped.
2. Nano transcribes the piece; the worker clears MLX's cache after every request.
3. The loop check: a piece whose text looks like a decoder loop is transcribed once more by
   Parakeet v3, whose text is used whole. v3 is loaded in Talkies' own process only then, and
   let go once that transcription is done: it is never kept beside Nano.
4. The formatter (spellings and digits) on the piece's text.

Pieces are joined with spaces; Talkies' cleanup and paste then run as for any model. What each
transcription cost (counts and times, never words) is kept for the dictation (``take_stats``).
If the runtime or the weights are missing, or Nano fails to load, Parakeet v3 (then Whisper)
stands in, as for any model chosen by name (transcriber.ParakeetOrWhisper).
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
from collections import Counter, deque
from dataclasses import replace
from pathlib import Path
from typing import Any

from . import outbound
from .config import data_dir

LOG = logging.getLogger(__name__)

SAMPLE_RATE = 16000
MODEL = "cohere-transcribe-2.0-nano"
REPO = "CohereLabs/cohere-transcribe-2.0-nano"
# Pinned to the commit Run 11 measured; licence Apache-2.0.
REVISION = "5c711e69110b7a9759876fe2e1ad4d831ab7bdc8"
# The files mlx-audio loads (not the model card, its pictures, test audio, the word-alignment
# tokenizer or the fp8 calibration scales).
FILES = [
    "config.json",
    "generation_config.json",
    "processor_config.json",
    "tokenizer.json",
    "tokenizer_config.json",
    "special_tokens_map.json",
    "chat_template.jinja",
    "model.safetensors",
]
WEIGHTS_BYTES = 913_977_716  # those files at REVISION
LABEL = "Cohere Transcribe 2 Nano"
LANGUAGES = frozenset({"en"})
# The candidate Run 11 froze (policy c1) with its resource fixes: MLX's cache cleared after every
# request, and v3 loaded only when a loop is found.
CANDIDATE = "c1-mem"
PIECE_SECONDS = 25.0  # Run 11's cut

# The runtime, in an environment of its own: mlx-audio and what it needs, at the versions Run 11
# measured (mlx 0.32.5, mlx-audio 0.6.10, on Python 3.12), every one pinned.
RUNTIME_REQUIREMENTS = (
    "mlx==0.32.5",
    "mlx-metal==0.32.5",
    "mlx-audio==0.6.10",
    "annotated-doc==0.0.7",
    "annotated-types==0.8.0",
    "anyio==4.16.0",
    "certifi==2026.11.20",
    "cffi==2.1.1",
    "charset-normalizer==3.5.3",
    "click==8.5.1",
    "filelock==4.4.2",
    "fsspec==2026.9.0",
    "h11==0.16.0",
    "hf-xet==1.8.2",
    "httpcore2==2.18.1",
    "httpx2==2.18.1",
    "huggingface-hub==2.7.0",
    "idna==3.21",
    "jinja2==3.1.6",
    "kernels==0.19.1",
    "markdown-it-py==4.3.0",
    "markupsafe==3.0.4",
    "mdurl==0.1.2",
    "miniaudio==1.73",
    "numpy==2.5.5",
    "packaging==26.4",
    "pycparser==3.12",
    "pydantic==2.14.4",
    "pydantic-core==2.50.5",
    "pygments==2.21.0",
    "pyyaml==6.0.4",
    "regex==2026.12.10",
    "requests==2.34.2",
    "rich==15.0.0",
    "safetensors==0.8.0",
    "scipy==1.18.1",
    "sentencepiece==0.2.3",
    "shellingham==1.5.4",
    "sounddevice==0.5.6",
    "tokenizers==0.23.3",
    "tomlkit==0.15.3",
    "tqdm==4.70.1",
    "transformers[chat-template]==5.27.0",
    "truststore==0.10.5",
    "typer==0.29.3",
    "typing-extensions==4.16.0",
    "typing-inspection==0.4.5",
    "urllib3==2.8.0",
)
RUNTIME_PYTHON = "3.12"
RUNTIME_MARKER = "talkies-runtime.json"
# About what the runtime adds on disk: Run 11's environment less the packages only its harness
# used (estimated, not measured from a fresh install).
RUNTIME_BYTES = 540_000_000
NEEDS_UV = (
    f"{LABEL} needs uv to install its runtime (MLX). Install uv (https://docs.astral.sh/uv/), "
    "then try again"
)
READY_SECONDS = 300.0  # the worker loads the model (a few seconds warm; longer from a cold disk)


def is_nano(model: str | None) -> bool:
    return model == MODEL


def unsupported() -> str | None:
    """Why Nano can't run on this computer; None when it can. Talkies runs it with MLX, on Apple
    silicon with macOS 14 or later; Linux and Intel Macs are not supported yet."""

    import platform

    if sys.platform == "darwin":
        if platform.machine().lower() != "arm64":
            return f"{LABEL} needs a Mac with Apple silicon (it runs on MLX)"
        release = platform.mac_ver()[0] or "0"
        try:
            major = int(release.split(".")[0])
        except ValueError:
            major = 0
        if major < 14:
            return f"{LABEL} needs macOS 14 or later"
        return None
    if sys.platform.startswith("linux"):
        return f"{LABEL} isn’t available on Linux yet: Talkies runs it with MLX, on Apple silicon"
    return f"{LABEL} runs on Macs with Apple silicon only"


def speaks(language: str | None) -> bool:
    """Whether Nano is used for ``language``: English ("en", "en-GB") only. Not "auto" (it
    would have to hear which language is spoken) nor any language ("")."""

    code = (language or "").lower().replace("_", "-").split("-")[0]
    return code in LANGUAGES


def meetings_model(config: Any) -> str:
    """``transcription.meeting_model`` as meetings and voice notes use it: with Nano for
    dictation, "Same as dictation" means Parakeet v3, and so does Nano chosen for meetings in
    config.toml. Anything else is as chosen ("" for dictation's)."""

    from . import parakeet

    chosen = str(getattr(config, "meeting_model", "") or "")
    if is_nano(chosen) or (not chosen and is_nano(getattr(config, "model", None))):
        return parakeet.DEFAULT
    return chosen


# --- the runtime ----------------------------------------------------------------------------------


def runtime_dir() -> Path:
    return data_dir() / "runtimes" / "cohere-transcribe-2-nano"


def runtime_python() -> Path:
    """The runtime's Python. ``TALKIES_NANO_PYTHON`` names another one that has mlx-audio (a
    development environment, say)."""

    override = os.environ.get("TALKIES_NANO_PYTHON")
    if override:
        return Path(override)
    return runtime_dir() / "bin" / "python"


def _requirements() -> list[str]:
    return list(RUNTIME_REQUIREMENTS)


def runtime_installed() -> bool:
    """The runtime is installed, with the packages this version of Talkies asks for."""

    if os.environ.get("TALKIES_NANO_PYTHON"):
        return runtime_python().exists()
    try:
        marker = json.loads((runtime_dir() / RUNTIME_MARKER).read_text("utf-8"))
    except (OSError, ValueError):
        return False
    return (
        isinstance(marker, dict)
        and marker.get("requirements") == _requirements()
        and runtime_python().exists()
    )


def runtime_bytes() -> int:
    """About what installing the runtime adds to the disk."""

    return RUNTIME_BYTES


def install_runtime(*, terminal: bool = False) -> Path:
    """Install the runtime: a Python environment of its own, with MLX and mlx-audio; the network
    use the user asked for, with the model's download. Built beside the old one and moved into
    place once it imports, so a failed install leaves nothing half done. ``terminal`` shows
    uv's progress (talkies download-model)."""

    from . import qwen

    reason = unsupported()
    if reason:
        raise RuntimeError(reason)
    uv = qwen.find_uv()
    if uv is None:
        raise RuntimeError(NEEDS_UV)
    folder = runtime_dir()
    folder.parent.mkdir(parents=True, exist_ok=True)
    # One install at a time (two downloads may overlap): the second waits, then finds the
    # runtime the first installed.
    with qwen._install_lock(folder.with_name(folder.name + ".lock")):
        if runtime_installed():
            return folder
        _install(uv, folder, terminal=terminal)
    LOG.info("Installed the %s runtime in %s", LABEL, folder)
    return folder


def _install(uv: str, folder: Path, *, terminal: bool) -> None:
    staging = folder.with_name(folder.name + ".partial")
    previous = folder.with_name(folder.name + ".previous")
    shutil.rmtree(staging, ignore_errors=True)
    python = staging / "bin" / "python"
    steps = [
        [uv, "venv", "--quiet", "--relocatable", "--python", RUNTIME_PYTHON, str(staging)],
        [uv, "pip", "install", "--python", str(python), *RUNTIME_REQUIREMENTS],
        [str(python), "-I", "-c", "import mlx.core, mlx_audio.stt.utils"],
    ]
    try:
        # From PyPI, with uv, which downloads its own Python 3 when there is none to use.
        with outbound.download(f"what {LABEL} needs to run", who="PyPI"):
            for step in steps:
                _run(step, terminal=terminal)
        (staging / RUNTIME_MARKER).write_text(
            json.dumps({"requirements": _requirements(), "installed": time.time()}) + "\n",
            "utf-8",
        )
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    # The old runtime is set aside, not deleted, until the new one is in its place.
    shutil.rmtree(previous, ignore_errors=True)
    if folder.exists():
        folder.rename(previous)
    try:
        staging.rename(folder)
    except BaseException:
        if previous.exists() and not folder.exists():
            previous.rename(folder)
        shutil.rmtree(staging, ignore_errors=True)
        raise
    shutil.rmtree(previous, ignore_errors=True)


def _run(command: list[str], *, terminal: bool) -> None:
    LOG.info("Running %s", " ".join(command))
    if terminal:
        done = subprocess.run(command, check=False, stdin=subprocess.DEVNULL)
        if done.returncode != 0:
            raise RuntimeError(f"Installing the {LABEL} runtime failed: {command[1:3]}")
        return
    done = subprocess.run(
        command, check=False, stdin=subprocess.DEVNULL, capture_output=True, text=True
    )
    if done.returncode != 0:
        lines = [line for line in (done.stderr or done.stdout or "").splitlines() if line.strip()]
        detail = lines[-1].strip() if lines else f"exit {done.returncode}"
        raise RuntimeError(f"Installing the {LABEL} runtime failed: {detail}")


# --- the weights ----------------------------------------------------------------------------------


def model_path(*, offline: bool = True) -> Path:
    """The model's folder at the pinned commit, downloading it first unless ``offline``.
    ``TALKIES_NANO_MODEL`` names local weights. A compatible 4-bit Nano config also opts
    into the experimental fast reader (docs/nano-local-fast.md)."""

    override = os.environ.get("TALKIES_NANO_MODEL")
    if override:
        return Path(override)
    from huggingface_hub import snapshot_download

    with outbound.download(f"the speech model {LABEL}", offline=offline):
        return Path(
            snapshot_download(
                REPO, revision=REVISION, allow_patterns=FILES, local_files_only=offline
            )
        )


def local_fast(folder: Path) -> bool:
    """Only an explicit local 4-bit Nano override selects the experimental fast reader."""

    if not os.environ.get("TALKIES_NANO_MODEL"):
        return False
    try:
        config = json.loads((folder / "config.json").read_text("utf-8"))
        return (
            config.get("model_type") == "cohere_asr_v2"
            and config.get("quantization", {}).get("bits") == 4
            and config.get("encoder_config", {}).get("num_hidden_layers") == 24
            and config.get("decoder_config", {}).get("num_hidden_layers") == 4
        )
    except (OSError, ValueError, AttributeError):
        return False


def weights_here() -> bool:
    """Every file the model loads is here (a download cut short leaves some out)."""

    try:
        folder = model_path(offline=True)
    except Exception:  # noqa: BLE001 - not in the cache
        return False
    return all((folder / name).is_file() for name in FILES)


def why_unavailable() -> str | None:
    """Why Nano can't load without the network here; None when it can."""

    reason = unsupported()
    if reason:
        return reason
    if not runtime_installed():
        return f"its runtime isn’t installed (talkies download-model {MODEL})"
    if not weights_here():
        return f"its weights aren’t downloaded (talkies download-model {MODEL})"
    return None


def available(model: str = MODEL) -> bool:
    """The runtime is installed and the model downloaded, so it loads without the network."""

    return is_nano(model) and why_unavailable() is None


# --- long audio -------------------------------------------------------------------------------


def pieces(samples: Any) -> list[tuple[int, int]]:
    """(first sample, one past the last) of each piece ``samples`` is transcribed in, exactly as
    Run 11 cut it: Talkies' planner at 25 s without overlap, and a silent piece dropped when the
    audio is longer than 25 s. No samples, no pieces."""

    from . import chunks

    if not len(samples):
        return []
    out = []
    for piece in chunks.plan(samples, PIECE_SECONDS, overlap=False):
        part = samples[piece.start : piece.end]
        if len(part) and not (len(samples) > PIECE_SECONDS * SAMPLE_RATE and chunks.silent(part)):
            out.append((piece.start, piece.end))
    return out


# --- what a dictation cost ------------------------------------------------------------------------


class Stats:
    """What Nano did for one dictation: counts and times only, never any words."""

    def __init__(self, *, cold: bool = False) -> None:
        self.audio_seconds = 0.0
        self.calls = 0
        self.pieces = 0
        self.nano_ms = 0.0
        self.fallbacks = 0
        self.fallback_ms = 0.0
        self.fallback_failures = 0
        self.v3_load_ms: float | None = None
        self.formatter = 0
        self.rules: Counter[str] = Counter()
        self.triggers: Counter[str] = Counter()
        self.cold = cold
        self.worker_start_ms: float | None = None
        self.peak_bytes = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "candidate": CANDIDATE,
            "audio_seconds": round(self.audio_seconds, 2),
            "calls": self.calls,
            "pieces": self.pieces,
            "nano_ms": round(self.nano_ms, 1),
            "fallbacks": self.fallbacks,
            "fallback_ms": round(self.fallback_ms, 1),
            "fallback_failures": self.fallback_failures,
            "v3_load_ms": None if self.v3_load_ms is None else round(self.v3_load_ms, 1),
            "formatter": self.formatter,
            "formatter_rules": dict(sorted(self.rules.items())),
            "loop_triggers": dict(sorted(self.triggers.items())),
            "worker_cold": self.cold,
            "worker_start_ms": None
            if self.worker_start_ms is None
            else round(self.worker_start_ms, 1),
            "peak_mb": round(self.peak_bytes / 1_000_000) if self.peak_bytes else None,
        }


def stats_line(stats: dict[str, Any]) -> str:
    """One log line of a dictation's numbers (no words)."""

    parts = [
        f"{stats['audio_seconds']:.1f} s of audio in {stats['pieces']} piece(s)",
        f"Nano {stats['nano_ms']:.0f} ms",
        f"fallbacks {stats['fallbacks']} ({stats['fallback_ms']:.0f} ms)",
        f"formatter {stats['formatter']}",
        "worker cold" if stats["worker_cold"] else "worker warm",
    ]
    if stats.get("v3_load_ms") is not None:
        parts.append(f"v3 loaded in {stats['v3_load_ms']:.0f} ms")
    if stats.get("worker_start_ms") is not None:
        parts.append(f"worker started in {stats['worker_start_ms']:.0f} ms")
    if stats.get("fallback_failures"):
        parts.append(f"{stats['fallback_failures']} fallback(s) failed")
    return ", ".join(parts)


# --- the transcriber ------------------------------------------------------------------------------


def worker_script() -> Path:
    return Path(__file__).with_name("nano_worker.py")


class NanoTranscriber:
    """The Transcriber interface (load, transcribe, transcribe_samples, close) for Nano, in a
    worker process of its own, with Run 11's policy on each piece."""

    def __init__(self, config: Any) -> None:
        self.config = config
        self._process: subprocess.Popen[bytes] | None = None
        self._ready: dict[str, Any] = {}
        self._path: Path | None = None
        self._lock = threading.Lock()  # one load, one request at a time
        self._errors: deque[str] = deque(maxlen=40)
        self._stats_lock = threading.Lock()
        self._stats = Stats(cold=True)

    @property
    def loaded(self) -> bool:
        process = self._process
        return process is not None and process.poll() is None

    @property
    def backend(self) -> str:
        return "mlx/gpu"

    def runtime_identity(self) -> dict[str, Any]:
        from .transcriber import snapshot_revision

        return {
            "runtime": f"mlx-audio {self._ready.get('mlx_audio')} (mlx {self._ready.get('mlx')})",
            "device": "gpu",
            "precision": "4bit" if self._ready.get("fast") else "bfloat16",
            "repository": "local" if self._ready.get("fast") else REPO,
            "revision": snapshot_revision(self._path),
            "policy": "local-fast-4bit" if self._ready.get("fast") else CANDIDATE,
        }

    # -- what it cost --

    def reset_stats(self) -> None:
        """Start counting for a new dictation (its worker cold if it isn't running now)."""

        with self._stats_lock:
            self._stats = Stats(cold=not self.loaded)

    def take_stats(self) -> dict[str, Any] | None:
        """What was counted since ``reset_stats`` (None if nothing was transcribed), and start
        counting afresh."""

        with self._stats_lock:
            stats, self._stats = self._stats, Stats(cold=not self.loaded)
        if not stats.calls:
            return None
        counted = stats.as_dict()
        if self._ready.get("fast"):
            counted["candidate"] = "local-fast-4bit"
        return counted

    def _count(self, **values: Any) -> None:
        with self._stats_lock:
            stats = self._stats
            for name, value in values.items():
                if name in {"rules", "triggers"}:
                    getattr(stats, name).update(value)
                elif name == "peak_bytes":
                    stats.peak_bytes = max(stats.peak_bytes, int(value or 0))
                elif name in {"cold"}:
                    stats.cold = stats.cold or bool(value)
                elif name in {"v3_load_ms", "worker_start_ms"}:
                    previous = getattr(stats, name)
                    setattr(stats, name, (previous or 0.0) + value)
                else:
                    setattr(stats, name, getattr(stats, name) + value)

    # -- the worker --

    def load(self) -> None:
        if self.loaded:
            return
        with self._lock:
            if not self.loaded:
                self._start()

    def _start(self) -> None:
        from .transcriber import TranscriptionError

        reason = why_unavailable()
        if reason:
            raise TranscriptionError(f"{LABEL} can’t load: {reason}")
        self._path, _offline = outbound.or_here(
            lambda offline: model_path(offline=offline), self.config.offline
        )
        command = [str(runtime_python()), "-I", str(worker_script()), "--model", str(self._path)]
        if local_fast(self._path):
            command.append("--fast")
        environment = {
            **os.environ,
            "HF_HUB_OFFLINE": "1",
            "TOKENIZERS_PARALLELISM": "false",
            "TRANSFORMERS_VERBOSITY": "error",
        }
        started = time.perf_counter()
        self._errors.clear()
        process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=environment,
        )
        threading.Thread(
            target=self._drain, args=(process,), name="talkies-nano-stderr", daemon=True
        ).start()
        try:
            ready = self._reply(process, timeout=READY_SECONDS)
        except Exception:
            _stop(process)
            raise
        if not ready.get("ready"):
            _stop(process)
            raise TranscriptionError(f"{LABEL} could not load: {ready.get('error')}")
        self._process, self._ready = process, ready
        took = (time.perf_counter() - started) * 1000
        self._count(cold=True, worker_start_ms=took)
        LOG.info("%s ready on %s in %.1f s (experimental)", LABEL, self.backend, took / 1000)

    def _drain(self, process: subprocess.Popen[bytes]) -> None:
        assert process.stderr is not None
        for raw in process.stderr:
            line = raw.decode("utf-8", "replace").rstrip()
            if line:
                self._errors.append(line)
                LOG.debug("nano worker: %s", line)

    def _reply(
        self, process: subprocess.Popen[bytes], timeout: float, request: bytes = b""
    ) -> dict[str, Any]:
        """Send ``request``, then the worker's next reply line, all within ``timeout``; an error
        naming its last words if it died. A worker out of time is stopped, and the next request
        starts another (as qwen.py's)."""

        from .transcriber import TranscriptionError

        assert process.stdout is not None
        box: list[bytes] = []
        failed: list[OSError] = []

        def exchange() -> None:
            if request:
                assert process.stdin is not None
                try:
                    process.stdin.write(request)
                    process.stdin.flush()
                except OSError as exc:
                    failed.append(exc)
                    return
            box.append(process.stdout.readline())

        worker = threading.Thread(target=exchange, name="talkies-nano-exchange", daemon=True)
        worker.start()
        worker.join(timeout)
        if worker.is_alive():
            _stop(process)  # closes the pipes under the stuck write or read
            raise TranscriptionError(f"{LABEL} didn’t answer in {timeout:.0f} s")
        if failed:
            raise TranscriptionError(f"{LABEL} stopped: {self._last_error()}") from failed[0]
        line = box[0] if box else b""
        if not line:
            process.wait(timeout=5)
            time.sleep(0.1)  # let the stderr reader catch the last lines
            raise TranscriptionError(f"{LABEL} stopped: {self._last_error()}")
        try:
            message = json.loads(line)
        except ValueError as exc:
            raise TranscriptionError(f"{LABEL} said something unexpected: {line[:200]!r}") from exc
        return message if isinstance(message, dict) else {}

    def _last_error(self) -> str:
        for line in reversed(self._errors):
            if not line.startswith((" ", "\t", "warnings.warn", "Traceback")):
                return line[:300]
        return "no reason given"

    def _recognise(self, samples: Any) -> str:
        """One piece (at most 25 s) to the worker; its text."""

        import numpy as np

        from .transcriber import TranscriptionError

        data = np.ascontiguousarray(samples, dtype="<f4").tobytes()
        with self._lock:
            process = self._process
            if process is None or process.poll() is not None:
                self._start()
                process = self._process
            assert process is not None
            request = {"op": "transcribe", "samples": len(data) // 4}
            if self._ready.get("fast"):
                from . import own_words

                request["words"] = list(own_words.wanted())
            header = json.dumps(request) + "\n"
            started = time.perf_counter()
            message = self._reply(
                process,
                timeout=max(120.0, 10 * len(data) / 4 / SAMPLE_RATE),
                request=header.encode() + data,
            )
            took = (time.perf_counter() - started) * 1000
        if "error" in message:
            raise TranscriptionError(f"Transcription failed: {message['error']}")
        self._count(nano_ms=took, peak_bytes=message.get("peak_bytes"))
        return str(message.get("text") or "").strip()

    # -- a fallback for a piece that loops --

    def _fallback_engine(self) -> Any:
        """Parakeet v3 in Talkies' own process, loaded now (a loop was found)."""

        from . import parakeet

        engine = parakeet.ParakeetTranscriber(replace(self.config, model=parakeet.DEFAULT))
        started = time.perf_counter()
        engine.load()
        self._count(v3_load_ms=(time.perf_counter() - started) * 1000)
        return engine

    # -- transcribing --

    def transcribe_samples(self, samples: Any) -> list[tuple[float, float, str]]:
        """Mono float32 samples at 16 kHz -> (start, end, text), one segment per piece that has
        words, each through the policy (loop check, v3 for a loop, formatter)."""

        from . import nano_policy

        self.load()
        cuts = pieces(samples)
        self._count(calls=1, pieces=len(cuts), audio_seconds=len(samples) / SAMPLE_RATE)
        segments: list[tuple[float, float, str]] = []
        fallback = None
        try:
            for start, end in cuts:
                part = samples[start:end]
                seconds = len(part) / SAMPLE_RATE
                text = self._recognise(part)
                hit = nano_policy.check(text, seconds)
                if hit:
                    self._count(triggers=hit["triggers"])
                    LOG.warning(
                        "%s looped on %.1f s of audio (%s); transcribing it with Parakeet v3",
                        LABEL,
                        seconds,
                        ", ".join(hit["triggers"]),
                    )
                    started = time.perf_counter()
                    try:
                        if fallback is None:
                            fallback = self._fallback_engine()
                        text = " ".join(t for _s, _e, t in fallback.transcribe_samples(part))
                        text = text.strip()
                    except Exception:  # noqa: BLE001 - Nano's text stays, as in Run 11
                        self._count(fallback_failures=1)
                        LOG.exception("Parakeet v3 couldn’t transcribe the piece Nano looped on")
                    self._count(fallbacks=1, fallback_ms=(time.perf_counter() - started) * 1000)
                text, changes = nano_policy.format_text(text)
                self._count(formatter=len(changes), rules=[change["rule"] for change in changes])
                if text:
                    segments.append((start / SAMPLE_RATE, end / SAMPLE_RATE, text))
        finally:
            if fallback is not None:
                # Never kept beside Nano: loaded for the loop, let go once it is transcribed.
                with contextlib.suppress(Exception):
                    fallback.close()
        return segments

    def transcribe(self, audio_path: Path) -> tuple[str, dict[str, object]]:
        from faster_whisper.audio import decode_audio

        from .transcriber import TranscriptionError

        try:
            samples = decode_audio(str(audio_path), sampling_rate=SAMPLE_RATE)
            segments = self.transcribe_samples(samples)
        except TranscriptionError:
            raise
        except Exception as exc:
            raise TranscriptionError(f"Transcription failed: {exc}") from exc
        text = " ".join(text for _start, _end, text in segments)
        metadata: dict[str, object] = {
            "language": self.config.language,
            "duration": round(len(samples) / SAMPLE_RATE, 2),
            "model": self.config.model,
            "backend": self.backend,
        }
        return text.strip(), metadata

    def close(self) -> None:
        """Stop the worker, which frees the model's memory."""

        with self._lock:
            process, self._process = self._process, None
        if process is not None:
            _stop(process, polite=True)


def _stop(process: subprocess.Popen[bytes], *, polite: bool = False) -> None:
    if process.poll() is not None:
        return
    if polite and process.stdin is not None:
        stdin = process.stdin

        def ask() -> None:
            with contextlib.suppress(OSError, ValueError):
                stdin.write(b'{"op": "quit"}\n')
                stdin.flush()

        # On a thread: a worker that stopped reading would block the write.
        threading.Thread(target=ask, name="talkies-nano-quit", daemon=True).start()
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.wait(timeout=5)
            return
    process.kill()
    with contextlib.suppress(subprocess.TimeoutExpired):
        process.wait(timeout=5)
