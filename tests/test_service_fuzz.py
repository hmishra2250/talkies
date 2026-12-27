"""Random requests against the real service, with a made-up microphone and speech model: keys
pressed while earlier words are transcribed, microphones that don't open or are pulled out, models
that fail or are replaced, settings changed and things retried meanwhile.

What must hold, whatever happens:
- one recording at a time; the words of one at a time are transcribed, and one is transcribed again
  at a time; never with a model already let go;
- a recording transcribed again waits for dictations, and is answered in the end;
- a start is refused only because something records already, or the microphone didn't open;
- dictations are pasted in the order they were spoken;
- every recording with sound in it ends in History, once;
- no two threads can wait for each other's locks: whatever is waited for with a lock held is never
  held, by anyone, while waiting for that lock.

A dictation and a recording transcribed again can both ask the model at once: a piece of the second
may be with it still when the first ends. That one goes after the other is the model's own promise
(test_retry_turns.py: test_each_model_takes_one_piece_at_a_time), kept here by ``Model.mine``.

The threads are real, so a seed repeats what is asked, not how the threads meet. For more seeds:
TALKIES_FUZZ_SEEDS=60. Only ever under pytest: conftest.py keeps the service away from this
computer's speakers, windows and microphones.
"""

from __future__ import annotations

import os
import random
import re
import threading
import time
from pathlib import Path

import pytest
from mac_keyboard import eventually
from test_hearing import sound
from test_service import FakeTranscriber, service

from talkies import daemon, media
from talkies.capture import WavWriter

REQUESTS = 60
SEEDS = int(os.environ.get("TALKIES_FUZZ_SEEDS", "12"))
KEY = {"source": "hotkey"}


class Watched:
    """A lock that notes which others were held by whoever waited for it."""

    held = threading.local()

    def __init__(self, name: str, lock, order: set[tuple[str, str]]) -> None:
        self.name, self.lock, self.order = name, lock, order

    def mine(self) -> list[str]:
        self.held.names = getattr(self.held, "names", [])
        return self.held.names

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        if blocking and self.name not in self.mine():
            self.order.update((other, self.name) for other in self.mine())
        taken = self.lock.acquire(blocking, timeout)
        if taken:
            self.mine().append(self.name)
        return taken

    def release(self) -> None:
        self.lock.release()
        self.mine().remove(self.name)

    def locked(self) -> bool:
        return self.lock.locked()

    def __enter__(self) -> bool:
        return self.acquire()

    def __exit__(self, *_exc) -> None:
        self.release()


def in_circles(order: set[tuple[str, str]]) -> list[str]:
    """The locks that can be waited for in a circle."""

    left = set(order)
    while True:
        waited_for = {second for _first, second in left}
        waiting = {first for first, _second in left}
        kept = {(one, two) for one, two in left if one in waited_for and two in waiting}
        if kept == left:
            return sorted({name for pair in left for name in pair})
        left = kept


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
        self.mine = threading.Lock()  # as every real one has: one piece at a time

    def transcribe(self, path: Path) -> tuple[str, dict]:
        world = self.world
        again = threading.current_thread() in world.retries
        one = world.again if again else world.transcribing
        if not one.acquire(blocking=False):
            what = "recordings transcribed again" if again else "transcriptions"
            world.wrong.append(f"two {what} at once")
            raise RuntimeError("busy")
        try:
            with self.mine:
                time.sleep(world.random.choice([0.0, 0.002, 0.02]))
                if self.closed:
                    world.wrong.append("transcribed with a model already let go")
            if world.random.random() < 0.08:
                raise RuntimeError("out of memory")
            return f"take {world.takes[path]}", {"language": "en"}
        finally:
            one.release()

    def close(self) -> None:
        self.closed = True


class World:
    def __init__(self, tmp_path: Path, monkeypatch, seed: int) -> None:
        guarded = not (daemon.IS_MACOS or media.IS_MACOS)
        assert guarded, "outside pytest this plays sounds and reads which app is in front"
        self.random = random.Random(seed)
        self.takes: dict[Path, int] = {}  # each recording's file, and its number
        self.spoken: set[int] = set()  # those with sound in them
        self.pasted: list[int] = []
        self.wrong: list[str] = []
        self.asked: list[str] = []
        self.transcribing, self.again = threading.Lock(), threading.Lock()
        self.retries: list[threading.Thread] = []
        self.chosen, self.models = 0, 0  # the model Settings has, and how many were built
        self.talkies = talkies = service(tmp_path, monkeypatch)
        talkies.recorder, talkies.transcriber = Microphone(self), Model(self)
        monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
        monkeypatch.setattr("talkies.daemon.PILL_BACK_SECONDS", 0.01)
        monkeypatch.setattr(talkies, "_replace_transcriber", self.new_model)
        monkeypatch.setattr(talkies, "_speech_key", lambda: self.chosen)
        self.order: set[tuple[str, str]] = set()
        for name in ("operation", "capture", "pill", "model", "meeting", "writing", "retry"):
            lock = getattr(talkies, f"_{name}_lock")
            setattr(talkies, f"_{name}_lock", Watched(name, lock, self.order))
        free = talkies.model_turns._free

        def looked() -> bool:
            # Who waits for a turn waits for a dictation to end, and that takes these two.
            held = talkies._capture_lock.mine()
            self.order.update((lock, end) for lock in held for end in ("operation", "capture"))
            return free()

        monkeypatch.setattr(talkies.model_turns, "_free", looked)
        inject = talkies.injector.inject

        def paste(text: str, **how):
            self.pasted.append(int(re.search(r"\d+", text)[0]))
            return inject(text, **how)

        talkies.injector.inject = paste

    def new_model(self, *, load: bool = False) -> Model:
        self.models += 1
        old, self.talkies.transcriber = self.talkies.transcriber, Model(self)
        self.talkies._built_for = self.chosen
        return old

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

    def long_after(self) -> None:
        """The loop again, when the model has been idle for as long as Settings keeps it."""

        self.talkies.release_idle_model(time.monotonic() + 1e6)

    def change_model(self) -> None:
        self.chosen += 1
        self.talkies._speech_changed()

    def downloaded(self) -> None:
        """The window asks whether the model is there, and it has just come."""

        self.talkies._model_ready, self.talkies._model_checked = False, float("-inf")
        self.talkies.model_ready()

    def change_setting(self) -> None:
        self.talkies.handle(
            {
                "command": "set_option",
                "key": "restore_clipboard",
                "value": self.random.random() < 0.5,
            }
        )

    def retry(self) -> None:
        """As the window asks: on a thread of its own, which waits for the answer."""

        rows = self.talkies.store.recent(5)
        wanted = [row for row in rows if row["status"] == "failed"] or rows
        if not wanted:
            return
        request = {"command": "retry_transcript", "transcript_id": wanted[0]["id"]}
        asking = threading.Thread(target=self.talkies.handle, args=(request,), daemon=True)
        self.retries.append(asking)
        asking.start()

    def ask(self) -> None:
        acts = {
            "start": (lambda: self.start("start"), 10),
            "stop": (lambda: self.end("stop"), 10),
            "cancel": (lambda: self.end("cancel"), 2),
            "record_note": (lambda: self.start("record_note"), 1),
            "record_meeting": (lambda: self.start("record_meeting"), 1),
            "hands_free": (lambda: self.end("hands_free"), 1),
            "loop": (self.loop, 4),
            "long after": (self.long_after, 1),
            "change model": (self.change_model, 3),
            "downloaded": (self.downloaded, 2),
            "change setting": (self.change_setting, 2),
            "retry": (self.retry, 3),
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
        for asking in self.retries:
            asking.join(20)
            assert not asking.is_alive(), "a recording transcribed again was never answered"
        assert eventually(lambda: talkies.idle, 20), "something never ended"
        assert not talkies._finishing and talkies.recorder.path is None
        assert not talkies._retrying and not talkies.model_turns._line
        assert not self.wrong, self.wrong
        assert not in_circles(self.order), f"could wait for each other: {sorted(self.order)}"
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


def test_a_circle_is_seen() -> None:
    assert in_circles({("a", "b"), ("b", "c"), ("d", "a")}) == []
    assert in_circles({("a", "b"), ("b", "c"), ("c", "a"), ("c", "d")}) == ["a", "b", "c"]


@pytest.mark.parametrize("seed", range(SEEDS))
def test_whatever_is_asked(tmp_path, monkeypatch, seed) -> None:
    world = World(tmp_path, monkeypatch, seed)
    try:
        for _ in range(REQUESTS):
            world.ask()
        world.check()
    except AssertionError as error:
        raise AssertionError(f"seed {seed}: {error}; after {world.asked[-15:]}") from error
