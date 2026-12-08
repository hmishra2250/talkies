"""Qwen3-ASR 0.6B: Hindi, English and the two mixed (Hinglish).

Talkies' Hindi path was Whisper small. On the MUCS Hindi-English test set it made 98% word
errors, wrote English words in Devanagari and took about 13 s per short clip. Measured on an M5
Mac (Run 2), stock Qwen3-ASR 0.6B made 54.5% errors on MUCS (technical tutorials) and 19.8% on
conversational CoSHE. It kept English words in Latin script, wrote nothing on 15 of 16 silence
clips, and took 0.7 s per clip under 15 s at the median (1.9 s at p95). Two Hinglish fine-tunes
did better on MUCS, which they were trained on, but worse on conversation, and they invented
sentences on silence. So the stock model is the one used.

It runs on PyTorch through Qwen's ``qwen-asr`` package: on the Apple GPU (MPS) in float16, on
an NVIDIA GPU, or on the CPU. These need versions of transformers and huggingface-hub that
Talkies' own environment can't share (it has newer ones). PyTorch is also about a gigabyte.
So the runtime goes in a Python environment of its own, in Talkies' data folder. It is
installed with uv, only when the user downloads this model. The model then runs in a process
of its own (qwen_worker.py), fed samples over a pipe.

The model hears which language is spoken (``language=None``, as Run 2 ran it). Audio up to
25 s goes in whole; longer audio is cut into pieces of at most 25 s, each cut where the speech
pauses. The voice detector only chooses the cut: every sample is transcribed.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from collections import Counter, deque
from functools import cache
from pathlib import Path
from typing import Any

from .config import data_dir

LOG = logging.getLogger(__name__)

SAMPLE_RATE = 16000
MODEL = "qwen3-asr-0.6b"
REPO = "Qwen/Qwen3-ASR-0.6B"
# Pinned to the commit Run 2 measured (also main's as of 2026-12-08); licence Apache-2.0.
REVISION = "5eb144179a02acc5e5ba31e748d22b0cf3e303b0"
# The files the model loads (not the model card).
FILES = [
    "config.json",
    "generation_config.json",
    "preprocessor_config.json",
    "chat_template.json",
    "tokenizer_config.json",
    "vocab.json",
    "merges.txt",
    "model.safetensors",
]
WEIGHTS_BYTES = 1_880_560_703  # those files at REVISION
# Where Settings offers it. It knows 52 languages, but Talkies offers it for these.
LANGUAGES = frozenset({"hi", "en"})
LABEL = "Qwen3-ASR"

# The runtime, in an environment of its own. qwen-asr goes in without its dependencies: they
# include its web demo's (gradio, flask), which the model doesn't need. These are the ones it
# imports, at the versions Run 2 measured.
RUNTIME_REQUIREMENTS = (
    "torch==2.15.0",
    "transformers==4.57.6",
    "accelerate==1.12.0",
    "librosa==1.0.1",
    "soundfile==0.14.0",
    "nagisa==0.2.11",
)
RUNTIME_PACKAGE = "qwen-asr==0.0.6"
RUNTIME_MARKER = "talkies-runtime.json"
# The runtime's size once installed: measured on macOS (arm64); estimated for Linux, where
# PyTorch is the CPU build, or the CUDA build (with NVIDIA's libraries) where a GPU is found.
RUNTIME_BYTES = {"darwin": 1_150_000_000, "linux": 1_400_000_000, "cuda": 5_000_000_000}
NEEDS_UV = (
    "Qwen3-ASR needs uv to install its runtime (PyTorch). Install uv "
    "(https://docs.astral.sh/uv/), then try again"
)

# Pieces of long audio: at most this long, each cut in the last SEARCH_SECONDS before that.
MAX_PIECE_SECONDS = 25.0
SEARCH_SECONDS = 5.0
FRAME_SECONDS = 0.05  # the quietest moment is looked for in frames this long ...
STEP_SECONDS = 0.01  # ... this far apart
READY_SECONDS = 600.0  # the worker loads the model (6 s warm; longer from a cold disk)
# On a rumbling, wordless clip Qwen once wrote a Chinese hesitation sound ("嗯。"). A reply
# that is only such a sound (and punctuation) is no speech.
_ONLY_HESITATION = re.compile(r"[\s嗯呃啊哦唔额噢。，、！？…,.!?]*")
_HESITATION = re.compile(r"[嗯呃啊哦唔额噢]")


def is_qwen(model: str) -> bool:
    return model == MODEL


def speaks(language: str | None) -> bool:
    """Whether Talkies offers it for ``language`` ("hi", "en-IN"; "auto": it hears which)."""

    if language == "auto":
        return True
    code = (language or "").lower().replace("_", "-").split("-")[0]
    return code in LANGUAGES


@cache
def hindi_detected() -> bool:
    """Hindi is among this computer's preferred languages (macOS's list, or the locale
    variables on Linux). Settings then offers Qwen3-ASR with the language on Auto too."""

    codes: list[str] = []
    if sys.platform == "darwin":
        try:
            from Foundation import NSLocale  # type: ignore[import-not-found]

            codes = [str(code) for code in NSLocale.preferredLanguages() or []]
        except Exception:  # noqa: BLE001 - no PyObjC: the environment's locale below
            codes = []
    for variable in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
        codes += os.environ.get(variable, "").split(":")
    return any(re.split(r"[-_.@]", code.strip().lower())[0] == "hi" for code in codes if code)


# --- the runtime ----------------------------------------------------------------------------------


def runtime_dir() -> Path:
    return data_dir() / "runtimes" / "qwen3-asr"


def runtime_python() -> Path:
    """The runtime's Python. ``TALKIES_QWEN_PYTHON`` names another one that has qwen-asr (a
    development checkout's environment, say)."""

    override = os.environ.get("TALKIES_QWEN_PYTHON")
    if override:
        return Path(override)
    return runtime_dir() / "bin" / "python"


def _requirements() -> list[str]:
    return [*RUNTIME_REQUIREMENTS, RUNTIME_PACKAGE]


def runtime_installed() -> bool:
    """The runtime is installed, with the packages this version of Talkies asks for."""

    if os.environ.get("TALKIES_QWEN_PYTHON"):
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
    """About what installing the runtime adds to the disk here."""

    if sys.platform == "darwin":
        return RUNTIME_BYTES["darwin"]
    return RUNTIME_BYTES["cuda" if shutil.which("nvidia-smi") else "linux"]


def find_uv() -> str | None:
    """uv on PATH, or where its installers put it (an app started from the Dock or a systemd
    unit has a short PATH)."""

    found = shutil.which("uv")
    if found:
        return found
    home = Path.home()
    for place in (
        home / ".local/bin/uv",
        home / ".cargo/bin/uv",
        Path("/opt/homebrew/bin/uv"),
        Path("/usr/local/bin/uv"),
    ):
        if place.is_file() and os.access(place, os.X_OK):
            return str(place)
    return None


def install_runtime(*, terminal: bool = False) -> Path:
    """Install the runtime: a Python environment of its own, with PyTorch and qwen-asr; the
    network use the user asked for, with the model's download. Built beside the old one and
    moved into place once it imports, so a failed install leaves nothing half done.

    On Linux uv picks PyTorch's CPU build, or its CUDA build where an NVIDIA driver is found.
    ``terminal`` shows uv's progress (talkies download-model).
    """

    uv = find_uv()
    if uv is None:
        raise RuntimeError(NEEDS_UV)
    folder = runtime_dir()
    staging = folder.with_name(folder.name + ".partial")
    shutil.rmtree(staging, ignore_errors=True)
    staging.parent.mkdir(parents=True, exist_ok=True)
    python = staging / "bin" / "python"
    version = f"{sys.version_info.major}.{sys.version_info.minor}"
    backend = ["--torch-backend", "auto"] if sys.platform.startswith("linux") else []
    steps = [
        [uv, "venv", "--quiet", "--relocatable", "--python", version, str(staging)],
        [uv, "pip", "install", "--python", str(python), *backend, *RUNTIME_REQUIREMENTS],
        [uv, "pip", "install", "--python", str(python), "--no-deps", RUNTIME_PACKAGE],
        [str(python), "-I", "-c", "import qwen_asr, torch"],
    ]
    try:
        for step in steps:
            _run(step, terminal=terminal)
        (staging / RUNTIME_MARKER).write_text(
            json.dumps({"requirements": _requirements(), "installed": time.time()}) + "\n",
            "utf-8",
        )
        shutil.rmtree(folder, ignore_errors=True)
        staging.rename(folder)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    LOG.info("Installed the Qwen3-ASR runtime in %s", folder)
    return folder


def _run(command: list[str], *, terminal: bool) -> None:
    LOG.info("Running %s", " ".join(command))
    if terminal:
        done = subprocess.run(command, check=False, stdin=subprocess.DEVNULL)
        if done.returncode != 0:
            raise RuntimeError(f"Installing the Qwen3-ASR runtime failed: {command[1:3]}")
        return
    done = subprocess.run(
        command, check=False, stdin=subprocess.DEVNULL, capture_output=True, text=True
    )
    if done.returncode != 0:
        lines = [line for line in (done.stderr or done.stdout or "").splitlines() if line.strip()]
        detail = lines[-1].strip() if lines else f"exit {done.returncode}"
        raise RuntimeError(f"Installing the Qwen3-ASR runtime failed: {detail}")


def folder_bytes(folder: Path) -> int:
    """Bytes in ``folder`` (the runtime as it installs), for the download's progress."""

    total = 0
    for root, _dirs, files in os.walk(folder):
        for name in files:
            with contextlib.suppress(OSError):
                total += os.lstat(os.path.join(root, name)).st_size
    return total


# --- the weights ----------------------------------------------------------------------------------


def model_path(*, offline: bool = True) -> Path:
    """The model's folder at the pinned commit, downloading it first unless ``offline``."""

    from huggingface_hub import snapshot_download

    return Path(
        snapshot_download(REPO, revision=REVISION, allow_patterns=FILES, local_files_only=offline)
    )


def weights_here() -> bool:
    try:
        model_path(offline=True)
    except Exception:  # noqa: BLE001 - not in the cache
        return False
    return True


def available(model: str = MODEL) -> bool:
    """The runtime is installed and the model downloaded, so it loads without the network."""

    return is_qwen(model) and runtime_installed() and weights_here()


# --- long audio -----------------------------------------------------------------------------------


def pieces(samples: Any) -> list[tuple[int, int]]:
    """(first sample, one past the last) of each piece ``samples`` is transcribed in.

    Together they hold every sample. Up to 25 s is one piece. Longer audio is cut in the last
    5 s before a piece would pass 25 s: in the longest stretch there that the voice detector
    hears no speech in, at its quietest moment; with no such stretch, at the quietest moment.
    """

    total = len(samples)
    limit = int(MAX_PIECE_SECONDS * SAMPLE_RATE)
    if total <= limit:
        return [(0, total)]
    quiet = _non_speech(samples)
    search = int(SEARCH_SECONDS * SAMPLE_RATE)
    out = []
    start = 0
    while total - start > limit:
        cut = _cut(samples, start + limit - search, start + limit, quiet)
        out.append((start, cut))
        start = cut
    out.append((start, total))
    return out


def _non_speech(samples: Any) -> list[tuple[int, int]]:
    """The stretches Silero (shipped with faster-whisper) hears no speech in."""

    try:
        from faster_whisper.vad import VadOptions, get_speech_timestamps
    except ImportError:
        return []
    spans = get_speech_timestamps(
        samples, VadOptions(min_silence_duration_ms=150, speech_pad_ms=30)
    )
    gaps = []
    position = 0
    for span in spans:
        if span["start"] > position:
            gaps.append((position, int(span["start"])))
        position = max(position, int(span["end"]))
    if position < len(samples):
        gaps.append((position, len(samples)))
    return gaps


def _cut(samples: Any, low: int, high: int, quiet: list[tuple[int, int]]) -> int:
    frame = int(FRAME_SECONDS * SAMPLE_RATE)
    best = (0, 0)
    for start, end in quiet:
        overlap = (max(start, low), min(end, high))
        if overlap[1] - overlap[0] > best[1] - best[0]:
            best = overlap
    if best[1] - best[0] >= frame:
        low, high = best
    return _quietest(samples, low, high)


def _quietest(samples: Any, low: int, high: int) -> int:
    """The middle of the quietest frame between ``low`` and ``high``."""

    import numpy as np

    frame = int(FRAME_SECONDS * SAMPLE_RATE)
    step = int(STEP_SECONDS * SAMPLE_RATE)
    region = np.asarray(samples[low:high], dtype=np.float64)
    if len(region) <= frame:
        return (low + high) // 2
    energy = np.concatenate(([0.0], np.cumsum(region**2)))
    starts = np.arange(0, len(region) - frame + 1, step)
    level = energy[starts + frame] - energy[starts]
    return int(low + starts[int(np.argmin(level))] + frame // 2)


def clean(text: str) -> str:
    """The model's text, without a reply that is only a hesitation sound."""

    text = (text or "").strip()
    if _HESITATION.search(text) and _ONLY_HESITATION.fullmatch(text):
        return ""
    return text


# --- the transcriber ------------------------------------------------------------------------------


def worker_script() -> Path:
    return Path(__file__).with_name("qwen_worker.py")


class QwenTranscriber:
    """The Transcriber interface (load, transcribe, transcribe_samples, close) for Qwen3-ASR,
    in a worker process of its own."""

    def __init__(self, config: Any) -> None:
        self.config = config
        self._process: subprocess.Popen[bytes] | None = None
        self._ready: dict[str, Any] = {}
        self._path: Path | None = None
        self._lock = threading.Lock()  # one load, one request at a time
        self._errors: deque[str] = deque(maxlen=40)

    @property
    def loaded(self) -> bool:
        process = self._process
        return process is not None and process.poll() is None

    @property
    def backend(self) -> str:
        device = str(self._ready.get("device") or "?").split(":")[0]
        return f"torch/{device}-{self._ready.get('precision') or '?'}"

    def runtime_identity(self) -> dict[str, Any]:
        from .transcriber import snapshot_revision

        return {
            "runtime": f"qwen-asr {self._ready.get('qwen_asr')} (torch {self._ready.get('torch')})",
            "device": self._ready.get("device"),
            "precision": self._ready.get("precision"),
            "repository": REPO,
            "revision": snapshot_revision(self._path),
        }

    def load(self) -> None:
        if self.loaded:
            return
        with self._lock:
            if not self.loaded:
                self._start()

    def _start(self) -> None:
        from .transcriber import TranscriptionError, cpu_threads

        if not runtime_installed():
            raise TranscriptionError(
                f"{LABEL}'s runtime isn’t installed. Download the model in the Talkies window, "
                f"or run talkies download-model {MODEL}"
            )
        self._path = model_path(offline=self.config.offline)
        device = self.config.device if self.config.device in {"cpu", "cuda"} else "auto"
        threads = cpu_threads(self.config.cpu_threads)
        command = [
            str(runtime_python()),
            "-I",
            str(worker_script()),
            "--model",
            str(self._path),
            "--device",
            device,
            "--threads",
            str(threads),
        ]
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
            target=self._drain, args=(process,), name="talkies-qwen-stderr", daemon=True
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
        LOG.info("%s ready on %s in %.1f s", LABEL, self.backend, time.perf_counter() - started)

    def _drain(self, process: subprocess.Popen[bytes]) -> None:
        assert process.stderr is not None
        for raw in process.stderr:
            line = raw.decode("utf-8", "replace").rstrip()
            if line:
                self._errors.append(line)
                LOG.debug("qwen worker: %s", line)

    def _reply(self, process: subprocess.Popen[bytes], timeout: float) -> dict[str, Any]:
        """The worker's next reply line; an error naming its last words if it died."""

        from .transcriber import TranscriptionError

        assert process.stdout is not None
        box: list[bytes] = []
        reader = threading.Thread(target=lambda: box.append(process.stdout.readline()))
        reader.daemon = True
        reader.start()
        reader.join(timeout)
        if reader.is_alive():
            _stop(process)
            raise TranscriptionError(f"{LABEL} didn’t answer in {timeout:.0f} s")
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

    def _recognise(self, samples: Any) -> tuple[str, str | None]:
        """One piece (at most 25 s) to the worker; its text and the language it heard."""

        import numpy as np

        from .transcriber import TranscriptionError

        data = np.ascontiguousarray(samples, dtype="<f4").tobytes()
        with self._lock:
            process = self._process
            if process is None or process.poll() is not None:
                self._start()
                process = self._process
            assert process is not None and process.stdin is not None
            header = json.dumps({"op": "transcribe", "samples": len(data) // 4}) + "\n"
            try:
                process.stdin.write(header.encode() + data)
                process.stdin.flush()
            except OSError as exc:
                raise TranscriptionError(f"{LABEL} stopped: {self._last_error()}") from exc
            # A piece takes well under a second on a GPU; on a slow CPU, longer.
            message = self._reply(process, timeout=max(120.0, 10 * len(data) / 4 / SAMPLE_RATE))
        if "error" in message:
            raise TranscriptionError(f"Transcription failed: {message['error']}")
        return clean(str(message.get("text") or "")), message.get("language")

    def transcribe_samples(self, samples: Any) -> list[tuple[float, float, str]]:
        """Mono float32 samples at 16 kHz -> (start, end, text), one segment per piece."""

        segments, _languages = self._transcribe_pieces(samples)
        return segments

    def _transcribe_pieces(self, samples: Any) -> tuple[list[tuple[float, float, str]], list[str]]:
        self.load()
        segments = []
        heard = []
        for start, end in pieces(samples):
            text, language = self._recognise(samples[start:end])
            if text:
                segments.append((start / SAMPLE_RATE, end / SAMPLE_RATE, text))
                if language:
                    heard.append(str(language))
        return segments, heard

    def transcribe(self, audio_path: Path) -> tuple[str, dict[str, object]]:
        from faster_whisper.audio import decode_audio

        from .transcriber import TranscriptionError

        try:
            samples = decode_audio(str(audio_path), sampling_rate=SAMPLE_RATE)
            segments, heard = self._transcribe_pieces(samples)
        except TranscriptionError:
            raise
        except Exception as exc:
            raise TranscriptionError(f"Transcription failed: {exc}") from exc
        text = " ".join(text for _start, _end, text in segments)
        metadata: dict[str, object] = {
            "language": language_code(heard) or self.config.language,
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


def language_code(heard: list[str]) -> str | None:
    """The language heard most, as a code ("Hindi" -> "hi"); a mix ("Hindi,English") counts
    as its first."""

    from . import languages

    names = [name.split(",")[0].strip() for name in heard if name and name.strip()]
    if not names:
        return None
    name = Counter(names).most_common(1)[0][0]
    by_name = {label.casefold(): code for code, label in languages.NAMES.items()}
    return by_name.get(name.casefold(), name)


def _stop(process: subprocess.Popen[bytes], *, polite: bool = False) -> None:
    if process.poll() is not None:
        return
    if polite and process.stdin is not None:
        with contextlib.suppress(OSError):
            process.stdin.write(b'{"op": "quit"}\n')
            process.stdin.flush()
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.wait(timeout=5)
            return
    process.kill()
    with contextlib.suppress(subprocess.TimeoutExpired):
        process.wait(timeout=5)
