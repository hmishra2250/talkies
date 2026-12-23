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
from typing import Any

from .heard import DETECTOR_RATE, for_detector, tail
from .live import speech_finder

LOG = logging.getLogger(__name__)

# Words a second, said slowly, pauses aside. Lower than most people speak: a recording kept that
# was only a command costs a look at History, one deleted can't be had back. Chosen, not measured.
SLOW = 1.5
WORTH_SAYING = 1.0  # seconds of speech without words from which some may be missing


def missing(path: Path, heard: str, engine: Any) -> bool:
    """Whether the recording at ``path`` holds clearly more speech than the words that ``engine``
    ``heard`` in it. False when that can't be told (no voice detector, a file that can't be
    read)."""

    said = len(heard.split()) / SLOW
    try:
        length = tail(path, 0)
        if length is not None and length[2] - said < WORTH_SAYING:
            return False  # too short to hold more: a command alone waits for nothing to load
        spans = speech_finder(engine)(for_detector(path), DETECTOR_RATE)
        speech = sum(end - start for start, end in spans)
    except Exception:  # noqa: BLE001 - the command is done as it was asked
        LOG.warning("Couldn't look for speech without words in a recording", exc_info=True)
        return False
    if speech - said < WORTH_SAYING:
        return False
    LOG.warning("Kept a recording: %.1f s of speech and %d words", speech, len(heard.split()))
    return True
