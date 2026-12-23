"""Turns lines into vectors, in a process of its own (see meaning.py): the model's memory goes
back to the computer when the process ends, and its work gives way to everything else's.

Talkies starts it as ``python -I -m talkies.meaning_worker --model <folder>``. It loads the model,
says it is ready, then answers one JSON line with another until its input closes:

- ``{"lines": ["...", ...]}`` gets ``{"vectors": "<base64>"}``, one row of int8 for each line;
- ``{"question": "..."}`` gets the same, for the question.

Vectors of a line and of a question that it answers point the same way. EmbeddingGemma 2 is told
which of the two it is reading by what is written before the text, and its first 256 numbers can
be used without the other 512 (its authors measured the loss: 60.4 for 61.4 on their
multilingual benchmark).
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
from pathlib import Path
from typing import Any

from . import outbound
from .platform import give_way, numpy_on_one_thread

DIMENSIONS = 256
QUESTION = "task: search result | query: "
LINE = "title: none | text: "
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
            str(folder / "onnx" / "model_q4.onnx"), options, providers=["CPUExecutionProvider"]
        )
        # The model reads pictures and sound too: it is given none.
        self.nothing = {
            given.name: np.zeros(
                [size if isinstance(size, int) else 0 for size in given.shape],
                np.float16 if "float16" in given.type else np.float32,
            )
            for given in self.session.get_inputs()
            if given.name.endswith("_features")
        }

    def vectors(self, texts: list[str]) -> Any:
        """A row of int8 for each text, pointing where the text's vector does. One at a time:
        lines differ in length, and padding them to the longest costs what a batch saves."""

        np = self.np
        rows = np.zeros((len(texts), DIMENSIONS), np.int8)
        for row, text in zip(rows, texts, strict=True):
            ids = np.array([self.tokenizer.encode(text).ids], np.int64)
            given = {"input_ids": ids, "attention_mask": np.ones_like(ids), **self.nothing}
            vector = self.session.run(["sentence_embedding"], given)[0][0][:DIMENSIONS]
            row[:] = np.rint(vector / max(float(np.abs(vector).max()), 1e-9) * 127)
        return rows


def answer(model: Any, request: dict[str, Any]) -> dict[str, Any]:
    if "question" in request:
        texts = [QUESTION + str(request["question"])]
    else:
        texts = [LINE + str(line) for line in request["lines"]]
    return {"vectors": base64.b64encode(model.vectors(texts).tobytes()).decode("ascii")}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m talkies.meaning_worker")
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--threads", type=int, default=1)
    options = parser.parse_args(argv)
    give_way(NICENESS)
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
    numpy_on_one_thread()
    outbound.stay_here()  # it reads meetings
    raise SystemExit(main())
