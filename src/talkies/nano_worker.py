"""The Cohere Transcribe 2 worker: runs in the Cohere runtime's own Python, not in Talkies'
(see nano.py).

Talkies starts it as ``python -I nano_worker.py --model <folder>``. It loads the model with
mlx-audio, transcribes a second of silence (so the first dictation doesn't wait for the GPU
kernels), says it is ready, then transcribes one request at a time until its input closes
(Talkies quit or let go of the model) or it is asked to quit.

The protocol is qwen_worker.py's: one JSON line per message. A request is a line such as
``{"op": "transcribe", "samples": 16000}`` followed by that many float32 samples (16 kHz mono,
little-endian). Each reply is one JSON line on the original stdout:

- ``{"ready": true, ...}`` once the model is loaded;
- then ``{"text": ..., "peak_bytes": ...}`` or ``{"error": ...}`` for each request.

After every request MLX's cache of freed buffers is cleared: without that the worker's footprint
grew to 11.4 GB over Run 11's clips; with it Nano peaked at 1.83 GB.

The pinned 4-bit Nano choice and compatible explicit local weights use ``--fast``; requests
may include ``words`` for a local acoustic vocabulary check. Large and the original Nano
weights keep the mlx-audio generation path.

Only the standard library is imported at the top: Talkies' tests import this file without MLX.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, BinaryIO, TextIO

SAMPLE_RATE = 16000
LANGUAGE = "en"  # Talkies uses Nano for English only


def read_exactly(stream: BinaryIO, size: int) -> bytes:
    chunks = []
    left = size
    while left > 0:
        chunk = stream.read(left)
        if not chunk:
            raise EOFError("the input ended inside a request")
        chunks.append(chunk)
        left -= len(chunk)
    return b"".join(chunks)


def serve(model: Any, requests: BinaryIO, replies: TextIO) -> None:
    """Answer requests until the input closes or a quit arrives. ``model`` has
    ``transcribe(samples) -> text``, ``release()`` (after every request) and ``peak() -> bytes``
    (the most memory the last request held, or None)."""

    import numpy as np

    while True:
        line = requests.readline()
        if not line:
            return
        try:
            request = json.loads(line)
        except ValueError:
            reply(replies, {"error": "not a request"})
            continue
        if request.get("op") == "quit":
            return
        count = int(request.get("samples") or 0)
        data = read_exactly(requests, count * 4)
        try:
            samples = np.frombuffer(data, dtype="<f4").astype(np.float32)
            if getattr(model, "fast", None) is not None:
                words = request.get("words") or []
                if not isinstance(words, list) or not all(isinstance(word, str) for word in words):
                    raise ValueError("not a list of vocabulary words")
                text = model.fast.text(samples, tuple(words[:2000]))
            else:
                text = model.transcribe(samples)
            reply(replies, {"text": text, "peak_bytes": model.peak()})
        except Exception as exc:  # noqa: BLE001 - said to Talkies, which raises it there
            reply(replies, {"error": f"{type(exc).__name__}: {exc}"})
        finally:
            model.release()


def reply(replies: TextIO, message: dict[str, Any]) -> None:
    replies.write(json.dumps(message, ensure_ascii=False) + "\n")
    replies.flush()


class _Nano:
    """Nano through mlx-audio, called as Run 11 measured it."""

    def __init__(self, folder: str, *, fast: bool = False) -> None:
        import mlx.core as mx
        from mlx_audio.stt.utils import load_model

        self.mx = mx
        self.model = load_model(folder)
        self.fast = None
        if fast:
            # -I omits the script directory. Only add this installed package's trusted root,
            # never the working directory or an environment-provided Python search path.
            from pathlib import Path

            sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
            from talkies.nano_fast import FastNano

            self.fast = FastNano(self.model)

    def transcribe(self, samples: Any) -> str:
        result = self.model.generate(self.mx.array(samples), language=LANGUAGE)
        text = getattr(result, "text", result)
        return (text if isinstance(text, str) else str(text)).strip()

    def release(self) -> None:
        """Hand MLX's freed buffers back to the system, as parakeet.py does after each
        transcription; the peak is measured afresh for the next request."""

        self.mx.clear_cache()
        self.mx.reset_peak_memory()

    def peak(self) -> int | None:
        return int(self.mx.get_peak_memory())


def stay_here() -> None:
    """No network for this process: it was given a model that is on disk and the user's audio.
    HF_HUB_OFFLINE says so to one library; this holds for whatever Python code asks. (Talkies'
    own processes have outbound.guard, which this environment can't import.)"""

    def watch(event: str, args: tuple[Any, ...]) -> None:
        if event in {"socket.connect", "socket.sendto", "socket.sendmsg"}:
            outside = isinstance(args[1], tuple) and args[1][0] not in {"127.0.0.1", "::1"}
        elif event in {"socket.getaddrinfo", "socket.gethostbyname"}:
            outside = args[0] not in {None, "", "localhost", "127.0.0.1", "::1"}
        else:
            return
        if outside:
            raise ConnectionError("the speech model's process may not use the network")

    sys.addaudithook(watch)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, help="the model's folder")
    parser.add_argument(
        "--fast", action="store_true", help="4-bit Nano reader with vocabulary checks"
    )
    args = parser.parse_args(argv)
    # Replies go to the original stdout; everything else printed goes to stderr.
    replies = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    stay_here()
    try:
        model = _Nano(args.model, fast=args.fast)
        import numpy as np

        silence = np.zeros(SAMPLE_RATE, dtype=np.float32)
        if model.fast is not None:
            model.fast.text(silence)
        else:
            model.transcribe(silence)  # compile the kernels now
        model.release()
    except Exception as exc:  # noqa: BLE001 - said to Talkies, which shows it
        reply(replies, {"ready": False, "error": f"{type(exc).__name__}: {exc}"})
        return 1
    reply(
        replies,
        {
            "ready": True,
            "device": "gpu",
            "fast": args.fast,
            "mlx": _version("mlx"),
            "mlx_audio": _version("mlx-audio"),
            "weights_bytes": int(model.mx.get_active_memory()),
        },
    )
    serve(model, sys.stdin.buffer, replies)
    return 0


def _version(package: str) -> str | None:
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version(package)
    except PackageNotFoundError:
        return None


if __name__ == "__main__":
    raise SystemExit(main())
