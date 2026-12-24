"""Which key types a letter with Command in the keyboard layout in use (macOS).

Paste, copy and undo are key presses, and a key press names a key, not a letter: key code 9 is
V on a US keyboard, K in Dvorak. Code 6, Z on a US keyboard, is W on an AZERTY one, where an
"undo" would close the window. So the key is looked up: every key is translated by the layout
in use *with Command held*, which is what the app in front does with the press. That also gives
"Dvorak - QWERTY ⌘" its QWERTY keys, and Russian, Greek or Arabic the Latin letters Apple gives
them under Command.

The input source calls must run on a process's main thread (macOS ends a process that makes
them elsewhere), and a process without an event loop keeps seeing the layout it started with.
The daemon would break both rules, so a child process reads the layout: this module, run by
name, answers in about 60 ms, and in several times that on a busy Mac. So it is read in the
background, as a dictation starts and again as its key goes up, which the transcription hides;
a paste hardly waits for it.

Undo is stricter (``key_now``): it reads the layout at that moment, as the user may have
switched since the last reading, and never guesses. A wrong key for paste types a letter or
does nothing; a wrong one for undo can close the window.
"""

from __future__ import annotations

import json
import logging
import subprocess
import sys
import threading
import time
from collections.abc import Callable

from .platform import python_command

LOG = logging.getLogger(__name__)

# Where the letters are on a US keyboard (Carbon's kVK_ANSI_*): the answer for paste and copy, and
# for Talkies' own shortcuts, when the layout can't be read or has no such letter, never for undo.
US_KEYS = {
    **{"a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9, "b": 11},
    **{"q": 12, "w": 13, "e": 14, "r": 15, "y": 16, "t": 17, "o": 31, "u": 32, "i": 34, "p": 35},
    **{"l": 37, "j": 38, "k": 40, "n": 45, "m": 46},
}
LETTER_KEYS = range(51)  # the main block: every letter in every layout is on one of these
FRESH_SECONDS = 60.0  # a dictation's reading serves its paste, the undo, the next few
RECENT_SECONDS = 5.0  # don't read again in the background sooner than this
READ_TIMEOUT_SECONDS = 1.5
# A paste or copy waits this long for a reading under way, then presses what the last one said.
PATIENCE_SECONDS = 0.15


def letters_by_key(translate: Callable[[int], str | None]) -> dict[str, int]:
    """Each letter a-z and the key that types it, ``translate`` saying what a key types. The
    first key wins where two type the same letter."""

    found: dict[str, int] = {}
    for code in LETTER_KEYS:
        typed = (translate(code) or "").lower()
        if len(typed) == 1 and "a" <= typed <= "z":
            found.setdefault(typed, code)
    return found


def _run_child() -> dict[str, int]:
    done = subprocess.run(
        python_command("talkies.keylayout"),
        capture_output=True,
        text=True,
        timeout=READ_TIMEOUT_SECONDS,
        check=True,
    )
    return {str(letter): int(code) for letter, code in json.loads(done.stdout).items()}


class KeyLayout:
    """The layout's letters, read again when the last reading has aged."""

    def __init__(
        self,
        read: Callable[[], dict[str, int]] = _run_child,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._read, self._clock = read, clock
        self._lock = threading.Lock()  # one reading at a time; the others wait for its answer
        self._starting = threading.Lock()  # held only to look at, or start, the thread
        self._reader: threading.Thread | None = None  # the background's, the last one started
        self._letters: dict[str, int] = {}
        self._read_at: float | None = None

    def _age(self) -> float:
        return float("inf") if self._read_at is None else self._clock() - self._read_at

    def _refresh(self, older_than: float) -> bool:
        """Read the layout unless a reading is recent enough; False when it couldn't be read."""

        with self._lock:
            if self._age() <= older_than:
                return True
            try:
                self._letters = self._read()
                return True
            except (OSError, ValueError, AttributeError, subprocess.SubprocessError) as exc:
                # What was read before is still the best guess, and US keys without one.
                LOG.warning("Could not read the keyboard layout: %s", exc)
                return False
            finally:
                self._read_at = self._clock()

    def prepare(self, older_than: float = RECENT_SECONDS) -> threading.Thread | None:
        """Read the layout in the background, unless that was done a moment ago. The thread that
        is reading it, which may be an earlier call's."""

        with self._starting:
            if self._reader is not None and self._reader.is_alive():
                return self._reader
            if self._age() <= older_than:
                return None
            self._reader = threading.Thread(
                target=self._refresh, args=(older_than,), name="talkies-keylayout", daemon=True
            )
            self._reader.start()
            return self._reader

    def key(self, letter: str) -> int:
        """The key code that types ``letter`` with Command held, for a paste or a copy: from a
        reading under way if it is done in a moment, else from the last one. Before the first
        there is no last one, and a US keyboard's key would be a guess: then it waits."""

        if reading := self.prepare(FRESH_SECONDS):
            reading.join(PATIENCE_SECONDS if self._letters else None)
        return self._letters.get(letter, US_KEYS[letter])

    def key_now(self, letter: str) -> int | None:
        """The key that types ``letter`` with Command in a reading made now, or None: the layout
        can't be read, or has no such letter. No last reading and no US keyboard stands in."""

        return self._letters.get(letter) if self._refresh(float("-inf")) else None

    def letter(self, code: int) -> str | None:
        """The letter key ``code`` types with Command, from the last reading: never waits, as
        the key event tap asks, and macOS drops a tap that is slow."""

        for letter, key in (self._letters or US_KEYS).items():
            if key == code:
                return letter
        return None


current = KeyLayout()


def _read_layout() -> dict[str, int]:
    """The letters of the layout in use, from Carbon's input source services. Main thread only."""

    import ctypes

    pointer = ctypes.c_void_p
    carbon = ctypes.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon")
    foundation = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    # The layout behind an input method too (Pinyin and Kana type with one).
    carbon.TISCopyCurrentKeyboardLayoutInputSource.restype = pointer
    carbon.TISGetInputSourceProperty.restype = pointer
    carbon.TISGetInputSourceProperty.argtypes = [pointer, pointer]
    foundation.CFDataGetBytePtr.restype = pointer
    foundation.CFDataGetBytePtr.argtypes = [pointer]
    carbon.LMGetKbdType.restype = ctypes.c_uint8
    carbon.UCKeyTranslate.argtypes = [
        pointer, ctypes.c_uint16, ctypes.c_uint16, ctypes.c_uint32, ctypes.c_uint32,
        ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32), ctypes.c_ulong,
        ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_uint16),
    ]  # fmt: skip
    source = carbon.TISCopyCurrentKeyboardLayoutInputSource()
    data = source and carbon.TISGetInputSourceProperty(
        source, pointer.in_dll(carbon, "kTISPropertyUnicodeKeyLayoutData")
    )
    if not data:
        return {}
    layout, keyboard = foundation.CFDataGetBytePtr(data), carbon.LMGetKbdType()
    display_action, command, no_dead_keys = 3, 1, 1  # kUCKeyActionDisplay, cmdKey >> 8, ...

    def translate(code: int) -> str | None:
        dead, length = ctypes.c_uint32(0), ctypes.c_ulong(0)
        typed = (ctypes.c_uint16 * 8)()
        failed = carbon.UCKeyTranslate(
            layout, code, display_action, command, keyboard, no_dead_keys,
            ctypes.byref(dead), len(typed), ctypes.byref(length), typed,
        )  # fmt: skip
        return None if failed else "".join(chr(unit) for unit in typed[: length.value])

    return letters_by_key(translate)


if __name__ == "__main__":
    sys.stdout.write(json.dumps(_read_layout()))
