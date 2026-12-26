"""Transcribe an audio or video file, as text or as SRT or WebVTT subtitles.

MacWhisper, VoiceInk and Superwhisper transcribe files as well as the microphone. Talkies does
it with the same local model, in this process (the service keeps answering the hotkey while a
long file is transcribed). ffmpeg's decoder (PyAV, via faster-whisper) reads any audio or video
container: WAV, MP3, M4A, MP4, MOV, MKV, WebM.

Parakeet on MLX gives one segment per sentence; Parakeet on ONNX and Whisper give longer
stretches. Subtitles want short cues, so a long segment is split at sentence ends, then commas,
then words, and its time shared out by the length of each piece.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SAMPLE_RATE = 16000
MAX_CUE_SECONDS = 6.0
MAX_CUE_CHARS = 84  # two lines of 42, the usual subtitle limit
FORMATS = ("txt", "srt", "vtt", "json")


@dataclass(frozen=True, slots=True)
class Cue:
    start: float
    end: float
    text: str


def cues(
    segments: list[tuple[float, float, str]],
    *,
    max_seconds: float = MAX_CUE_SECONDS,
    max_chars: int = MAX_CUE_CHARS,
) -> list[Cue]:
    """Short subtitle cues from (start, end, text) segments."""

    out: list[Cue] = []
    for start, end, text in segments:
        text = " ".join(text.split())
        if not text:
            continue
        # Short enough to read, and short enough on screen: a long stretch of slow speech is
        # split into as many pieces as it has max_seconds.
        count = max(1, math.ceil((end - start) / max_seconds))
        pieces = _split(text, min(max_chars, max(12, math.ceil(len(text) / count))))
        total = sum(len(piece) for piece in pieces)
        at = start
        for piece in pieces:
            length = (end - start) * len(piece) / total
            out.append(Cue(round(at, 3), round(at + length, 3), piece))
            at += length
    return out


_BREAKS = (r"(?<=[.!?…])\s+", r"(?<=[,;:])\s+", r"\s+")  # sentences, then clauses, then words


def _split(text: str, limit: int, level: int = 0) -> list[str]:
    """Pieces of at most ``limit`` characters, broken at the strongest break that will do."""

    if len(text) <= limit or level >= len(_BREAKS):
        return [text]
    parts = re.split(_BREAKS[level], text)
    if len(parts) == 1:
        return _split(text, limit, level + 1)
    if level == len(_BREAKS) - 1:
        return _even(parts, math.ceil(len(text) / limit))
    pieces: list[str] = []
    for part in parts:
        joined = f"{pieces[-1]} {part}" if pieces else part
        if pieces and len(joined) <= limit:
            pieces[-1] = joined
        else:
            pieces.append(part)
    return [smaller for piece in pieces for smaller in _split(piece, limit, level + 1)]


def _even(words: list[str], count: int) -> list[str]:
    """Words in ``count`` lines of about equal length, so no line is a lone word."""

    target = sum(len(word) + 1 for word in words) / count
    pieces: list[list[str]] = [[]]
    length = 0
    for word in words:
        if pieces[-1] and length + len(word) / 2 > target * len(pieces) and len(pieces) < count:
            pieces.append([])
        pieces[-1].append(word)
        length += len(word) + 1
    return [" ".join(piece) for piece in pieces]


def _stamp(seconds: float, separator: str) -> str:
    milliseconds = max(0, round(seconds * 1000))
    hours, rest = divmod(milliseconds, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    secs, millis = divmod(rest, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}{separator}{millis:03d}"


def to_srt(items: list[Cue]) -> str:
    return "".join(
        f"{index}\n{_stamp(cue.start, ',')} --> {_stamp(cue.end, ',')}\n{cue.text}\n\n"
        for index, cue in enumerate(items, start=1)
    )


def to_vtt(items: list[Cue]) -> str:
    return "WEBVTT\n\n" + "".join(
        f"{_stamp(cue.start, '.')} --> {_stamp(cue.end, '.')}\n{cue.text}\n\n" for cue in items
    )


def to_text(items: list[Cue]) -> str:
    """Paragraphs: a new one after a pause of two seconds or more."""

    paragraphs: list[list[str]] = []
    last_end = None
    for cue in items:
        if last_end is None or cue.start - last_end >= 2.0:
            paragraphs.append([])
        paragraphs[-1].append(cue.text)
        last_end = cue.end
    return "\n\n".join(" ".join(paragraph) for paragraph in paragraphs) + ("\n" if items else "")


def render(segments: list[tuple[float, float, str]], fmt: str) -> str:
    if fmt not in FORMATS:
        raise ValueError(f"Unknown format {fmt!r}; use one of {', '.join(FORMATS)}")
    if fmt == "json":
        return (
            json.dumps(
                [{"start": s, "end": e, "text": t} for s, e, t in segments],
                ensure_ascii=False,
                indent=2,
            )
            + "\n"
        )
    items = cues(segments)
    return {"srt": to_srt, "vtt": to_vtt, "txt": to_text}[fmt](items)


def transcribe_file(
    path: Path, transcriber: Any, clean: Any = None
) -> list[tuple[float, float, str]]:
    """(start, end, text) segments for an audio or video file; ``clean`` tidies each text."""

    from faster_whisper.audio import decode_audio

    try:
        samples = decode_audio(str(path), sampling_rate=SAMPLE_RATE)
    except IndexError as exc:  # it asks for the file's first sound track: a picture has none
        raise ValueError("there is no sound in this file") from exc
    segments = transcriber.transcribe_samples(samples)
    out = []
    for start, end, text in segments:
        text = clean(text) if clean else text.strip()
        if text:
            out.append((float(start), float(end), text))
    return out
