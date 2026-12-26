"""Finding what was said in past meetings by what it means: "When will we ship?" finds "The
release goes live on Monday", which shares no word with it.

Off until the user asks for it in Settings, which downloads a small model once
(EmbeddingGemma 2, Google, Apache 2.0, 207 MB). The model turns each line of a meeting, and then
a question, into numbers that lie close together when the two are about the same thing. It runs
on this computer, on the processor, in a process of its own (meaning_worker.py) that ends when it
has nothing to do; the numbers are kept in the history's own database. Nothing is sent anywhere.

The index is built in the background, newest meeting first, and stands aside while anything is
recorded or transcribed. It never holds a private or discarded meeting: the database itself
deletes a meeting's numbers with the meeting, when it is made private and when its words change
(the triggers in store.py), and what is written is checked again as it is written. Turning the
setting off deletes the index.

A question is searched for by its words as before (retrieval.Lexical) and by meaning, and the
two orders are merged (retrieval.fuse). A meeting not read yet is found by its words alone.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import logging
import os
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import IO, Any

from . import outbound, speech_model
from .passages import Line, Passage, meeting_lines
from .platform import python_command
from .power import on_mains
from .retrieval import Query
from .store import TranscriptStore

LOG = logging.getLogger(__name__)

LABEL = "EmbeddingGemma 2"
REPO = "onnx-community/embeddinggemma-2-ONNX"
REVISION = "daa72c51243991dfcaf9f9137d2c573d8f7790c0"
FILES = ["onnx/model_q4.onnx", "onnx/model_q4.onnx_data", "tokenizer.json"]
DOWNLOAD_BYTES = 206_690_052
# What the kept numbers were made with: others are not comparable, and are made again.
MODEL = f"{REPO}@{REVISION[:10]} q4 256"

# Lines read at once while the index is built: a question waits for no more than these.
BATCH = 16
# The model stays in memory this long after its last use: people ask more than one question.
KEEP_SECONDS = 120.0
LOOK_SECONDS = 30.0  # between looks for meetings to read (and for a model just downloaded)
REST_SECONDS = 600.0  # after a failure, before the index is tried again
READY_SECONDS = 60.0
REPLY_SECONDS = 60.0  # for a batch, on a busy computer
# Rest after a batch, as a share of the time it took: a year of meetings is hours of work, which
# must not keep a laptop hot.
PAUSE = 1.0
# Only so many days back, unless the user asks for the older ones too: a long history is hours of
# work, and most questions are about lately. The older are counted now and then, to say so.
DAYS = 90
COUNT_SECONDS = 600.0
QUESTION_SECONDS = 12.0  # past this a question is answered by its words alone

# How alike (the cosine) a line and a question must be for the line to count, and how far below
# the best line of all it may be. The line that answers a question is alike by 0.73 to 0.95, and
# the best line for a question nobody answered by 0.72 to 0.86: so what is only close in meaning
# is never called an answer (ask.py's ``loose``). Measured on the test set's development half
# (docs/meetings.md).
LIKE = 0.6
NEAR = 0.12
MEETINGS_ADDED = 12  # meetings read for their meaning, beside those found by words


def model_path(*, offline: bool = True) -> Path:
    """The model's folder; downloaded first unless ``offline``."""

    from huggingface_hub import snapshot_download

    with outbound.download("the model that finds meetings by meaning", offline=offline):
        return Path(
            snapshot_download(
                REPO, revision=REVISION, allow_patterns=FILES, local_files_only=offline
            )
        )


def downloaded() -> bool:
    try:
        folder = model_path()
    except Exception:  # noqa: BLE001 - not in the cache
        return False
    return all((folder / name).exists() for name in FILES)


def _fetch(_name: str, progress: Callable[[int], None]) -> None:
    """Download the model, telling ``progress`` the bytes written so far."""

    done = threading.Event()
    before = speech_model.cache_bytes(REPO)

    def watch() -> None:
        while not done.wait(speech_model.POLL_SECONDS):
            progress(max(0, speech_model.cache_bytes(REPO) - before))

    watcher = threading.Thread(target=watch, name="talkies-download-progress", daemon=True)
    watcher.start()
    try:
        model_path(offline=False)
    finally:
        done.set()
        watcher.join(timeout=2)


def lines_key(lines: Sequence[Line]) -> str:
    """Which lines a meeting's numbers were made from: they are cut again for each question,
    and another cut (two voices given one name) leaves the numbers out of step with them."""

    return hashlib.sha256("\n".join(line.text for line in lines).encode("utf-8")).hexdigest()[:16]


class WorkerError(RuntimeError):
    pass


class Worker:
    """The process that holds the model, started when first asked."""

    def __init__(self, folder: Callable[[], Path] = model_path) -> None:
        self._folder = folder
        self._lock = threading.Lock()
        self._process: subprocess.Popen[bytes] | None = None
        self._errors: IO[bytes] | None = None  # what the process says when it fails
        self.used = 0.0

    @property
    def running(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def ask(self, request: dict[str, Any], *, timeout: float, count: int = 1) -> Any:
        """The vectors for ``count`` texts: an array of int8, a row for each."""

        import numpy as np

        deadline = time.monotonic() + timeout
        if not self._lock.acquire(timeout=timeout):
            raise WorkerError("the model is busy")
        try:
            if not self.running:
                self._start(min(READY_SECONDS, timeout))
            left = max(0.1, deadline - time.monotonic())
            message = self._exchange(json.dumps(request).encode() + b"\n", left)
            self.used = time.monotonic()
        finally:
            self._lock.release()
        if "vectors" not in message:
            raise WorkerError(str(message.get("error") or "no answer"))
        return np.frombuffer(base64.b64decode(message["vectors"]), np.int8).reshape(count, -1)

    def _start(self, timeout: float) -> None:
        command = python_command("talkies.meaning_worker", "--model", str(self._folder()))
        self._errors = tempfile.TemporaryFile()  # noqa: SIM115 - closed with the process
        self._process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self._errors,
            env={**os.environ, "HF_HUB_OFFLINE": "1", "TOKENIZERS_PARALLELISM": "false"},
        )
        message = self._exchange(b"", timeout)
        if not message.get("ready"):
            self._end()
            raise WorkerError(f"the model couldn't load: {message.get('error')}")

    def _exchange(self, request: bytes, timeout: float) -> dict[str, Any]:
        """Send ``request`` and read one reply. A process out of time is ended, which closes
        the pipe under the read; the next request starts another."""

        process = self._process
        assert process is not None and process.stdin is not None and process.stdout is not None
        late = threading.Timer(timeout, process.kill)
        late.daemon = True
        late.start()
        try:
            if request:
                process.stdin.write(request)
                process.stdin.flush()
            message = json.loads(process.stdout.readline())
        except (OSError, ValueError) as exc:
            said = self._end()
            raise WorkerError(f"the model's process stopped, or took too long. {said}") from exc
        finally:
            late.cancel()
        return message if isinstance(message, dict) else {}

    def _end(self) -> str:
        """End the process; the last thing it complained of."""

        process, self._process = self._process, None
        if process is None:
            return ""
        for pipe in (process.stdin, process.stdout):
            if pipe is not None:
                with contextlib.suppress(OSError):
                    pipe.close()
        try:
            process.wait(timeout=2)  # its input closed: it leaves by itself
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        errors, self._errors = self._errors, None
        if errors is None:
            return ""
        with errors:
            errors.seek(0)
            return errors.read()[-2000:].decode("utf-8", "replace").strip().rpartition("\n")[2]

    def idle(self, seconds: float) -> bool:
        """The process is there, and was not used for so long."""

        return self.running and time.monotonic() - self.used >= seconds

    def close(self, *, unused_for: float = 0.0) -> None:
        """End the process, unless it was used in the last ``unused_for`` seconds. One in the
        middle of a request is left to it when only unused ones are to end."""

        if unused_for:
            if not self._lock.acquire(blocking=False):
                return
            try:
                if self.idle(unused_for):
                    self._end()
            finally:
                self._lock.release()
            return
        process = self._process
        if process is not None and process.poll() is None:
            process.kill()  # frees a request waiting on it
        with self._lock:
            self._end()


class Near:
    """What a question's meaning is close to: a ranking for ask.search, and the meetings it
    would add to those found by words."""

    name = "meaning"

    def __init__(
        self,
        likeness: dict[int, tuple[str, Any]],
        out_of_step: Callable[[int], object] = lambda _meeting: None,
    ) -> None:
        # For each meeting read: its lines' key, and how alike each line is to the question.
        self._out_of_step = out_of_step  # told of a meeting whose lines aren't those read
        self._likeness = {meeting: one for meeting, one in likeness.items() if len(one[1])}
        self.best = max((float(like.max()) for _, like in self._likeness.values()), default=0.0)
        self._enough = max(LIKE, self.best - NEAR)

    def meetings(self) -> list[int]:
        """Those with a line close enough to the question, closest first."""

        best = {meeting: float(like.max()) for meeting, (_, like) in self._likeness.items()}
        close = [meeting for meeting, like in best.items() if like >= self._enough]
        return sorted(close, key=lambda meeting: (-best[meeting], -meeting))[:MEETINGS_ADDED]

    def rank(self, _query: Query, passages: Sequence[Passage]) -> list[Passage]:
        """The passages with a line close enough to the question, by their closest line."""

        cut: dict[int, dict[int, Line]] = {}
        for passage in passages:
            if passage.meeting_id in self._likeness and not passage.notes:
                lines = cut.setdefault(passage.meeting_id, {})
                lines.update(enumerate(passage.lines, start=passage.first))
        for meeting, lines in list(cut.items()):
            if lines_key([lines[at] for at in sorted(lines)]) != self._likeness[meeting][0]:
                self._out_of_step(meeting)
                del cut[meeting]
        ranked = []
        for passage in passages:
            meeting = passage.meeting_id
            if meeting not in cut or passage.notes:
                continue
            _, like = self._likeness[meeting]
            here = [float(one) for one in like[passage.first : passage.first + len(passage.lines)]]
            if max(here) < self._enough:
                continue
            ranked.append((max(here), passage))
            if not any(passage.weights):
                passage.weights = here
        ranked.sort(key=lambda one: (-one[0], -one[1].meeting_id, one[1].first))
        return [passage for _, passage in ranked]


class Meaning:
    """The index and the model behind it, as the daemon keeps them.

    ``wanted`` says whether the setting is on, ``older`` whether meetings from before the last
    DAYS are to be read too, ``busy`` whether something is being recorded or transcribed. The
    index waits for that, and for ``mains`` power; a question waits for neither."""

    def __init__(
        self,
        store: TranscriptStore,
        *,
        wanted: Callable[[], bool],
        busy: Callable[[], bool],
        older: Callable[[], bool] = lambda: False,
        mains: Callable[[], bool] = on_mains,
        worker: Worker | None = None,
        here: Callable[[], bool] = downloaded,
    ) -> None:
        self.store = store
        self.wanted = wanted
        self.busy = busy
        self.older = older
        self.mains = mains
        self.worker = worker or Worker()
        self._here = here
        self._ready = False  # the model is on disk, as last checked
        self._checked = float("-inf")
        self._looked = float("-inf")
        self._rest_until = float("-inf")
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._last: tuple[str, Any] | None = None
        self.waiting = 0  # meetings still to read, as last counted
        self.left_out = (0, 0.0)  # older ones not asked for, and the seconds of talk in them
        self._counted = float("-inf")
        self.on_battery = False  # and so waiting, as last looked
        self.download = speech_model.Download(
            size=lambda _name: DOWNLOAD_BYTES,
            plan=lambda _name: (DOWNLOAD_BYTES, None),
            fetch=_fetch,
        )

    def ready(self, *, look: bool = False) -> bool:
        """Whether the model is on disk; looked up again now and then until it is."""

        now = time.monotonic()
        if not self._ready and (look or now - self._checked >= LOOK_SECONDS):
            self._ready, self._checked = self._here(), now
        return self._ready

    def fetch(self) -> bool:
        """Download the model, as the user asked; False when it is here, or on its way."""

        if self.ready(look=True):
            return False
        started = self.download.start(LABEL, self._fetched)
        if started:
            LOG.info("Downloading %s to find meetings by meaning, as asked", LABEL)
        return started

    def _fetched(self) -> None:
        self.look_now()
        self.ready(look=True)

    def switched(self, on: bool) -> None:
        """The setting was turned on (read what is there) or off (keep nothing)."""

        if on:
            self.look_now()
        else:
            self.forget()

    def older_switched(self, on: bool) -> None:
        """The older meetings were asked for, or no longer: what was read of them stays."""

        if not on:
            self._stop.set()  # what is being read now may be one of them
        self.look_now()

    def snapshot(self) -> dict[str, Any]:
        """For Settings and Ask: whether the model is here, what it has not read, the download."""

        older, seconds = self.left_out
        return {
            "on": self.wanted(),
            "ready": self._ready,  # as last looked: this is asked every second or two
            "days": DAYS,
            "older": older,
            "older_seconds": seconds,
            "on_battery": self.on_battery,
            "label": LABEL,
            "size": DOWNLOAD_BYTES,
            "waiting": self.waiting if self.wanted() else 0,
            "download": self.download.snapshot(),
        }

    @property
    def building(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def tick(self) -> None:
        """Now and then, from the service's loop, which also takes the shortcuts' requests: it
        only looks at the clock here. A thread of its own asks the database, which may be slow
        or held by another program, and waits for the model's process to end."""

        if self.building:
            return
        now = time.monotonic()
        # With the setting off the model is looked for once, for Settings to know.
        asked = self.wanted() or self._checked == float("-inf")
        look = asked and now - self._looked >= LOOK_SECONDS and now >= self._rest_until
        if not look and not self.worker.idle(KEEP_SECONDS):
            return
        if look:
            self._looked = now
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._work, args=(look,), name="talkies-meaning", daemon=True
        )
        self._thread.start()

    def _work(self, look: bool) -> None:
        """On the module's own thread: let go of the model, or find what is missing and read it."""

        try:
            self.worker.close(unused_for=KEEP_SECONDS)
            if look and self.ready() and self.wanted() and not self.busy():
                self._look()
        except Exception as exc:  # noqa: BLE001 - Ask works by words without it
            LOG.warning("Reading meetings for their meaning stopped: %s", exc)
            self._rest_until = time.monotonic() + REST_SECONDS

    def _look(self) -> None:
        now, mains = time.monotonic(), self.mains()
        if self.on_battery and not mains and now - self._counted < COUNT_SECONDS:
            return  # counted lately, and nothing is read before it is plugged in
        older = self.older()
        waiting = self.store.without_vectors(MODEL, days=None if older else DAYS)
        self.waiting = len(waiting)
        if older:
            self.left_out, self._counted = (0, 0.0), now
        elif now - self._counted >= COUNT_SECONDS:
            self.left_out, self._counted = self.store.older_without_vectors(MODEL, DAYS), now
        self.on_battery = bool(waiting) and not mains
        if waiting and mains:
            self._build(waiting)

    def wait(self, timeout: float | None = None) -> bool:
        """Wait for the work under way, if any; whether it is over."""

        if self._thread is not None:
            self._thread.join(timeout)
        return not self.building

    def look_now(self) -> None:
        """The next tick looks for work: the setting was turned on, a meeting saved."""

        self._checked = self._looked = self._rest_until = self._counted = float("-inf")

    def _build(self, waiting: list[int]) -> None:
        began, read = time.monotonic(), 0
        try:
            for meeting_id in waiting:
                if not self._read(meeting_id):
                    return
                read += 1
                self.waiting = max(0, self.waiting - 1)
        finally:
            if read:
                took = time.monotonic() - began
                LOG.info("Read %d meetings for their meaning in %.0f s", read, took)

    def _read(self, meeting_id: int) -> bool:
        """One meeting's lines into the index; False when to stop."""

        import numpy as np

        rows = self.store.askable([meeting_id])
        if not rows:
            return True  # deleted or made private meanwhile
        lines = meeting_lines(rows[0])
        texts = [line.text for line in lines]
        found = [np.zeros((0, 1), np.int8)] if not texts else []
        for at in range(0, len(texts), BATCH):
            while self.busy():
                if self._stop.wait(1.0):
                    return False
            if self._stop.is_set() or not self.wanted() or not self.mains():
                return False  # unplugged: this meeting is read again, from its start, on mains
            if not self.store.may_ask(meeting_id):
                return True  # deleted, discarded or made private while it was read
            batch = texts[at : at + BATCH]
            began = time.monotonic()
            found.append(self.worker.ask({"lines": batch}, timeout=REPLY_SECONDS, count=len(batch)))
            self._stop.wait(PAUSE * (time.monotonic() - began))
        self.store.keep_vectors(rows[0], MODEL, lines_key(lines), np.concatenate(found).tobytes())
        if not self.wanted():  # turned off, and the index deleted, while this was read
            self.store.forget_vectors()
            return False
        return True

    def near(self, question: str, among: Sequence[int] | None = None) -> Near | None:
        """What is close to ``question``, of all meetings or ``among`` these; None when it is to
        be answered by its words alone."""

        if not self.wanted() or not self.ready(look=True):
            return None
        try:
            asked = self._question(question)
        except Exception as exc:  # noqa: BLE001 - its words still find most of it
            LOG.warning("Searching by words only: %s", exc)
            return None
        return Near(
            {
                meeting: (key, _alike(vectors, asked))
                for meeting, key, vectors in self.store.line_vectors(MODEL)
                if among is None or meeting in among
            },
            self.store.forget_vectors,  # it is read again
        )

    def _question(self, question: str) -> Any:
        if self._last is None or self._last[0] != question:  # asked for the preview, then again
            asked = self.worker.ask({"question": question}, timeout=QUESTION_SECONDS)[0]
            self._last = (question, asked)
        return self._last[1]

    def forget(self) -> None:
        """The setting was turned off: no index, no model in memory."""

        self._stop.set()
        self._last = None
        self.waiting, self.left_out, self.on_battery = 0, (0, 0.0), False
        self.store.forget_vectors()
        self.worker.close()

    def close(self) -> None:
        self._stop.set()
        self.worker.close()


def _alike(vectors: bytes, asked: Any) -> Any:
    """The cosine of each of a meeting's lines with the question."""

    import numpy as np

    rows = np.frombuffer(vectors, np.int8).reshape(-1, len(asked)).astype(np.float32)
    question = asked.astype(np.float32)
    lengths = np.linalg.norm(rows, axis=1) * np.linalg.norm(question)
    return rows @ question / np.maximum(lengths, 1e-9)
