"""Live transcription of a recording while it is still being written.

ffmpeg writes the recording as a plain PCM WAV file. A background thread reads the new audio
every couple of seconds and, once enough has gathered, transcribes it in chunks cut at the
quietest moment near the end, so words are rarely split across chunks. The segments it
produces are what the live meeting view, the "paste meeting context" shortcut and the MCP
server show while the meeting is still going; at the end only the unread tail is transcribed,
so stopping a long meeting is quick.

Meetings are recorded in stereo, microphone on the left and the speaker output on the right.
Each segment is labelled "you" or "them" by which side was louder while it was spoken; a
mono recording (voice notes) has no labels.
"""

from __future__ import annotations

import logging
import struct
import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

LOG = logging.getLogger(__name__)

# A function that transcribes mono float32 samples at the recording's rate and returns
# (start, end, text) segments, timed from the start of the samples.
SegmentTranscriber = Callable[[Any], list[tuple[float, float, str]]]

CHUNK_SECONDS = 12.0  # transcribe once this much new audio has gathered
MAX_CHUNK_SECONDS = 25.0  # never let a chunk grow past this, even without a pause
CUT_WINDOW_SECONDS = 4.0  # look for the quietest moment in this final stretch of a chunk
QUIET_STEP_SECONDS = 0.1
POLL_SECONDS = 2.0
SILENCE_RMS = 0.004  # a chunk quieter than this throughout is skipped without transcribing
SPEAKER_RATIO = 1.6  # one side must be this much louder to name the speaker


@dataclass(frozen=True, slots=True)
class Segment:
    start: float  # seconds from the start of the recording
    end: float
    text: str
    speaker: str | None = None  # "you", "them", or None when unknown
    voice: str | None = None  # "them-2": which voice on that side, once voices are told apart

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _clock(seconds: float) -> str:
    seconds = max(0, int(seconds))
    hours, rest = divmod(seconds, 3600)
    return (
        f"{hours}:{rest // 60:02d}:{rest % 60:02d}"
        if hours
        else f"{rest // 60:02d}:{rest % 60:02d}"
    )


SPEAKER_NAMES = {"you": "You", "them": "Them"}
MERGE_GAP_SECONDS = 20.0  # a longer pause starts a new line, even for the same speaker
MERGE_LINE_CHARS = 600


def speaker_label(segment: dict[str, Any], voices: dict[str, Any] | None = None) -> str:
    """ "Priya" once named, "Speaker 2" when a side has several voices, else "You" or "Them"."""

    speaker = str(segment.get("speaker") or "")
    voice = segment.get("voice")
    if voice and voices:
        name = str((voices.get(voice) or {}).get("name") or "").strip()
        if name:
            return name
        if sum(1 for key in voices if key.startswith(f"{speaker}-")) > 1:
            return f"Speaker {str(voice).rsplit('-', 1)[-1]}"
    return SPEAKER_NAMES.get(speaker, "")


def format_segments(
    segments: list[Segment] | list[dict[str, Any]], voices: dict[str, Any] | None = None
) -> str:
    """Transcript lines: "[mm:ss] You: text", or "[mm:ss] Priya: text" once voices are named.

    Consecutive segments by the same speaker share a line while the pauses between them are
    short and the line stays readable; a long monologue still gets a timestamp now and then.
    """

    lines: list[str] = []
    last_label: object = object()
    last_end = 0.0
    for raw in segments:
        segment = raw.as_dict() if isinstance(raw, Segment) else raw
        label = speaker_label(segment, voices)
        start, end = float(segment["start"]), float(segment["end"])
        same_turn = (
            lines
            and label == last_label
            and start - last_end <= MERGE_GAP_SECONDS
            and len(lines[-1]) < MERGE_LINE_CHARS
        )
        last_end = end
        if same_turn:
            lines[-1] += " " + segment["text"]
            continue
        prefix = f"{label}: " if label else ""
        lines.append(f"[{_clock(start)}] {prefix}{segment['text']}")
        last_label = label
    return "\n".join(lines)


def wav_data_offset(header: bytes) -> tuple[int, int, int] | None:
    """(offset of the PCM data, channels, sample rate) of a 16-bit WAV header, if complete."""

    if len(header) < 12 or header[:4] != b"RIFF" or header[8:12] != b"WAVE":
        return None
    position, channels, rate = 12, 0, 0
    while position + 8 <= len(header):
        chunk, size = (
            header[position : position + 4],
            struct.unpack_from("<I", header, position + 4)[0],
        )
        body = position + 8
        if chunk == b"fmt " and body + 16 <= len(header):
            fmt, channels, rate = struct.unpack_from("<HHI", header, body)
            bits = struct.unpack_from("<H", header, body + 14)[0]
            if fmt not in (1, 0xFFFE) or bits != 16:
                return None
        elif chunk == b"data":
            return (body, channels, rate) if channels and rate else None
        # ffmpeg writes a placeholder size while recording; chunks before "data" are small.
        position = body + size + (size & 1)
    return None


class LiveTranscript:
    """Follows a growing 16-bit WAV file and transcribes it in pause-aligned chunks."""

    def __init__(
        self,
        path: Path,
        transcribe: SegmentTranscriber,
        *,
        chunk_seconds: float = CHUNK_SECONDS,
        max_chunk_seconds: float = MAX_CHUNK_SECONDS,
        poll_seconds: float = POLL_SECONDS,
    ) -> None:
        self.path = path
        self._transcribe = transcribe
        self.chunk_seconds = chunk_seconds
        self.max_chunk_seconds = max(max_chunk_seconds, chunk_seconds)
        self.poll_seconds = poll_seconds
        self._segments: list[Segment] = []
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._read_bytes = 0  # PCM bytes read from the file so far
        self._format: tuple[int, int, int] | None = None
        self._pending: Any = None  # samples read but not yet transcribed, shape (frames, channels)
        self._pending_start = 0.0  # recording time of the first pending sample
        self.error: str | None = None
        self.chunks = 0

    # ---- reading ------------------------------------------------------------------------

    @property
    def channels(self) -> int:
        return self._format[1] if self._format else 1

    @property
    def rate(self) -> int:
        return self._format[2] if self._format else 16000

    def _read_new(self) -> None:
        import numpy as np

        try:
            with self.path.open("rb") as handle:
                if self._format is None:
                    self._format = wav_data_offset(handle.read(4096))
                    if self._format is None:
                        return
                offset, channels, _rate = self._format
                frame_bytes = 2 * channels
                handle.seek(offset + self._read_bytes)
                data = handle.read()
        except FileNotFoundError:
            return
        usable = len(data) - len(data) % frame_bytes
        if not usable:
            return
        self._read_bytes += usable
        frames = np.frombuffer(data[:usable], dtype="<i2").reshape(-1, channels)
        samples = frames.astype(np.float32) / 32768.0
        if self._pending is None or not len(self._pending):
            self._pending = samples
        else:
            self._pending = np.concatenate((self._pending, samples))

    # ---- chunking -----------------------------------------------------------------------

    def _cut_point(self, mono: Any) -> int:
        """The sample index to end this chunk at: the quietest moment near its end."""

        import numpy as np

        rate = self.rate
        step = max(1, int(QUIET_STEP_SECONDS * rate))
        window_start = max(0, len(mono) - int(CUT_WINDOW_SECONDS * rate))
        tail = mono[window_start:]
        blocks = len(tail) // step
        if blocks < 2:
            return len(mono)
        energy = (tail[: blocks * step].reshape(blocks, step) ** 2).mean(axis=1)
        quietest = int(np.argmin(energy))
        return window_start + quietest * step + step // 2

    def _take_chunk(self, final: bool) -> tuple[Any, float] | None:
        pending = self._pending
        if pending is None or not len(pending):
            return None
        seconds = len(pending) / self.rate
        if not final and seconds < self.chunk_seconds:
            return None
        mono = pending.mean(axis=1)
        if final:
            cut = len(mono)
        elif seconds >= self.max_chunk_seconds:
            cut = self._cut_point(mono[: int(self.max_chunk_seconds * self.rate)])
        else:
            cut = self._cut_point(mono)
        chunk = pending[:cut]
        start = self._pending_start
        self._pending = pending[cut:]
        self._pending_start = start + cut / self.rate
        return chunk, start

    def _speaker(self, chunk: Any, start: float, end: float) -> str | None:
        if chunk.shape[1] < 2:
            return None
        first = max(0, int(start * self.rate))
        last = max(first + 1, int(end * self.rate))
        part = chunk[first:last]
        if not len(part):
            return None
        mic, speakers = (float((part[:, side] ** 2).mean()) ** 0.5 for side in (0, 1))
        if mic > speakers * SPEAKER_RATIO:
            return "you"
        if speakers > mic * SPEAKER_RATIO:
            return "them"
        return None

    def _transcribe_chunk(self, chunk: Any, start: float) -> None:
        mono = chunk.mean(axis=1)
        if not len(mono) or float((mono**2).mean()) ** 0.5 < SILENCE_RMS:
            return
        found = []
        for seg_start, seg_end, text in self._transcribe(mono):
            text = text.strip()
            if text:
                speaker = self._speaker(chunk, seg_start, seg_end)
                found.append(Segment(start + seg_start, start + seg_end, text, speaker))
        self.chunks += 1
        with self._lock:
            self._segments.extend(found)

    def step(self, *, final: bool = False) -> None:
        """Read new audio and transcribe whatever chunks are ready (one call, no thread)."""

        self._read_new()
        while (taken := self._take_chunk(final)) is not None:
            self._transcribe_chunk(*taken)
            if final:
                break

    # ---- thread -------------------------------------------------------------------------

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="talkies-live", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.wait(self.poll_seconds):
            try:
                self.step()
            except Exception as exc:  # keep recording; the full file is transcribed at the end
                LOG.exception("Live transcription failed; it stops until the recording ends")
                self.error = str(exc)
                return

    def finish(self) -> list[Segment]:
        """Stop following the file (after the recorder has closed it) and transcribe the rest."""

        self._stop.set()
        if self._thread is not None:
            self._thread.join()
        if self.error is None:
            self.step(final=True)
        return self.segments()

    def cancel(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=60)

    # ---- reading results ----------------------------------------------------------------

    def segments(self, since_seconds: float | None = None) -> list[Segment]:
        with self._lock:
            segments = list(self._segments)
        if since_seconds is None or not segments:
            return segments
        horizon = max(segment.end for segment in segments) - since_seconds
        return [segment for segment in segments if segment.end >= horizon]

    def pending_seconds(self) -> float:
        pending = self._pending
        return len(pending) / self.rate if pending is not None else 0.0

    @property
    def text(self) -> str:
        return " ".join(segment.text for segment in self.segments()).strip()

    @property
    def healthy(self) -> bool:
        return self.error is None
