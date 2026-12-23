"""Read aloud: the text selected in the app in front, a dictation, or an item of History.

One sentence at a time, so that it can go back one, change its speed and stop at once. What speaks
is this computer's own (``make_voice``): the Mac's voices, in a process of Talkies' own
(mac_voice.py), or speech-dispatcher on Linux. Nothing is read while something is recorded or a
call is on: the microphone would hear it, and so would the others.
"""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

from .platform import IS_MACOS

if TYPE_CHECKING:
    from .daemon import TalkiesService

LOG = logging.getLogger("talkies.daemon")

COMMANDS = frozenset(
    {
        "read_aloud",  # {"transcript_id"}, {"sample": voice}, or neither: the selection
        "read_toggle",  # the key: stops it, or reads
        "read_stop",
        "read_pause",  # or goes on
        "read_back",
        "read_speed",  # the next one
        "read_voices",
    }
)
SPEEDS = (0.8, 1.0, 1.25, 1.5, 2.0)
KEY_NAME = "\tread"  # its name among the transforms' shortcuts, which nobody can type
MAX_CHARS = 60_000  # about an hour
LONG_SENTENCE = 320  # longer ones are read in parts, broken where a comma is
SAMPLE = "This is how your words will sound when Talkies reads them to you."
KIND, WORD_KIND = "reading", "read_word"

Heard = Callable[[str, int, int, int], None]  # what, which utterance, a word's start and length


class Voice(Protocol):
    """Speaks one text at a time and tells ``Heard``: "word" as it comes to each, where it can,
    then "done", or "failed"."""

    def say(self, number: int, text: str, voice: str, speed: float) -> None: ...
    def pause(self) -> None: ...
    def resume(self) -> bool: ...  # False: it can't, and is asked to say it again
    def stop(self) -> None: ...
    def close(self) -> None: ...
    def voices(self) -> list[dict[str, str]]: ...


# ---- the text ------------------------------------------------------------------------------------

_FENCE = re.compile(r"^[ \t]*(```|~~~).*?(?:^[ \t]*\1[ \t]*$|\Z)", re.MULTILINE | re.DOTALL)
_LINK = re.compile(r"!?\[([^\]\n]*)\]\([^)\s]*(?:\s+\"[^\"\n]*\")?\)")
_URL = re.compile(r"\bhttps?://(?:www\.)?([^\s/<>\"'?#]+)[^\s<>\"']*")
_LINE_MARK = re.compile(r"^[ \t]*(?:#{1,6}[ \t]+|>[ \t]?|[-*+•][ \t]+(?:\[[ xX]\][ \t]+)?)", re.M)
_RULE = re.compile(r"^[ \t]*(?:[-*_=][ \t]*){3,}$", re.MULTILINE)
_BOLD = re.compile(r"(\*\*|__|~~|`)(?=\S)(.+?)(?<=\S)\1")


def speakable(text: str) -> str:
    """``text`` as somebody would read it out: no marks of Markdown, a link by its site, and not
    a listing of code letter by letter."""

    text = _FENCE.sub("Some code.", text.replace("\r\n", "\n"))
    text = _LINK.sub(r"\1", text)
    text = _URL.sub(lambda found: found.group(1).rstrip(".,;:"), text)
    text = _RULE.sub("", text)
    text = _LINE_MARK.sub("", text)
    return _BOLD.sub(r"\2", text)


# A full stop here ends no sentence.
_SHORT = re.compile(
    r"(?:\b(?:mr|mrs|ms|dr|prof|sr|jr|st|vs|no|fig|approx|etc|e\.g|i\.e|a\.m|p\.m)|\b[A-Z])\.$",
    re.IGNORECASE,
)
_END = re.compile(r"[.!?…।]+[\"'”’)\]]*(?=\s)|\n+")


def sentences(text: str) -> list[str]:
    """``text`` a sentence at a time; a line of its own is one too."""

    found, start = [], 0
    for end in _END.finditer(text):
        piece = text[start : end.end()]
        if end.group().startswith("."):
            following = text[end.end() :].lstrip()[:1]
            if following.islower() or (_SHORT.search(piece) and len(end.group()) == 1):
                continue
        found.append(piece)
        start = end.end()
    found.append(text[start:])
    whole = [" ".join(piece.split()) for piece in found]
    return [
        part
        for piece in whole
        if any(char.isalnum() for char in piece)
        for part in _in_parts(piece)
    ]


def _in_parts(sentence: str) -> list[str]:
    parts = []
    while len(sentence) > LONG_SENTENCE:
        head = sentence[:LONG_SENTENCE]
        cut = max(head.rfind(mark) for mark in (", ", "; ", ": ", " – ", " — "))
        if cut < LONG_SENTENCE // 3:
            cut = head.rfind(" ")
        cut = cut + 1 if cut > 0 else LONG_SENTENCE
        parts.append(sentence[:cut].strip())
        sentence = sentence[cut:].strip()
    return [*parts, sentence]


# ---- reading it ----------------------------------------------------------------------------------


@dataclass(slots=True)
class Reading:
    sentences: list[str]
    voice: str
    at: int = 0  # the sentence being read
    start: int = 0  # where in it the voice was last begun, after a change of speed
    word: tuple[int, int] = (0, 0)  # the word it has come to: start and length
    paused: bool = False
    number: int = 0  # the utterance under way: what is heard about an earlier one is late


class Reader:
    """What is being read aloud, and what the player's buttons do to it."""

    def __init__(self, service: TalkiesService) -> None:
        self._service = service
        self._lock = threading.RLock()
        self._voice: Voice | None = None
        self._now: Reading | None = None
        self._number = 0

    @property
    def going(self) -> bool:
        """Whether something is being read, or is paused. Takes no lock: the Mac's event tap
        asks."""

        return self._now is not None

    # ---- the commands ------------------------------------------------------------------------

    def handle(self, request: dict[str, Any]) -> dict[str, Any]:
        command = request["command"]
        if command == "read_toggle":
            return self.stop() if self.going else self._read_selection()
        if command == "read_aloud":
            if request.get("sample") is not None:
                return self.read(SAMPLE, voice=str(request["sample"]))
            if request.get("transcript_id") is None:
                return self._read_selection()
            return self._read_item(int(request["transcript_id"]), request.get("text"))
        if command == "read_voices":
            return {"ok": True, "voices": self.voices()}
        if command == "read_stop":
            return self.stop()
        with self._lock:
            now = self._now
            if now is None:
                return {"ok": False, "error": "Nothing is being read"}
            if command == "read_pause":
                self._pause(now)
            elif command == "read_back":
                self._back(now)
            else:
                self._next_speed(now)
        return {"ok": True}

    def voices(self) -> list[dict[str, str]]:
        with self._lock:
            voice = self._ready()
        return voice.voices() if voice is not None else []

    def read(self, text: str, *, voice: str | None = None) -> dict[str, Any]:
        if refused := self._refusal():
            return self._say_no(refused)
        spoken = sentences(speakable(text[:MAX_CHARS]))
        if not spoken:
            return self._say_no("Nothing to read")
        with self._lock:
            self._end()
            if self._ready() is None:
                return self._say_no(
                    "No voice to read with", "" if IS_MACOS else "Install speech-dispatcher"
                )
            chosen = self._service.config.behavior.read_voice if voice is None else voice
            self._now = Reading(spoken, chosen)
            LOG.info("Reading aloud: %d sentences", len(spoken))
            self._speak(self._now)
        return {"ok": True, "sentences": len(spoken)}

    def stop(self) -> dict[str, Any]:
        """At once, and nothing more is said about it."""

        with self._lock:
            if not self.going:
                return {"ok": False, "error": "Nothing is being read"}
            self._end()
        self._service._say({"status": "hidden"})
        return {"ok": True}

    def for_recording(self) -> None:
        """Something is about to be recorded: silence first, before the microphone is on."""

        with self._lock:
            self._end()

    def close(self) -> None:
        with self._lock:
            self._end()
            voice, self._voice = self._voice, None
        if voice is not None:
            voice.close()

    # ---- what to read ------------------------------------------------------------------------

    def _read_selection(self) -> dict[str, Any]:
        """The text selected in the app in front, else the last dictation."""

        if refused := self._refusal():
            return self._say_no(refused)
        text = self._service.selected_text()
        if text is None or not text.strip():
            row = self._service.store.last_dictation()
            if row is None or row["status"] == "cancelled":
                return self._say_no("Nothing to read")
            text = str(row["text"])
        return self.read(text)

    def _read_item(self, transcript_id: int, part: object) -> dict[str, Any]:
        row = self._service.store.get(transcript_id)
        if row is None:
            raise ValueError("That recording is not in History")
        # The page may ask for what it shows: a write-up, or the words selected in it.
        text = part if isinstance(part, str) and part.strip() else row.get("text")
        return self.read(str(text or ""))

    def _refusal(self) -> str:
        if self._service.active is not None or self._service._starting:
            return "Not while recording"
        return "Not during a call" if self._service._on_a_call() else ""

    def _say_no(self, message: str, detail: str = "") -> dict[str, Any]:
        self._service._say({"kind": "quiet", "message": message, "detail": detail})
        return {"ok": False, "error": message}

    # ---- one sentence after another ----------------------------------------------------------

    def _ready(self) -> Voice | None:
        if self._voice is None:
            self._voice = make_voice(self._heard)
        return self._voice

    def _speak(self, now: Reading) -> None:
        if self._service.active is not None or self._service._starting:
            self._end()  # a recording began since it was looked at
            return
        self._number += 1
        now.number, now.paused = self._number, False
        now.word = (now.start, 0)
        self._show(now)
        assert self._voice is not None
        text = now.sentences[now.at][now.start :]
        self._voice.say(now.number, text, now.voice, self._speed)

    @property
    def _speed(self) -> float:
        return float(self._service.config.behavior.read_speed)

    def _heard(self, what: str, number: int, start: int, length: int) -> None:
        """From the voice, on a thread of its own."""

        with self._lock:
            now = self._now
            if now is None or number != now.number:
                return
            if what == "word":
                now.word = (now.start + start, length)
                self._service._say_reading(
                    {"kind": WORD_KIND, "start": now.word[0], "length": length}
                )
                return
            if what == "failed":
                self._end()
                self._say_no("Couldn’t read it aloud")
                return
            now.at, now.start = now.at + 1, 0
            over = now.at >= len(now.sentences)
        # Asked between two sentences, without the lock: a call may have begun meanwhile.
        refused = "" if over else self._refusal()
        with self._lock:
            if self._now is not now or number != now.number:
                return
            if over or refused:
                self._end()
                state = {"kind": "quiet", "message": refused} if refused else {"status": "hidden"}
                self._service._say(state)
                return
            self._speak(now)

    def _pause(self, now: Reading) -> None:
        assert self._voice is not None
        if not now.paused:
            now.paused = True
            self._voice.pause()
        elif self._refusal():
            return
        elif self._voice.resume():
            now.paused = False
        else:
            now.start = now.word[0]
            self._speak(now)
            return
        self._show(now)

    def _back(self, now: Reading) -> None:
        now.at, now.start = max(0, min(now.at, len(now.sentences) - 1) - 1), 0
        self._speak(now)

    def _next_speed(self, now: Reading) -> None:
        """The next speed, kept for the next time, from the word it has come to."""

        faster = [speed for speed in SPEEDS if speed > self._speed + 0.01]
        self._service.set_option("read_speed", faster[0] if faster else SPEEDS[0])
        now.start = now.word[0]
        self._speak(now)

    def _end(self) -> None:
        now, self._now = self._now, None
        if now is not None and self._voice is not None:
            self._voice.stop()

    def _show(self, now: Reading) -> None:
        self._service._say(
            {
                "kind": KIND,
                "message": now.sentences[now.at],
                "place": f"{now.at + 1} of {len(now.sentences)}",
                "paused": now.paused,
                "speed": self._speed,
                "word": list(now.word),
                "follows": getattr(self._voice, "tells_words", False),
            }
        )


# ---- what speaks ---------------------------------------------------------------------------------


def make_voice(heard: Heard) -> Voice | None:
    """This computer's voice; None when it has none. The demo and the tests put a silent one
    here."""

    if IS_MACOS:
        from .mac_voice import MacVoice

        return MacVoice(heard)
    return SpeechDispatcher(heard) if shutil.which("spd-say") else None


class SpeechDispatcher:
    """Linux's own, through its ``spd-say``. It tells no words, and can't go on after a pause:
    the sentence begins again."""

    tells_words = False

    def __init__(self, heard: Heard, popen: Callable[..., Any] = subprocess.Popen) -> None:
        self._heard = heard
        self._popen = popen
        self._process: Any = None

    def say(self, number: int, text: str, voice: str, speed: float) -> None:
        self.stop()
        rate = round(max(-100, min((speed - 1.0) * 60, 100)))
        command = ["spd-say", "--wait", "--rate", str(rate)]
        if voice:
            command += ["--synthesis-voice", voice]
        process = self._process = self._popen([*command, "--", text])

        def wait() -> None:
            done = process.wait() == 0
            if self._process is process:
                self._heard("done" if done else "failed", number, 0, 0)

        threading.Thread(target=wait, name="talkies-reading", daemon=True).start()

    def pause(self) -> None:
        self.stop()

    def resume(self) -> bool:
        return False

    def stop(self) -> None:
        process, self._process = self._process, None
        if process is None or process.poll() is not None:
            return
        # Ending spd-say alone leaves the server speaking.
        self._popen(["spd-say", "--cancel"])
        time.sleep(0.02)
        process.terminate()

    def close(self) -> None:
        self.stop()

    def voices(self) -> list[dict[str, str]]:
        try:
            listed = subprocess.run(
                ["spd-say", "--list-synthesis-voices"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            ).stdout
        except (OSError, subprocess.SubprocessError):
            return []
        # NAME   LANGUAGE   VARIANT, under a heading.
        rows = [re.split(r"\s{2,}", line.strip()) for line in listed.splitlines()[1:]]
        return [{"id": row[0], "name": row[0], "language": row[1]} for row in rows if len(row) >= 2]
