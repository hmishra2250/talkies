"""Meeting context for the user's AI assistant: the "Ask about this meeting" companion.

Builds a prompt from the live (or just-finished) meeting transcript: a one-line preamble, the
labelled lines, and optionally a preset question. The user then pastes it into ChatGPT or
Claude, or Talkies opens the assistant with it prefilled. Talkies never sends it anywhere by
itself: the text goes to the clipboard or the focused app, and a prefilled prompt is not sent
until the user presses Return.
"""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from . import outbound
from .live import Segment, format_segments, within_last
from .platform import IS_MACOS

# A preset is the question added after the transcript. "context" adds none, for when the user
# wants to type their own question after pasting.
PRESETS: dict[str, tuple[str, str]] = {
    "context": ("Paste Context", ""),
    "catch_up": (
        "Catch Me Up",
        "Catch me up: summarise what was just discussed in a few short bullets, and point out "
        "anything I was asked or need to respond to.",
    ),
    "reply": (
        "Suggest a Reply",
        "Suggest what I could say next: two or three short options I could say out loud.",
    ),
    "explain": (
        "Explain Terms",
        "Explain any terms, names, acronyms or numbers from this part of the conversation that "
        "I might not know, briefly.",
    ),
    "decisions": (
        "Decisions & Actions",
        "List the decisions made and the action items so far, with owners and dates if they "
        "were mentioned.",
    ),
    "follow_up": (
        "Draft Follow-up",
        "Draft a short follow-up message to the other participants summarising this meeting, "
        "the decisions and next steps.",
    ),
}
DEFAULT_PRESET = "context"
# Claude Desktop truncates a prefilled prompt at about 14,000 characters; ChatGPT has no
# documented prefill at all. Keep the newest part of long meetings under this.
MAX_CONTEXT_CHARS = 12_000
CLAUDE_PREFILL_LIMIT = 14_000

ASSISTANTS: dict[str, dict[str, Any]] = {
    "claude": {
        "name": "Claude",
        "mac_apps": ["/Applications/Claude.app"],
        # Documented by Anthropic: fills the prompt in Claude Desktop without sending it.
        "prefill": "claude://claude.ai/new?q={q}",
        "web": "https://claude.ai/new",
    },
    "chatgpt": {
        "name": "ChatGPT",
        "mac_apps": ["/Applications/ChatGPT.app"],
        "prefill": None,  # no documented prefill: copy and open, the user presses ⌘V
        "web": "https://chatgpt.com/",
    },
}


@dataclass(frozen=True, slots=True)
class MeetingContext:
    text: str
    preset: str
    minutes: float | None
    live: bool  # from a meeting being recorded now, not a saved one
    truncated: bool
    segments: int
    # Which recording it is, for the record of what left this computer (outbound.py).
    item: tuple[int | None, str] | None = None

    def handed_to(self, who: str) -> outbound.Trip:
        """What that record says when it is put into another app."""

        items = (self.item,) if self.item else ()
        return outbound.Trip(
            outbound.HANDED, who, "hand_over", words=outbound.words(self.text), items=items
        )


def _segments(raw: list[Segment] | list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [item.as_dict() if isinstance(item, Segment) else item for item in raw]


# A meeting longer than a local model can read at once is written up in parts: notes on each
# part, with its times, then the write-up from those notes. Nothing of it is left out.
PART_REQUEST = (
    "Write notes on this part of the meeting only: what was discussed, decisions, action items "
    "(with the owner when one is named), open questions, and any numbers or dates. Put the time "
    "in brackets, as in the transcript ([12:30]), after each point. Use only what the transcript "
    "says. At most 250 words, as a Markdown list."
)


def split_lines(body: str, size: int) -> list[str]:
    """``body`` in parts of at most ``size`` characters, each made of whole lines (a line longer
    than ``size`` is carried over several parts)."""

    lines = [
        piece
        for line in body.splitlines()
        for piece in ([line[i : i + size] for i in range(0, len(line), size)] or [""])
    ]
    parts: list[str] = []
    current: list[str] = []
    length = 0
    for line in lines:
        if current and length + len(line) + 1 > size:
            parts.append("\n".join(current))
            current, length = [], 0
        current.append(line)
        length += len(line) + 1
    if current:
        parts.append("\n".join(current))
    return parts


def part_prompts(
    segments: list[Segment] | list[dict[str, Any]],
    *,
    started_at: datetime | None,
    plain_text: str = "",
    max_chars: int = MAX_CONTEXT_CHARS,
    voices: dict[str, Any] | None = None,
) -> list[str]:
    """One prompt per part of a transcript too long for ``max_chars``, each asking for notes on
    that part (PART_REQUEST). Empty when the whole transcript fits."""

    items = _segments(segments)
    body = format_segments(items, voices) if items else plain_text.strip()
    if len(body) <= max_chars:
        return []
    parts = split_lines(body, max_chars)
    when = f", started {started_at.astimezone():%H:%M}" if started_at else ""
    return [
        f"Here is part {number} of {len(parts)} of the transcript of a meeting I just had{when}. "
        '"You" is me.\n\n<transcript>\n'
        f"{part}\n</transcript>\n\n{PART_REQUEST}\n"
        for number, part in enumerate(parts, start=1)
    ]


def combine_prompt(part_notes: list[str], *, notes: str = "", question: str) -> str:
    """The write-up request over the notes on each part, in order."""

    lines = [
        f"Here are notes on each of the {len(part_notes)} parts of a meeting I just had, in "
        "order, with the times things were said."
    ]
    if notes.strip():
        lines += ["", "My own notes:", "<my_notes>", notes.strip()[:4000], "</my_notes>"]
    for number, text in enumerate(part_notes, start=1):
        lines += ["", f'<part number="{number}">', text.strip(), "</part>"]
    lines += ["", question, "Keep the times in brackets where a point came from."]
    return "\n".join(lines) + "\n"


def build_context(
    segments: list[Segment] | list[dict[str, Any]],
    *,
    started_at: datetime | None,
    mode: str = "meeting",
    live: bool = True,
    minutes: float | None = None,
    preset: str = DEFAULT_PRESET,
    plain_text: str = "",
    notes: str = "",
    question: str | None = None,
    max_chars: int = MAX_CONTEXT_CHARS,
    voices: dict[str, Any] | None = None,
) -> MeetingContext:
    """The text to hand to an assistant. plain_text is used when there are no segments.

    question replaces the preset's request (a write-up template's, say). minutes with only
    plain_text is refused (ValueError): untimed text cannot be cut to the last few minutes."""

    if preset not in PRESETS:
        raise ValueError(f"Unknown preset: {preset}")
    items = _segments(segments)
    if minutes is not None and not items and plain_text.strip():
        # Without timed lines there is no way to cut the last few minutes, and handing over
        # the whole text as "the last N minutes" would share more than the user asked for.
        raise ValueError(
            f"This transcript has no times to take the last {minutes:g} minutes from (it was "
            "edited, or transcribed without them): ask about the whole meeting instead"
        )
    if minutes is not None and items:
        items = within_last(items, minutes)
    body = format_segments(items, voices) if items else plain_text.strip()
    truncated = False
    if len(body) > max_chars:
        cut = body[-max_chars:]
        if "\n" in cut:
            cut = cut[cut.find("\n") + 1 :]  # start at a whole line
        body = "[…earlier part omitted]\n" + cut
        truncated = True

    kind = "meeting" if mode == "meeting" else "voice note"
    when = f", started {started_at.astimezone():%H:%M}" if started_at else ""
    tense = "I'm in" if live else "I just had"
    span = f"; the last {minutes:g} minutes" if minutes is not None else ""
    lines = [f"Here is the transcript of a {kind} {tense}{when}{span}."]
    if any(item.get("voice") for item in items) and voices:
        lines[0] += (
            ' "You" is me; the other names (or Speaker 1, Speaker 2, ...) are the people on the'
            " call, told apart by voice."
        )
        if any(str(item.get("voice") or "").startswith("room-") for item in items):
            lines[0] += ' "In the room" (or Room 1, Room 2, ...) is someone in the room with me.'
    elif any(item.get("speaker") for item in items):
        lines[0] += ' "You" is me; "Them" is the other side.'
    if any(item.get("speaker") == "mic" for item in items):
        lines[0] += (
            ' "Mic" is whoever my microphone heard while the call was silent: perhaps me, perhaps'
            " somebody else."
        )
    if any(item.get("attribution") and not item.get("voice") for item in items):
        lines[0] += (
            ' "Overlapping voices" and "Speaker unclear" are not names: who spoke there, on the'
            " call or on my microphone (mic), could not be told."
        )
    if notes.strip():
        lines += ["", "My own notes so far:", "<my_notes>", notes.strip()[:4000], "</my_notes>"]
    lines += ["", "<transcript>", body or "(nothing transcribed yet)", "</transcript>"]
    if question is None:
        question = PRESETS[preset][1]
    if question:
        lines += ["", question]
    return MeetingContext(
        text="\n".join(lines) + "\n",
        preset=preset,
        minutes=minutes,
        live=live,
        truncated=truncated,
        segments=len(items),
    )


def assistant_target(assistant: str, text: str, *, macos: bool = IS_MACOS) -> tuple[str, bool]:
    """(what to open, whether it carries the prompt prefilled) for an assistant."""

    spec = ASSISTANTS.get(assistant)
    if spec is None:
        raise ValueError(f"Unknown assistant: {assistant}")
    app = next((path for path in spec["mac_apps"] if Path(path).exists()), None) if macos else None
    prefill = spec["prefill"]
    if app and prefill and len(text) <= CLAUDE_PREFILL_LIMIT:
        return prefill.format(q=quote(text, safe="")), True
    if app:
        return app, False
    return spec["web"], False


def show_file(path: Path, *, macos: bool = IS_MACOS) -> None:
    """Show a file or folder where it is: chosen in Finder, or its folder open in Files."""

    if macos:
        subprocess.Popen(
            ["/usr/bin/open", "-R", str(path)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return
    open_target(str(path if path.is_dir() else path.parent), macos=False)


def open_target(target: str, *, macos: bool = IS_MACOS) -> None:
    """Open an app bundle, URL or custom-scheme link without waiting for it."""

    if macos:
        command = ["/usr/bin/open", target]
    else:
        opener = shutil.which("xdg-open") or shutil.which("gio")
        if opener is None:
            raise RuntimeError("Neither xdg-open nor gio is available to open a browser")
        command = [opener, target] if opener.endswith("xdg-open") else [opener, "open", target]
    subprocess.Popen(
        command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
