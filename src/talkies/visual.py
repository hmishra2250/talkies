"""Deliberate visual evidence packets, written only where the user asks.

Packets are independent files. Their images and OCR never enter History or requests to models.
"""

from __future__ import annotations

import argparse
import base64
import html
import json
import math
import os
import struct
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from . import fixed_lines, ocr, published
from .platform import IS_MACOS

MAX_IMAGE = 12 * 1024 * 1024
MAX_TEXT = 32000


def arguments(parser: argparse.ArgumentParser) -> None:
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--image", type=Path, help="a PNG you chose, cropped or marked")
    source.add_argument("--capture", action="store_true", help="select a region on your Mac")
    words = parser.add_mutually_exclusive_group()
    words.add_argument("--instruction", default="", help="what the image shows or should change")
    words.add_argument("--dictation", type=int, help="use this saved dictation as the instruction")
    parser.add_argument("--meeting", type=int, help="include a saved meeting passage")
    parser.add_argument("--at", type=float, default=0, help="seconds into that meeting")
    parser.add_argument(
        "--mark",
        action="append",
        default=[],
        metavar="X,Y,W,H",
        help="outline a rectangle in image pixels; repeat to mark more",
    )
    parser.add_argument("--ocr", action="store_true", help="include text read locally on a Mac")
    parser.add_argument("--output", type=Path, required=True, help="new local .html packet")


def png(path: Path) -> tuple[bytes, int, int]:
    with path.open("rb") as source:
        data = source.read(MAX_IMAGE + 1)
    if len(data) > MAX_IMAGE:
        raise ValueError("Choose a PNG of 12 MB or less")
    if len(data) < 33 or data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
        raise ValueError("Choose a PNG image")
    width, height = struct.unpack(">II", data[16:24])
    if not 0 < width <= 16000 or not 0 < height <= 16000 or width * height > 64000000:
        raise ValueError("Choose an image of at most 64 million pixels")
    return data, width, height


def marks(values: list[str], width: int, height: int) -> list[tuple[float, ...]]:
    if len(values) > 32:
        raise ValueError("Use at most 32 marks")
    result = []
    for value in values:
        try:
            parts = tuple(float(n) for n in value.split(","))
        except ValueError:
            raise ValueError("A mark needs X,Y,W,H in image pixels") from None
        if len(parts) != 4 or not all(math.isfinite(n) for n in parts):
            raise ValueError("A mark needs four finite numbers")
        x, y, w, h = parts
        if x < 0 or y < 0 or w <= 0 or h <= 0 or x + w > width or y + h > height:
            raise ValueError("Keep each mark inside the image")
        result.append(parts)
    return result


def meeting_passage(row: dict[str, Any], at: float) -> str:
    if row.get("mode") != "meeting" or row.get("status") == "cancelled":
        raise ValueError("Choose a saved meeting")
    if not math.isfinite(at) or at < 0:
        raise ValueError("The meeting time must be a finite number of seconds, at least zero")
    metadata = json.loads(str(row.get("metadata_json") or "{}"))
    if not isinstance(metadata, dict):
        raise ValueError("This meeting has no timed lines")
    if metadata.get("private"):
        raise ValueError("Private meetings cannot be added to a visual instruction")
    if fixed_lines.text_only(row.get("edited_at"), str(row.get("text") or ""), metadata):
        raise ValueError("The edited meeting has no matching timed lines")
    segments = metadata.get("segments") or []
    if not isinstance(segments, list):
        raise ValueError("This meeting has no timed lines")
    lines = [
        str(s.get("text", ""))
        for s in segments
        if isinstance(s, dict)
        and isinstance(s.get("start"), (int, float))
        and s["start"] < at + 30
        and (s["end"] > at if isinstance(s.get("end"), (int, float)) else s["start"] >= at)
    ]
    if not lines:
        raise ValueError("No timed lines were found near that meeting time")
    return " ".join(lines)[:MAX_TEXT]


def document(
    data: bytes,
    width: int,
    height: int,
    boxes: list[tuple[float, ...]],
    instruction: str,
    passage: str,
    meeting: int | None,
    at: float,
    recognised: list[str],
) -> str:
    escape = html.escape
    encoded = base64.b64encode(data).decode("ascii")
    rectangles = "".join(
        f'<rect x="{x}" y="{y}" width="{w}" height="{h}"/>' for x, y, w, h in boxes
    )
    source = f"Meeting {meeting}, {at:g} seconds" if meeting is not None else "Visual instruction"
    sections = [
        ("Instruction", instruction),
        ("Meeting passage near the selected time", passage),
        ("Text read from the image", "\n".join(recognised)),
    ]
    content = "".join(
        f"<h2>{escape(title)}</h2><pre>{escape(body)}</pre>" for title, body in sections if body
    )
    return f'''<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:;
style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>Talkies visual instruction</title><style>
body{{max-width:1000px;margin:32px auto;padding:0 20px;color:#173b35;
background:#faf9f4;font:17px/1.5 system-ui}}
h1{{line-height:1.1}}h2{{font-size:19px}}pre{{white-space:pre-wrap;font:inherit;overflow-wrap:anywhere}}
svg{{width:100%;height:auto;background:white}}rect{{fill:none;stroke:#e44424;stroke-width:4}}
small{{color:#536a62}}</style><h1>{escape(source)}</h1>
<small>This file contains the chosen picture and text. Preview it before sharing.</small>
{content}<svg viewBox="0 0 {width} {height}"
role="img" aria-label="Chosen image with rectangle marks">
<image width="{width}" height="{height}" href="data:image/png;base64,{encoded}"/>
{rectangles}</svg></html>'''


def run(args: argparse.Namespace, store: Any = None) -> int:
    """Never starts recording, pastes text, opens an agent or sends a network request."""
    try:
        if args.output.suffix.lower() != ".html":
            raise ValueError("Give the packet a new .html filename")
        if args.ocr and not IS_MACOS:
            raise ValueError("Talkies reads the text in a picture on a Mac only. Leave out --ocr")
        instruction = args.instruction
        if args.dictation is not None or args.meeting is not None:
            if store is None:
                from .store import TranscriptStore

                store = TranscriptStore()
            if args.dictation is not None:
                row = store.get(args.dictation)
                if (
                    not row
                    or row.get("mode") != "dictation"
                    or row.get("status") not in {"pasted", "saved"}
                ):
                    raise ValueError("Choose a saved dictation")
                meta = json.loads(str(row.get("metadata_json") or "{}"))
                if not isinstance(meta, dict) or meta.get("private"):
                    raise ValueError("Choose a non-private dictation")
                instruction = str(row.get("text") or "")
            if args.meeting is not None:
                row = store.get(args.meeting)
                if not row or row.get("status") != "saved":
                    raise ValueError("Choose a saved meeting")
                passage = meeting_passage(row, args.at)
            else:
                passage = ""
        else:
            passage = ""
        if len(instruction) > MAX_TEXT:
            raise ValueError("Keep the instruction within 32,000 characters")
        with tempfile.TemporaryDirectory(prefix="talkies-visual-") as temporary:
            image = args.image
            if args.capture:
                if not IS_MACOS:
                    raise ValueError("Select a screenshot in your desktop tool and use --image")
                image = Path(temporary) / "selected.png"
                done = subprocess.run(
                    ["/usr/sbin/screencapture", "-i", "-t", "png", str(image)],
                    capture_output=True,
                    timeout=120,
                    check=False,
                )
                if done.returncode != 0 or not image.is_file():
                    raise ValueError("No screenshot was selected")
            data, width, height = png(image)
            boxes = marks(args.mark, width, height)
            recognised = ocr.read_file(image) if args.ocr else []
            if args.ocr and not recognised:
                raise ValueError("No image text was read; omit --ocr to keep the picture alone")
            body = document(
                data, width, height, boxes, instruction, passage, args.meeting, args.at, recognised
            )
            # Exclusive creation protects existing packets and refuses destination symlinks.
            fd = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as output:
                    output.write(body)
            except BaseException:
                args.output.unlink(missing_ok=True)
                raise
        print(f"Saved {args.output}. Open it to review before sharing.")
        return 0
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        said = published.problem(error) if isinstance(error, OSError) else str(error)
        if isinstance(error, subprocess.SubprocessError):
            said = "No screenshot was selected in time"
        print(f"talkies: {said}", file=sys.stderr)
        return 1
