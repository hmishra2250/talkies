"""One WAV recorded in parts: what a pause leaves in the file, and how the next part goes on.

A paused recording stops the microphone and the call's capture altogether, and resuming starts
them again on the end of the same file. So the file holds only what was recorded, one part
after the other, with JOIN_SECONDS of silence where they meet. Times in a transcript are places
in this file, so the words, the speakers and the player stay in step however long the pause was,
and whoever follows the file as it grows (live transcription, the call's voices) needs no word
of it. Two other ways were left out: recording on in silence keeps a microphone open that the
user believes is closed, and writes 230 MB for every hour away; a file per part makes the
transcript, the player, the voices and the recovery after a crash each put them together.
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO

# Written where two parts meet: speech cut off by the pause and speech after it would otherwise
# run into one another, for the recogniser as for someone listening.
JOIN_SECONDS = 1.0
UNKNOWN_SIZE = 0xFFFFFFFF  # as ffmpeg writes while recording: readers go on to the file's end


def _layout(path: Path) -> tuple[int, int, int] | None:
    """(offset of the audio, channels, rate), or None when nothing was recorded yet."""

    from .live import wav_data_offset

    try:
        with path.open("rb") as handle:
            return wav_data_offset(handle.read(4096))
    except FileNotFoundError:
        return None


def _write_sizes(handle: BinaryIO, offset: int, data: int | None) -> None:
    """The header's two sizes: ``data`` bytes of audio, or None while more is being written."""

    unknown = data is None or offset - 8 + data > UNKNOWN_SIZE
    handle.seek(4)
    handle.write(struct.pack("<I", UNKNOWN_SIZE if unknown else offset - 8 + data))
    handle.seek(offset - 4)
    handle.write(struct.pack("<I", UNKNOWN_SIZE if unknown else data))


def end_part(path: Path, *, silence: float = 0.0) -> float:
    """Finish the file as it stands, a whole WAV again, with ``silence`` seconds added.

    Returns the seconds of audio it held before the silence; 0.0, with nothing written, when
    there was none.
    """

    found = _layout(path)
    if found is None:
        return 0.0
    offset, channels, rate = found
    frame = 2 * channels
    with path.open("r+b") as handle:
        data = handle.seek(0, 2) - offset
        data -= data % frame  # a recorder that was killed can leave half a frame
        if data <= 0:
            return 0.0
        handle.truncate(offset + data)
        handle.seek(offset + data)
        quiet = b"\0" * (int(silence * rate) * frame)
        handle.write(quiet)
        _write_sizes(handle, offset, data + len(quiet))
    return data / frame / rate


def next_part(path: Path, *, channels: int, rate: int) -> BinaryIO | None:
    """The file open for the next part's audio (raw 16-bit PCM), written at its end.

    None when nothing was recorded before the pause: the next part then starts the file anew.
    A crash from here on leaves a header of unknown length, which reads to the file's end.
    """

    found = _layout(path)
    if found is None or path.stat().st_size <= found[0]:
        return None
    if found[1:] != (channels, rate):
        raise ValueError(f"The recording has {found[1:]} channels and rate, not {channels, rate}")
    with path.open("r+b") as handle:
        data = handle.seek(0, 2) - found[0]
        handle.truncate(found[0] + data - data % (2 * channels))  # a full disk can halve a sample
        _write_sizes(handle, found[0], None)
    return path.open("ab", buffering=0)
