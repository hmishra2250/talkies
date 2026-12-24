"""Audio diagnostics for failed recordings. Signal levels do not establish speech."""

from __future__ import annotations

import math
import wave
from pathlib import Path
from typing import Any

# A screening threshold for an exceptionally low signal, measured before any gain.
QUIET_PEAK_DBFS = -40.0
BLOCK_SAMPLES = 65_536


def inspect_audio(path: Path) -> dict[str, Any]:
    """Measure complete PCM16 frames, including WAVs left with unfinished headers.

    Read in bounded blocks. Missing, unreadable and unsupported files remain unknown.
    No samples, file contents or paths are returned, and the source is never changed.
    """
    result: dict[str, Any] = {
        "signal": "unknown",
        "audio_seconds": None,
        "peak_dbfs": None,
        "rms_dbfs": None,
        "bytes": 0,
    }
    try:
        result["bytes"] = path.stat().st_size
        if not result["bytes"]:
            return {**result, "signal": "empty", "audio_seconds": 0.0}
        with path.open("rb") as source, wave.open(source, "rb") as audio:
            if not audio.getnframes() and result["bytes"] > source.tell():
                return {**result, "truncated": True}
            channels = audio.getnchannels()
            rate = audio.getframerate()
            if (
                audio.getsampwidth() != 2
                or audio.getcomptype() != "NONE"
                or not 1 <= channels <= 64
                or rate <= 0
            ):
                return result
            import numpy as np

            frames = peak = 0
            squares = 0.0
            partial_frame = False
            while block := audio.readframes(max(1, BLOCK_SAMPLES // channels)):
                complete = len(block) // (channels * 2)
                partial_frame |= len(block) % (channels * 2) != 0
                if not complete:
                    continue
                samples = np.frombuffer(block[: complete * channels * 2], dtype="<i2")
                # Convert before abs and squaring, including the int16 minimum.
                values = samples.astype(np.float64)
                peak = max(peak, int(np.max(np.abs(values))))
                squares += float(np.dot(values, values))
                frames += complete
            result.update(
                audio_seconds=frames / rate,
                sample_rate=rate,
                channels=channels,
                truncated=partial_frame or frames < audio.getnframes(),
            )
            if not frames:
                result["signal"] = "empty"
            elif not peak:
                result["signal"] = "silent"
            else:
                result["peak_dbfs"] = round(20 * math.log10(peak / 32768), 2)
                rms = math.sqrt(squares / (frames * channels)) / 32768
                result["rms_dbfs"] = round(20 * math.log10(rms), 2)
                result["signal"] = (
                    "quiet" if 20 * math.log10(peak / 32768) < QUIET_PEAK_DBFS else "present"
                )
    except (OSError, EOFError, wave.Error, ValueError, OverflowError, RuntimeError):
        # Uncertainty must not be mistaken for an empty capture.
        result["signal"] = "unknown"
    return result
