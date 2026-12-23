"""Random requests against the real service, with a made-up microphone and speech model: keys
pressed while earlier words are transcribed, microphones that don't open or are pulled out, models
that fail or are replaced, settings changed and things retried meanwhile.

What must hold, whatever happens:
- one recording at a time, and one transcription at a time, never with a model already let go;
- a start is refused only because something records already, or the microphone didn't open;
- dictations are pasted in the order they were spoken;
- every recording with sound in it ends in History, once.

The threads are real, so a seed repeats what is asked, not how the threads meet.
"""

from __future__ import annotations

import random
import re
import threading
import time
from pathlib import Path

import pytest
from mac_keyboard import eventually
from test_hearing import sound
from test_service import FakeTranscriber, service

from talkies.capture import WavWriter

REQUESTS = 60
KEY = {"source": "hotkey"}


class Microphone:
    process = None

    def __init__(self, world: World) -> None:
        self.world = world
        self.path: Path | None = None

    def start(self, path: Path, *, include_system_audio: bool = False) -> None:
        assert self.path is None, "two recordings at once"
        world = self.world
        if world.random.random() < 0.05:
            raise RuntimeError("The microphone didn’t open")
        path.parent.mkdir(parents=True, exist_ok=True)
        number = len(world.takes) + 1
        silent = world.random.random() < 0.05  # it opens, and never delivers a sample
        writer = WavWriter(path, sample_rate=16000, channels=2 if include_system_audio else 1)
        if not silent:
            writer.write(sound(0.1))
        writer.close()
        world.takes[path] = number
        if not silent:
            world.spoken.add(number)
        self.path = path

    def stop(self) -> Path:
        path, self.path = self.path, None
        assert path is not None, "stopped twice"
        if self.world.random.random() < 0.05:
            raise RuntimeError("The microphone was pulled out")
        return path


class Model(FakeTranscriber):
    def __init__(self, world: World) -> None:
        super().__init__()
        self.world, self.closed = world, False

    def transcribe(self, path: Path) -> tuple[str, dict]:
        world = self.world
        assert world.transcribing.acquire(blocking=False), "two transcriptions at once"
        try:
            time.sleep(world.random.choice([0.0, 0.002, 0.02]))
            if self.closed:
                world.wrong.append("transcribed with a model already let go")
            if world.random.random() < 0.08:
                raise RuntimeError("out of memory")
            return f"take {world.takes[path]}", {"language": "en"}
        finally:
            world.transcribing.release()

    def close(self) -> None:
        self.closed = True


class World:
    def __init__(self, tmp_path: Path, monkeypatch, seed: int) -> None:
        self.random = random.Random(seed)
        self.takes: dict[Path, int] = {}  # each recording's file, and its number
        self.spoken: set[int] = set()  # those with sound in them
        self.pasted: list[int] = []
        self.wrong: list[str] = []
        self.asked: list[str] = []
        self.transcribing = threading.Lock()
        self.chosen, self.models = 0, 0  # the model Settings has, and how many were built
        self.talkies = talkies = service(tmp_path, monkeypatch)
        talkies.recorder, talkies.transcriber = Microphone(self), Model(self)
        monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
        monkeypatch.setattr("talkies.daemon.PILL_BACK_SECONDS", 0.01)
        monkeypatch.setattr(talkies, "_use_new_model", self.new_model)
        monkeypatch.setattr(talkies, "_speech_key", lambda: self.chosen)
        inject = talkies.injector.inject

        def paste(text: str, **how):
            self.pasted.append(int(re.search(r"\d+", text)[0]))
            return inject(text, **how)

        talkies.injector.inject = paste

    def new_model(self) -> None:
        self.models += 1
        self.talkies._retired.append(self.talkies.transcriber)
        self.talkies.transcriber = Model(self)

    # ---- what is asked ---------------------------------------------------------------------------

    def start(self, command: str) -> None:
        mode = "note" if command == "record_note" else "dictation"
        active = self.talkies.active
        ends = command == "record_note" and active is not None and active.mode == "note"
        answer = self.talkies.begin({"command": command, "mode": mode, **KEY})
        if not callable(answer) and not answer["ok"] and not ends:
            told = str(answer["error"])
            if not told.startswith(("Already recording", "The microphone")):
                self.wrong.append(f"{command} was refused: {told}")

    def end(self, command: str) -> None:
        self.talkies.begin({"command": command, **KEY})

    def loop(self) -> None:
        """What the daemon's loop does between requests."""

        self.talkies.check_recording()
        self.talkies.switch_to_downloaded_model()
        self.talkies.release_idle_model()

    def change_model(self) -> None:
        self.chosen += 1
        self.talkies._speech_changed()

    def change_setting(self) -> None:
        self.talkies.handle(
            {"command": "set_option", "key": "sound_cues", "value": self.random.random() < 0.5}
        )

    def retry(self) -> None:
        for row in self.talkies.store.recent(5):
            if row["status"] == "failed":
                self.talkies.handle({"command": "retry_transcript", "transcript_id": row["id"]})
                return

    def ask(self) -> None:
        acts = {
            "start": (lambda: self.start("start"), 10),
            "stop": (lambda: self.end("stop"), 10),
            "cancel": (lambda: self.end("cancel"), 2),
            "record_note": (lambda: self.start("record_note"), 1),
            "record_meeting": (lambda: self.start("record_meeting"), 1),
            "hands_free": (lambda: self.end("hands_free"), 1),
            "loop": (self.loop, 4),
            "change model": (self.change_model, 3),
            "change setting": (self.change_setting, 2),
            "retry": (self.retry, 1),
        }
        name = self.random.choices(list(acts), [weight for _, weight in acts.values()])[0]
        self.asked.append(name)
        acts[name][0]()
        time.sleep(self.random.choice([0.0, 0.0, 0.001, 0.01]))

    # ---- what must hold --------------------------------------------------------------------------

    def check(self) -> None:
        talkies = self.talkies
        if talkies.active:
            self.end("stop")
        assert eventually(lambda: talkies.idle, 20), "something never ended"
        assert not talkies._finishing and talkies.recorder.path is None
        assert not self.wrong, self.wrong
        rows = talkies.store.recent(1000)
        kept = []
        for row in rows:
            found = re.search(r"\d+", str(row["text"] or ""))
            path = Path(row["audio_path"]) if row["audio_path"] else None
            kept.append(int(found[0]) if found else self.takes.get(path))
        missing = self.spoken - set(kept)
        assert not missing, f"not in History: {sorted(missing)}"
        assert len(kept) == len(set(kept)), f"twice in History: {sorted(map(str, kept))}"
        assert self.pasted == sorted(self.pasted), f"pasted out of order: {self.pasted}"


@pytest.mark.parametrize("seed", range(12))
def test_whatever_is_asked(tmp_path, monkeypatch, seed) -> None:
    world = World(tmp_path, monkeypatch, seed)
    try:
        for _ in range(REQUESTS):
            world.ask()
        world.check()
    except AssertionError as error:
        raise AssertionError(f"seed {seed}: {error}; after {world.asked[-15:]}") from error
