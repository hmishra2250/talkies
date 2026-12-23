"""Speech in a recording that its text has no words for, looked for before it is thrown away.

Now and then the speech model gives no words at all for ordinary speech, and hears only what was
said after it: "press enter", "delete that", "never mind". Taken by itself such a command leaves
nothing to keep, and the recording would be deleted with everything said before it. So first the
voice detector counts the seconds of speech, and they are compared with what the words that were
heard take to say.
"""

from __future__ import annotations

import logging
from pathlib import Path

from .live import find_speech

LOG = logging.getLogger(__name__)

RATE = 16000
# Words a second, said slowly, pauses aside. Lower than most people speak: a recording kept that
# was only a command costs a look at History, one deleted can't be had back. Chosen, not measured.
SLOW = 1.5
WORTH_SAYING = 1.0  # seconds of speech without words from which some may be missing


def missing(path: Path, heard: str) -> bool:
    """Whether the recording at ``path`` holds clearly more speech than the words ``heard`` in
    it. False when that can't be told (no voice detector, a file that can't be read)."""

    from faster_whisper.audio import decode_audio

    said = len(heard.split()) / SLOW
    try:
        mono = decode_audio(str(path), sampling_rate=RATE)
        if len(mono) / RATE - said < WORTH_SAYING:
            return False  # too short to hold more: a command alone doesn't wait for the detector
        speech = sum(end - start for start, end in find_speech(mono, RATE))
    except Exception:  # noqa: BLE001 - the command is done as it was asked
        LOG.warning("Couldn't look for speech without words in a recording", exc_info=True)
        return False
    if speech - said < WORTH_SAYING:
        return False
    LOG.warning("Kept a recording: %.1f s of speech and %d words", speech, len(heard.split()))
    return True
