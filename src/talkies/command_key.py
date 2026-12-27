"""Command Mode's key: press it with text selected, say what to do with the text, press it again.

A shortcut the user chooses (``behavior.command_key``, none until then), heard as a transform's
and Read aloud's are. The menu's line and ``talkies command`` begin the same recording.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .daemon import TalkiesService

NAME = "Command Mode"
KEY_NAME = "\tcommand"  # its name among the transforms' shortcuts, which nobody can type
CANCEL = "command_cancel"  # what the Mac's listener says of Esc while it listens
MODE = "command"  # the recording's
START = {"command": "start", "mode": MODE, "hands_free": True}


def listening(service: TalkiesService) -> bool:
    """Whether what to do is being said now, which Esc cancels. Takes no lock: the Mac's event
    tap asks."""

    active = service.active
    return active is not None and active.mode == MODE


def press(service: TalkiesService) -> dict[str, Any]:
    """Begins to listen, or does what was said. Never ends another recording: a meeting goes on,
    and the pill says what is in the way."""

    return _end(service, "stop") or service.handle({**START, "source": "hotkey"})


def cancel(service: TalkiesService) -> dict[str, Any]:
    return _end(service, "cancel") or {"ok": False, "error": "Nothing is being recorded"}


def _end(service: TalkiesService, command: str) -> dict[str, Any] | None:
    """The end of its own recording, by name: one begun meanwhile is another's."""

    active = service.active
    if active is None or active.mode != MODE:
        return None
    return service.handle({"command": command, "source": "hotkey", "recording": active.capture_id})
