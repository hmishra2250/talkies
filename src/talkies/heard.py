"""Whether a short recording holds any speech, judged by its sound alone.

Letting the talk key go at once leaves half a second of the key's own clicks and the room.
Transcribed, that became a word now and then, mostly "Yeah.", and was pasted. A real "no" can be
as short, so length can't tell them apart. How long the sound lasts can: a click is over in a few
hundredths of a second, and the shortest spoken word goes on for more than a tenth.

The rule is careful in one direction. A recording is called empty only when nothing in it lasts,
and the voice detector hears no speech in it either: a quiet word in a noisy room hardly stands
out from it. A rustle, a fan or anything loud and steady goes to the speech model as before.
Recordings longer than SHORT are never judged here.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from .live import SILENCE_RMS, speech_finder, wav_data_offset

LOG = logging.getLogger(__name__)

SHORT = 1.5  # seconds: a longer recording is always given to the model
LASTS = 0.1  # seconds of sound, without a break, that may be a word
FRAME = 0.01
BREAK = 0.03  # a dip shorter than this, as in the "t" of "later", doesn't end a sound
# A sound stands out from the room: this many times the recording's own quiet moments ...
ABOVE_ROOM = 2.0
FAINT = 0.0015  # ... and never quieter than this, below which a microphone only hisses
# ... but this level always counts, so that a recording with no quiet moment (a word from the
# first sample to the last) isn't measured against itself.
LOUD = 0.01
# A louder sound shorter than this is the talk key coming up, not a word: 160 short words ("it",
# "no", "a", "up") from five synthetic voices lasted 0.07 s or more in every room and at every
# level tried, most clicks 0.06 or less. A longer click only costs a transcription.
CLICK = 0.06
# The voice detector misses quiet words, so a recording is brought to this level for it.
SPOKEN = 0.05
DETECTOR_RATE = 16000  # the only one it takes; at any other nothing here asks it
QUIET_RATIO = 0.06  # quiet, in a dictation: below this share of the loud parts of the speech


def tail(path: Path, seconds: float | None) -> tuple[Any, int, float] | None:
    """The last ``seconds`` of a 16-bit WAV file (None: all of it), its channels mixed, with the
    sample rate and the length of the whole; None for a file that isn't one."""

    import numpy as np

    try:
        with path.open("rb") as handle:
            found = wav_data_offset(handle.read(4096))
            if found is None:
                return None
            offset, channels, rate = found
            width = 2 * channels
            frames = max(0, path.stat().st_size - offset) // width
            wanted = frames if seconds is None else min(frames, round(seconds * rate))
            handle.seek(offset + (frames - wanted) * width)
            data = handle.read(wanted * width)
    except OSError:
        return None
    samples = np.frombuffer(data[: len(data) // width * width], dtype="<i2")
    mono = samples.reshape(-1, channels).astype(np.float32).mean(axis=1) / 32768.0
    return mono, rate, frames / rate


def for_detector(path: Path) -> Any:
    """All of a recording as the voice detector takes it. Read here when it was recorded so (the
    default), without faster-whisper's reader and the libraries that come with it."""

    found = tail(path, None)
    if found is not None and found[1] == DETECTOR_RATE:
        return found[0]
    from faster_whisper.audio import decode_audio

    return decode_audio(str(path), sampling_rate=DETECTOR_RATE)


def levels(samples: Any, rate: int, frame: float = FRAME) -> Any:
    """The loudness of each whole ``frame`` seconds, over all channels, without the microphone's
    offset."""

    import numpy as np

    size = max(1, round(frame * rate))
    count = len(samples) // size
    if not count:
        return np.zeros(0, dtype=np.float32)
    frames = np.asarray(samples[: count * size], dtype=np.float32).reshape(count, size, -1)
    return np.sqrt(frames.var(axis=1).mean(axis=1))


def longest_sound(samples: Any, rate: int, above: float | None = None) -> float:
    """Seconds the longest unbroken sound lasts: what is louder than ``above``, or than the
    recording's own quiet moments."""

    import numpy as np

    found = levels(samples, rate)
    if not len(found):
        return 0.0
    if above is None:
        above = max(FAINT, min(LOUD, ABOVE_ROOM * float(np.percentile(found, 20))))
    loud = found >= above
    longest = run = gap = 0
    for sounds in loud:
        if sounds:
            run += gap + 1
            gap = 0
            longest = max(longest, run)
        elif run and gap < round(BREAK / FRAME):
            gap += 1
        else:
            run = gap = 0
    return longest * FRAME


def nothing_said(path: Path, engine: Any = None) -> bool:
    """Whether a recording is short and nothing in it lasts long enough to be a word. False
    when in doubt, and for a file that can't be read here. ``engine``: the speech model, whose
    process looks for speech when it has one."""

    found = tail(path, SHORT)
    if found is None:
        return False
    mono, rate, seconds = found
    if not 0 < seconds <= SHORT or longest_sound(mono, rate) >= LASTS:
        return False
    return not _spoken(mono, rate, engine)


def get_ready() -> None:
    """Load the voice detector here, for a thread nobody waits for: only where the speech model
    has no process of its own. On a Linux laptop its first use in a process took from a fifth of a
    second to over one, each later one a few milliseconds."""

    import numpy as np

    try:
        speech_finder(None)(np.zeros(DETECTOR_RATE // 2, dtype=np.float32), DETECTOR_RATE)
    except Exception:  # noqa: BLE001 - no voice detector: the rule stands alone
        LOG.debug("Couldn't load the voice detector", exc_info=True)


def _spoken(mono: Any, rate: int, engine: Any) -> bool:
    """Whether the voice detector hears speech in ``mono`` made as loud as speech usually is.
    False when it can't say."""

    import numpy as np

    found = levels(mono, rate)
    if not len(found):
        return False
    gain = SPOKEN / max(1e-6, float(np.percentile(found, 95)))
    # Without the microphone's offset, which made louder would drown everything else.
    louder = np.clip((mono - mono.mean()) * gain, -1, 1).astype(np.float32)
    try:
        return bool(speech_finder(engine)(louder, rate))
    except Exception:  # noqa: BLE001 - no voice detector: the rule stands alone
        LOG.warning("Couldn't look for speech in a short recording", exc_info=True)
        return False


def quiet_after(mono: Any, rate: int) -> float | None:
    """Seconds from the last sound of speech to the end; None when there is none at all. A sound
    under CLICK is no speech: the key coming up often makes one, after the last word."""

    import numpy as np

    frame = 0.02
    shortest = round(CLICK / frame)
    found = levels(mono, rate, frame)
    if not len(found):
        return None
    loud = found >= max(SILENCE_RMS, QUIET_RATIO * float(np.percentile(found, 95)))
    edges = np.flatnonzero(np.diff(np.concatenate(([0], loud.astype(np.int8), [0]))))
    ends = [
        end for start, end in zip(edges[::2], edges[1::2], strict=True) if end - start >= shortest
    ]
    return max(0.0, len(mono) / rate - int(ends[-1]) * frame) if ends else None


def quiet_at_end(path: Path, after_release: float = 0.0) -> float | None:
    """How long after the last word the key was let go: how much could be done meanwhile. The
    recording goes on ``after_release`` seconds past that, and a moment more while the recorder
    stops, which is counted in. None without speech in its last 10 seconds."""

    ending = tail(path, 10.0)
    quiet = quiet_after(ending[0], ending[1]) if ending else None
    return None if quiet is None else round(max(0.0, quiet - after_release), 2)
