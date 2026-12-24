"""Notes written on this computer, for somebody who has nothing here yet that can write them.

"Write notes on this Mac" on a meeting's page opens a sheet that says what is about to happen
(notes-here.js), and one press on it does the rest, as far as Talkies can:

1. **Ollama**, the free app that runs models here. It is started when it is installed and not
   running. When it isn't installed its maker's page is opened: Talkies installs no programs.
2. **A model**, the one that suits this computer's memory. Ollama fetches it, asked on 127.0.0.1.
3. **The notes** that were asked for, as soon as something here can write them.

It runs in the service, so the sheet or the whole window can be closed meanwhile. A model that is
already here is used and nothing is fetched; LM Studio will do as well.

Each step that opens a page, starts a program or downloads is refused while "Never send anything"
is on. The download goes in the record of what left this computer (outbound.py), as every
other does: nothing of the meeting is in it.
"""

from __future__ import annotations

import contextlib
import http.client
import json
import logging
import os
import shutil
import socket
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.request import Request

from . import answerers, outbound, port_owner, writeup

LOG = logging.getLogger(__name__)

GB = 2**30
OLLAMA = answerers.RUNNERS[0]
# Below 24 GB of video memory Ollama gives a model 4,096 tokens to read in (32,768 above), less
# than the 24,000 characters a meeting is written up in at a time (llm/local.py), and it drops the
# beginning without a word. So the model Talkies has fetched is given room under a name of its own.
ROOM = 8192
LOOK_EVERY = 2.0  # seconds, while a program is installed or started
SLOW_START = 30.0  # after which it is said that it doesn't answer
STALLED = 120.0  # seconds without a word from Ollama while it downloads
SPARE = 2 * 10**9  # bytes of disk to leave free


@dataclass(frozen=True, slots=True)
class Model:
    id: str  # as Ollama names it
    name: str
    maker: str
    size: int  # bytes to download, about: Ollama says how many as it begins
    memory: float  # GB of memory from which it is the one offered


# The largest first. A model needs about its own size in memory and some more to read in, beside
# the speech model (2 GB) and a call: so it is offered where it takes up to about a third.
MODELS = (
    Model("gemma3:12b", "Gemma 3 12B", "Google", 8_100_000_000, 23),
    Model("gemma3:4b", "Gemma 3 4B", "Google", 3_300_000_000, 11),
    Model("llama3.2:3b", "Llama 3.2 3B", "Meta", 2_000_000_000, 0),
)


def memory() -> int:
    """This computer's, in bytes; 0 when it doesn't say."""

    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (AttributeError, OSError, ValueError):
        return 0


def model_for(has: int) -> Model:
    return next((one for one in MODELS if has >= one.memory * GB), MODELS[-1])


def _lines(model: str, opened: Callable[[socket.socket], None]) -> Iterator[dict[str, Any]]:
    """What Ollama says while it fetches ``model``, line by line. Asked only of a server that is
    this user's own, as for everything else it is given (port_owner)."""

    trip = outbound.Trip(outbound.FETCHED, "Ollama", "notes_model", what=model)
    with outbound.leave(trip) as going:
        connection = http.client.HTTPConnection("127.0.0.1", 11434, timeout=STALLED)
        try:
            connection.connect()
            sock = connection.sock
            opened(sock)
            going.stop = lambda: _hang_up(sock)  # "Never send anything" was turned on
            if not port_owner.owned_by_me(11434, "127.0.0.1", 3.0):
                raise ValueError(writeup.FOREIGN_SERVER.format(port=11434))
            body = json.dumps({"model": model, "stream": True})
            connection.request("POST", "/api/pull", body, {"Content-Type": "application/json"})
            response = connection.getresponse()
            if response.status >= 400:
                raise OSError(f"Ollama answered {response.status} {response.reason}")
            while line := response.readline(65536):
                said = json.loads(line)
                if isinstance(said, dict):
                    yield said
        finally:
            connection.close()


def _hang_up(sock: socket.socket) -> None:
    with contextlib.suppress(OSError):
        sock.shutdown(socket.SHUT_RDWR)


def _with_room(model: str) -> str:
    """``model`` under a name of Talkies' own, with room to read half an hour of talk. It shares
    the downloaded file. An Ollama too old for it: the model as it is."""

    name = f"{model}-talkies"
    body = {"model": name, "from": model, "parameters": {"num_ctx": ROOM}, "stream": False}
    request = Request(
        f"{OLLAMA.url.removesuffix('/v1')}/api/create",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        writeup._fetch_json(request, 60)
    except (OSError, ValueError) as exc:
        LOG.warning("Ollama wouldn't give %s more room: %s", model, exc)
        return model
    return name


def _best(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Which program is nearest to writing: one with a model, then Ollama running without one,
    then one that Talkies can start, then one its owner starts. Else Ollama, to be got."""

    ways = (
        lambda row: row["state"] == answerers.READY,
        lambda row: row["state"] == answerers.NO_MODEL and row["id"] == OLLAMA.id,
        lambda row: row["state"] == answerers.STOPPED and row["do"] == answerers.OPEN,
        lambda row: row["state"] in {answerers.STOPPED, answerers.NO_MODEL},
    )
    return next((row for fits in ways for row in rows if fits(row)), rows[0])


class Stopped(Exception):
    pass


class NotesHere:
    """The way to the first notes written here: one at a time, for as many meetings as asked."""

    def __init__(self, service: Any) -> None:
        self.service = service
        self.model = model_for(memory())
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._wanted: dict[int, str] = {}  # meeting -> the kind of notes
        # "", "install", "start", "run", "model", "fetch", "write", "done" or "failed".
        self._now: dict[str, Any] = {"phase": ""}

    # What the page is told ---------------------------------------------------------------------

    @property
    def busy(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def view(self, *, look: bool = False) -> dict[str, Any]:
        has = memory()
        shown = {
            "ok": True,
            **self._now,
            "meetings": sorted(self._wanted),
            "never": outbound.never(),
            "model": {key: getattr(self.model, key) for key in ("id", "name", "maker", "size")},
            "memory": round(has / GB),
        }
        if look:
            shown["runner"] = self._runner()
        return shown

    def _runner(self) -> dict[str, Any]:
        rows = answerers.found(self.service.config.behavior, cli=lambda _name: None, never=False)
        return _best([row for row in rows if not row["leaves"]])

    # Doing it ----------------------------------------------------------------------------------

    def begin(self, transcript_id: int, template: str) -> dict[str, Any]:
        row = self.service.store.get(transcript_id)
        if row is None or row.get("mode") not in {"meeting", "note"}:
            raise ValueError("That meeting isn’t in History any more")
        runner = self._runner()
        if runner["state"] != answerers.READY:
            refuse(runner)
        with self._lock:
            self._wanted[transcript_id] = template
            if not self.busy or self._stop.is_set():  # the last one was given up, and is ending
                self._stop = threading.Event()
                self._now = {"phase": "look"}
                self._thread = threading.Thread(
                    target=self._run, args=(self._stop,), name="talkies-notes-here", daemon=True
                )
                self._thread.start()
        return self.view()

    def stop(self) -> dict[str, Any]:
        """Given up. What was downloaded stays with Ollama, which goes on from there."""

        with self._lock:
            self._stop.set()
            self._wanted.clear()
            self._now = {"phase": ""}
            sock = self._sock
        if sock is not None:  # it is waiting for Ollama's next word
            _hang_up(sock)
        return self.view()

    def _say(self, stop: threading.Event, phase: str, **more: Any) -> None:
        with self._lock:
            if stop.is_set():
                raise Stopped
            self._now = {"phase": phase, **more}

    def _run(self, stop: threading.Event) -> None:
        try:
            made = self._until_ready(stop)
            self._say(stop, "write")
            self._write(made)
            self._say(stop, "done")
        except Stopped:
            pass
        except Exception as exc:  # noqa: BLE001 - whatever it was, the page says so
            if stop.is_set():
                return
            LOG.warning("No model to write notes here yet: %s", exc)
            with self._lock:
                self._now = {"phase": "failed", "error": str(exc)}

    def _until_ready(self, stop: threading.Event) -> str:
        """Wait until something here can write, doing what can be done. The model's name when
        Talkies had it fetched, "" when there was one already."""

        opened, started = False, 0.0
        while not stop.is_set():
            runner = self._runner()
            state, name = runner["state"], runner["name"]
            if state == answerers.READY:
                asked = self.service.config.behavior.notes_model
                has = str(runner.get("model") or "")
                # The one Settings names was taken off this computer: another that is here.
                return has if asked and has and not writeup.same_model(asked, has) else ""
            if state == answerers.NO_MODEL and runner["id"] == OLLAMA.id:
                return self._fetch(stop)
            if state == answerers.STOPPED and runner["do"] == answerers.OPEN:
                if not started:
                    refuse(runner)
                    self._say(stop, "start", name=name)
                    say = answerers.start(runner["id"])
                    self._say(stop, "start", name=name, say=say)
                    started = time.monotonic()
                elif time.monotonic() - started > SLOW_START:
                    self._say(stop, "start", name=name, say=f"{name} doesn’t answer yet. Open it")
            elif state == answerers.STOPPED:
                self._say(stop, "run", name=name, run=runner["run"])
            else:  # not here, or LM Studio with nothing in it
                phase = "install" if state == answerers.ABSENT else "model"
                if not opened:
                    self._say(stop, phase, name=name)
                    answerers.get(runner["id"])
                    opened = True
            stop.wait(LOOK_EVERY)
        raise Stopped

    def _fetch(self, stop: threading.Event) -> str:
        model = self.model
        free = shutil.disk_usage(Path.home()).free
        if free < model.size + SPARE:
            raise ValueError(
                f"{model.name} needs {model.size / 1e9:.1f} GB of disk, and some to spare. "
                f"{free / 1e9:.1f} GB is free"
            )
        began = time.monotonic()
        parts: dict[str, list[int]] = {}  # digest -> bytes here at first, here now, and in all
        self._say(stop, "fetch", done=0, total=model.size)
        mine: list[socket.socket] = []

        def opened(sock: socket.socket) -> None:
            mine.append(sock)
            self._opened(sock)

        try:
            for said in _lines(model.id, opened):
                if said.get("error"):
                    raise OSError(f"Ollama couldn’t download it: {said['error']}")
                if said.get("digest") and said.get("total"):
                    here = int(said.get("completed") or 0)
                    # Some may be here from a time before: how fast it goes is of what came since.
                    part = parts.setdefault(said["digest"], [here, here, 0])
                    part[1:] = here, int(said["total"])
                    done = sum(now for _first, now, _whole in parts.values())
                    total = max(sum(whole for _first, _now, whole in parts.values()), done)
                    came = done - sum(first for first, _now, _whole in parts.values())
                    took = time.monotonic() - began
                    left = round((total - done) * took / came) if came and took > 3 else None
                    self._say(stop, "fetch", done=done, total=total, left=left)
                if said.get("status") == "success":
                    break
            else:
                raise OSError("Ollama stopped before the model was here")
        except (OSError, ValueError, http.client.HTTPException) as exc:
            if stop.is_set():
                raise Stopped from exc
            if outbound.never():  # turned on while it was coming
                raise outbound.Blocked(outbound.refusal(outbound.FETCHED)) from exc
            raise
        finally:
            if mine and self._sock is mine[0]:  # not the next one's, after this was given up
                self._sock = None
        self._say(stop, "fetch", done=1, total=1, left=0)
        return _with_room(model.id)

    def _opened(self, sock: socket.socket) -> None:
        self._sock = sock

    def _write(self, made: str) -> None:
        """Who writes from now on, where that has to change, and then the notes asked for."""

        service, behavior = self.service, self.service.config.behavior
        if behavior.notes_provider != "local":
            service.set_option("notes_provider", "local")
        if behavior.notes_model_url and not answerers._answers(behavior.notes_model_url):
            service.set_option("notes_model_url", "")  # whichever does answer
        if made:
            service.set_option("notes_model", made)
        with self._lock:
            wanted, self._wanted = self._wanted, {}
        failed: list[Exception] = []
        for transcript_id, template in wanted.items():
            try:
                service.write_up_meeting(transcript_id=transcript_id, template=template)
            except Exception as exc:  # noqa: BLE001 - deleted meanwhile, say: the others are written
                LOG.warning("Couldn't begin the notes of #%s: %s", transcript_id, exc)
                failed.append(exc)
        if failed and len(failed) == len(wanted):
            raise failed[0]


def refuse(runner: dict[str, Any]) -> None:
    """Say so before anything is opened, started or fetched, while nothing may be."""

    if outbound.never():
        what = {answerers.ABSENT: "opened", answerers.STOPPED: "started"}
        raise outbound.Blocked(
            f"Not {what.get(runner['state'], 'downloaded')}: {outbound.switch()}"
        )


def _view(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    return service.notes_here.view(look=request["command"] == "notes_here_look")


def _begin(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    if request.get("stop") is True:
        return service.notes_here.stop()
    template = str(request.get("template") or writeup.DEFAULT_TEMPLATE)
    return service.notes_here.begin(int(request.get("transcript_id") or 0), template)


READS = {
    # How far it is; and that with what this computer has now, for the sheet.
    "/api/notes-here": "notes_here",
    "/api/notes-here/look": "notes_here_look",
}
WRITES = {
    # {"transcript_id", "template"}: get what is missing and write them; {"stop": true}: don't.
    "/api/notes-here": ("notes_here_begin", ("transcript_id", "template", "stop")),
}
COMMANDS = {"notes_here": _view, "notes_here_look": _view, "notes_here_begin": _begin}
