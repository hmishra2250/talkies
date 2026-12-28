"""Talkies' window on invented data, for looking at a change, for pictures and for tests by hand.

    uv run python scripts/demo/serve.py [--home FOLDER] [--port 8899] [--fresh] [--empty] [--big N]

It is the real service and the real pages, in a home folder of its own, with everything that
could reach the computer it runs on taken out: no microphone, no keys, no pasting, no
notifications, no network and no model. A Talkies in use here never notices it.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import threading
import time
import wave
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
VOICES = HERE.parent.parent / "build" / "demo-voices"  # git-ignored
sys.path[:0] = [str(HERE), str(HERE.parent.parent / "src")]


def apart(home: Path) -> None:
    """Before talkies is imported: its folders are read from the environment."""

    os.environ["HOME"] = str(home)
    for name, place in {
        "XDG_CONFIG_HOME": "config",
        "XDG_STATE_HOME": "state",
        "XDG_DATA_HOME": "data",
        "XDG_RUNTIME_DIR": "run",
    }.items():
        (home / place).mkdir(parents=True, exist_ok=True)
        os.environ[name] = str(home / place)
    (home / "run").chmod(0o700)
    os.environ["HF_HUB_OFFLINE"] = "1"


def _voice_over(
    lines: list[tuple[str, str]],
    target: Path,
    seconds: list[tuple[float, float]],
    after: list[float] | None = None,
) -> bool:
    """The call read out by macOS' own voices into a file, each line at its time. Never played."""

    if sys.platform != "darwin" or not shutil.which("say"):
        return False
    rate = 16000
    voices = {"you": "Daniel", "them-1": "Samantha", "them-2": "Karen", "them-3": "Moira"}
    VOICES.mkdir(parents=True, exist_ok=True)
    # Kept by what is said and by whom: reading it all out takes a minute, the first time only.
    pieces = [
        VOICES / f"{hashlib.sha256(f'{who}|{words}'.encode()).hexdigest()[:20]}.wav"
        for who, words in lines
    ]

    def read_out(job: tuple[Path, tuple[str, str]]) -> bool:
        piece, (who, words) = job
        if piece.exists():
            return True
        making = piece.with_suffix(f".{os.getpid()}.wav")
        command = ["say", "-v", voices.get(who, "Samantha"), "-o", str(making)]
        done = subprocess.run(
            [*command, "--data-format=LEI16@16000", words], capture_output=True, check=False
        )
        if done.returncode == 0:
            making.replace(piece)
        return done.returncode == 0

    with ThreadPoolExecutor(4) as several:
        read = list(several.map(read_out, zip(pieces, lines, strict=True)))
    track = bytearray()
    for index, piece in enumerate(pieces if all(read) else []):
        with wave.open(str(piece)) as sound:
            frames = sound.readframes(sound.getnframes())
        start = len(track) / 2 / rate
        track += frames
        seconds[index] = (round(start, 2), round(len(track) / 2 / rate, 2))
        track += b"\0\0" * int(rate * (after[index] if after else 0.45))
    if not all(read):
        return False
    with wave.open(str(target), "wb") as sound:
        sound.setnchannels(1)
        sound.setsampwidth(2)
        sound.setframerate(rate)
        sound.writeframes(bytes(track))
    return True


def _words(text: str, start: float, end: float) -> list[float]:
    """About when each word starts, longer words taking longer: what the speech model says of a
    real recording."""

    lengths = [len(word) + (6 if word[-1] in ".,?!" else 2) for word in text.split()]
    each = (end - start - 0.1) / max(1, sum(lengths))
    return [round(start + each * sum(lengths[:i]), 2) for i in range(len(lengths))]


def _tone(target: Path, seconds: float) -> None:
    with wave.open(str(target), "wb") as sound:
        sound.setnchannels(1)
        sound.setsampwidth(2)
        sound.setframerate(16000)
        sound.writeframes(b"\0\0" * int(16000 * seconds))


def _copied_while_talking(store, now) -> None:
    from talkies.while_talking import Copied, record, written

    code = "    def get(self, key):\n        return self._cache.get(key)"
    found = [
        Copied(0, code, 1.2, "Visual Studio Code", "client.py", lines=2, placed=True),
        Copied(1, "Use cached results", 3.4, "Safari", placed=True),
    ]
    store.save(
        mode="dictation",
        text="Why does [1] return null when [2] is set?" + written(found),
        raw_text="Why does this return null when this is set?",
        audio_path=None,
        note_path=None,
        metadata={"model": "parakeet-tdt-0.6b-v3", "copied": record(found)},
        status="pasted",
        duration_seconds=4.1,
        app_name="Ghostty",
        created_at=now - timedelta(minutes=4),
    )


def _rambled(store, now, recordings: Path) -> None:
    """A dictation of a minute and a half, with its pauses, to look over."""

    import data

    lines = [("you", said) for said, _silence in data.RAMBLE]
    after = [silence for _said, silence in data.RAMBLE]
    times, at = [], 0.3
    for (_who, said), silence in zip(lines, after, strict=True):
        times.append((round(at, 2), round(at + len(said) / 15, 2)))
        at = times[-1][1] + silence
    audio = recordings / "dictation-ramble.wav"
    if not _voice_over(lines, audio, times, after):
        _tone(audio, at)
    store.save(
        mode="dictation",
        text=" ".join(said for _who, said in lines),
        raw_text=" ".join(said for _who, said in lines),
        audio_path=audio,
        note_path=None,
        metadata={
            "model": "parakeet-tdt-0.6b-v3",
            "segments": [
                {"start": a, "end": b, "text": words, "words": _words(words, a, b)}
                for (_who, words), (a, b) in zip(lines, times, strict=True)
            ],
        },
        status="pasted",
        duration_seconds=times[-1][1] + 0.4,
        app_name="Ghostty",
        created_at=now - timedelta(minutes=2),
    )


def fill(store, recordings: Path, *, big: int = 0) -> None:
    import data

    now = datetime.now().astimezone()
    recordings.mkdir(parents=True, exist_ok=True)
    folders = {name: store.create_folder(name)["id"] for name in data.FOLDERS}
    latest = data.dictations(now, weeks=9)
    if big:
        latest = (latest * (big // len(latest) + 1))[:big]
    for number, row in enumerate(latest):
        audio = None
        if len(latest) - number <= 12:
            audio = recordings / f"dictation-{number}.wav"
            _tone(audio, min(row["seconds"], 20))
        raw = row["text"]
        text = raw.replace("Ghosty", "Ghostty")
        ident = store.save(
            mode="dictation",
            text=text,
            raw_text=raw if not row["fixed"] else raw.replace("the", "uh the", 1),
            audio_path=audio,
            note_path=None,
            metadata={
                "model": "parakeet-tdt-0.6b-v3",
                "dictation_mode": "Exact" if row["app"] == "Ghostty" else "Everyday",
            },
            status="pasted",
            duration_seconds=row["seconds"],
            app_name=row["app"],
            created_at=row["at"],
        )
        if row["fixed"]:
            store.update_text(ident, text + " ")
    _copied_while_talking(store, now)
    _rambled(store, now, recordings)
    failed = recordings / "dictation-failed.wav"
    _tone(failed, 41)
    store.save(
        mode="dictation",
        text="",
        raw_text="",
        audio_path=failed,
        note_path=None,
        metadata={
            "error": "The speech model stopped before it answered",
            "recovery": {"reason": "error", "signal": "present"},
        },
        status="failed",
        duration_seconds=41.0,
        app_name="Ghostty",
        created_at=now - timedelta(hours=5),
    )
    for back, (title, text, seconds) in enumerate(data.NOTES):
        audio = recordings / f"note-{back}.wav"
        said = re.findall(r"[^.?!]+[.?!]+", text)
        lines = [("you", one.strip()) for one in said]
        times = [(i * seconds / len(said), (i + 1) * seconds / len(said)) for i in range(len(said))]
        if not _voice_over(lines, audio, times):
            _tone(audio, seconds)
        store.save(
            mode="note",
            text=text,
            raw_text=text,
            audio_path=audio,
            note_path=None,
            metadata={
                "title": title,
                "model": "parakeet-tdt-0.6b-v3",
                "segments": [
                    {"start": a, "end": b, "text": words, "words": _words(words, a, b)}
                    for (_who, words), (a, b) in zip(lines, times, strict=True)
                ],
            },
            status="saved",
            duration_seconds=times[-1][1],
            app_name=None,
            created_at=data.when(now, 1 + back * 2.5, 18, 20 + back),
        )
    for number, call in enumerate(reversed(data.MEETINGS)):
        lines = call["lines"]
        at, seconds = 4.0, []
        for _who, words in lines:
            length = max(1.6, len(words.split()) / 2.6)
            seconds.append((round(at, 2), round(at + length, 2)))
            at += length + 0.7
        audio = recordings / f"meeting-{number}.wav"
        if not _voice_over(lines, audio, seconds):
            _tone(audio, at)
        segments = [
            {
                "start": start,
                "end": end,
                "text": words,
                "speaker": "you" if who == "you" else "them",
                "words": _words(words, start, end),
                **({} if who == "you" else {"voice": who}),
            }
            for (who, words), (start, end) in zip(lines, seconds, strict=True)
        ]
        spoke = {
            voice: sum(
                end - start
                for (who, _), (start, end) in zip(lines, seconds, strict=True)
                if who == voice
            )
            for voice in call["voices"]
        }
        voices = {
            voice: {"name": name or None, "seconds": round(spoke[voice], 1)}
            for voice, name in call["voices"].items()
        }
        metadata = {
            "segments": segments,
            "voices": voices,
            "voices_status": "done",
            "model": "parakeet-tdt-0.6b-v3",
            **({"title": call["title"]} if call["title"] else {}),
            **({"notes": call["notes"]} if call["notes"] else {}),
            # Each typed as the line of the call it is about came to its end.
            **(
                {"note_times": [round(seconds[at][1] - 1.5, 1) for at in call["typed"]]}
                if call.get("typed")
                else {}
            ),
            **({"voice_hints": call["hints"]} if call.get("hints") else {}),
            **({"calendar": call["calendar"]} if call.get("calendar") else {}),
            **(
                {
                    "summary": call["summary"],
                    "summary_model": "gemma-4-e4b",
                    "summary_preset": "general",
                }
                if call["summary"]
                else {}
            ),
        }
        ident = store.save(
            mode="meeting",
            text=" ".join(words for _who, words in lines),
            raw_text=None,
            audio_path=audio,
            note_path=None,
            metadata=metadata,
            status="saved",
            duration_seconds=seconds[-1][1] + 3,
            app_name=call["app"],
            created_at=data.when(now, call["days"], call["hour"], 2),
        )
        if call["folder"]:
            store.move_to_folder([ident], folders[call["folder"]])


class SilentVoice:
    """Read aloud without a sound: it comes to each word when a voice would."""

    tells_words = True

    def __init__(self, heard, *_args: object) -> None:
        self._heard = heard
        self._saying = threading.Event()
        self._going = threading.Event()

    def say(self, number: int, text: str, _voice: str, speed: float) -> None:
        self.stop()
        over, going = self._saying, self._going = threading.Event(), threading.Event()
        going.set()

        def words() -> None:
            for word in re.finditer(r"\S+", text):
                going.wait()
                if over.is_set():
                    return
                self._heard("word", number, word.start(), len(word.group()))
                over.wait(0.35 / speed)
            if not over.is_set():
                self._heard("done", number, 0, 0)

        threading.Thread(target=words, daemon=True).start()

    def pause(self) -> None:
        self._going.clear()

    def resume(self) -> bool:
        self._going.set()
        return True

    def stop(self) -> None:
        self._saying.set()
        self._going.set()

    close = stop

    def voices(self) -> list[dict[str, str]]:
        return [
            {"id": "demo.aman", "name": "Aman", "language": "en-IN", "quality": "premium"},
            {"id": "demo.tara", "name": "Tara", "language": "en-IN", "quality": ""},
            {"id": "demo.samantha", "name": "Samantha", "language": "en-US", "quality": ""},
            {"id": "demo.lekha", "name": "Lekha", "language": "hi-IN", "quality": ""},
        ]


class InventedMicrophone:
    """What setup's microphone step listens to here: somebody talking, made of numbers."""

    def __init__(self, *_args: object) -> None:
        self._begun = self._given = time.monotonic()

    def read(self) -> bytes:
        time.sleep(0.05)
        now = time.monotonic()
        samples = int((now - self._given) * 16000)
        self._given = now
        said = now - self._begun
        loud = abs(math.sin(said * 5.1) * math.sin(said * 1.3)) * 0.4 + 0.004
        return struct.pack("<hh", int(loud * 32767), -int(loud * 32767)) * (samples // 2)

    def close(self) -> None:
        pass


def quiet() -> None:
    """Take out of the service what could touch this computer."""

    import socket

    from talkies import (
        apps,
        calendars,
        capture,
        companion,
        daemon,
        first_run,
        hearing,
        injector,
        mac_keys,
        mac_voice,
        macos,
        macos_notify,
        macos_pasteboard,
        media,
        mic,
        ocr,
        readback,
        share,
        takeout,
        terminals,
        while_talking,
    )
    from talkies.audio import AudioError
    from talkies.first_run import FirstRun

    # No microphone is ever opened, whatever asks for one: an empty list of them isn't enough, as
    # the system's own is opened by no name at all.
    def no_microphone(*_args, **_kwargs):
        raise AudioError("The demo has no microphone")

    capture.DeviceSource.__init__ = no_microphone
    mic.start = no_microphone
    first_run.open_microphone = InventedMicrophone
    daemon.input_devices = lambda: []
    hearing.input_devices = lambda: []
    # Nothing speaks through the speakers: the Mac's voice is in a process of Talkies' own, which
    # the look at programs below doesn't catch.
    readback.make_voice = readback.SpeechDispatcher = mac_voice.MacVoice = SilentVoice
    mac_voice.run_voice = lambda *_args, **_kwargs: None
    macos_notify.IS_MACOS = False
    macos_notify._fallback = lambda *_args: None
    media._run = media._spawn = media._mac_sound = lambda *_args, **_kwargs: None
    daemon.notify = lambda *_args, **_kwargs: None

    # Everything taken out goes into the demo's home: no disk of this computer is offered.
    takeout._drives = lambda: []

    # What is copied goes to a file in the demo's home, never to this computer's clipboard.
    clipboard = Path(os.environ["HOME"]) / "clipboard.txt"

    def copied(text: str) -> bool:
        clipboard.write_text(text)
        return True

    def inject(self, text, *_args, paste=True, **_kwargs):
        if paste:
            raise RuntimeError("The demo doesn't paste")
        copied(text)
        return False

    injector.TextInjector.inject = inject
    macos_pasteboard.copy_this_mac_only = macos_pasteboard.put_temporary = copied

    def copied_rich(html: str, text: str, **_how) -> bool:
        clipboard.with_suffix(".html").write_text(html)
        return copied(text)

    macos_pasteboard.copy_rich = copied_rich

    # A new email goes to a file beside it, never to a mail program; and the account's own name
    # isn't offered as the user's.
    opened = companion.open_target

    def no_mail(target: str, **how) -> None:
        if not target.startswith("mailto:"):
            return opened(target, **how)
        clipboard.with_name("mail.txt").write_text(target)

    companion.open_target = no_mail
    share.account_name = lambda: "Sam Rivera"

    # Nor is it looked at, for what is copied while talking.
    def no_clipboard():
        raise RuntimeError("The demo doesn't look at the clipboard")

    macos_pasteboard._general = no_clipboard
    while_talking.start = lambda *_args: None

    # No window of this computer comes forward, and no terminal is asked for its tabs.
    apps._mac_forward = lambda _target: None
    terminals.Terminals.reach = lambda *_args: terminals.Reached(terminals.NO_WINDOW)
    terminals.Terminals.put_back = lambda *_args: None

    # Nothing of this computer is opened, muted, restarted or asked for its permission.
    begin = subprocess.Popen.__init__

    def only_harmless(self, args, *rest, **options):
        words = args.split() if isinstance(args, str) else [str(word) for word in args]
        name = Path(words[0]).name
        harmless = name in {"git", "sw_vers", "uname"} or name.startswith("python")
        if not harmless and not (name == "say" and "-o" in words):
            raise FileNotFoundError(f"The demo doesn't run {name}")
        begin(self, args, *rest, **options)

    subprocess.Popen.__init__ = only_harmless
    webbrowser.open = lambda *_args, **_kwargs: True
    mac_keys.request_permission = macos.request_permission = lambda _name: None
    ocr.request_permission = lambda: "denied"
    FirstRun.ask_to_paste = lambda _self: {"ok": True}
    invented_ollama()
    daemon.TalkiesService._permissions = lambda self: {
        "accessibility": True,
        "input_monitoring": True,
        "microphone": True,
    }
    daemon.TalkiesService.model_ready = lambda self, *args, **kwargs: True

    connect = socket.socket.connect

    def local_only(self, address):
        if isinstance(address, tuple) and str(address[0]) not in {"127.0.0.1", "localhost", "::1"}:
            raise OSError("The demo doesn't use the network")
        return connect(self, address)

    socket.socket.connect = local_only

    # What the window's commands (⌘K) ask for: it neither listens, nor shows the live panel of
    # the Talkies in the menu bar.
    daemon.toggle_live_panel = lambda *_args: {"ok": True}

    # The panel over any app (?panel=1): opened over a Slack that isn't there, before a meeting
    # that nobody has. What is pasted goes to a file beside the clipboard's.
    from talkies import look_over, panel
    from talkies.calendars import Event

    review = datetime.now().astimezone().replace(second=0, microsecond=0) + timedelta(minutes=12)
    event = Event(
        "demo-review",
        "Design review",
        review,
        review + timedelta(minutes=30),
        url="https://meet.google.com/abc-defg-hij",
    )
    pasted = clipboard.with_name("pasted.txt")
    panel.Panel.toggle = lambda _self: {"ok": True}
    look_over.LookOver.open = lambda _self: {"ok": True}  # its card is the menu bar app's
    panel.Panel.join = lambda _self, _start: {"ok": False, "error": "The demo joins no calls"}
    panel.Panel._next = lambda _self: event
    panel.Panel._name = "Slack"
    panel.Panel._put = lambda _self, text, *_where: pasted.write_text(text) and None

    def deaf(self, *_args, **_kwargs):
        raise RuntimeError("The demo doesn't listen")

    daemon.TalkiesService._start_recorder = deaf

    # A model that runs on this computer is somebody's: the demo asks none (see made_up_model).
    daemon.find_model = lambda *_args, **_kwargs: None

    # Nor is this computer's own calendar read, if the demo's is turned on: it has one call in it.
    calendars.eventkit_events = calendars.eds_events = lambda _start, _end: [invented_call(95)]
    calendars.eventkit_permission = lambda *_args, **_kwargs: "granted"


def invented_ollama() -> None:
    """An Ollama that isn't there: "Get" is followed by it being installed three seconds later,
    then it starts, then it fetches a model in ten seconds. This computer's own Ollama and LM
    Studio are neither looked at nor started, no page is opened, and nothing is fetched."""

    import data

    from talkies import answerers, daemon, notes_here, outbound
    from talkies.writeup import LocalModel

    has = {"got": 0.0, "runs": False, "model": ""}

    def runner(one, _asked_for):
        row = {"id": one.id, "name": one.name, "leaves": False}
        if one.id != "ollama" or not has["got"] or time.monotonic() - has["got"] < 3:
            return {**row, "state": "absent", "do": "get"}
        if not has["runs"]:
            return {**row, "state": "stopped", "do": "open"}
        if not has["model"]:
            return {**row, "state": "no_model", "do": "get"}
        return {**row, "state": "ready", "do": "use", "model": has["model"], "url": one.url}

    def get(_runner) -> None:
        has["got"] = has["got"] or time.monotonic()

    def start(_runner) -> str:
        has["runs"] = True
        return ""

    def lines(_model, _opened):
        if outbound.never():
            raise outbound.Blocked(outbound.refusal(outbound.FETCHED))
        for part in range(41):
            time.sleep(0.25)
            yield {"digest": "invented", "total": 3_340_000_000, "completed": part * 83_500_000}
        yield {"status": "success"}

    def with_room(model: str) -> str:
        has["model"] = f"{model}-talkies"
        daemon.find_model = lambda *_args, **_kwargs: LocalModel(
            "Ollama", "http://127.0.0.1:11434/v1", has["model"]
        )
        return has["model"]

    another = daemon.LocalProvider.complete

    def complete(self, system, prompt, *, timeout) -> str:
        if not has["model"]:  # that of --model
            return another(self, system, prompt, timeout=timeout)
        time.sleep(4)
        return data.WRITTEN

    answerers._runner, answerers.get, answerers.start = runner, get, start
    notes_here._lines, notes_here._with_room = lines, with_room
    notes_here.memory = lambda: 16 * notes_here.GB
    daemon.LocalProvider.complete = complete


def invented_call(minutes: int):
    """A call that many minutes from now, with people who were in an earlier one: its brief has
    something to say."""

    from talkies.ics import Attendee, Event

    start = datetime.now().astimezone().replace(second=0, microsecond=0) + timedelta(
        minutes=minutes
    )
    return Event(
        uid="demo-pilot",
        title="Pilot check-in",
        start=start,
        end=start + timedelta(minutes=30),
        url="https://meet.google.com/abc-defg-hij",
        attendees=[
            Attendee(name="Sam Rivera", email="sam@example.com", current_user=True),
            Attendee(name="Priya Raman", email="priya@example.com"),
            Attendee(name="Leo Brandt", email="leo@example.com"),
        ],
    )


def made_up_model() -> None:
    """--model: one that "runs on this computer" and has written the invented voice notes another
    way beforehand (data.SHAPES). It takes two seconds, as a real one would take longer."""

    import data

    from talkies import daemon
    from talkies.llm import local
    from talkies.writeup import LocalModel

    def cited(prompt: str, said: str) -> str:
        line = re.search(rf"\[?(L\d+)\b[^\n]*{re.escape(said)}", prompt)
        return f" [{line[1]}]." if line else "."

    def chat(_local, _system, prompt, **_kwargs) -> str:
        time.sleep(2)
        for (begins, asked), answer in data.SHAPES.items():
            if begins in prompt and asked in prompt.split("<", 1)[0]:
                return answer
        for asked, parts in data.ANSWERS.items():
            if asked in prompt:
                return " ".join(f"{text}{cited(prompt, said)}" for text, said in parts)
        for begins, answer in data.WRITTEN_AGAIN.items():
            if begins in prompt:
                return answer
        raise OSError("The demo's model has only what it was given")

    daemon.find_model = lambda *_args, **_kwargs: LocalModel(
        "Ollama", "http://127.0.0.1:11434/v1", "gemma-4-e4b"
    )
    daemon.chat = chat
    local.chat = chat  # a meeting's write-up asks here: never the model somebody really has


def expect_a_call(service) -> None:
    """A calendar with one call in it, always eleven minutes from now, with people who were in an
    earlier one: its brief has something to say. Joining it opens nothing."""

    from talkies import daemon

    def coming(_now, _within):
        return [invented_call(11)]

    daemon.open_target = lambda *_args, **_kwargs: None
    service.config.behavior.calendar_names = True
    service.config.behavior.meeting_brief = True
    service.calendar.next_meetings = coming
    service.calendar.cached_events = lambda: coming(datetime.now().astimezone(), None)
    service.check_calendar(announce=False)


def everyday(service, recordings: Path) -> None:
    """Two invented dictations and a silent note for the browser workflow checks."""

    recordings.mkdir(parents=True, exist_ok=True)
    audio = recordings / "review.wav"
    _tone(audio, 180)
    service.store.save(
        mode="note",
        text="Ask Sam to review the launch checklist before Thursday’s call.",
        app_name="Voice notes",
        metadata={"title": "Launch checklist"},
        audio_path=audio,
        note_path=None,
        status="saved",
        duration_seconds=180,
        created_at=datetime.now().astimezone() - timedelta(days=2),
    )

    for text, state in (
        (
            "Do not deploy. Email test@example.org. Use port eight zero eight zero. "
            "Run with double dash log dash level equals info.",
            "pasted",
        ),
        ("Keep this complete dictation until it can be copied.", "failed"),
    ):
        number = service.store.save(
            mode="dictation",
            text=text,
            status="saved",
            app_name="Everyday demo",
            audio_path=None,
            note_path=None,
            metadata={},
        )
        service.store.set_delivery(number, state)


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--home", type=Path, default=HERE.parent.parent / "build" / "demo-home")
    parser.add_argument("--port", type=int, default=8899)
    parser.add_argument("--fresh", action="store_true", help="make the invented data again")
    parser.add_argument("--empty", action="store_true", help="a Talkies nobody has used yet")
    parser.add_argument("--big", type=int, default=0, metavar="N", help="with this many dictations")
    parser.add_argument("--call", action="store_true", help="with a call soon in the calendar")
    parser.add_argument("--model", action="store_true", help="with a made-up model that writes")
    parser.add_argument("--everyday", action="store_true", help="with browser acceptance examples")
    parser.add_argument("--setup", action="store_true", help="leave first-run setup to be done")
    given = parser.parse_args()
    home = given.home.resolve()
    if given.fresh and (home / "talkies-demo").exists():
        shutil.rmtree(home)
    home.mkdir(parents=True, exist_ok=True)
    (home / "talkies-demo").touch()
    apart(home)

    import data

    from talkies import config
    from talkies.dashboard import start_dashboard

    quiet()
    from talkies.daemon import TalkiesService

    first = not (home / "filled").exists()
    if first and not given.empty:
        config.ensure_user_dirs()
        config.save_replacements(data.WORDS)
        config.save_snippets(data.SNIPPETS)
    service = TalkiesService()
    if first and given.everyday:
        everyday(service, home / "data" / "talkies" / "recordings")
    if first and not given.empty:
        fill(service.store, home / "data" / "talkies" / "recordings", big=given.big)
        (home / "filled").touch()
    if not given.setup:
        service.first_run.progress.mark(step=None, state="done")
    if given.call:
        expect_a_call(service)
    if given.model:
        made_up_model()
    handle = start_dashboard(service, port=given.port, token="demo")
    service.dashboard_url = handle.url
    print(
        json.dumps({"url": f"{handle.url}?skin=mac&shell=mac#t=demo", "home": str(home)}),
        flush=True,
    )
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        handle.shutdown()


if __name__ == "__main__":
    main()
