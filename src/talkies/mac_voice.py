"""The Mac's own voices, for reading aloud (readback.py).

They need a run loop, which the service has none of, so they speak from a small process of
Talkies' own, started for the first thing read and gone a while after the last, or with Talkies.
"""

from __future__ import annotations

import logging
import multiprocessing
import os
import queue
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from typing import Any

LOG = logging.getLogger("talkies.daemon")

WORDS_A_MINUTE = 180.0  # at a speed of 1
LOOK_SECONDS = 0.02  # how soon a stop is heard
IDLE_SECONDS = 120.0
LIST_SECONDS = 8.0
# Made to amuse, or for a screen reader's speed: not to be listened to for long.
NOT_OFFERED = ("com.apple.speech.synthesis.voice.", "com.apple.eloquence.")


class MacVoice:
    """The service's end: what it asks goes on one queue, what is heard comes on another."""

    tells_words = True

    def __init__(self, heard: Callable[[str, int, int, int], None]) -> None:
        self._heard = heard
        self._lock = threading.Lock()
        self._process: Any = None
        self._asked: Any = None
        self._saying = 0  # the utterance asked for last, until it is over
        self._listed: queue.Queue[list[dict[str, str]]] = queue.Queue()

    def _ask(self, *what: Any, start: bool = False) -> None:
        with self._lock:
            if self._process is None or not self._process.is_alive():
                if not start:
                    return
                context = multiprocessing.get_context("spawn")
                self._asked, told = context.Queue(), context.Queue()
                self._process = context.Process(
                    target=run_voice, args=(self._asked, told), name="talkies-voice", daemon=True
                )
                self._process.start()
                threading.Thread(
                    target=self._listen, args=(self._process, told), daemon=True
                ).start()
            self._asked.put(what)

    def _listen(self, process: Any, told: Any) -> None:
        while True:
            try:
                what, number, *rest = told.get(timeout=1.0)
            except queue.Empty:
                if not process.is_alive():
                    if self._saying and process is self._process:  # it broke down
                        self._heard("failed", self._saying, 0, 0)
                    return
                continue
            except (EOFError, OSError):
                return
            if what == "voices":
                self._listed.put(rest[0])
                continue
            if what != "word" and number == self._saying:
                self._saying = 0
            self._heard(what, number, *rest)

    def say(self, number: int, text: str, voice: str, speed: float) -> None:
        self._saying = number
        self._ask("say", number, text, voice, speed, start=True)

    def pause(self) -> None:
        self._ask("pause")

    def resume(self) -> bool:
        with self._lock:
            alive = self._process is not None and self._process.is_alive()
        self._ask("resume")
        return alive

    def stop(self) -> None:
        self._saying = 0
        self._ask("stop")

    def close(self) -> None:
        self._saying = 0
        self._ask("quit")

    def voices(self) -> list[dict[str, str]]:
        self._ask("voices", start=True)
        try:
            return self._listed.get(timeout=LIST_SECONDS)
        except queue.Empty:
            return []


# ---- the process ---------------------------------------------------------------------------------


def run_voice(asked: Any, told: Any, *, to_file: str = "") -> None:
    """Speaks what it is asked to until told to quit, idle for long, or left by the service.
    ``to_file``: into sound files instead of the speakers, to look at how it does."""

    from AppKit import NSSpeechSynthesizer
    from Foundation import NSURL, NSDate, NSObject, NSRunLoop

    parent = os.getppid()
    now: dict[str, Any] = {"number": 0}

    class Delegate(NSObject):
        def speechSynthesizer_willSpeakWord_ofString_(self, voice, word, _text):  # noqa: N802
            if voice is now.get("voice"):
                told.put(("word", now["number"], *now["points"](word.location, word.length)))

        def speechSynthesizer_didFinishSpeaking_(self, voice, _well):  # noqa: N802
            if voice is now.get("voice"):
                now["voice"] = None
                told.put(("done", now["number"], 0, 0))

    delegate = Delegate.alloc().init()
    found: list[dict[str, str]] = []

    def voices() -> list[dict[str, str]]:
        if not found:  # it takes the Mac a moment, and most reading is in its own voice
            found.extend(listed(NSSpeechSynthesizer))
        return found

    used = time.monotonic()

    def say(number: int, text: str, voice: str, speed: float) -> None:
        stop()
        chosen = voice_for(text, voice, voices) if voice or not text.isascii() else ""
        speaker = NSSpeechSynthesizer.alloc().initWithVoice_(chosen or None)
        speaker.setDelegate_(delegate)
        speaker.setRate_(WORDS_A_MINUTE * speed)
        now.update(number=number, voice=speaker, points=code_points(text))
        if to_file:
            begun = speaker.startSpeakingString_toURL_(
                text, NSURL.fileURLWithPath_(f"{to_file}-{number}.aiff")
            )
        else:
            begun = speaker.startSpeakingString_(text)
        if not begun:
            now["voice"] = None
            told.put(("failed", number, 0, 0))

    def stop() -> None:
        speaker, now["voice"] = now.get("voice"), None
        if speaker is not None:
            speaker.stopSpeaking()

    loop = NSRunLoop.currentRunLoop()
    while os.getppid() == parent:
        loop.runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(LOOK_SECONDS))
        if now.get("voice") is not None:
            used = time.monotonic()
        elif time.monotonic() - used > IDLE_SECONDS:
            break
        try:
            what, *rest = asked.get_nowait()
        except queue.Empty:
            continue
        except (EOFError, OSError):
            break
        used = time.monotonic()
        if what == "say":
            say(*rest)
        elif what == "stop":
            stop()
        elif what == "voices":
            told.put(("voices", 0, offered(voices())))
        elif what == "quit":
            break
        elif now.get("voice") is not None:
            speaker = now["voice"]
            # At once: at the end of the word would be a moment late.
            speaker.pauseSpeakingAtBoundary_(0) if what == "pause" else speaker.continueSpeaking()
    stop()
    with suppress(Exception):
        told.close()


def listed(synthesizer: Any) -> list[dict[str, str]]:
    found = []
    for voice in synthesizer.availableVoices():
        about = synthesizer.attributesForVoice_(voice) or {}
        found.append(
            {
                "id": str(voice),
                "name": str(about.get("VoiceName") or voice),
                "language": str(about.get("VoiceLocaleIdentifier") or "").replace("_", "-"),
            }
        )
    return found


def offered(voices: list[dict[str, str]]) -> list[dict[str, str]]:
    """The voices to choose from: the natural ones, each once, in its best quality."""

    best: dict[tuple[str, str], dict[str, str]] = {}
    for voice in voices:
        if voice["id"].startswith(NOT_OFFERED):
            continue
        quality = next((q for q in ("premium", "enhanced") if q in voice["id"]), "")
        # "Aman (English (India))": the language is said beside it.
        name = voice["name"].split(" (")[0]
        key = (name, voice["language"])
        rank = ("", "enhanced", "premium").index(quality)
        if key not in best or rank > int(best[key]["rank"]):
            best[key] = {**voice, "name": name, "quality": quality, "rank": str(rank)}
    chosen = [{k: v for k, v in voice.items() if k != "rank"} for voice in best.values()]
    return sorted(chosen, key=lambda voice: (voice["language"], voice["name"]))


def voice_for(text: str, voice: str, voices: Callable[[], list[dict[str, str]]]) -> str:
    """``voice`` if it is still here, or one that knows the script of ``text``: an English one
    says nothing at all for Hindi written in Devanagari. Empty for the Mac's own choice."""

    if voice and voice not in {known["id"] for known in voices()}:
        voice = ""

    script = {"hi": (0x0900, 0x097F)}
    for language, (first, last) in script.items():
        letters = [char for char in text if char.isalpha()]
        if letters and sum(first <= ord(char) <= last for char in letters) * 2 > len(letters):
            speaks = [known for known in voices() if known["language"].startswith(language)]
            if speaks and voice not in {known["id"] for known in speaks}:
                return speaks[0]["id"]
    return voice


def code_points(text: str) -> Callable[[int, int], tuple[int, int]]:
    """Cocoa counts in UTF-16, Python in characters: an emoji before the word is two there."""

    if all(ord(char) < 0x10000 for char in text):
        return lambda start, length: (int(start), int(length))
    units = text.encode("utf-16-le")

    def convert(start: int, length: int) -> tuple[int, int]:
        before = len(units[: 2 * start].decode("utf-16-le", "ignore"))
        word = units[2 * start : 2 * (start + length)].decode("utf-16-le", "ignore")
        return before, len(word)

    return convert
