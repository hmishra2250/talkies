"""The Qwen3-ASR worker: runs in the Qwen runtime's own Python, not in Talkies' (see qwen.py).

Talkies starts it as ``python -I qwen_worker.py --model <folder> --device auto``. It loads the
model, says it is ready, then transcribes one request at a time until its input closes (Talkies
quit or let go of the model) or it is asked to quit.

The protocol is one JSON line per message. A request is a line such as
``{"op": "transcribe", "samples": 16000}`` followed by that many float32 samples (16 kHz mono,
little-endian). Each reply is one JSON line on the original stdout:

- ``{"ready": true, ...}`` once the model is loaded;
- then ``{"text": ..., "language": ...}`` or ``{"error": ...}`` for each request.

Anything the libraries print goes to stderr, so it can't corrupt a reply.

Only the standard library is imported at the top: Talkies' tests import this file without
PyTorch.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, BinaryIO, TextIO

SAMPLE_RATE = 16000
# As in Run 2's measurement. A piece is at most 25 s, about 150 tokens of Hindi or English.
MAX_NEW_TOKENS = 448


def pick_device(torch: Any, wanted: str) -> tuple[str, Any]:
    """Where the model runs, and in which precision: the Apple GPU (MPS) in float16, as Run 2
    measured it; an NVIDIA GPU in bfloat16 (float16 where the GPU lacks bfloat16); else the CPU
    in float32. ``wanted`` is transcription.device: "auto", "cpu" or "cuda"."""

    if wanted in {"auto", "cuda"} and torch.cuda.is_available():
        bf16 = getattr(torch.cuda, "is_bf16_supported", lambda: False)()
        return "cuda:0", torch.bfloat16 if bf16 else torch.float16
    mps = getattr(torch.backends, "mps", None)
    if wanted == "auto" and mps is not None and mps.is_available():
        return "mps", torch.float16
    return "cpu", torch.float32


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


def serve(model: Any, requests: BinaryIO, replies: TextIO, release: Any = None) -> None:
    """Answer requests until the input closes or a quit arrives. ``model`` has
    ``transcribe(samples) -> (text, language)``."""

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
            text, language = model.transcribe(samples)
            reply(replies, {"text": text, "language": language})
        except Exception as exc:  # noqa: BLE001 - said to Talkies, which raises it there
            reply(replies, {"error": f"{type(exc).__name__}: {exc}"})
        finally:
            if release is not None:
                release()


def reply(replies: TextIO, message: dict[str, Any]) -> None:
    replies.write(json.dumps(message, ensure_ascii=False) + "\n")
    replies.flush()


class _Qwen:
    def __init__(self, folder: str, wanted: str, threads: int) -> None:
        import torch
        from qwen_asr import Qwen3ASRModel

        if threads > 0:
            torch.set_num_threads(threads)
        self.torch = torch
        self.device, dtype = pick_device(torch, wanted)
        self.precision = str(dtype).removeprefix("torch.")
        self.model = Qwen3ASRModel.from_pretrained(
            folder, dtype=dtype, device_map=self.device, max_new_tokens=MAX_NEW_TOKENS
        )

    def transcribe(self, samples: Any) -> tuple[str, str | None]:
        # language=None: the model hears which language is spoken, and keeps English words in
        # Latin script within Hindi. Run 2 measured it this way.
        result = self.model.transcribe(audio=(samples, SAMPLE_RATE), language=None)[0]
        return (result.text or "").strip(), getattr(result, "language", None) or None

    def release(self) -> None:
        """Hand the GPU's cached buffers back between requests, as parakeet.py does for MLX."""

        if self.device == "mps":
            self.torch.mps.empty_cache()
        elif self.device.startswith("cuda"):
            self.torch.cuda.empty_cache()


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
    parser.add_argument("--device", default="auto", choices=("auto", "cpu", "cuda"))
    parser.add_argument("--threads", type=int, default=0)
    args = parser.parse_args(argv)
    # Replies go to the original stdout; everything else printed goes to stderr.
    replies = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    stay_here()
    try:
        model = _Qwen(args.model, args.device, args.threads)
        import numpy as np

        model.transcribe(np.zeros(SAMPLE_RATE, dtype=np.float32))  # compile the kernels now
        model.release()
    except Exception as exc:  # noqa: BLE001 - said to Talkies, which shows it
        reply(replies, {"ready": False, "error": f"{type(exc).__name__}: {exc}"})
        return 1
    import qwen_asr

    reply(
        replies,
        {
            "ready": True,
            "device": model.device,
            "precision": model.precision,
            "torch": model.torch.__version__,
            "qwen_asr": getattr(qwen_asr, "__version__", None) or _version("qwen-asr"),
        },
    )
    serve(model, sys.stdin.buffer, replies, model.release)
    return 0


def _version(package: str) -> str | None:
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version(package)
    except PackageNotFoundError:
        return None


if __name__ == "__main__":
    raise SystemExit(main())
