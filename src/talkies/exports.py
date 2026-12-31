"""A transcript as a file to keep or hand on: text, Markdown, or SRT and WebVTT subtitles.

The window asks for one and saves it where the user says; nothing is written here.
"""

from __future__ import annotations

import base64
import json
import re
from collections.abc import Iterable
from datetime import datetime
from typing import Any

from .live import format_segments, speaker_label
from .meeting_time import dated_title, meeting_start
from .notefile import as_words, without_pictures
from .store import meeting_title
from .subtitles import Cue, cues, to_srt, to_text, to_vtt

FORMATS = ("txt", "md", "srt", "vtt")


class ExportError(ValueError):
    """Why there is nothing to save, said for the user."""


def export(
    row: dict[str, Any],
    fmt: str,
    *,
    lines: list[dict[str, Any]],
    notes: str = "",
    title: str = "",
    facts: Iterable[str] = (),
    unheard: str = "",
    meeting_timezone: str = "",
) -> str:
    """``row`` of History as ``fmt``. ``lines``: its timed lines as they are shown, none once
    the user has edited its text; ``notes``: its write-up. For the folder of everything
    (takeout.py), Markdown's ``title`` when it isn't the meeting's, ``facts`` under the date, and
    what to say in place of words that never came (``unheard``)."""

    if fmt not in FORMATS:
        raise ExportError(f"Talkies can’t save this as {fmt}")
    metadata = json.loads(str(row.get("metadata_json") or "{}"))
    voices = metadata.get("voices") or {}
    text = str(row.get("text") or "").strip() or unheard
    if not text:
        raise ExportError("There are no words in this one to save")
    if fmt in ("srt", "vtt"):
        if not lines:
            raise ExportError(
                "Its text was edited, so the times of its words are gone. Save it as text."
                if row.get("edited_at")
                else "Its words have no times, which subtitles need. Save it as text."
            )
        return _subtitles(lines, voices, fmt)
    named = _told_apart(lines, voices)
    if fmt == "txt":
        if lines and named:
            return _turns(lines, voices)
        return to_text([Cue(s["start"], s["end"], s["text"]) for s in lines]) or f"{text}\n"
    title = title or meeting_title(row)
    if row.get("mode") == "meeting":
        title = dated_title(title, meeting_start(row, metadata), meeting_timezone)
        parts = [f"# {as_words(title)}", *facts]
    else:
        when = (
            datetime.fromisoformat(str(row["created_at"])).strftime("%d %B %Y, %H:%M").lstrip("0")
        )
        parts = [f"# {as_words(title)}", when, *facts]
    said_first = len(parts)
    if notes.strip():
        parts += ["## Notes", _under(without_pictures(notes.strip()))]
    mine = str(metadata.get("notes") or "").strip()
    if mine:
        parts += ["## My notes", _under(mine)]
    if len(parts) > said_first:
        parts.append("## Transcript")
    # Each turn is a paragraph: Markdown joins lines that only follow one another.
    said = re.sub(r"\n+", "\n\n", format_segments(lines, voices)) if lines else text
    parts.append(as_words(said))
    return "\n\n".join(parts) + "\n"


def for_window(service: Any, row: dict[str, Any], fmt: str) -> str:
    """A saved transcript as History shows it, with its write-up."""

    metadata = json.loads(str(row.get("metadata_json") or "{}"))
    lines = service._shown_segments(row, metadata)
    return export(
        row,
        fmt,
        lines=lines,
        notes=service._summary_as_kept(row),
        meeting_timezone=service.config.behavior.meeting_timezone,
    )


def file_name(row: dict[str, Any], fmt: str) -> str:
    """ "Interview with Asha.srt": safe on every system Talkies and its files go to."""

    return f"{safe_name(meeting_title(row)) or 'Transcript'}.{fmt}"


def safe_name(name: str) -> str:
    """A name with nothing in it that some system can't have in a file's."""

    name = re.sub(r'[\x00-\x1f\x7f<>:"/\\|?*]+', " ", name)
    name = " ".join(name.split()).strip(". ")[:120]
    # 255 bytes is the most a name may have, and a letter of Hindi is three.
    return name.encode()[:200].decode("utf-8", "ignore").strip(". ")


def file_bytes(body: Any) -> bytes:
    """What a window was asked to save: a picture as base64 (``png``), else ``text``."""

    if body.get("png"):
        return base64.b64decode(str(body["png"]), validate=True)
    return str(body.get("text") or "").encode("utf-8")


def _told_apart(lines: list[dict[str, Any]], voices: dict[str, Any]) -> bool:
    """Whether there is more than one speaker to name: a name on every line of one is noise."""

    return len({speaker_label(line, voices) for line in lines} - {""}) > 1


def _turns(lines: list[dict[str, Any]], voices: dict[str, Any]) -> str:
    """ "Asha: ..." a paragraph a turn, without the times."""

    timed = format_segments(lines, voices)
    return re.sub(r"\n+", "\n\n", re.sub(r"(?m)^\[[\d:]+\] ", "", timed)) + "\n"


def _subtitles(lines: list[dict[str, Any]], voices: dict[str, Any], fmt: str) -> str:
    named = _told_apart(lines, voices)
    out: list[Cue] = []
    for line in lines:
        who = speaker_label(line, voices) if named else ""
        pieces = cues([(float(line["start"]), float(line["end"]), str(line["text"]))])
        for number, cue in enumerate(pieces):
            text = cue.text
            if fmt == "vtt":
                # "-->" in the words would be read as another cue's times.
                text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                if who:
                    voice = re.sub(r"[&<>]+", " ", who)
                    text = f"<v {voice}>{text}"
            elif who and number == 0:
                text = f"{who}: {text}"
            out.append(Cue(cue.start, cue.end, text))
    # A short reply can start before a later piece of the previous speaker’s line.
    # Keep both intervals and retain input order for simultaneous starts.
    out.sort(key=lambda cue: cue.start)
    return to_vtt(out) if fmt == "vtt" else to_srt(out)


def _under(text: str) -> str:
    """Markdown put under a second-level heading: its own headings go below that."""

    return re.sub(r"(?m)^(#{1,5}) ", lambda found: "#" * max(3, len(found[1]) + 1) + " ", text)
