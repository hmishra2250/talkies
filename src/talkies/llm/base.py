"""What every model that writes meeting notes offers, wherever it runs."""

from __future__ import annotations

from typing import Any, Protocol


class ProviderError(RuntimeError):
    """The model didn't answer: not signed in, timed out, or it failed. Never holds the prompt."""


class SendingOff(ProviderError):
    """Nothing was sent: "Never send anything" is on, or it couldn't be recorded (outbound.py)."""


class ToolUseAttempted(ProviderError):
    """A CLI tried to use a tool (run a command, read a file): the run was stopped."""


class SessionMissing(ProviderError):
    """A CLI couldn't resume a chat's session: it was deleted, expired, or isn't in its folder."""


class Provider(Protocol):
    id: str  # "local" | "claude-cli" | "codex-cli"
    name: str  # what the pill and the window call it: "llama3.2", "Claude", "Codex"
    cloud: bool  # whether what it is given leaves this computer
    company: str  # where it goes when it does ("Anthropic", "OpenAI"); "" on this computer
    # How much of a meeting it reads at once; a longer one is written up in parts.
    window_chars: int

    def complete(self, system: str, prompt: str, *, timeout: float) -> str:
        """One reply to ``prompt``, with ``system`` as its instructions. A cloud provider also
        takes ``gate`` (see cli.run_cli), passed just before the prompt leaves."""
        ...

    def describe(self) -> dict[str, Any]:
        """The provider as the window shows it (no secrets, nothing from a meeting)."""
        ...

    @property
    def summary_label(self) -> str:
        """Who wrote the notes, as kept with them ("Ollama · llama3.2")."""
        ...
