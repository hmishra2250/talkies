"""Turns lines into vectors, in a process of its own (see meaning.py): the model's memory goes
back to the computer when the process ends, and its work gives way to everything else's.

Talkies starts it as ``python -I -m talkies.meaning_worker --model <folder>``. It loads the model,
says it is ready, then answers one JSON line with another until its input closes:

- ``{"lines": ["...", ...]}`` gets ``{"vectors": "<base64>"}``, one row of int8 for each line;
- ``{"question": "..."}`` gets the same, for the question.

The vectors of a line and of a question that it answers point the same way. Rounding their 384
numbers to a byte each cost nothing on the test set (scripts/ask_eval).
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
from pathlib import Path
from typing import Any

DIMENSIONS = 384
# Tokens of one text the model reads: far more than a line has (passages.MAX_LINE_CHARS).
TOKENS = 512
# Below dictation, calls and their transcription.
NICENESS = 10


class Model:
    """The model in ONNX Runtime, which Talkies ships for Whisper's voice detector."""

    def __init__(self, folder: Path, threads: int) -> None:
        import numpy as np
        import onnxruntime
        from tokenizers import Tokenizer

        self.np = np
        self.tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        self.tokenizer.no_padding()
        self.tokenizer.enable_truncation(TOKENS)
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
        options.log_severity_level = 3
        # Threads that wait by spinning keep a laptop's fan on between lines, and the arena
        # keeps the memory of the longest line it has seen.
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        options.enable_cpu_mem_arena = False
        self.session = onnxruntime.InferenceSession(
            str(folder / "onnx" / "model_int8.onnx"), options, providers=["CPUExecutionProvider"]
        )
        self.output = self.session.get_outputs()[0].name

    def vectors(self, texts: list[str]) -> Any:
        """A row of int8 for each text, pointing where the text's vector does. One at a time:
        lines differ in length, and padding them to the longest costs what a batch saves."""

        np = self.np
        rows = np.zeros((len(texts), DIMENSIONS), np.int8)
        for row, text in zip(rows, texts, strict=True):
            ids = np.array([self.tokenizer.encode(text).ids], np.int64)
            given = {"input_ids": ids, "attention_mask": np.ones_like(ids)}
            # The first token's: what this model says of the text as a whole.
            vector = self.session.run([self.output], given)[0][0, 0]
            row[:] = np.rint(vector / max(float(np.abs(vector).max()), 1e-9) * 127)
        return rows


def answer(model: Any, request: dict[str, Any]) -> dict[str, Any]:
    texts = [request["question"]] if "question" in request else request["lines"]
    texts = [str(text) for text in texts]
    return {"vectors": base64.b64encode(model.vectors(texts).tobytes()).decode("ascii")}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m talkies.meaning_worker")
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--threads", type=int, default=2)
    options = parser.parse_args(argv)
    if hasattr(os, "nice"):
        os.nice(NICENESS)
    # Replies go to the original stdout; anything a library prints goes to stderr.
    replies = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)

    def reply(message: dict[str, Any]) -> None:
        replies.write(json.dumps(message) + "\n")
        replies.flush()

    try:
        model = Model(options.model, options.threads)
    except Exception as exc:  # noqa: BLE001 - said to Talkies, which logs it
        reply({"error": f"{type(exc).__name__}: {exc}"})
        return 1
    reply({"ready": True})
    for line in sys.stdin.buffer:
        try:
            reply(answer(model, json.loads(line)))
        except Exception as exc:  # noqa: BLE001 - the next request may be fine
            reply({"error": f"{type(exc).__name__}: {exc}"})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
