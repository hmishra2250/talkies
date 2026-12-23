"""Who writes meeting notes: a model on this computer, or a subscription the owner already has
(Claude Code, OpenAI Codex) through its CLI. See base.Provider."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .base import Provider, ProviderError, SendingOff, SessionMissing, ToolUseAttempted
from .cli import ClaudeCLI, CodexCLI, find_cli
from .local import LocalProvider

__all__ = [
    "CLI_PROVIDERS",
    "PROVIDERS",
    "ClaudeCLI",
    "CodexCLI",
    "LocalProvider",
    "Provider",
    "ProviderError",
    "SendingOff",
    "SessionMissing",
    "ToolUseAttempted",
    "cli_provider",
    "notes_providers",
]

# Provider id -> (class, the command it runs).
CLI_PROVIDERS: dict[str, tuple[type[ClaudeCLI] | type[CodexCLI], str]] = {
    "claude-cli": (ClaudeCLI, "claude"),
    "codex-cli": (CodexCLI, "codex"),
}
PROVIDERS = ("local", *CLI_PROVIDERS)


def cli_provider(
    provider_id: str, *, model: str = "", find: Callable[[str], str | None] = find_cli
) -> ClaudeCLI | CodexCLI | None:
    """The CLI provider, or None when its CLI isn't installed."""

    cls, command = CLI_PROVIDERS[provider_id]
    executable = find(command)
    return cls(executable, model=model) if executable else None


def notes_providers(
    current: str = "local", *, find: Callable[[str], str | None] = find_cli
) -> list[dict[str, Any]]:
    """The choices for "Write meeting notes with": this computer, and each CLI that is installed
    (and the one chosen, if its CLI has gone, so the window can say so)."""

    choices: list[dict[str, Any]] = [{"id": "local", "label": "A model on this computer"}]
    for provider_id, (cls, command) in CLI_PROVIDERS.items():
        executable = find(command)
        if not executable and provider_id != current:
            continue
        provider = cls(executable or command)
        choices.append(
            {
                "id": provider_id,
                "name": provider.program,
                "label": f"{provider.program}, on your {provider.plan}",
                "consent": provider.consent,
                "installed": bool(executable),
            }
        )
    return choices
