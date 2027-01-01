"""Telling the people on a call apart while the meeting is still being recorded.

The call's side of a meeting (the right channel of the recording) goes through Nemotron as it
is written, a few seconds at a time, in a process of its own (``python -m
talkies.live_speakers``): Nemotron streams natively, and its speaker cache keeps each person
under the same number for the whole meeting, so a line said an hour in is "Speaker 2" if that
is who it was at the start. Its probabilities come back as JSON lines; this process turns
them into turns with the same settings as after the meeting (``diarize.speech_turns``) and
labels the live transcript's lines from them. Now and then the process also prints each
voice heard for a minute or more, so remembered voices can suggest a name during the call.

After the meeting the usual separation (``diarize.run_channels``) hears the whole recording
again and replaces these labels; the names typed during the call stay with the voices they
were typed for (see ``carry_live_names``).

Measured against the offline separation of the same meetings, see ``LIVE``.
"""

from __future__ import annotations

import argparse
import base64
import contextlib
import json
import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from . import diarize, outbound
from .platform import give_way, python_command

LOG = logging.getLogger(__name__)

# The streaming profile, in Nemotron's 80 ms frames: 3.2 s given out per step, once 0.56 s more
# has been heard, the 188 frames before it heard again and a speaker cache of 264 frames.
# Chosen on six AMI meetings (ES2004a-c, IS1009a-c) and checked on four others (TS3003a-d);
# see docs/meetings.md for the numbers.
LIVE_CHUNK, LIVE_RIGHT, LIVE_FIFO, LIVE_UPDATE = 40, 7, 188, 144
THREADS = 1  # one core at most, whatever the computer: the call and its transcript come first
POLL_SECONDS = 0.5  # how often the recording is read for new audio
PRINT_EVERY_SECONDS = 60.0  # how often the voices heard long enough are printed
STOP_SECONDS = 5.0  # how long stopping waits for the process before ending it
# A line ending this long before the end of what was heard keeps its voice: the turns around
# it no longer change (a pause shorter than SPEECH_BRIDGE may still join two runs, padded).
SETTLED_SECONDS = diarize.SPEECH_BRIDGE + 2 * diarize.SPEECH_PAD
# Name transfer must have a clear majority in both directions, with actual shared speech.
NAME_OVERLAP_SECONDS = 1.0
NAME_COVERAGE = 0.6
NAME_MARGIN = 1.5


def profile() -> Any:
    from . import nemotron

    return nemotron.Profile(
        chunk=LIVE_CHUNK,
        right=LIVE_RIGHT,
        fifo=LIVE_FIFO,
        cache=nemotron.CACHE,
        update=LIVE_UPDATE,
        most=nemotron.CHUNK,  # fallen behind: catch up in steps of up to 27 s
    )


def available(method: str = "auto") -> bool:
    """Whether the call's voices can be told apart live: Nemotron and the voiceprint model
    downloaded, and the setting not the classic way (which can't stream)."""

    return method != "classic" and diarize.available(method="nemotron") and _nemotron_ready()


def _nemotron_ready() -> bool:
    try:
        from . import nemotron

        return bool(nemotron.available())
    except Exception:  # noqa: BLE001 - not installed: no live labels
        return False


# ---- the process that listens ----------------------------------------------------------------


class Recording:
    """One channel of a 16-bit WAV file that is still being written, read as it grows.

    ``new()`` gives the samples written since the last call; ``[a:b]`` reads any stretch
    already written again from the file, for voiceprints, so the audio is never held whole.
    """

    def __init__(self, path: Path, channel: int) -> None:
        self.path, self.channel = path, channel
        self._format: tuple[int, int, int] | None = None
        self._read = 0  # frames read by ``new``
        # While the call's side is silent the people are heard on the microphone, if anywhere:
        # [first, last) frames taken from it instead, the same stretches live.py labels "mic".
        self._swapped: list[list[int]] = []
        self._zero_from: int | None = None  # where the silence under way began
        self._sounded = False  # the call has been heard, or is known to be on

    def _header(self) -> tuple[int, int, int] | None:
        from .live import wav_data_offset

        if self._format is None:
            try:
                with self.path.open("rb") as handle:
                    self._format = wav_data_offset(handle.read(4096))
            except FileNotFoundError:
                return None
        return self._format

    def _frames(self, first: int, count: int | None) -> Any:
        import numpy as np

        found = self._header()
        if found is None:
            return np.zeros(0, np.float32)
        offset, channels, _rate = found
        with self.path.open("rb") as handle:
            handle.seek(offset + first * 2 * channels)
            data = handle.read(-1 if count is None else count * 2 * channels)
        usable = len(data) - len(data) % (2 * channels)
        frames = np.frombuffer(data[:usable], dtype="<i2").reshape(-1, channels)
        side = frames[:, min(self.channel, channels - 1)]
        for begin, end in self._swapped:
            a, b = max(0, begin - first), min(len(side), end - first)
            if a < b:
                side = side.copy() if side.base is not None else side
                side[a:b] = frames[a:b, 0]
        return side.astype(np.float32) / 32768.0

    @property
    def rate(self) -> int:
        found = self._header()
        return found[2] if found else diarize.SAMPLE_RATE

    @property
    def channels(self) -> int:
        """0 until the header is written."""

        found = self._header()
        return found[1] if found else 0

    def new(self) -> Any:
        samples = self._frames(self._read, None)
        if self.channel == 1 and self.channels == 2 and self._follow(samples):
            samples = self._frames(self._read, len(samples))  # part of it from the microphone
        self._read += len(samples)
        return samples

    def call_began(self, at: float) -> None:
        """As LiveTranscript.call_began: from ``at`` on, silence counts though nothing was heard."""

        if not self._sounded:
            self._sounded = True
            if self._zero_from is not None:
                self._zero_from = max(self._zero_from, int(at * self.rate))

    def _follow(self, samples: Any) -> bool:
        """Note where the call's side is silent in the next ``samples``, after it was heard, as
        LiveTranscript._track_remote does. Whether any of them are the microphone's now."""

        import numpy as np

        from .live import REMOTE_ZERO_SECONDS, SILENCE_RMS

        if not len(samples):
            return False
        zero, swapped = samples == 0, False
        edges = [0, *(np.flatnonzero(zero[1:] != zero[:-1]) + 1), len(samples)]
        for left, right in zip(edges, edges[1:], strict=False):
            if not zero[left]:
                self._zero_from = None
                part = samples[left:right]
                self._sounded |= float((part**2).mean()) ** 0.5 >= SILENCE_RMS
                continue
            if self._zero_from is None:
                self._zero_from = self._read + left
            begin = self._zero_from + int(REMOTE_ZERO_SECONDS * self.rate)
            end = self._read + right
            if self._sounded and end > begin:
                if self._swapped and self._swapped[-1][0] == begin:
                    self._swapped[-1][1] = end
                else:
                    self._swapped.append([begin, end])
                swapped = True
        return swapped

    def __len__(self) -> int:
        return self._read

    def __getitem__(self, span: slice) -> Any:
        start, stop, _ = span.indices(self._read)
        return self._frames(start, max(0, stop - start))


def listen(
    path: Path,
    channel: int,
    say: Any,
    stopped: threading.Event,
    *,
    threads: int = THREADS,
    poll: float = POLL_SECONDS,
    print_every: float = PRINT_EVERY_SECONDS,
    session: Any = None,
    extractor: Any = None,
    calls: list[float] | None = None,
) -> None:
    """Follow the recording until ``stopped``, saying each step's probabilities as they come.
    ``calls`` gets the second a call began at, once one is known to be on.

    ``say`` gets dicts: ``{"frames": n, "probs": ...}`` (the next frames of 10 ms, float16 in
    base64), ``{"prints": {column: [...]}, "seconds": {column: s}}`` for voices heard long
    enough, and ``{"error": "..."}`` if it stops.
    """

    import numpy as np

    from . import nemotron

    recording = Recording(path, channel)
    stream = nemotron.Stream(session or nemotron.load(threads=threads), profile())
    probs: list[Any] = []  # every frame so far, for the voices' turns
    printed = time.monotonic()
    while True:
        last = stopped.is_set()
        while calls:
            recording.call_began(calls.pop(0))
        samples = recording.new()
        if recording.channels == 1:  # a microphone alone: no call to tell apart
            say({"error": "The call isn't recorded on a channel of its own"})
            return
        if len(samples) and recording.rate != diarize.SAMPLE_RATE:
            say({"error": "Only 16 kHz recordings can be told apart live"})
            return
        clock = time.monotonic()
        out = stream.push(samples)
        if last:  # the recording has ended: the frames still waiting for more, too
            out = np.concatenate([out, stream.finish()])
        if len(out):
            probs.append(out)
            say(
                {
                    "frames": stream.frames,
                    "probs": base64.b64encode(out.astype(np.float16).tobytes()).decode(),
                    "step_seconds": round(time.monotonic() - clock, 3),
                }
            )
        if probs and (last or time.monotonic() - printed >= print_every):
            printed = time.monotonic()
            prints = _prints(np.concatenate(probs), recording, threads, extractor)
            if prints:
                say(prints)
        if last:
            return
        stopped.wait(poll)


def _prints(probs: Any, recording: Recording, threads: int, extractor: Any) -> dict[str, Any]:
    """Each voice heard long enough to be recognised (``diarize.RECOGNISE_SECONDS``), its
    voiceprint and talk time, by Nemotron's column."""

    turns = diarize.speech_turns(probs, len(probs) * diarize.NEMOTRON_FRAME, numbered=False)
    talk: dict[int, float] = {}
    for turn in turns:
        talk[turn.voice] = talk.get(turn.voice, 0.0) + turn.end - turn.start
    ready = [voice for voice, seconds in talk.items() if seconds >= diarize.RECOGNISE_SECONDS]
    if not ready:
        return {}
    if extractor is None:
        extractor = diarize._extractor(diarize.embedding_file(), threads)
    prints = {}
    for voice in ready:
        # At most VOICEPRINT_SECONDS of each turn: the print needs no more, and one person
        # talking for minutes would otherwise be read back whole every minute.
        bounded = [
            diarize.Turn(t.start, min(t.end, t.start + diarize.VOICEPRINT_SECONDS), t.voice)
            for t in turns
            if t.voice == voice
        ]
        vector = diarize._voiceprint(extractor, recording, bounded)
        if vector is not None:
            prints[str(voice)] = [round(float(x), 5) for x in vector]
    return {"prints": prints, "seconds": {str(v): round(talk[v], 1) for v in ready}}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m talkies.live_speakers")
    parser.add_argument("path", type=Path)
    parser.add_argument("--channel", type=int, default=1, help="1 the call (default)")
    parser.add_argument("--threads", type=int, default=THREADS)
    args = parser.parse_args(argv)
    outbound.guard()
    stopped = threading.Event()
    calls: list[float] = []

    def until_closed() -> None:
        # The daemon closes this process's input to stop it, or by quitting: either way the
        # rest is heard and the process ends. All it ever says is when a call began.
        for line in sys.stdin:
            with contextlib.suppress(ValueError):
                calls.append(float(line))
        stopped.set()

    threading.Thread(target=until_closed, name="talkies-live-stdin", daemon=True).start()

    def say(message: dict[str, Any]) -> None:
        sys.stdout.write(json.dumps(message) + "\n")
        sys.stdout.flush()

    try:
        listen(args.path, args.channel, say, stopped, threads=args.threads, calls=calls)
    except Exception as exc:  # noqa: BLE001 - said, so the daemon stops waiting for labels
        LOG.warning("Live speakers stopped: %s", exc)
        say({"error": str(exc) or type(exc).__name__})
        return 1
    return 0


# ---- in the daemon ---------------------------------------------------------------------------


class LiveSpeakers:
    """The call's voices so far, from a ``python -m talkies.live_speakers`` process.

    ``label(segments)`` gives the live transcript's lines from the call their voices, and the
    voices: "them-1", "them-2"... numbered by their first line, and kept so for the rest of the
    meeting. ``names`` are the names the user typed during the call.

    While the call's side is silent the process hears the microphone in its place (Recording),
    and the lines from there ("mic") get voices too: a person heard on the call before keeps
    theirs, others are numbered on from there, and ``you``, the user's voice when it is known,
    makes the user's lines "You" once enough of them was heard.
    """

    def __init__(self, path: Path, *, channel: int = 1) -> None:
        self.path, self.channel = path, channel
        self.error: str | None = None
        self.names: dict[str, str] = {}  # voice -> the name the user typed during the call
        self._recognition_stopped = False
        self.recognised: dict[str, dict[str, Any]] = {}  # voice -> named_by/suggestion fields
        self.cleared: set[str] = set()  # names the user took away: not recognised again
        self.forgotten: set[str] = set()  # typed names whose voices aren't to be learned
        self.complete = False  # the process heard the whole recording and ended well
        self.sealed = False  # the meeting is being saved: names typed now would be lost
        self.prints: dict[int, list[float]] = {}  # Nemotron's column -> voiceprint
        self.steps = 0
        self.step_seconds = 0.0  # time the steps took, all together
        self.started = time.monotonic()
        self._probs: list[Any] = []
        self._frames = 0
        self._lock = threading.Lock()
        self._turns: tuple[int, list[diarize.Turn]] = (-1, [])
        self._order: dict[int, str] = {}  # Nemotron's column -> the voice shown for it
        self._mic_only: dict[int, str] = {}  # the same, of those not heard on the call itself
        self._user: int | None = None  # the user's column, once it is clear
        self._numbers = 0  # given to voices: never one twice, for a name may be typed for it
        self.you: list[float] | None = None  # the user's voice, from their dictations
        self._labelled: dict[tuple[float, float, str], list[dict[str, Any]]] = {}
        self._child: subprocess.Popen[str] | None = None
        self._reader: threading.Thread | None = None

    def start(self) -> None:
        command = python_command("talkies.live_speakers", str(self.path))
        command += ["--channel", str(self.channel)]
        self._child = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            env=diarize.child_environment(),
        )
        self._reader = threading.Thread(target=self._read, name="talkies-live-voices", daemon=True)
        self._reader.start()

    def call_began(self, at: float) -> None:
        """Tell the process that a call is on, from ``at`` seconds in (Recording.call_began)."""

        child = self._child
        if child is not None and child.stdin is not None:
            # Ended meanwhile, it needs no telling: the voices are told apart after the meeting.
            with contextlib.suppress(OSError, ValueError):
                child.stdin.write(f"{at}\n")
                child.stdin.flush()

    def _read(self) -> None:
        import numpy as np

        assert self._child is not None and self._child.stdout is not None
        for line in self._child.stdout:  # read to the end whatever it says: it never blocks
            try:
                message = json.loads(line)
                if "probs" in message:
                    probs = np.frombuffer(base64.b64decode(message["probs"]), np.float16)
                    probs = probs.reshape(-1, 8).astype(np.float32)
                    with self._lock:
                        self._probs.append(probs)
                        self._frames = int(message["frames"])
                        self.steps += 1
                        self.step_seconds += float(message.get("step_seconds") or 0)
                elif "prints" in message:
                    prints = {int(k): v for k, v in message["prints"].items()}
                    with self._lock:
                        self.prints.update(prints)
                elif "error" in message:
                    self.error = str(message["error"])
            except (ValueError, TypeError, KeyError, AttributeError) as exc:
                self.error = self.error or f"Couldn't read the voices heard: {exc}"
        if self._child.wait() not in (0, None) and self.error is None:
            self.error = f"exit {self._child.returncode}"

    @property
    def heard_until(self) -> float:
        """Seconds of the recording whose voices are decided."""

        return self._frames * diarize.NEMOTRON_FRAME

    def turns(self) -> list[diarize.Turn]:
        """The turns so far, voices by Nemotron's column (1-8); worked out again only when more
        has been heard."""

        return self._heard()[1]

    def _heard(self) -> tuple[int, list[diarize.Turn]]:
        """The frames heard and the turns in them, from the same moment."""

        import numpy as np

        with self._lock:
            frames = self._frames
            if self._turns[0] == frames:
                return self._turns
            if len(self._probs) > 1:
                self._probs = [np.concatenate(self._probs)]
            probs = self._probs[0] if self._probs else np.zeros((0, 8), np.float32)
            probs = probs[:frames]
        turns = diarize.speech_turns(probs, frames * diarize.NEMOTRON_FRAME, numbered=False)
        with self._lock:
            self._turns = (frames, turns)
        return frames, turns

    def label(
        self,
        segments: list[dict[str, Any]],
        known: dict[str, dict[str, Any]] | None = None,
        *,
        final: bool = False,
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """``segments`` (dicts, as saved) with the call's lines given their voices, and the
        voices: talk time, the name typed, and a name remembered voices suggest (``known``,
        from ``diarize.profiles``). Lines after what has been heard so far keep no voice yet,
        unless it is ``final`` (the meeting has ended and all of it was heard).
        """

        frames, turns = self._heard()
        # Ended early (killed, or it failed), the process heard only part of the recording:
        # lines past that are left to the separation after the meeting.
        whole = final and self.complete
        until = float("inf") if whole else frames * diarize.NEMOTRON_FRAME
        raw = [[t.start, t.end, t.voice] for t in turns]
        labelled: list[dict[str, Any]] = []
        for segment in segments:
            start, end = float(segment["start"]), float(segment["end"])
            side = segment.get("speaker")
            if end > until or side not in {"them", "mic"}:
                labelled.append({k: v for k, v in segment.items() if k != "voice"})
                continue
            # A line well before the end of what was heard keeps its voice: worked out once.
            key = (start, end, str(segment.get("text") or ""))
            pieces = self._labelled.get(key)
            if pieces is None:
                near = [t for t in raw if t[1] >= start - 1.5 and t[0] <= end + 1.5]
                pieces = diarize.assign([segment], near, side=side)
                if end <= until - SETTLED_SECONDS:
                    self._labelled[key] = pieces
            labelled += [dict(piece) for piece in pieces]
        talk: dict[int, float] = {}
        for turn in turns:
            talk[turn.voice] = talk.get(turn.voice, 0.0) + turn.end - turn.start
        with self._lock:
            for segment in labelled:
                voice = segment.get("voice")
                if not voice or segment.get("speaker") != "them":
                    continue
                column = int(str(voice).rsplit("-", 1)[-1])
                if column not in self._order:
                    self._order[column] = self._mic_only.pop(column, "") or self._number()
                segment["voice"] = self._order[column]
            labelled = self._only_mic(labelled, talk)
            order = self._order | self._mic_only
            order.pop(self._user, None)
        voices: dict[str, Any] = {}
        for column, key in order.items():
            name = self.names.get(key) or None
            voices[key] = {
                "name": name,
                "seconds": round(talk.get(column, 0.0), 1),
                "embedding": self.prints.get(column),
                "live": True,
                **({"forgotten": True} if name and name.casefold() in self.forgotten else {}),
            }
        with self._lock:
            if known and not self._recognition_stopped:
                self._recognise(voices, known)
            for key, fields in self.recognised.items():
                if key in voices and not voices[key]["name"]:
                    voices[key].update(fields)
        return labelled, voices

    def _number(self) -> str:
        self._numbers += 1
        return f"them-{self._numbers}"

    def _only_mic(
        self, labelled: list[dict[str, Any]], talk: dict[int, float]
    ) -> list[dict[str, Any]]:
        """The lines heard on the microphone alone given to who said them, as after the meeting
        (``diarize.label_only_mic``). One voice alone, not known to be the user's, stays "Mic".
        ``talk``: the seconds each column has spoken. ``labelled`` may be a part of the meeting:
        who is the user is judged by everybody heard so far."""

        columns = [
            int(str(line["voice"]).rsplit("-", 1)[-1])
            if line.get("speaker") == "mic" and line.get("voice")
            else None
            for line in labelled
        ]
        heard = [
            column
            for column in dict.fromkeys(columns)
            if column is not None
            and (self.prints.get(column) or talk.get(column, 0.0) >= diarize.VOICE_SECONDS)
        ]
        # Somebody heard on the call itself is not the user, whatever they sound like.
        likeness = {
            column: diarize.similarity(print_, self.you)
            for column, print_ in self.prints.items()
            if self.you and column not in self._order
        }
        best = max(likeness, key=likeness.__getitem__, default=None)
        user = best if best is not None and likeness[best] >= diarize.YOU_SIMILARITY else None
        self._user = user
        for column in heard:
            # The user's number is kept, unseen: it may turn out to be somebody else's after all.
            if column == user or column in self._order or column in self._mic_only:
                continue
            if len(heard) > 1 or user is not None:
                self._mic_only[column] = self._number()
        out = []
        for line, column in zip(labelled, columns, strict=True):
            if column is None:
                out.append(line)
            elif column == user:
                out.append(diarize.from_microphone(line, None))
            elif voice := self._order.get(column) or self._mic_only.get(column):
                out.append(diarize.from_microphone(line, voice))
            else:
                out.append({k: v for k, v in line.items() if k != "voice"})
        return out

    def _recognise(self, voices: dict[str, Any], known: dict[str, dict[str, Any]]) -> None:
        """Names remembered voices give the voices heard long enough, as after a meeting
        (``diarize.recognise``), kept so a name doesn't come and go between updates."""

        current = {}
        for key, value in voices.items():
            name = value["name"] or (self.recognised.get(key) or {}).get("name")
            current[key] = {**value, "name": name}
        pending = [
            key
            for key, value in current.items()
            if not value["name"]
            and value.get("embedding")
            and key not in self.recognised
            and key not in self.cleared
        ]
        if not pending:
            return
        offered = {
            str(fields["suggestion"]["name"]).casefold()
            for fields in self.recognised.values()
            if fields.get("suggestion")
        }
        found = diarize.recognise(current, {k: v for k, v in known.items() if k not in offered})
        for key in pending:
            value = found.get(key) or {}
            if value.get("named_by") == "voice":
                self.recognised[key] = {
                    "name": value["name"],
                    "named_by": "voice",
                    "match": value.get("match"),
                }
            elif value.get("suggestion"):
                self.recognised[key] = {"suggestion": value["suggestion"]}

    def name(self, voice: str, name: str) -> bool:
        """The user names a voice during the call ("" takes the name away). False if there is
        no such voice yet, or the meeting is already being saved."""

        with self._lock:
            if self.sealed or voice not in {*self._order.values(), *self._mic_only.values()}:
                return False
            name = " ".join(str(name or "").split())[:60]
            if name:
                self.names[voice] = name
                self.forgotten.discard(name.casefold())  # named again since: known again
            else:
                self.names.pop(voice, None)
                self.cleared.add(voice)  # not named by voice again during this call
            self.recognised.pop(voice, None)  # the user's word settles it
            return True

    def named(self) -> list[str]:
        """The names the call's voices have: typed by the user, or known from earlier calls."""

        with self._lock:
            known = [fields.get("name") for fields in list(self.recognised.values())]
            return [name for name in [*self.names.values(), *known] if name]

    def stop_recognising(self) -> None:
        """Drop automatic matches for this call, including suggestions. Keep typed names."""
        with self._lock:
            self._recognition_stopped = True
            self.you = None
            self.recognised.clear()

    def forget(self, name: str) -> None:
        """A person forgotten during the call: no longer named or suggested by voice. A name
        the user typed stays, but isn't learned from after the call."""

        folded = " ".join(name.split()).casefold()
        with self._lock:
            for key, fields in list(self.recognised.items()):
                said = fields.get("name") or (fields.get("suggestion") or {}).get("name")
                if str(said or "").casefold() == folded:
                    del self.recognised[key]
                    self.cleared.add(key)
            if any(typed.casefold() == folded for typed in self.names.values()):
                self.forgotten.add(folded)

    def seal(self) -> None:
        """The meeting is being saved with the names it has: no more names now."""

        with self._lock:
            self.sealed = True

    def hear_the_rest(self) -> None:
        """The recording has stopped: the process hears what is left of it, then ends."""

        child = self._child
        try:
            if child is not None and child.stdin is not None and not child.stdin.closed:
                child.stdin.close()
        except OSError:
            pass

    def stop(self, *, wait: float = STOP_SECONDS) -> None:
        """Stop listening: the process hears what is left and ends, given ``wait`` seconds
        for that (none: it is ended at once)."""

        child = self._child
        if child is None:
            return
        self.hear_the_rest()
        killed = not wait
        try:
            child.wait(timeout=wait) if wait else child.kill()
        except subprocess.TimeoutExpired:
            child.kill()
            killed = True
        child.wait()
        if self._reader is not None:
            self._reader.join(timeout=STOP_SECONDS)
        self.complete = not killed and child.returncode == 0 and self.error is None

    @property
    def healthy(self) -> bool:
        return self.error is None


def _heard_on(line: dict[str, Any]) -> Any:
    return line.get("heard") or line.get("speaker")


def carry_live_names(
    segments: list[dict[str, Any]],
    voices: dict[str, Any],
    live_segments: list[dict[str, Any]],
    live_voices: dict[str, Any],
) -> tuple[dict[str, Any], set[str]]:
    """Match typed names by shared lines, also for a saved pass without voiceprints.

    Transfer requires at least a second of shared lines, 60% coverage of both voices, and
    1.5 times the overlap of either competing match. Otherwise the name needs confirmation.
    A name remembered voices gave live is left to them to give again.
    Only new names typed during the call are returned for learning. Restoring a name from
    an earlier saved pass must not re-enrol a forgotten person, nor must a name typed before
    the user forgot that person's voice ("forgotten", TalkiesService.forget_person).
    """

    typed = {
        key: value["name"]
        for key, value in (live_voices or {}).items()
        if (value.get("live") or not value.get("embedding"))
        and value.get("name")
        and value.get("named_by") != "voice"
    }
    out = {key: dict(value) for key, value in voices.items()}
    if not typed:
        return out, set()

    def duration(intervals: list[tuple[float, float]]) -> float:
        # Transcript revisions or overlapping lines must not manufacture more evidence.
        total, until = 0.0, float("-inf")
        for start, end in sorted(intervals):
            total += max(0.0, end - max(start, until))
            until = max(until, end)
        return total

    def spans(lines: list[dict[str, Any]]) -> dict[tuple[Any, str], list[tuple[float, float]]]:
        found: dict[tuple[Any, str], list[tuple[float, float]]] = {}
        for line in lines:
            if line.get("voice"):
                found.setdefault((_heard_on(line), str(line["voice"])), []).append(
                    (float(line["start"]), float(line["end"]))
                )
        return found

    # Each side by itself: on the call, and on the microphone while the call was silent. The same
    # person can be two voices after the call, one on each, and is still most of one of them.
    old_seconds = {key: duration(value) for key, value in spans(live_segments or []).items()}
    new_seconds = {key: duration(value) for key, value in spans(segments).items()}
    shared_spans: dict[tuple[Any, str, str], list[tuple[float, float]]] = {}
    for old in live_segments or []:
        if not old.get("voice"):
            continue
        for new in segments:
            side = _heard_on(old)
            if not new.get("voice") or _heard_on(new) != side:
                continue
            start = max(float(new["start"]), float(old["start"]))
            end = min(float(new["end"]), float(old["end"]))
            if end > start:
                pair = (side, str(old["voice"]), str(new["voice"]))
                shared_spans.setdefault(pair, []).append((start, end))
    overlap = {pair: duration(value) for pair, value in shared_spans.items()}
    best: list[tuple[bool, float, str, str]] = []
    for (side, old, new), seconds in overlap.items():
        if old not in typed:
            continue
        rival = max(
            (
                value
                for (a, b, c), value in overlap.items()
                if a == side and (b == old) != (c == new)
            ),
            default=0.0,
        )
        if (
            seconds >= NAME_OVERLAP_SECONDS
            and seconds >= NAME_COVERAGE * old_seconds[side, old]
            and seconds >= NAME_COVERAGE * new_seconds[side, new]
            and seconds >= NAME_MARGIN * rival
        ):
            best.append((side != "mic", seconds, old, new))
    carried: set[str] = set()
    given: set[str] = set()
    for _on_call, _seconds, old, new in sorted(best, reverse=True):  # what the call said first
        if new not in out or out[new].get("name") or new in carried or old in given:
            continue
        out[new]["name"] = typed[old]
        if live_voices[old].get("live") and not live_voices[old].get("forgotten"):
            carried.add(new)
        given.add(old)
    return out, carried


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING, format="talkies.live_speakers %(message)s")
    for pool in diarize.THREAD_POOLS:  # before numpy is loaded
        os.environ.setdefault(pool, "1")
    give_way(diarize.NICENESS)  # below the daemon: the call and its transcript come first
    raise SystemExit(main())
