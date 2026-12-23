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
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import signal
import subprocess
import sys
import time
from dataclasses import asdict
from pathlib import Path
from threading import Lock
from typing import Any, BinaryIO

from . import parakeet, transcriber
from .config import TranscriptionConfig
from .platform import python_command
from .transcriber import ModelUnavailableError, TranscriptionError

LOG = logging.getLogger(__name__)

LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"  # the service's (cli.py)
STOP_SECONDS = 5  # for a child told to end, before it is killed


def make_transcriber(
    config: TranscriptionConfig, *, fallback: bool = False, strict: bool = False
) -> Any:
    """transcriber.make_transcriber for the service: in a child process, except with MLX."""

    if parakeet.use_mlx():
        return transcriber.make_transcriber(config, fallback=fallback, strict=strict)
    return EngineProcess(config, fallback=fallback, strict=strict)


class ProcessEnded(TranscriptionError):
    """The child ended before it answered (killed for its memory, a crash in the GPU's driver)."""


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
        return process is not None and process.poll() is None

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

        text, metadata = self._ask(
            {"op": "transcribe", "path": str(audio_path), "language": language}
        )
        return text, metadata

    def transcribe_samples(
        self, samples: Any, *, language: str | None = None
    ) -> list[tuple[float, float, str]]:
        asked = {"op": "samples", "language": language}
        return [tuple(segment) for segment in self._ask(asked, samples)]

    def in_language(self, language: str) -> Any:
        """See transcriber.in_language, which the child asks about its own engine: that may not
        be the one planned here, and one that isn't told a language transcribes as it always
        does."""

        return transcriber.InLanguage(self, language)

    @property
    def transcribe_words(self) -> Any:
        """As the engine's own: None for a Whisper, which gives no word times."""

        if self._state:
            return self._words if self._state["words"] else None
        return self._words if _has(self._planned, "transcribe_words") else None

    def _words(self, samples: Any, *, careful: bool = False) -> list[tuple[Any, ...]]:
        return [
            tuple(segment) for segment in self._ask({"op": "words", "careful": careful}, samples)
        ]

    def close(self) -> None:
        """End the child, after what it is transcribing: all of its memory is free again."""

        with self._lock:
            self._closed = True
            process, self._process = self._process, None
        if process is not None:
            _stop(process)

    # ---- the child --------------------------------------------------------------------------

    def _ask(self, request: dict[str, Any], samples: Any = None) -> Any:
        import numpy as np

        audio = b"" if samples is None else np.asarray(samples, dtype="<f4").tobytes()
        with self._lock:
            self._ensure()
            try:
                return self._exchange({**request, "bytes": len(audio)}, audio)
            except ProcessEnded as exc:
                # The recording is still here: once more, with a new child.
                LOG.warning("%s; starting it again", exc)
                self._ensure()
                return self._exchange({**request, "bytes": len(audio)}, audio)

    def _ensure(self) -> None:
        if self.loaded:
            return
        if self._closed:
            raise TranscriptionError("This speech model was let go")
        started = time.perf_counter()
        self._process = None
        process = subprocess.Popen(
            python_command("talkies.engine_process"),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        )
        try:
            self._exchange(self._asked, process=process)
        except Exception:
            _stop(process)
            raise
        self._process = process
        LOG.info("The speech model's process was ready in %.1f s", time.perf_counter() - started)

    def _exchange(
        self,
        message: dict[str, Any],
        audio: bytes = b"",
        *,
        process: subprocess.Popen[bytes] | None = None,
    ) -> Any:
        child = process or self._process
        assert child is not None and child.stdin is not None and child.stdout is not None
        line = b""
        with contextlib.suppress(OSError):  # it ended: said below
            child.stdin.write(json.dumps(message).encode() + b"\n" + audio)
            child.stdin.flush()
            line = child.stdout.readline()
        if not line.endswith(b"\n"):
            _stop(child)
            raise ProcessEnded(f"The speech model’s process ended ({child.returncode})")
        answer = json.loads(line)
        self._state = answer.get("state") or self._state
        if "error" in answer:
            kind = ModelUnavailableError if answer.get("unavailable") else TranscriptionError
            raise kind(answer["error"])
        return answer["result"]


def _has(engine: Any, name: str) -> bool:
    return getattr(engine, name, None) is not None


def _stop(process: subprocess.Popen[bytes]) -> None:
    """End a child by closing its input; kill one that doesn't."""

    for pipe in (process.stdin, process.stdout):
        if pipe is not None:
            with contextlib.suppress(OSError):
                pipe.close()
    try:
        process.wait(timeout=STOP_SECONDS)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


# ---- in the child -----------------------------------------------------------------------------


def serve(requests: BinaryIO, replies: BinaryIO) -> None:
    """Make and load what the first line asks for, then answer until ``requests`` closes."""

    line = requests.readline()
    if not line:
        return
    asked = json.loads(line)
    engine = None
    try:
        engine = transcriber.make_transcriber(
            TranscriptionConfig(**asked["config"]),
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
    engine = transcriber.in_language(engine, request.get("language") or "")
    if request["op"] == "transcribe":
        return engine.transcribe(Path(request["path"]))
    import numpy as np

    samples = np.frombuffer(audio, dtype="<f4").astype(np.float32)
    words = getattr(engine, "transcribe_words", None)
    if request["op"] == "words" and words is not None:
        return words(samples, careful=request["careful"])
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
