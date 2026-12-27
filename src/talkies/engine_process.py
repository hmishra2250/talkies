"""The service's speech model in a process of its own, so that letting it go gives everything back
and loading it holds nothing up.

The service listens for the talk key, so its process stays for as long as Talkies runs: it used to
replace itself (``os.execv``) to free an idle model, and a key pressed meanwhile was lost. What
closing a model gives back without that depends on what runs it. Measured on 2026-12-23 with a
5 second clip, on two busy computers (load averages of 34 to 49):

- Parakeet on MLX (Apple silicon): 2.2 GB, and 0.08 to 0.13 GB once closed. While it loaded, other
  threads never waited more than 0.2 s. It stays in the service's process.
- Whisper small.en on CUDA: 0.85 GB and 498 MB on the GPU; 0.48 to 0.56 GB and 136 MB stayed.
- Parakeet on ONNX Runtime: 0.77 GB, and 0.07 to 0.1 GB once closed. But ONNX Runtime holds
  Python's lock for as long as it reads and prepares a model, 5 to 13 s at a time here, and no other
  thread of the process runs until it is done: not the key listener's either.

So wherever MLX doesn't run the model, a child process does, started when the model is first needed
and ended when it is let go: ``python -m talkies.engine_process``. It is told what to make on its
standard input (never on its command line, which every user of the computer can read: the dictionary
is part of it), loads it, then answers one request at a time until its input closes. A message is a
line of JSON; one that carries audio is followed by its float32 samples at 16 kHz. Audio and words
pass through these pipes only, and the child logs to the service's own log.

A child that hangs (in a GPU's driver, say) would keep every later dictation waiting, so each
request has a limit, set by the length of its audio and far above what a busy computer needs. A
child that goes over it is ended, and the request goes to a new one, once.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import select
import signal
import subprocess
import sys
import threading
import time
from dataclasses import asdict
from pathlib import Path
from threading import Lock
from typing import Any, BinaryIO

from . import chunks, outbound, own_words, parakeet, speech_model, transcriber
from .config import TranscriptionConfig
from .live import find_speech
from .platform import python_command
from .transcriber import ModelUnavailableError, TranscriptionError

LOG = logging.getLogger(__name__)

LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"  # the service's (cli.py)
STOP_SECONDS = 5  # for a child told to end, before it is killed
# Limits, for a computer at its worst. On 2026-12-23, with load averages of 40 to 60, a model took
# up to 37 s to be ready and 5 s of speech up to 12 s to transcribe.
LOAD_SECONDS = 180.0
ANSWER_SECONDS = 60.0  # for any request, and for each second of its audio:
ANSWER_PER_SECOND = 10.0


def make_transcriber(
    config: TranscriptionConfig, *, fallback: bool = False, strict: bool = False
) -> Any:
    """transcriber.make_transcriber for the service: in a child process, except with MLX."""

    if parakeet.use_mlx():
        return transcriber.make_transcriber(config, fallback=fallback, strict=strict)
    return EngineProcess(config, fallback=fallback, strict=strict)


class ProcessEnded(TranscriptionError):
    """The child ended before it answered (killed for its memory, a crash in the GPU's driver), or
    was ended because it never did."""


class EngineProcess:
    """What make_transcriber makes, in a child process. ``close`` is for good: the service makes
    another when it needs the model again."""

    def __init__(
        self, config: TranscriptionConfig, *, fallback: bool = False, strict: bool = False
    ) -> None:
        self._asked = {"config": asdict(config), "fallback": fallback, "strict": strict}
        # The same thing, made here and never loaded: says what the child's will be until it is.
        self._planned = transcriber.make_transcriber(config, fallback=fallback, strict=strict)
        self._state: dict[str, Any] | None = None  # what the child's is, since its last answer
        self._process: subprocess.Popen[bytes] | None = None
        self._closed = False
        self._lock = Lock()  # one request at a time

    @property
    def loaded(self) -> bool:
        process = self._process
        return process is not None and not self._closed and process.poll() is None

    @property
    def config(self) -> TranscriptionConfig:
        state = self._state
        return TranscriptionConfig(**state["config"]) if state else self._planned.config

    @property
    def backend(self) -> str:
        return str(self._state["backend"] if self._state else self._planned.backend)

    def load(self) -> None:
        if self.loaded:
            return
        with self._lock:
            self._ensure()

    def transcribe(
        self, audio_path: Path, *, language: str | None = None
    ) -> tuple[str, dict[str, object]]:
        """``language``: this recording's (its mode's), in place of the one in Settings."""

        request = {"op": "transcribe", "path": str(audio_path), "language": language}
        text, metadata = self._ask(request, seconds=_seconds(audio_path))
        return text, metadata

    def transcribe_samples(
        self, samples: Any, *, language: str | None = None
    ) -> list[tuple[float, float, str]]:
        asked = {"op": "samples", "language": language}
        return [tuple(segment) for segment in self._ask(asked, samples)]

    def speech(self, samples: Any, rate: int) -> list[tuple[float, float]]:
        """live.find_speech, in the child: it loads the voice detector the first time it is asked,
        and ending the child gives that memory back too."""

        if rate != 16000:
            return []
        return [tuple(span) for span in self._ask({"op": "speech"}, samples)]

    def speech_chances(self, samples: Any) -> Any:
        """chunks.speech_chances, in the child: for a long recording cut here (chunks.plan)."""

        import numpy as np

        return np.asarray(self._ask({"op": "chances"}, samples), dtype=np.float64)

    def in_language(self, language: str) -> Any:
        """See transcriber.in_language, which the child asks about its own engine: that may not
        be the one planned here, and one that isn't told a language transcribes as it always
        does."""

        return transcriber.InLanguage(self, language)

    def spoken_language(self, samples: Any) -> tuple[str, float] | None:
        """See Transcriber.spoken_language; None too for an engine that hears it for itself."""

        found = self._ask({"op": "language"}, samples)
        return (str(found[0]), float(found[1])) if found else None

    @property
    def transcribe_words(self) -> Any:
        """As the engine's own: None for a Whisper, which gives no word times."""

        if self._state:
            return self._words if self._state["words"] else None
        return self._words if _has(self._planned, "transcribe_words") else None

    def _words(self, samples: Any, *, careful: bool = False) -> list[tuple[Any, ...]]:
        return [
            (*segment[:3], chunks.WordStarts(segment[3], segment[4]))
            if len(segment) == 5
            else tuple(segment)
            for segment in self._ask({"op": "words", "careful": careful}, samples)
        ]

    def close(self) -> threading.Thread:
        """Let the model go, for good. Returns at once: what the child is still transcribing is
        waited for, and a child that doesn't end is killed, on the thread returned."""

        self._closed = True
        ending = threading.Thread(target=self._end, name="talkies-model-end", daemon=True)
        ending.start()
        return ending

    def _end(self) -> None:
        with self._lock:
            process, self._process = self._process, None
        if process is not None:
            _stop(process)

    # ---- the child --------------------------------------------------------------------------

    def _ask(self, request: dict[str, Any], samples: Any = None, *, seconds: float = 0.0) -> Any:
        import numpy as np

        audio = b""
        if samples is not None:
            audio = np.asarray(samples, dtype="<f4").tobytes()
            seconds = len(audio) / 4 / 16000
        # Recording-scoped words cross only the anonymous pipe, never the child command or
        # its load configuration. Snapshot before waiting for another recording's request.
        vocabulary = (
            list(own_words.wanted()) if request["op"] in {"transcribe", "samples", "words"} else []
        )
        message = (
            json.dumps({**request, "bytes": len(audio), "vocabulary": vocabulary}).encode()
            + b"\n"
            + audio
        )
        limit = ANSWER_SECONDS + ANSWER_PER_SECOND * seconds
        with self._lock:
            process = self._ensure()
            try:
                return self._exchange(process, message, limit)
            except ProcessEnded as exc:
                # The recording is still here: once more, with a new child.
                LOG.warning("%s; starting it again", exc)
                self._process = None
            process = self._ensure()
            try:
                return self._exchange(process, message, limit)
            except ProcessEnded:
                self._process = None
                raise

    def _ensure(self) -> subprocess.Popen[bytes]:
        """The child, with its model loaded; started if there is none."""

        process = self._process
        if process is not None and process.poll() is None:
            return process
        if self._closed:
            raise TranscriptionError("This speech model was let go")
        started = time.perf_counter()
        self._process = None
        process = subprocess.Popen(
            python_command("talkies.engine_process"),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            bufsize=0,
        )
        assert process.stdin is not None
        os.set_blocking(process.stdin.fileno(), False)  # a child that reads nothing: see _talk
        # A model still to be fetched (transcription.offline off) takes as long as it takes.
        config = self._planned.config
        here = config.offline or speech_model.on_disk(config.model)
        try:
            message = json.dumps(self._asked).encode() + b"\n"
            self._exchange(process, message, LOAD_SECONDS if here else None)
        except Exception:
            _stop(process)
            raise
        self._process = process
        LOG.info("The speech model's process was ready in %.1f s", time.perf_counter() - started)
        return process

    def _exchange(
        self, process: subprocess.Popen[bytes], message: bytes, limit: float | None
    ) -> Any:
        """Send ``message``; the child's answer, within ``limit`` seconds (None: however long)."""

        try:
            line = _talk(process, message, limit)
        except TimeoutError:
            _stop(process, now=True)
            raise ProcessEnded(f"The speech model didn’t answer in {limit:.0f} s") from None
        except OSError:  # it ended before it had read everything
            line = b""
        if not line:
            _stop(process)
            raise ProcessEnded(f"The speech model’s process ended ({process.returncode})")
        answer = json.loads(line)
        self._state = answer.get("state") or self._state
        if "error" in answer:
            kind = ModelUnavailableError if answer.get("unavailable") else TranscriptionError
            raise kind(answer["error"])
        return answer["result"]


def _talk(process: subprocess.Popen[bytes], message: bytes, limit: float | None) -> bytes:
    """Write ``message``, then read one line; b"" if the child ended first. Never blocks past
    ``limit``, not even on a child that can't be killed (stuck in a driver)."""

    assert process.stdin is not None and process.stdout is not None
    to, back = process.stdin.fileno(), process.stdout.fileno()
    deadline = None if limit is None else time.monotonic() + limit

    def ready(pipe: int, event: int) -> None:
        poll = select.poll()
        poll.register(pipe, event)
        left = None if deadline is None else max(0.0, deadline - time.monotonic()) * 1000
        if not poll.poll(left):
            raise TimeoutError

    rest = memoryview(message)
    while rest:
        ready(to, select.POLLOUT)
        with contextlib.suppress(BlockingIOError):  # less room than it said: look again
            rest = rest[os.write(to, rest[: 1 << 16]) :]
    line = bytearray()
    while not line.endswith(b"\n"):
        ready(back, select.POLLIN)
        read = os.read(back, 1 << 16)
        if not read:
            return b""
        line += read
    return bytes(line)


def _seconds(audio_path: Path) -> float:
    """At least how long a recording is, for the limit: from its size, 16 kHz mono in a WAV and
    a very low bit rate in anything else."""

    try:
        size = audio_path.stat().st_size
    except OSError:
        return 0.0  # the child says what is wrong with it
    return size / (32000 if audio_path.suffix.lower() == ".wav" else 2000)


def _has(engine: Any, name: str) -> bool:
    return getattr(engine, name, None) is not None


def _stop(process: subprocess.Popen[bytes], *, now: bool = False) -> None:
    """End a child by closing its input; kill one that doesn't, or at once with ``now``. One stuck
    in a driver outlives even that until the driver lets go: it is left behind, not waited for."""

    if now:
        process.kill()
    for pipe in (process.stdin, process.stdout):
        if pipe is not None:
            with contextlib.suppress(OSError):
                pipe.close()
    try:
        process.wait(timeout=STOP_SECONDS)
    except subprocess.TimeoutExpired:
        process.kill()
        try:
            process.wait(timeout=STOP_SECONDS)
        except subprocess.TimeoutExpired:
            LOG.error("The speech model's process (%d) can't be ended", process.pid)


# ---- in the child -----------------------------------------------------------------------------


def serve(requests: BinaryIO, replies: BinaryIO) -> None:
    """Make and load what the first line asks for, then answer until ``requests`` closes."""

    line = requests.readline()
    if not line:
        return
    asked = json.loads(line)
    config = TranscriptionConfig(**asked["config"])
    engine = None
    try:
        # What hears everything said has no network, but to fetch a model that isn't here yet
        # when the user lets it (transcription.offline off). The one that loads, which may stand
        # in for the one wanted.
        loads = transcriber.resolve_model(config, strict=asked["strict"])
        if config.offline or speech_model.on_disk(loads):
            outbound.stay_here()
        engine = transcriber.make_transcriber(
            config,
            fallback=asked["fallback"],
            strict=asked["strict"],
        )
        engine.load()
    except Exception as exc:  # noqa: BLE001 - raised in the service
        LOG.exception("The speech model could not load")
        _answer(replies, engine, error=exc)
        return
    _answer(replies, engine)
    while line := requests.readline():
        request = json.loads(line)
        audio = requests.read(request["bytes"])
        if len(audio) < request["bytes"]:
            return  # the service ended while it sent this
        try:
            _answer(replies, engine, _run(engine, request, audio))
        except BrokenPipeError:
            return
        except Exception as exc:  # noqa: BLE001 - raised in the service
            _answer(replies, engine, error=exc)


def _run(engine: Any, request: dict[str, Any], audio: bytes) -> Any:
    vocabulary = request.get("vocabulary", [])
    if (
        not isinstance(vocabulary, list)
        or len(vocabulary) > own_words.MOST_WORDS
        or any(not isinstance(word, str) for word in vocabulary)
    ):
        raise ValueError("Invalid recording vocabulary")
    # Legacy requests explicitly hear no scoped words. Restore the prior context on errors
    # too, so one client never leaves its names behind for the next recording.
    with own_words.listening_for(vocabulary):
        engine = transcriber.in_language(engine, request.get("language") or "")
        if request["op"] == "transcribe":
            return engine.transcribe(Path(request["path"]))
        import numpy as np

        samples = np.frombuffer(audio, dtype="<f4").astype(np.float32)
        if request["op"] == "language":
            return transcriber.spoken_language(engine, samples)
        if request["op"] == "speech":
            return find_speech(samples, 16000)
        if request["op"] == "chances":
            return chunks.speech_chances(samples).tolist()
        words = getattr(engine, "transcribe_words", None)
        if request["op"] == "words" and words is not None:
            # List subclasses lose attributes in JSON. Keep decoder evidence
            # inside this private pipe, restoring the four-field result on receipt.
            return [
                (*segment, segment[3].inner)
                if len(segment) == 4 and isinstance(segment[3], chunks.WordStarts)
                else segment
                for segment in words(samples, careful=request["careful"])
            ]
        return engine.transcribe_samples(samples)


def _answer(
    replies: BinaryIO, engine: Any, result: Any = None, *, error: Exception | None = None
) -> None:
    message: dict[str, Any] = {"result": result}
    if error is not None:
        message = {"error": str(error), "unavailable": isinstance(error, ModelUnavailableError)}
    if engine is not None:
        message["state"] = {
            "config": asdict(engine.config),
            "backend": engine.backend,
            "words": _has(engine, "transcribe_words"),
        }
    # default=float: a model's own numbers can be NumPy's.
    replies.write(json.dumps(message, default=float).encode() + b"\n")
    replies.flush()


def main() -> int:
    logging.basicConfig(level=logging.INFO, format=LOG_FORMAT)
    outbound.guard()  # until serve knows whether the model is here
    # Ctrl-C in a terminal reaches the whole group; the service ends this by closing its input.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    # Answers go to the original output; anything a library prints goes to the log.
    replies = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)
    serve(sys.stdin.buffer, replies)
    logging.shutdown()
    os._exit(0)  # at once: the libraries' own endings take time and free nothing more


if __name__ == "__main__":
    raise SystemExit(main())
