"""Explicit, local excerpts of retained meeting recordings and their timed words."""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import sys
import wave
from collections.abc import Callable
from pathlib import Path
from typing import Any, BinaryIO

from . import exports, fixed_lines, published
from .live import format_segments
from .store import TranscriptStore, is_private, meeting_title


class ClipError(ValueError):
    """Why a selected excerpt cannot be exported."""


def add_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "clip", help="save a selected meeting passage and its audio locally"
    )
    parser.add_argument("id", type=int, help="meeting ID from talkies history")
    parser.add_argument("output", type=Path, help="a new folder for the excerpt")
    parser.add_argument("--start", type=float, required=True, help="first second in the recording")
    parser.add_argument("--end", type=float, required=True, help="last second in the recording")
    parser.add_argument("--include-private", action="store_true", help="allow this private meeting")


def run(args: argparse.Namespace, *, open_store: Callable[[], Any] = TranscriptStore) -> int:
    try:
        export(
            open_store(),
            args.id,
            args.start,
            args.end,
            args.output,
            include_private=args.include_private,
        )
    except (ClipError, OSError, wave.Error, EOFError) as exc:
        if isinstance(exc, OSError):
            said = published.problem(exc)
        elif isinstance(exc, ClipError):
            said = str(exc)
        else:
            said = "This meeting’s recording isn’t WAV sound that can be cut"
        print(f"talkies: {said}", file=sys.stderr)
        return 1
    print(args.output)
    return 0


def export(
    store: Any,
    item: int,
    start: float,
    end: float,
    output: Path,
    *,
    include_private: bool = False,
) -> None:
    """Write a new folder with audio, source-timed Markdown and clip-relative SRT.

    Only complete lines within the requested audio range are included. A boundary through a
    line cannot justify exporting that line's words, even if some were spoken inside the clip.
    """

    if not (math.isfinite(start) and math.isfinite(end) and 0 <= start < end):
        raise ClipError("Choose finite times with 0 <= start < end")
    row = store.get(item)
    if not row or row.get("mode") != "meeting" or row.get("status") != "saved":
        raise ClipError("Choose a saved meeting; discarded or failed recordings cannot be clipped")
    try:
        metadata = json.loads(str(row.get("metadata_json") or "{}"))
        if not isinstance(metadata, dict):
            raise ValueError
    except ValueError as exc:
        raise ClipError("This meeting's details cannot be read") from exc
    if is_private(row) and not include_private:
        raise ClipError("This meeting is private. Use --include-private to export this local copy")
    if fixed_lines.text_only(row.get("edited_at"), row.get("text"), metadata):
        raise ClipError("This meeting's corrected text has no matching times")
    path = Path(str(row.get("audio_path") or ""))
    if not row.get("audio_path") or not path.is_file():
        raise ClipError("This meeting has no retained audio")
    with wave.open(str(path), "rb") as recording:
        rate = recording.getframerate()
        first, last = math.ceil(start * rate), math.floor(end * rate)
        if last <= first or last > recording.getnframes():
            raise ClipError("The selected range must fit inside the retained audio")
        actual_start, actual_end = first / rate, last / rate
        lines = _lines(metadata.get("segments"), actual_start, actual_end)
        if not lines:
            raise ClipError(
                "No complete timed lines fit this range. Widen it to include a full line"
            )
        voices = metadata.get("voices") or {}
        if not isinstance(voices, dict):
            raise ClipError("This meeting’s speaker details cannot be read")
        source = format_segments(lines, voices)
        relative = [
            {
                **line,
                "start": float(line["start"]) - actual_start,
                "end": float(line["end"]) - actual_start,
            }
            for line in lines
        ]
        subtitles = exports.export(row, "srt", lines=relative)
        title = " ".join(meeting_title(row).split())
        markdown = (
            f"# {title}\n\nMeeting {item} · {row['created_at']}\n\n"
            f"Source recording {actual_start:g}–{actual_end:g} seconds. "
            "Times below refer to the original recording.\n\n"
            "Only complete timed lines inside the excerpt are included. "
            "Other speech inside the audio may be absent from this text.\n\n"
            f"{source}\n"
        )
        # Never replace an earlier folder, source file, or a symlink. Create it only once all
        # bounds and transcript checks have succeeded; failures remove only what we created.
        output = output.expanduser()
        output.mkdir(mode=0o700)
        try:
            recording.setpos(first)
            remaining = last - first
            with _new(output / "clip.wav") as file, wave.open(file, "wb") as target:
                target.setparams(recording.getparams())
                while remaining:
                    count = min(remaining, rate)
                    chunk = recording.readframes(count)
                    frames = len(chunk) // (recording.getnchannels() * recording.getsampwidth())
                    if not frames:
                        raise ClipError("The recording ended before the selected range")
                    target.writeframesraw(chunk)
                    remaining -= frames
            for name, text in (("transcript.md", markdown), ("clip.srt", subtitles)):
                with _new(output / name) as file:
                    file.write(text.encode())
            if store.get(item) != row or not path.is_file():
                raise ClipError("This meeting changed during export. Choose the passage again")
        except BaseException:
            shutil.rmtree(output)
            raise


def _new(path: Path) -> BinaryIO:
    """For its owner alone, also once it has been taken out of the folder."""

    return os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb")


def _lines(value: Any, start: float, end: float) -> list[dict[str, Any]]:
    selected = []
    if not isinstance(value, list):
        return selected
    for line in value:
        if not isinstance(line, dict):
            continue
        try:
            first, last = float(line["start"]), float(line["end"])
        except (KeyError, ValueError, TypeError):
            continue
        if start <= first < last <= end and str(line.get("text") or "").strip():
            selected.append({**line, "start": first, "end": last})
    return selected
