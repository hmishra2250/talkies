"""The model on this computer (Ollama, LM Studio, llama.cpp), as a provider."""

from __future__ import annotations

from typing import Any

from ..writeup import LocalModel, chat
from .base import ProviderError


class LocalProvider:
    id = "local"
    cloud = False
    company = ""
    # A local model's context is small (Ollama's default is 4096 tokens unless
    # OLLAMA_CONTEXT_LENGTH is raised): a longer meeting is written up in parts.
    window_chars = 24_000

    def __init__(self, local: LocalModel) -> None:
        self.local = local
        self.name = local.model

    def complete(self, system: str, prompt: str, *, timeout: float) -> str:
        finished: list[str] = []
        reply = chat(self.local, system, prompt, timeout=timeout, finish_reasons=finished)
        if "length" in finished:  # half a sentence can say the opposite of the whole one
            raise ProviderError("The local notes model's reply was cut short. Try again.")
        return reply

    def converse(
        self, system: str, prompt: str, *, history: list[tuple[str, str]], timeout: float
    ) -> str:
        """A chat's next reply: the model keeps nothing, so its earlier turns go every time."""
        return chat(self.local, system, prompt, timeout=timeout, history=history)

    def describe(self) -> dict[str, Any]:
        return {
            "provider": self.id,
            "server": self.local.server,
            "url": self.local.url,
            "model": self.local.model,
            "cloud": False,
        }

    @property
    def summary_label(self) -> str:
        return f"{self.local.server} · {self.local.model}"
