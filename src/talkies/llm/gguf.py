"""A notes model loaded from a local GGUF file only while a reply is being written.

The existing llama.cpp server lifecycle binds a free loopback port and verifies its owner.
Each reply stops that server in a finally block, returning its memory even after a failure.
Discovery checks the file and executable without loading model weights.
"""

from __future__ import annotations

import atexit
import threading
import time
from pathlib import Path
from typing import Any

from .. import shadow
from ..writeup import LocalModel, chat
from .base import ProviderError

# A manual write-up can arrive while automatic notes are running. Keep one file model in RAM.
_RUN_LOCK = threading.Lock()
CONTEXT = 16_384


class FileProvider:
    id = "local"
    cloud = False
    company = ""
    window_chars = 24_000

    def __init__(self, model: Path, executable: str) -> None:
        self.path = model
        self.name = model.name
        self.executable = executable

    def complete(self, system: str, prompt: str, *, timeout: float) -> str:
        return self.converse(system, prompt, history=[], timeout=timeout)

    def converse(
        self, system: str, prompt: str, *, history: list[tuple[str, str]], timeout: float
    ) -> str:
        deadline = time.monotonic() + timeout
        if not _RUN_LOCK.acquire(timeout=max(0, timeout)):
            raise ProviderError("The local notes model is busy. Try again when it finishes.")
        try:
            server = shadow.EditorServer(
                str(self.path), self.executable, context=CONTEXT, parallel=1
            )
            atexit.register(server.close)
            try:
                server.start(timeout=max(0, min(shadow.START_TIMEOUT, deadline - time.monotonic())))
                left = deadline - time.monotonic()
                if left <= 0:
                    raise ProviderError("The local notes model took too long to start.")
                finished: list[str] = []
                reply = chat(
                    LocalModel("llama.cpp", f"{server.url}/v1", self.name),
                    system,
                    prompt,
                    history=history,
                    timeout=left,
                    finish_reasons=finished,
                )
                if "length" in finished:
                    raise ProviderError("The local notes model's reply was cut short. Try again.")
                return reply
            finally:
                try:
                    server.close()
                finally:
                    atexit.unregister(server.close)
        finally:
            _RUN_LOCK.release()

    def describe(self) -> dict[str, Any]:
        return {
            "provider": self.id,
            "server": "llama.cpp (on demand)",
            "url": "",
            "model": self.name,
            "cloud": False,
        }

    @property
    def summary_label(self) -> str:
        return f"llama.cpp · {self.name}"


def file_provider(url: str, model: str) -> FileProvider | None:
    """Use an explicit absolute GGUF path with no model-server URL; otherwise let discovery run."""
    path = Path(model)
    if url or not path.is_absolute() or path.suffix.lower() != ".gguf":
        return None
    if not path.is_file():
        raise ProviderError("The local meeting notes model file is missing. Choose it again.")
    executable = shadow.find_llama_server()
    if executable is None:
        raise ProviderError(
            "llama-server isn't installed. Install llama.cpp to use this notes file."
        )
    return FileProvider(path, executable)
