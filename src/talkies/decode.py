"""An audio or video file's sound, as the WAV Talkies works with: 16 kHz, mono, 16 bit.

It runs in a process of its own (``to_wav`` starts it). The file came from anywhere, and
FFmpeg's decoders are where a damaged or hostile one would do harm: a crash there is a file
that couldn't be read, not a dictation lost. Cancelling is killing it, and it runs below
everything else on the computer.

The WAV is written as it is decoded, so the size of the file doesn't matter to memory, and a
place in the WAV is the same place in the file: a video whose sound starts late, or stops for a
while, gets silence there. Its subtitles are in step with the picture.
"""

from __future__ import annotations

import errno
import json
import logging
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from .platform import give_way, python_command

LOG = logging.getLogger(__name__)

SAMPLE_RATE = 16000
NICENESS = 10
PROGRESS_SECONDS = 0.2  # how often the process says how far it is
# Silence is written where the file has no sound: from this much up, and never more than this
# much at once (a longer jump is a broken clock in the file, not a quiet quarter of an hour).
GAP_SECONDS = 0.1
GAP_MAX_SECONDS = 900.0
# The containers read. A list, so that a file can't name others for FFmpeg to open: a playlist
# (HLS, concat) is a text file with addresses in it, on this computer or on the network.
CONTAINERS = (
    *("mov", "matroska", "webm", "avi", "asf", "flv", "mpeg", "mpegts", "mxf", "ogg"),
    *("wav", "w64", "mp3", "aac", "flac", "aiff", "caf", "amr", "ac3", "eac3", "au", "wv", "ape"),
)
UNREADABLE = "Talkies can’t read this file. It takes audio and video, such as MP3, M4A, WAV or MP4."
SILENT = "There’s no sound in this file"


class DecodeError(ValueError):
    """The file can't be turned into sound, said for the user."""


def to_wav(
    source: Path,
    target: Path,
    *,
    max_seconds: float,
    progress: Callable[[float, float | None], None] | None = None,
    started: Callable[[Callable[[], None]], None] | None = None,
    recorded: Callable[[datetime], None] | None = None,
) -> float:
    """Write ``source``'s sound to ``target``; how many seconds it is.

    ``progress(done, total)`` hears seconds decoded, and of how many when the file says.
    ``started`` is given a function that stops it; it then fails like any other that stopped.
    """

    command = python_command("talkies.decode", str(source), str(target), str(max_seconds))
    child = subprocess.Popen(
        command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8"
    )
    stderr: list[str] = []
    reader = threading.Thread(
        target=lambda: stderr.extend(child.stderr or []), name="talkies-decode-err", daemon=True
    )
    reader.start()
    if started is not None:
        started(child.kill)
    seconds = None
    problem = ""
    try:
        for line in child.stdout or []:
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if "seconds" in message:
                seconds = float(message["seconds"])
            elif "recorded" in message:
                if recorded is not None and (made := recording_time(message["recorded"])):
                    recorded(made)
            elif "error" in message:
                problem = str(message["error"])
            elif progress is not None:
                progress(float(message["done"]), message.get("total"))
        child.wait()
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()
        reader.join(timeout=5)
        for pipe in (child.stdout, child.stderr):
            if pipe is not None:
                pipe.close()
    if seconds is None:
        if not problem:
            LOG.warning("Decoding ended with %s: %s", child.returncode, "".join(stderr)[-400:])
        raise DecodeError(problem or UNREADABLE)
    return seconds


def write_wav(
    source: Path,
    target: Path,
    *,
    max_seconds: float,
    progress: Callable[[float, float | None], None] | None = None,
    recorded: Callable[[datetime], None] | None = None,
) -> float:
    """The work itself, in this process."""

    import av

    from .capture import WavWriter

    options = {"protocol_whitelist": "file", "format_whitelist": ",".join(CONTAINERS)}
    try:
        container = av.open(str(source), options=options, metadata_errors="ignore")
    except (av.error.FFmpegError, ValueError) as exc:
        LOG.warning("Can't open it: %s", exc)
        raise DecodeError(UNREADABLE) from exc
    with container:
        stream = container.streams.best("audio")
        if stream is None:
            raise DecodeError(SILENT)
        if recorded is not None:
            for key in ("com.apple.quicktime.creationdate", "creation_time"):
                if made := recording_time(container.metadata.get(key)):
                    recorded(made)
                    break
        total = container.duration / 1_000_000 if container.duration else None
        if total and total > max_seconds:
            raise DecodeError(too_long(max_seconds))
        origin = container.start_time / 1_000_000 if container.start_time else 0.0
        writer = WavWriter(target, sample_rate=SAMPLE_RATE, channels=1)
        try:
            written = _copy(container, stream, writer, origin, total, max_seconds, progress)
        finally:
            writer.close()
    if not written:
        raise DecodeError(SILENT)
    return written / SAMPLE_RATE


def recording_time(value: object) -> datetime | None:
    """An explicit recording date with an offset, plausible for a phone recording."""

    if not isinstance(value, str):
        return None
    try:
        made = datetime.fromisoformat(value)
        if made.tzinfo is not None and made.year >= 2000 and made <= datetime.now().astimezone():
            return made
    except (ValueError, OverflowError):
        pass
    return None


def _copy(
    container: Any,
    stream: Any,
    writer: Any,
    origin: float,
    total: float | None,
    max_seconds: float,
    progress: Callable[[float, float | None], None] | None,
) -> int:
    """Decode ``stream`` into ``writer``; the samples written."""

    import av

    written = 0
    skew = origin  # what to take off the file's times
    shape: tuple[Any, ...] | None = None
    resampler: Any = None
    said = 0.0

    def write(frames: list[Any]) -> None:
        nonlocal written
        for frame in frames:
            writer.write(frame.to_ndarray().tobytes())
            written += frame.samples

    for packet in container.demux(stream):
        try:
            frames = packet.decode()
        except av.error.InvalidDataError:
            continue  # a damaged stretch: the rest is still worth having
        for frame in frames:
            now = (frame.format.name, frame.layout.name, frame.sample_rate)
            if now != shape:  # the first, or a broadcast that changes on the way
                if resampler is not None:
                    write(resampler.resample(None))
                resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
                shape = now
            if frame.time is not None:
                gap = frame.time - skew - written / SAMPLE_RATE
                if gap > GAP_MAX_SECONDS or gap < -GAP_SECONDS:
                    skew += gap  # its clock jumped: go on from here
                elif gap > GAP_SECONDS:
                    silence = round(gap * SAMPLE_RATE)
                    writer.write(bytes(2 * silence))
                    written += silence
            frame.pts = None  # the resampler would follow the file's clock by itself
            write(resampler.resample(frame))
        done = written / SAMPLE_RATE
        if done > max_seconds:
            raise DecodeError(too_long(max_seconds))
        if progress is not None and time.monotonic() - said >= PROGRESS_SECONDS:
            said = time.monotonic()
            progress(done, total)
    if resampler is not None:
        write(resampler.resample(None))
    return written


def too_long(max_seconds: float) -> str:
    return f"This file is longer than {round(max_seconds / 3600)} hours, the most Talkies takes"


def main(argv: list[str] | None = None) -> int:
    source, target, max_seconds = argv or sys.argv[1:]

    def say(**message: Any) -> None:
        sys.stdout.write(json.dumps(message) + "\n")
        sys.stdout.flush()

    try:
        seconds = write_wav(
            Path(source),
            Path(target),
            max_seconds=float(max_seconds),
            progress=lambda done, total: say(done=round(done, 1), total=total),
            recorded=lambda made: say(recorded=made.isoformat()),
        )
    except DecodeError as exc:
        say(error=str(exc))
        return 1
    except OSError as exc:
        say(error="The disk is full" if exc.errno == errno.ENOSPC else UNREADABLE)
        LOG.warning("%s", exc)
        return 1
    say(seconds=seconds)
    return 0


if __name__ == "__main__":
    give_way(NICENESS)
    raise SystemExit(main())
