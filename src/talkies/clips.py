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

from . import exports, fixed_lines, meeting_time, published
from .live import format_segments
from .notefile import as_words
from .store import TranscriptStore, is_private, meeting_title

ROUNDING = 0.02  # seconds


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
    row, metadata, path = _kept(store, item)
    if is_private(row) and not include_private:
        raise ClipError("This meeting is private. Use --include-private to export this local copy")
    with wave.open(str(path), "rb") as recording:
        rate = recording.getframerate()
        first, last = math.ceil(start * rate), math.floor(end * rate)
        if last <= first or last > recording.getnframes():
            raise ClipError("The selected range must fit inside the retained audio")
        actual_start, actual_end = first / rate, last / rate
        length = recording.getnframes() / rate
        lines = _lines(metadata.get("segments"), actual_start, actual_end, length)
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
                "start": max(0.0, float(line["start"]) - actual_start),
                "end": float(line["end"]) - actual_start,
            }
            for line in lines
        ]
        subtitles = exports.export(row, "srt", lines=relative)
        title = " ".join(meeting_title(row).split())
        began = meeting_time.started(row, metadata, meeting_time.chosen_zone())
        when = meeting_time.told(began) if began else row["created_at"]
        markdown = (
            f"# {as_words(title)}\n\nMeeting {item} · {when}\n\n"
            f"Source recording {actual_start:g}–{actual_end:g} seconds. "
            "Times below refer to the original recording.\n\n"
            "Only complete timed lines inside the excerpt are included. "
            "Other speech inside the audio may be absent from this text.\n\n"
            f"{as_words(source)}\n"
        )
        # Never replace an earlier folder, source file, or a symlink. Create it only once all
        # bounds and transcript checks have succeeded; failures remove only what we created.
        output = output.expanduser()
        _room(output.parent, (last - first) * recording.getnchannels() * recording.getsampwidth())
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


def _kept(store: Any, item: int) -> tuple[dict[str, Any], dict[str, Any], Path]:
    """The meeting, what is known of it and its sound; ClipError when it has none to cut."""

    row = store.get(item)
    if not row or row.get("mode") != "meeting" or row.get("status") != "saved":
        raise ClipError("Choose a saved meeting; discarded or failed recordings cannot be clipped")
    try:
        metadata = json.loads(str(row.get("metadata_json") or "{}"))
        if not isinstance(metadata, dict):
            raise ValueError
    except ValueError as exc:
        raise ClipError("This meeting's details cannot be read") from exc
    if fixed_lines.text_only(row.get("edited_at"), row.get("text"), metadata):
        raise ClipError("This meeting's corrected text has no matching times")
    path = Path(str(row.get("audio_path") or ""))
    if not row.get("audio_path") or not path.is_file():
        raise ClipError("This meeting has no retained audio")
    return row, metadata, path


def _room(into: Path, needed: int) -> None:
    from .takeout import SPARE, size_label

    if not into.is_dir():
        raise ClipError(f"There is no folder at {into}")
    free = shutil.disk_usage(into).free
    if free < needed + SPARE:
        raise ClipError(
            f"There isn’t room for it there: it takes {size_label(needed)}, and "
            f"{size_label(free)} is free. Choose another disk"
        )


def _lines(value: Any, start: float, end: float, length: float) -> list[dict[str, Any]]:
    """The lines said wholly inside, but for the rounding of a time to a sample or a hundredth. The
    last one can be timed to a moment after the sound ends (``length``): it ends with it."""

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
        last = min(last, length)
        if (
            start - ROUNDING <= first < last <= end + ROUNDING
            and str(line.get("text") or "").strip()
        ):
            selected.append({**line, "start": first, "end": last})
    return selected


# ---- on a meeting's page (clip.js) ----


def _look(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    """Where a clip can go and how long the sound is, or why there can be none."""

    from . import takeout

    row, _metadata, path = _kept(service.store, int(request.get("id") or 0))
    try:
        with wave.open(str(path), "rb") as recording:
            seconds = recording.getnframes() / recording.getframerate()
            size = recording.getnchannels() * recording.getsampwidth() * recording.getframerate()
    except (wave.Error, EOFError) as exc:
        raise ClipError(
            "Only a WAV recording can be cut, and this meeting’s sound is another kind of file"
        ) from exc
    return {
        "ok": True,
        "seconds": seconds,
        "bytes_a_second": size,
        "private": is_private(row),
        "places": takeout.places(),
        "spare": takeout.SPARE,
    }


def _save(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    """Cut one, into a new folder named after the meeting and the times."""

    from . import takeout

    item = int(request.get("id") or 0)
    start, end = (_seconds(request.get(key)) for key in ("start", "end"))
    row, _metadata, _path = _kept(service.store, item)
    if is_private(row) and request.get("private") is not True:
        raise ClipError("This meeting is private. Tick that you want a copy of it outside Talkies")
    into = takeout.place(str(request.get("folder") or ""))
    times = " to ".join(_clock(seconds) for seconds in (start, end))
    name = exports.safe_name(f"{exports.safe_name(meeting_title(row))[:80]}, {times}")
    for number in range(1, 100):
        folder = into / (name if number == 1 else f"{name} ({number})")
        try:
            private = request.get("private") is True
            export(service.store, item, start, end, folder, include_private=private)
        except FileExistsError:
            continue  # an earlier one, or something else by that name: left as it is
        except (wave.Error, EOFError) as exc:
            raise ClipError("This meeting’s sound can’t be read") from exc
        service.last_clip = folder
        return {"ok": True, "folder": str(folder), "name": folder.name}
    raise ClipError("There are too many clips by that name there. Choose another folder")


def _show(service: Any, _request: dict[str, Any]) -> dict[str, Any]:
    """The clip just saved, in Finder (Files). A page can't name a path of its own."""

    from . import companion

    folder = service.last_clip
    if folder is None or not folder.exists():
        raise ClipError("It isn’t there any more")
    companion.show_file(folder)
    return {"ok": True}


def _seconds(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ClipError("Choose where it starts and ends")
    return float(value)


def _clock(seconds: float) -> str:
    """ "1.30", and "1.02.05" from an hour on: a colon can't be in a file's name everywhere."""

    whole = int(seconds)
    hours, minutes = whole // 3600, whole % 3600 // 60
    return f"{hours}.{minutes:02d}.{whole % 60:02d}" if hours else f"{minutes}.{whole % 60:02d}"


READS = {"/api/clip": "clip_look"}
WRITES = {
    "/api/clip": ("clip_save", ("id", "start", "end", "folder", "private")),
    "/api/clip/show": ("clip_show", ()),
}
COMMANDS: dict[str, Callable[[Any, dict[str, Any]], dict[str, Any]]] = {
    "clip_look": _look,
    "clip_save": _save,
    "clip_show": _show,
}
