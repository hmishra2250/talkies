from __future__ import annotations

import atexit
import json
import logging
import math
import multiprocessing
import os
import queue
import subprocess
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from itertools import pairwise
from multiprocessing.process import BaseProcess
from typing import Any

from . import reader_card, second_pill

LOG = logging.getLogger(__name__)

ActionCallback = Callable[[str], None]
OverlayState = dict[str, Any] | str

_STOP = "__talkies_overlay_stop__"
_DEFAULT_READY_MS = 1400
_current_overlay: OverlayHandle | None = None
_current_lock = threading.Lock()


def start_overlay(callback: ActionCallback) -> OverlayHandle:
    """Start the optional desktop overlay and return its process handle.

    The UI runs in a child process so Tkinter owns its own main thread. The daemon can safely call
    publish() from any thread, and user actions are delivered to callback on a small reader thread.
    """

    global _current_overlay
    with _current_lock:
        if _current_overlay and _current_overlay.running:
            return _current_overlay
        handle = _create_overlay(callback)
        _current_overlay = handle
        atexit.register(handle.stop)
        return handle


def publish(state: OverlayState) -> None:
    """Publish state to the active overlay, if it is running."""

    with _current_lock:
        handle = _current_overlay
    if handle:
        handle.publish(state)


def reset_pill_position() -> None:
    """Forget where the pill was dragged to, and move a pill that is up back to its place."""

    reset_pill_spots()
    publish({"kind": PILL_RESET_KIND})


def overlay_running() -> bool:
    """Whether a pill is up to show a level to."""

    with _current_lock:
        handle = _current_overlay
    return bool(handle and handle.running)


def pill_kind() -> str:
    """The kind of state on the pill now; "" when it has hidden, or there is no pill. Takes no
    lock: the Mac's event tap may ask (questions.Questions.up)."""

    handle = _current_overlay
    state = handle.shown if handle else None
    if state is None or state["status"] == "hidden":
        return ""
    hides = state["auto_hide_ms"] / 1000
    return "" if hides and time.monotonic() - handle.shown_at >= hides else state["kind"]


LEVEL_KIND = "level"
# The microphone's peak in dBFS mapped to 0..1 for the pill: a quiet room (about -50 dBFS)
# reads as still and speech near the microphone (about -12 dBFS) fills the bars.
LEVEL_FLOOR_DB = -50.0
LEVEL_FULL_DB = -12.0


def mic_level(peak: float) -> float:
    """The pill's level, 0..1, for a microphone peak (0..1 of full scale)."""

    import math

    if peak <= 0:
        return 0.0
    db = 20 * math.log10(min(peak, 1.0))
    return max(0.0, min((db - LEVEL_FLOOR_DB) / (LEVEL_FULL_DB - LEVEL_FLOOR_DB), 1.0))


def level_update(item: Any) -> float | None:
    """The level carried by a queue item that is only a level, else None."""

    if isinstance(item, dict) and item.get("kind") == LEVEL_KIND:
        try:
            return max(0.0, min(float(item.get("level") or 0.0), 1.0))
        except (TypeError, ValueError):
            return 0.0
    return None


def copies_update(item: Any) -> list[dict[str, Any]] | None:
    """The chips of what was copied while talking, carried by a queue item that is only those
    (maybe none), else None (while_talking.shown; Mac only)."""

    if isinstance(item, dict) and item.get("kind") == "copies":
        return [chip for chip in item.get("chips") or () if isinstance(chip, dict)]
    return None


RING_KIND = "ring"


def ring_update(item: Any) -> tuple[float | None, float] | None:
    """The ring round a hands-free pill's microphone, carried by a queue item that is only that:
    the seconds it has left (None: it is full again) and those it takes to empty (stopping.py)."""

    if not isinstance(item, dict) or item.get("kind") != RING_KIND:
        return None
    try:
        left, of = item.get("left"), max(0.1, float(item.get("of") or 1.0))
        return (None if left is None else max(0.0, min(float(left), of))), of
    except (TypeError, ValueError):
        return None, 1.0


class Ring:
    """How full that ring is, from one frame to the next: it empties by the clock, and fills at
    once (REFILL seconds, so that the eye sees it happen)."""

    REFILL = 0.12

    def __init__(self) -> None:
        self.full()

    def full(self) -> None:
        self._from, self._at, self._of = 1.0, float("-inf"), 0.0  # _of: 0 while it fills

    def take(self, update: tuple[float | None, float], now: float) -> None:
        left, of = update
        if left is None:
            self._from, self._at, self._of = self.share(now), now, 0.0
        else:
            self._from, self._at, self._of = left / of, now, of

    def share(self, now: float) -> float:
        """How much of the ring is there, 0 to 1."""

        passed = now - self._at
        if self._of:
            return max(0.0, self._from - passed / self._of)
        return min(1.0, self._from + passed / self.REFILL)


PARTIAL_KIND = "partial"
# The words as you speak (Settings, "Shows words as you speak"): the pill shows at most the
# last few, one line, cut from the left, so the newest word is always in view.
PARTIAL_WORDS = 8
ELLIPSIS = "…"


def partial_tail(text: str, words: int = PARTIAL_WORDS) -> str:
    """The last ``words`` words of ``text``, after an ellipsis when some were left out."""

    parts = str(text or "").split()
    if len(parts) <= words:
        return " ".join(parts)
    return ELLIPSIS + " ".join(parts[-words:])


def partial_update(item: Any) -> str | None:
    """The words carried by a queue item that is only words so far (maybe ""), else None."""

    if isinstance(item, dict) and item.get("kind") == PARTIAL_KIND:
        return partial_tail(str(item.get("text") or ""))
    return None


def take_pill_updates(
    items: list[Any], current: dict[str, Any], clock_base: float, words: dict[str, Any]
) -> tuple[dict[str, Any] | None, bool]:
    """Apply what one poll of the Linux pill's queue drained, in the order it came.

    Returns the newest state (normalised; None when there was none) and whether the words so
    far changed. A result, or the next recording, clears the words when it is taken, so the
    first words of that recording drained with it stay.
    """

    latest: dict[str, Any] | None = None
    shown_start = clock_base
    changed = False
    for item in items:
        if reader_card.word_update(item) is not None or ring_update(item) is not None:
            continue
        said = partial_update(item)
        if said is not None:
            # Only for a listening pill: none is sent after the key is let go, and a late one
            # must not bring back the words over the result.
            if (latest if latest is not None else current).get("kind") in LIVE_KINDS:
                words["text"], changed = said, True
            continue
        state = _normalise_state(item)
        started = state["started_at"]
        new_recording = started > 0 and bool(latest or current) and started != shown_start
        if state["kind"] not in LIVE_KINDS or new_recording:
            # The final text, or the next recording, replaces the words so far.
            words.update(text="", floor=0)
        if state["kind"] in LIVE_KINDS and started > 0:
            shown_start = started
        latest = state
    return latest, changed


def fit_from_left(text: str, max_width: float, measure: Callable[[str], float]) -> str:
    """``text`` cut from the left, after an ellipsis, until ``measure`` says it fits."""

    if not text or measure(text) <= max_width:
        return text
    body = text.removeprefix(ELLIPSIS)
    while body:
        # Whole words while there are several, so a word isn't cut in half needlessly.
        space = body.find(" ")
        body = body[space + 1 :] if 0 <= space < len(body) - 1 else body[1:]
        if measure(ELLIPSIS + body) <= max_width:
            return ELLIPSIS + body
    return ELLIPSIS


def stop_overlay() -> None:
    """Stop the active overlay, if one exists."""

    global _current_overlay
    with _current_lock:
        handle = _current_overlay
        _current_overlay = None
    if handle:
        handle.stop()


@dataclass(slots=True)
class OverlayHandle:
    state_queue: Any
    action_queue: Any
    process: BaseProcess | None
    reader_thread: threading.Thread | None
    callback: ActionCallback
    _closed: bool = False
    shown: dict[str, Any] | None = None  # the last state sent to the pill, and when
    shown_at: float = 0.0

    @property
    def running(self) -> bool:
        return bool(self.process and self.process.is_alive() and not self._closed)

    def publish(self, state: OverlayState) -> None:
        if self._closed:
            return
        try:
            # A level, or the words so far, is not a state: it goes as is, or it would become
            # a "Ready" pill that replaced "Listening" a dozen times a second.
            passes = (
                level_update(state) is not None
                or partial_update(state) is not None
                or copies_update(state) is not None
                or ring_update(state) is not None
                or pill_reset_update(state)
                or reader_card.word_update(state) is not None
            )
            item = state if passes else _normalise_state(state)
            self.state_queue.put(item, block=False)
            if not passes:
                self.shown, self.shown_at = item, time.monotonic()
        except Exception:
            LOG.debug("Could not publish overlay state", exc_info=True)

    def stop(self) -> None:
        if self._closed:
            return
        self._closed = True
        for target in (self.state_queue, self.action_queue):
            with suppress(Exception):
                target.put(_STOP, block=False)
        if self.process:
            self.process.join(timeout=0.5)
            if self.process.is_alive():
                self.process.terminate()
                self.process.join(timeout=0.5)


def service_gone() -> bool:
    """In the pill's process: whether the service it belongs to has ended without a word, by a
    crash. Its queue doesn't say so, as this process holds the queue's other end too, and
    "Listening" would stay on the screen beside the next service's pill."""

    service = multiprocessing.parent_process()
    return service is not None and os.getppid() != service.pid


def _spawn_overlay_process() -> tuple[Any, Any, BaseProcess]:
    context = multiprocessing.get_context("spawn")
    state_queue = context.Queue()
    action_queue = context.Queue()
    process = context.Process(
        target=_overlay_target(),
        args=(state_queue, action_queue),
        daemon=True,
    )
    process.start()
    return state_queue, action_queue, process


def _use_tk_pill(handle: OverlayHandle) -> None:
    """The GTK pill didn't start: the Tk pill takes over the same handle (its reader thread
    reads whichever action queue the handle has)."""

    if handle._closed:
        return
    try:
        state_queue, action_queue, process = _spawn_overlay_process()
    except Exception:
        LOG.info("Talkies overlay is unavailable", exc_info=True)
        handle.state_queue, handle.process = _NullQueue(), None
        return
    handle.state_queue, handle.action_queue, handle.process = state_queue, action_queue, process


def _create_overlay(callback: ActionCallback) -> OverlayHandle:
    from .platform import IS_MACOS

    if not IS_MACOS:
        # Returns at once: the GTK pill says whether it can draw on a thread of its own, so
        # a slow one never holds up the daemon's start, and the Tk pill steps in if it can't.
        handle = _start_gtk_pill(callback, fallback=_use_tk_pill)
        if handle is not None:
            return handle
    try:
        state_queue, action_queue, process = _spawn_overlay_process()
    except Exception:
        LOG.info("Talkies overlay is unavailable", exc_info=True)
        return OverlayHandle(
            state_queue=_NullQueue(),
            action_queue=_NullQueue(),
            process=None,
            reader_thread=None,
            callback=callback,
        )

    handle = OverlayHandle(
        state_queue=state_queue,
        action_queue=action_queue,
        process=process,
        reader_thread=None,
        callback=callback,
    )
    reader = threading.Thread(target=_read_actions, args=(handle,), daemon=True)
    handle.reader_thread = reader
    reader.start()
    return handle


# ---- the GNOME pill: GTK 3 under the system Python (gtk_pill.py), else the Tk pill ---------------

GTK_PILL_READY_SECONDS = 8.0
SYSTEM_PYTHON = "/usr/bin/python3"


def gtk_pill_command(env: dict[str, str]) -> list[str] | None:
    """How to start the GTK pill, or None for the Tk pill (TALKIES_PILL=tk, or no system
    Python). TALKIES_GNOME_PYTHON names another Python with PyGObject, as for the window."""

    if env.get("TALKIES_PILL", "").casefold() == "tk":
        return None
    python = env.get("TALKIES_GNOME_PYTHON") or SYSTEM_PYTHON
    if not os.path.exists(python):
        return None
    return [python, "-I", os.path.join(os.path.dirname(os.path.abspath(__file__)), "gtk_pill.py")]


class _PipeQueue:
    """The state queue's put(), as JSON lines on the GTK pill's standard input, written by a
    thread of its own so a publish never waits on the pill. A line is written whole or not at
    all; while the pill is behind, levels are the first to go."""

    LIMIT = 256

    def __init__(self, pipe: Any) -> None:
        self.pipe = pipe
        self.lines: queue.Queue = queue.Queue(maxsize=self.LIMIT)
        self.writer = threading.Thread(target=self._write, daemon=True)
        self.writer.start()

    def put(self, item: object, *, block: bool = True) -> None:
        if item == _STOP:
            with suppress(queue.Full):
                self.lines.put(None, timeout=0.5)  # closes the pipe once what is queued is sent
            return
        if level_update(item) is not None and self.lines.qsize() > self.LIMIT // 2:
            return  # behind: a level now is worth little
        line = (json.dumps(item, ensure_ascii=False, default=str) + "\n").encode()
        with suppress(queue.Full):
            self.lines.put_nowait(line)

    def _write(self) -> None:
        while True:
            line = self.lines.get()
            if line is None:
                break
            try:
                self.pipe.write(line)
                self.pipe.flush()
            except (OSError, ValueError):
                break
        with suppress(OSError, ValueError):
            self.pipe.close()


class _HelperProcess:
    """A subprocess.Popen with the multiprocessing.Process calls OverlayHandle makes."""

    def __init__(self, process: Any) -> None:
        self.process = process

    def is_alive(self) -> bool:
        return self.process.poll() is None

    def join(self, timeout: float | None = None) -> None:
        with suppress(subprocess.TimeoutExpired):
            self.process.wait(timeout)

    def terminate(self) -> None:
        """Stop it, killing it if it won't, and reap it: never a zombie or a stray pill."""

        with suppress(OSError):
            self.process.terminate()
        try:
            self.process.wait(1.0)
        except subprocess.TimeoutExpired:
            with suppress(OSError):
                self.process.kill()
            with suppress(subprocess.TimeoutExpired):
                self.process.wait(1.0)


def _first_line(stream: Any, timeout: float) -> bytes:
    found: list[bytes] = []
    reader = threading.Thread(target=lambda: found.append(stream.readline()), daemon=True)
    reader.start()
    reader.join(timeout)
    return found[0].strip() if found else b""


def _pump_actions(stream: Any, actions: queue.Queue) -> None:
    with suppress(OSError, ValueError):
        for line in stream:
            action = line.decode("utf-8", "replace").strip()
            if action:
                actions.put(action)
    actions.put(_STOP)  # the pill has gone


def _start_gtk_pill(
    callback: ActionCallback,
    *,
    env: dict[str, str] | None = None,
    popen: Callable[..., Any] = subprocess.Popen,
    timeout: float = GTK_PILL_READY_SECONDS,
    fallback: Callable[[OverlayHandle], None] | None = None,
) -> OverlayHandle | None:
    """Start the GTK pill. Without ``fallback`` it waits for "ready" and returns None if the
    pill can't draw. With one it returns the handle at once and calls ``fallback(handle)`` on a
    thread if the pill then doesn't say "ready" (what the daemon does)."""

    env = dict(os.environ if env is None else env)
    command = gtk_pill_command(env)
    if command is None:
        return None
    # On GNOME's Wayland session through Xwayland: an X11 window may place itself and stay on
    # top, which a Wayland one may not.
    env["GDK_BACKEND"] = "x11"
    try:
        process = popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env)
    except OSError:
        LOG.info("The GTK pill could not start", exc_info=True)
        return None
    actions: queue.Queue = queue.Queue()
    helper = _HelperProcess(process)
    handle = OverlayHandle(
        state_queue=_PipeQueue(process.stdin),
        action_queue=actions,
        process=helper,  # type: ignore[arg-type]
        reader_thread=None,
        callback=callback,
    )

    def handshake() -> bool:
        first = _first_line(process.stdout, timeout)
        if first == b"ready":
            pump = threading.Thread(target=_pump_actions, args=(process.stdout, actions))
            pump.daemon = True
            pump.start()
            return True
        LOG.info(
            "The GTK pill is unavailable (%s): using the Tk pill", first.decode() or "no answer"
        )
        helper.terminate()
        return False

    def start_reader() -> None:
        reader = threading.Thread(target=_read_actions, args=(handle,), daemon=True)
        handle.reader_thread = reader
        reader.start()

    if fallback is None:
        if not handshake():
            return None
        start_reader()
        return handle
    start_reader()

    def settle() -> None:
        if not handshake():
            fallback(handle)

    threading.Thread(target=settle, name="talkies-pill-start", daemon=True).start()
    return handle


def _overlay_target() -> Callable[[Any, Any], None]:
    from .platform import IS_MACOS

    if IS_MACOS:
        from .macos_overlay import run_overlay

        return run_overlay
    return _run_overlay


def _read_actions(handle: OverlayHandle) -> None:
    while not handle._closed:
        try:
            action = handle.action_queue.get(timeout=0.2)
        except queue.Empty:
            continue
        except (EOFError, OSError):
            return
        if action == _STOP:
            return
        try:
            handle.callback(str(action))
        except Exception:
            LOG.exception("Overlay action callback failed")


# The overlay state contract, shared by the Tk overlay (Linux) and the AppKit pill (macOS).
#
#   kind          live | handsfree | paused | work | done | quiet | error | info: what the pill
#                 looks like; held: a dictation not pasted, waiting for the user to say where;
#                 question: a coding agent's, drawn as a card in its place (question_card.py);
#                 recall: an earlier dictation, stepped back to, on another (stepback.py; Mac only);
#                 fixing | fixed | choose: correcting the last dictation (second_pill.py);
#                 reading: something read aloud, a player in its place (reader_card.py);
#                 agent: the coding agent the user has been taken to, and why it waits (agents.py)
#   status        the older coarse state (recording | transcribing | ready | cancelled | hidden);
#                 "hidden" hides the overlay whatever the kind
#   message       the bold label ("Listening", "42 words", "Didn't catch that")
#   detail        muted meta text ("→ Mail"); live kinds show their own m:ss clock instead
#   action        "" or a daemon command sent back verbatim when the button is pressed
#   second_action another command, offered beside it ("" for none; only a held, a paused or a
#                 fixed pill has one)
#   side          "" | pause | resume: a second, round button before the first, sent back the same
#                 way (what records without a key held can be paused)
#   show_cancel   True iff action is cancel or stop (kept for older renderers)
#   auto_hide_ms  hide after this long; 0 keeps the overlay up until the next state
#   started_at    epoch seconds when the recording began (live kinds), else 0.0
#   key           the shortcut that does what the button does (paused only, where there is one)
#   ring          whether it ends by itself, which a ring round the microphone shows (handsfree)
#   next          the cue after the present one, which is the message (handsfree; cues.py)
#   target        the app the words will go to: its name, its icon's file, and a note where there
#                 is one (live kinds; whereto.py)
#   hint          how to answer (question only); its message is the question, its detail who asks
#   options       what it can be answered with, up to four, numbered (question only, where given)
KINDS = (
    "live",
    "handsfree",
    "paused",
    "work",
    "done",
    "quiet",
    "error",
    "info",
    "held",
    "question",
    "recall",
    *second_pill.KINDS,
    reader_card.KIND,
    "agent",
)
ACTIONS = (
    "",
    "cancel",
    "stop",
    "undo_paste",
    "open_permissions",
    "record_meeting",
    "join_meeting",
    "paste_here",
    "paste_back",
    "always_record",
    "decline_question",
    "use_builtin_mic",
    "resume",
    "bring_back",
    "use_return",
    "look_over",
    *second_pill.ACTIONS,
    *reader_card.ACTIONS,
)
SIDES = ("", "pause", "resume")
LIVE_KINDS = frozenset({"live", "handsfree"})

_KIND_ALIASES = {"err": "error", "hands_free": "handsfree", "hands-free": "handsfree"}
_STATUS_KINDS = {
    "recording": "live",
    "transcribing": "work",
    "ready": "info",
    "cancelled": "quiet",
    "hidden": "quiet",
}
_KIND_STATUSES = {
    "live": "recording",
    "handsfree": "recording",
    "paused": "recording",
    "work": "transcribing",
    "done": "ready",
    "quiet": "cancelled",
    "error": "ready",
    "info": "ready",
    "held": "ready",
    "question": "ready",
    "recall": "ready",
    **second_pill.STATUSES,
    reader_card.KIND: "ready",
    "agent": "ready",
}
_KIND_MESSAGES = {
    "live": "Listening",
    "handsfree": "Hands-free",
    "paused": "Paused",
    "work": "Transcribing",
    "done": "Done",
    "quiet": "Cancelled",
    "error": "Something went wrong",
    "info": "Ready",
    "held": "Not pasted",
    "question": "An assistant asks",
    "recall": "An earlier dictation",
    **second_pill.MESSAGES,
    reader_card.KIND: "Reading aloud",
    "agent": "An agent waits",
}
_KIND_ACTIONS = {
    "live": "cancel",
    "handsfree": "stop",
    "held": "paste_here",
    "paused": "stop",
    "question": "decline_question",
}
_KIND_AUTO_HIDE_MS = {
    "done": 1500,
    "quiet": _DEFAULT_READY_MS,
    "info": _DEFAULT_READY_MS,
    "error": 6000,
    "held": 60_000,
    **second_pill.AUTO_HIDE_MS,
}


def _normalise_state(state: OverlayState) -> dict[str, Any]:
    if isinstance(state, str):
        state = {"status": state}
    raw_kind = str(state.get("kind") or "").casefold()
    raw_kind = _KIND_ALIASES.get(raw_kind, raw_kind)
    raw_status = str(state.get("status") or "").casefold()
    kind = raw_kind if raw_kind in KINDS else _STATUS_KINDS.get(raw_status or "ready", "info")
    status = raw_status or _KIND_STATUSES[kind]
    hidden = status == "hidden"

    message = state.get("message")
    if message is None:
        legacy = bool(raw_status) and raw_kind not in KINDS
        message = _default_message(status) if legacy else _KIND_MESSAGES[kind]
    detail = state.get("detail")

    if hidden:
        action = ""
    elif "action" in state:
        action = str(state.get("action") or "")
        action = action if action in ACTIONS else ""
    elif "show_cancel" in state:
        # Older callers only said whether to offer a cancel button.
        action = (_KIND_ACTIONS.get(kind) or "cancel") if state["show_cancel"] else ""
    elif kind == "done":
        action = "undo_paste" if state.get("pasted") else ""
    else:
        action = _KIND_ACTIONS.get(kind, "")

    second = str(state.get("second_action") or "")
    offers = {"held", "paused", second_pill.FIXED}
    offered = kind in offers or (kind == "done" and second == "look_over")
    second = second if offered and action and second in ACTIONS else ""

    auto_hide = state.get("auto_hide_ms")
    if auto_hide is None:
        auto_hide = 0 if hidden else _KIND_AUTO_HIDE_MS.get(kind, 0)
    try:
        started_at = float(state.get("started_at") or 0.0)
    except (TypeError, ValueError):
        started_at = 0.0
    side = str(state.get("side") or "")
    if hidden or side not in SIDES or kind not in {"handsfree", "paused"}:
        side = ""

    return {
        "kind": kind,
        "status": status,
        "message": "" if hidden else str(message),
        "detail": str(detail) if detail is not None else "",
        "action": action,
        "second_action": second,
        "side": side,
        "show_cancel": action in {"cancel", "stop"},
        "auto_hide_ms": max(0, int(auto_hide)),
        "started_at": started_at if kind in LIVE_KINDS else 0.0,
        **({"hint": str(state.get("hint") or "")} if kind == "question" else {}),
        **(
            {"options": [str(option) for option in state["options"]]}
            if kind == "question" and state.get("options")
            else {}
        ),
        **({"ring": True} if kind == "handsfree" and state.get("ring") else {}),
        **({"next": str(state["next"])} if kind == "handsfree" and "next" in state else {}),
        **_target(state, kind),
        **({"key": str(state["key"])} if kind == "paused" and state.get("key") else {}),
        **second_pill.kept(state, kind),
        **reader_card.kept(state, kind),
    }


def _target(state: dict[str, Any], kind: str) -> dict[str, Any]:
    found = state.get("target")
    if kind not in LIVE_KINDS or not isinstance(found, dict):
        return {}
    return {"target": {key: str(found.get(key) or "") for key in ("name", "icon", "note")}}


def _default_message(status: str) -> str:
    return {
        "recording": "Listening",
        "transcribing": "Transcribing",
        "ready": "Ready",
        "cancelled": "Cancelled",
        "hidden": "",
    }.get(status, status.capitalize())


# ---- the pill's content (docs/design-system/v2/index.html, "The pill") -------------------------
#
# What the pill shows for a normalised state, kept free of any toolkit so it is tested on every
# host. The pill is symbols first: Listening is a microphone and bars, Working three dots, Pasted
# a check with where the words went, Copied a clipboard, an error a coral dot and plain words.
# Text appears only when it says something the symbol cannot ("Voice note", "Zoom call").

PILL_SHAPES = (
    *("listening", "working", "pasted", "copied", "check", "error", "plain", "held"),
    "resting",  # paused: the bars lie flat, and grey
)
# How the pill's one control is drawn: a round stop button, a quiet key hint (⌘Z), a small
# capsule with a word in it, or nothing.
PILL_CONTROLS = ("", "stop", "hint", "chip")
PILL_MAX_WIDTH = 200  # results are at most this wide; listening and working are far narrower
PILL_WORDS_MAX_WIDTH = 320  # listening with the words so far: about eight words fit
PILL_HELD_MAX_WIDTH = 460  # a held dictation's first words, why it is held, and two buttons
_PILL_DEFAULT_TEXT = {"live": "Listening", "handsfree": "Hands-free", "work": "Transcribing"}
_PILL_SPOKEN = {"live": "Listening", "handsfree": "Listening hands-free", "work": "Working"}
# Plain misses read as errors in the spec ("Didn't catch that": a coral dot and plain words).
_PILL_MISSES = (
    *("didn’t catch that", "didn't catch that", "didn’t hear anything"),
    "microphone is silent",
)
_PILL_CONTROL_TEXT = {
    "undo_paste": "⌘Z",
    "open_permissions": "Open",
    "record_meeting": "Record",
    "join_meeting": "Join",
    "always_record": "Always",
    "cancel": "Cancel",
    "paste_here": "Paste here",
    "paste_back": "Go back and paste",
    "decline_question": "Decline",
    "use_builtin_mic": "Built-in",
    "resume": "Go on",
    "bring_back": "Undo",
    "use_return": "Turn on",
    "look_over": "Look it over",
}
_PILL_SECOND_TEXT = {**_PILL_CONTROL_TEXT, "stop": "Finish"}
_PILL_CONTROL_NAMES = {
    "stop": "Stop",
    "pause": "Pause",
    "resume": "Resume",
    "cancel": "Cancel",
    "undo_paste": "Undo paste",
    "open_permissions": "Open System Settings",
    "record_meeting": "Record this meeting",
    "join_meeting": "Join and record this meeting",
    "paste_here": "Paste here",
    "paste_back": "Go back and paste",
    "always_record": "Always record these calls",
    "decline_question": "Decline to answer",
    "use_builtin_mic": "Use the built-in microphone",
    "bring_back": "Undo cancelling: paste it",
    "use_return": "Turn on: Return finishes and sends",
    "look_over": "Look it over",
}


@dataclass(frozen=True, slots=True)
class PillContent:
    shape: str  # one of PILL_SHAPES: the symbol at the left
    text: str  # the label; "" for a symbol-only pill
    detail: str  # quieter text after the label, dropped first when the pill runs out of room
    clock: bool  # show the recording's m:ss after the bars
    action: str  # what a click on the control sends back ("" for none)
    control: str  # one of PILL_CONTROLS
    control_text: str  # the chip's or hint's word
    control_name: str  # the control's accessible name
    spoken: str  # said once by VoiceOver when the pill changes
    auto_hide_ms: int
    partial: bool = False  # the text is the words so far: cut from the left, not the right
    second: str = ""  # a held pill's other command, in a chip of its own after the first
    second_text: str = ""
    max_width: int = PILL_MAX_WIDTH
    side: str = ""  # one of SIDES: the round button before the stop button
    side_name: str = ""  # its accessible name
    control_key: str = ""  # the chip's shortcut, written after its word
    glyph: str = ""  # "pencil" in place of the microphone (second_pill.py)
    struck: int = 0  # how many of the text's first characters are struck through
    ring: bool = False  # round the microphone: it ends by itself (Ring)
    cued: bool = False  # the text is a cue to speak to, and the detail the one after it
    target: str = ""  # the file of the icon of the app the words will go to
    target_name: str = ""  # and what it is called, for who can't see it
    target_note: str = ""  # what is to be known about that place: its icon is then faint

    @property
    def live(self) -> bool:
        return self.shape == "listening"


def live_words_label(state: dict[str, Any], partial: str) -> str:
    """The words so far, when they take the place of a listening pill's label, else "".

    Only plain listening: a voice note, a meeting or a warning ("Microphone is silent",
    "Stopping in 30 s") keeps its words, which matter more.
    """

    kind = state.get("kind")
    if not partial or kind not in LIVE_KINDS:
        return ""
    message = str(state.get("message") or "").strip()
    return partial if message == _PILL_DEFAULT_TEXT[kind] else ""


def pill_content(
    state: dict[str, Any], *, labels: bool = False, partial: str = ""
) -> PillContent | None:
    """What the pill shows for a normalised overlay state; None when it is hidden.

    ``labels`` is the spec's optional "With labels" variant: words beside the listening bars.
    ``partial`` is the words heard so far, shown beside the bars of a plain listening pill.
    """

    state = _normalise_state(state)
    if state["status"] == "hidden":
        return None
    if state["kind"] in second_pill.KINDS:
        return second_pill.content(state)
    if state["kind"] == reader_card.KIND:
        return reader_card.content(state)
    kind, message, detail = state["kind"], state["message"].strip(), state["detail"].strip()
    action = state["action"]
    text, shape, clock, words = message, "plain", False, ""
    held = kind == "held"
    if kind in LIVE_KINDS:
        shape = "listening"
        custom = message != _PILL_DEFAULT_TEXT[kind]
        # A voice note, a meeting or a warning keeps its words; plain dictation is symbols only.
        text = message if custom or labels else ""
        if labels and not custom:
            text = "Listening"
        cued = "next" in state  # one cue bright and the next one dim, in place of the clock
        clock = (kind == "handsfree" or custom) and not cued
        detail = state["next"] if cued else ""
        # Esc cancels a dictation and the talk key stops it; the pill only offers Stop when
        # there is no key held down to let go of (hands-free).
        action = "stop" if kind == "handsfree" else ""
        words = live_words_label(state, partial)
        if words:
            text = words
    elif kind == "work":
        shape = "working"
        text = "" if message == _PILL_DEFAULT_TEXT["work"] else message
        detail = ""
    elif kind == "done":
        if action == "undo_paste" or detail.startswith("→"):
            shape = "pasted"
            if not detail or detail.startswith("→"):
                app = detail.lstrip("→").strip()
                text = f"Pasted in {app}" if app else "Pasted"
                detail = ""
            else:
                # A note on the paste ("Rewritten for Slack", why it went in as spoken), not the
                # app it went to: only "→ App" names that. It is the label, as the Mac pill
                # shows ⌘Z where a detail would go.
                text, detail = detail, ""
        elif detail.casefold() == "copied":
            shape, text, detail = "copied", "Copied", ""
        elif message.casefold().startswith("copied") or message.casefold().endswith("copied"):
            shape = "copied"
        else:
            shape = "check"
    elif kind == "paused":
        shape = "resting"
    elif held or kind == "agent":
        shape = "held"  # words only, and why: cut to fit, where a detail would be dropped
    elif kind == "error" or message.casefold() in _PILL_MISSES:
        shape = "error"
        if kind != "error":
            detail = ""  # "Didn't catch that" says it all
    target = state.get("target", {})
    control = ""
    if action == "stop":
        control = "stop"
    elif action == "undo_paste":
        control = "hint"
    elif action:
        control = "chip"
    return PillContent(
        shape=shape,
        text=text,
        detail=detail,
        clock=clock,
        action=action,
        control=control,
        control_text=_PILL_CONTROL_TEXT.get(action, ""),
        control_name=_PILL_CONTROL_NAMES.get(action, ""),
        # The words so far change every second or so: VoiceOver hears "Listening", once.
        spoken=(
            f"Not pasted. {detail}. {message}"
            if held
            else f"{message}. {detail}"
            if kind == "agent"
            else _PILL_SPOKEN[kind]
            if words
            else text
        )
        or _PILL_SPOKEN.get(kind, ""),
        auto_hide_ms=state["auto_hide_ms"],
        partial=bool(words),
        second=state["second_action"],
        second_text=_PILL_SECOND_TEXT.get(state["second_action"], ""),
        max_width=PILL_HELD_MAX_WIDTH
        if held
        or kind == "agent"
        or state["second_action"]
        or action == "use_return"
        or "next" in state
        else PILL_WORDS_MAX_WIDTH
        if words or target.get("note")
        else PILL_MAX_WIDTH,
        side=state["side"],
        side_name=_PILL_CONTROL_NAMES.get(state["side"], ""),
        control_key=state.get("key", "") if control == "chip" else "",
        ring=bool(state.get("ring")),
        cued="next" in state,
        target=target.get("icon", ""),
        target_name=target.get("name", ""),
        target_note=target.get("note", ""),
    )


@dataclass(frozen=True, slots=True)
class PillRow:
    width: float
    xs: tuple[float, ...]  # each part's left edge, in the order given


# The pill's geometry, in points: 26 tall, 10 in from each end, 6 between parts, at least 44
# wide (Working). Its parts are centred when they need less than the minimum.
PILL_HEIGHT = 26.0
PILL_PAD = 10.0
PILL_GAP = 6.0
PILL_MIN_WIDTH = 44.0
PILL_STOP_OVERHANG = 5.0  # the stop button sits 5 pt closer to the end (CSS margin-right:-5px)


def pill_row(
    widths: list[float],
    *,
    tight_end: bool = False,
    tight_start: bool = False,
    pad: float = PILL_PAD,
    gap: float = PILL_GAP,
    min_width: float = PILL_MIN_WIDTH,
    overhang: float = PILL_STOP_OVERHANG,
) -> PillRow:
    """Lay parts of the given widths out left to right; ``tight_end`` for a stop button last,
    ``tight_start`` for the ring round the microphone, as large, first.

    The defaults are the Mac pill's points; the GNOME pill (linux_pill.py) passes its pixels.
    """

    content = sum(widths) + gap * max(0, len(widths) - 1)
    if tight_end:
        content -= overhang
    if tight_start:
        content -= overhang
    natural = pad * 2 + content
    width = max(min_width, natural)
    x = pad + (width - natural) / 2 - (overhang if tight_start else 0)
    xs = []
    for part in widths:
        xs.append(x)
        x += part + gap
    return PillRow(width=width, xs=tuple(xs))


PILL_DOCK_GAP = 10.0  # above the Dock


def pill_origin(
    visible: tuple[float, float, float, float],
    width: float,
    caret: tuple[float, float, float, float] | None,
) -> tuple[float, float]:
    """Where the pill goes on a screen, in bottom-left-origin points.

    ``visible`` is the screen's visible frame (x, y, w, h: the Dock and menu bar left out). The
    pill is always centred 10 pt above the Dock: one place to glance at, never by the camera.
    ``caret`` (the text caret's rectangle, or None) only picks the screen, elsewhere.
    """

    x, y, w, _h = visible
    return round(x + (w - width) / 2), round(y + PILL_DOCK_GAP)


# ---- where the pill goes once it has been moved -------------------------------------------------
#
# Both pills can be dragged anywhere on a screen (a press that moves a few pixels is a drag, so
# their buttons still click). Where one is dropped is remembered per screen, as the pill's centre
# in fractions of that screen's area, so it survives restarts and resolution changes. Double-
# clicking the pill, or Settings' Reset, forgets every spot. The same arithmetic serves X11
# (y counted down from the top) and AppKit (y counted up): it never mixes the two.

PILL_DRAG_THRESHOLD = 4  # pixels (points on the Mac) a press moves before it is a drag
PILL_POSITION_FILE = "pill-position"
PILL_RESET_KIND = "pill_reset"  # a queue item: forget the spots and go back to the default place

Area = tuple[float, float, float, float]  # x, y, width, height
Spot = tuple[float, float]  # the pill's centre, as fractions of an area's width and height


def pill_position_path() -> Any:
    from .config import state_dir

    return state_dir() / PILL_POSITION_FILE


def load_pill_spots(path: Any = None) -> dict[str, Spot]:
    """The remembered spots, by screen name; {} when there are none or the file is unreadable."""

    import json

    path = path or pill_position_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        screens = data.get("screens") if isinstance(data, dict) else None
    except (OSError, ValueError):
        return {}
    spots: dict[str, Spot] = {}
    for name, spot in (screens or {}).items() if isinstance(screens, dict) else ():
        try:
            fx, fy = float(spot["x"]), float(spot["y"])
        except (KeyError, TypeError, ValueError):
            continue
        if math.isfinite(fx) and math.isfinite(fy):
            spots[str(name)] = (min(max(fx, 0.0), 1.0), min(max(fy, 0.0), 1.0))
    return spots


def save_pill_spot(screen: str, spot: Spot, path: Any = None) -> None:
    """Remember where the pill was dropped on a screen (never raises: it is only a preference)."""

    import json
    import os

    path = path or pill_position_path()
    spots = load_pill_spots(path)
    spots[screen] = spot
    data = {
        "screens": {name: {"x": round(x, 4), "y": round(y, 4)} for name, (x, y) in spots.items()}
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        partial = path.with_name(path.name + ".tmp")
        partial.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
        os.replace(partial, path)
    except OSError:
        LOG.debug("Could not remember where the pill was put", exc_info=True)


def reset_pill_spots(path: Any = None) -> bool:
    """Forget every remembered spot; True if there were any."""

    path = path or pill_position_path()
    try:
        path.unlink()
    except FileNotFoundError:
        return False
    except OSError:
        LOG.debug("Could not forget where the pill was put", exc_info=True)
        return False
    return True


def pill_reset_update(item: Any) -> bool:
    return isinstance(item, dict) and item.get("kind") == PILL_RESET_KIND


def clamp_origin(
    area: Area, origin: tuple[float, float], size: tuple[float, float]
) -> tuple[int, int]:
    """``origin`` moved the least needed for a pill of ``size`` to lie wholly inside ``area``."""

    ax, ay, aw, ah = area
    width, height = size
    x = min(max(origin[0], ax), ax + max(0.0, aw - width))
    y = min(max(origin[1], ay), ay + max(0.0, ah - height))
    return round(x), round(y)


def pill_spot(area: Area, origin: tuple[float, float], size: tuple[float, float]) -> Spot:
    """Where a pill at ``origin`` is, as its centre in fractions of ``area``."""

    ax, ay, aw, ah = area
    cx = origin[0] + size[0] / 2
    cy = origin[1] + size[1] / 2
    fx = (cx - ax) / aw if aw > 0 else 0.5
    fy = (cy - ay) / ah if ah > 0 else 0.5
    return min(max(fx, 0.0), 1.0), min(max(fy, 0.0), 1.0)


def spot_origin(area: Area, spot: Spot, size: tuple[float, float]) -> tuple[int, int]:
    """The origin of a pill of ``size`` centred on ``spot``, kept inside ``area``."""

    ax, ay, aw, ah = area
    cx, cy = ax + spot[0] * aw, ay + spot[1] * ah
    return clamp_origin(area, (cx - size[0] / 2, cy - size[1] / 2), size)


def is_drag(start: tuple[float, float], point: tuple[float, float]) -> bool:
    """Whether the pointer has moved far enough from where it was pressed to be a drag."""

    return max(abs(point[0] - start[0]), abs(point[1] - start[1])) >= PILL_DRAG_THRESHOLD


# Linux overlay: the GNOME on-screen display from docs/design-system (Linux tab), drawn with Tk.
# Anatomy, left to right, with one left edge for the label in every state:
#   [16 pad][20 indicator][12][label, takes the slack][12][84 level][12][meta][12][32 button][8 pad]
_OSD_HEIGHT = 48
_OSD_MIN_WIDTH = 252
_OSD_PAD_LEFT = 16
_OSD_PAD_RIGHT = 20
_OSD_PAD_RIGHT_BUTTON = 8
_OSD_GAP = 12
_OSD_INDICATOR = 20
_OSD_GLYPH = 18
_OSD_LEVEL_WIDTH = 84
_OSD_LEVEL_HEIGHT = 6
_OSD_BUTTON = 32
_OSD_BUTTON_PAD = 10
_OSD_BUTTON_GAP = 6  # between the pause button and the stop button
_OSD_TOP_GAP = 8  # below GNOME's top bar
_OSD_TOP_BAR = 32  # GNOME Shell's top bar (2.2 em of 11 pt Cantarell) when Mutter doesn't say
_OSD_WORDS_MAX = 300  # the words so far take at most this much of the label's room


Monitor = tuple[int, int, int, int]  # x, y, width, height on the X screen


def x_screens(run: Callable[..., Any] | None = None) -> list[tuple[str, Monitor]]:
    """The monitors making up the X screen, by name (``xrandr --listmonitors``); [] if unknown."""

    import re
    import subprocess

    run = run or subprocess.run
    try:
        output = run(["xrandr", "--listmonitors"], capture_output=True, text=True, timeout=2).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    found = []
    pattern = r"^\s*\d+:\s+\+?\*?(\S+)\s+(\d+)/\d+x(\d+)/\d+\+(-?\d+)\+(-?\d+)"
    for match in re.finditer(pattern, output or "", re.MULTILINE):
        name = match.group(1)
        width, height, x, y = (int(group) for group in match.groups()[1:])
        found.append((name, (x, y, width, height)))
    return found


def x_monitors(run: Callable[..., Any] | None = None) -> list[Monitor]:
    """The monitors making up the X screen (``xrandr --listmonitors``); empty if unknown."""

    return [area for _name, area in x_screens(run)]


def screen_at(
    point: tuple[float, float], screens: list[tuple[str, Monitor]], screen: tuple[int, int]
) -> tuple[str, Monitor]:
    """The named monitor ``point`` is on: else the first, or the whole X screen without xrandr."""

    px, py = point
    return next(
        (
            s
            for s in screens
            if s[1][0] <= px < s[1][0] + s[1][2] and s[1][1] <= py < s[1][1] + s[1][3]
        ),
        screens[0] if screens else ("", (0, 0, *screen)),
    )


def x_workareas(run: Callable[..., Any] | None = None) -> list[Monitor]:
    """Each monitor's work area on this desktop (Mutter's ``_GTK_WORKAREAS_D<n>``): the monitor
    less GNOME's top bar and any docks. ``_NET_WORKAREA`` is no use with several monitors: it
    is one rectangle for the whole X screen. [] when unknown (no xprop, or not Mutter)."""

    import re
    import subprocess

    run = run or subprocess.run

    def root(name: str) -> str:
        try:
            done = run(["xprop", "-root", name], capture_output=True, text=True, timeout=2)
        except (OSError, subprocess.SubprocessError):
            return ""
        return str(getattr(done, "stdout", "") or "")

    desktop = re.search(r"=\s*(\d+)", root("_NET_CURRENT_DESKTOP"))
    numbers = re.search(
        r"=\s*([-\d,\s]+)$", root(f"_GTK_WORKAREAS_D{desktop[1] if desktop else 0}")
    )
    if not numbers:
        return []
    values = [int(value) for value in numbers[1].replace(",", " ").split()]
    return [
        (values[i], values[i + 1], values[i + 2], values[i + 3])
        for i in range(0, len(values) - 3, 4)
        if values[i + 2] > 0 and values[i + 3] > 0
    ]


def work_area(monitor: Monitor, workareas: list[Monitor]) -> Monitor:
    """The part of a monitor windows may use: its work area, or without one the monitor less a
    top bar's height, which is where GNOME's is (on the primary monitor; on another the pill is
    only a little lower)."""

    mx, my, mw, mh = monitor
    best, overlap = None, 0
    for area in workareas:
        ax, ay, aw, ah = area
        width = min(mx + mw, ax + aw) - max(mx, ax)
        height = min(my + mh, ay + ah) - max(my, ay)
        if width > 0 and height > 0 and width * height > overlap:
            best, overlap = area, width * height
    if best is not None:
        ax, ay, aw, ah = best
        left, top = max(mx, ax), max(my, ay)
        return left, top, min(mx + mw, ax + aw) - left, min(my + mh, ay + ah) - top
    return mx, my + _OSD_TOP_BAR, mw, max(0, mh - _OSD_TOP_BAR)


def osd_origin(width: int, monitor: Monitor, work: Monitor) -> tuple[int, int]:
    """Where the Linux pill goes by default: centred on the monitor (under GNOME's clock), just
    below the top bar. Every pill goes there, a short dictation as well as an hour's meeting:
    one place to glance at, and clear of what is usually at the bottom of the screen, a call's
    controls (Zoom, Meet, Teams) and the box you are typing into in a chat."""

    left, _top, monitor_width, _height = monitor
    x = left + int((monitor_width - width) / 2)
    return clamp_origin(work, (x, work[1] + _OSD_TOP_GAP), (width, _OSD_HEIGHT))


_OSD_FRAME_MS = 40

# docs/design-system/v2, "The pill" (GNOME): a #1C2729 capsule with the Mac pill's rim, since GTK
# can't blur. The spec's capsule is 78% opaque; Tk can only fade a whole window, text included, so
# it is drawn opaque. The rgba colours are pre-blended onto it because Tk has no per-item alpha.
_OSD_BG = "#1c2729"
_OSD_EDGE = "#4e5658"  # white at 22 %: the rim
_OSD_TEXT = "#f4f2ee"  # the pill's dark-mode ink
_OSD_META = "#bebfbd"  # ink at 75 %
_OSD_MUTED = "#9ea19f"  # ink at 60 %
_OSD_MUTED_DIM = "#636a6a"
_OSD_TRACK = "#454e50"  # white at 18 %
_OSD_SPIN_TRACK = "#4e5658"  # white at 22 %
_OSD_BUTTON_BG = "#353d3e"  # rgba(127, 127, 127, .25), as the Mac pill's stop button
_OSD_BUTTON_HOVER = "#444a4b"  # the same at 40 %
_OSD_AQUA = "#85ced1"  # Aqua Splash: the microphone is live, nothing else
_OSD_OK = "#7fd6aa"  # the done check
_OSD_ERROR = "#e0574a"  # coral: the error dot

# The pill's type: Atkinson Hyperlegible Next at the Mac pill's weights, 600 for the label and 500
# for the clock and details. The bundled face (web/fonts) is a variable font, and Tk on X11 (Xft)
# can't pick an instance of one: asked for bold it smears the regular outline into a ghosted,
# doubled word. So the pill has two static cuts of it (assets/pill-fonts, OFL, no reserved name),
# each its own family, asked for at weight "normal". They are added to fontconfig for the
# overlay process only, so nothing is installed. Tk is never asked for bold from a variable face.
_PILL_FONT_DIR = ("assets", "pill-fonts")
_PILL_FACES = {
    "label": ("AtkinsonHyperlegibleNext-SemiBold.ttf", "Atkinson Hyperlegible Next SemiBold"),
    "quiet": ("AtkinsonHyperlegibleNext-Medium.ttf", "Atkinson Hyperlegible Next Medium"),
}
# Without those files: a system face, bold only where its bold is a real, static cut.
_PILL_FALLBACK_FAMILIES = ("Adwaita Sans", "Cantarell", "Inter", "Noto Sans", "DejaVu Sans")
_OSD_BUTTON_TEXT = {
    "undo_paste": "Undo",
    "open_permissions": "Open",
    "record_meeting": "Record",
    "join_meeting": "Join",
    "paste_here": "Paste here",  # the one of a held pill's two that this pill has room for
    "use_builtin_mic": "Built-in",
    "always_record": "Always",
    "bring_back": "Undo",
    "look_over": "Look it over",
}
# Width of the level bar over one second, as in the spec's @keyframes lvl.
_OSD_LEVEL_KEYFRAMES = ((0.0, 0.22), (0.35, 0.78), (0.6, 0.48), (0.8, 0.92), (1.0, 0.22))


@dataclass(frozen=True, slots=True)
class _OsdLayout:
    width: int
    indicator_x: int
    label_x: int
    level_x: int | None
    meta_right: int | None
    button_x: int | None
    button_width: int
    side_x: int | None = None  # the pause button, before the stop button


def _osd_layout(
    label_width: int, *, level: bool, meta_width: int, button_width: int, side: bool = False
) -> _OsdLayout:
    """Place the OSD parts. The label starts at the same x in every state."""

    label_x = _OSD_PAD_LEFT + _OSD_INDICATOR + _OSD_GAP
    tail = 0
    if level:
        tail += _OSD_GAP + _OSD_LEVEL_WIDTH
    if meta_width:
        tail += _OSD_GAP + meta_width
    if button_width:
        tail += _OSD_GAP + button_width
    if side:
        tail += _OSD_BUTTON_GAP + _OSD_BUTTON
    pad_right = _OSD_PAD_RIGHT_BUTTON if button_width else _OSD_PAD_RIGHT
    width = max(_OSD_MIN_WIDTH, label_x + label_width + tail + pad_right)
    # The label takes any slack (flex: 1 0 auto), so the rest sits against the right end.
    right = width - pad_right
    button_x = side_x = meta_right = level_x = None
    if button_width:
        button_x = right - button_width
        right = button_x - _OSD_GAP
    if side:
        side_x = right + _OSD_GAP - _OSD_BUTTON_GAP - _OSD_BUTTON
        right = side_x - _OSD_GAP
    if meta_width:
        meta_right = right
        right -= meta_width + _OSD_GAP
    if level:
        level_x = right - _OSD_LEVEL_WIDTH
    return _OsdLayout(
        width=width,
        indicator_x=_OSD_PAD_LEFT,
        label_x=label_x,
        level_x=level_x,
        meta_right=meta_right,
        button_x=button_x,
        button_width=button_width,
        side_x=side_x,
    )


def _capsule_insets(height: int) -> list[int]:
    """How far each pixel row of a capsule with fully rounded ends starts from the left."""

    radius = height / 2
    insets = []
    for row in range(height):
        dy = row + 0.5 - radius
        insets.append(round(radius - math.sqrt(max(0.0, radius * radius - dy * dy))))
    return insets


def _capsule_rects(width: int, height: int) -> list[tuple[int, int, int, int]]:
    """The capsule as (x, y, w, h) rectangles, rows with the same inset merged."""

    rects: list[tuple[int, int, int, int]] = []
    for row, inset in enumerate(_capsule_insets(height)):
        if rects and rects[-1][0] == inset and rects[-1][1] + rects[-1][3] == row:
            x, y, w, h = rects[-1]
            rects[-1] = (x, y, w, h + 1)
        else:
            rects.append((inset, row, max(0, width - 2 * inset), 1))
    return rects


def _capsule_ring(width: int, height: int) -> list[tuple[int, int, int, int]]:
    """The capsule's 1 px outline as (x, y, w, h) runs that exactly follow its shape."""

    insets = _capsule_insets(height)
    runs: list[tuple[int, int, int, int]] = []
    for row, inset in enumerate(insets):
        if row in (0, height - 1):
            runs.append((inset, row, max(0, width - 2 * inset), 1))
            continue
        # Rows near the top and bottom step in by several pixels; fill the step.
        outer = insets[row - 1] if row < height / 2 else insets[row + 1]
        run = max(1, outer - inset)
        runs.append((inset, row, run, 1))
        runs.append((width - inset - run, row, run, 1))
    return runs


def clock_text(seconds: float) -> str:
    """A recording's length as the pill shows it: 4:05, 75:12."""

    seconds = max(0, int(seconds))
    return f"{seconds // 60}:{seconds % 60:02d}"


def _osd_level(phase: float) -> float:
    """The level bar's fill (0..1) at a point in its one-second loop."""

    phase %= 1.0
    for (start, low), (end, high) in pairwise(_OSD_LEVEL_KEYFRAMES):
        if start <= phase <= end:
            t = (phase - start) / (end - start)
            t = t * t * (3 - 2 * t)  # ease-in-out between keyframes
            return low + (high - low) * t
    return _OSD_LEVEL_KEYFRAMES[0][1]


class _XShape:
    """Cut the overlay window to a capsule with the X11 SHAPE extension, through ctypes.

    Tk cannot make part of a window transparent on X11. libX11 and libXext ship with every
    X11 desktop that runs Tk; if either is missing the overlay stays a dark rectangle.
    """

    def __init__(self) -> None:
        import ctypes
        import ctypes.util

        def load(name: str) -> Any:
            path = ctypes.util.find_library(name) or f"lib{name}.so.6"
            return ctypes.CDLL(path)

        self._ctypes = ctypes
        self.x11 = load("X11")
        self.xext = load("Xext")
        self.x11.XOpenDisplay.restype = ctypes.c_void_p
        self.x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        self.x11.XFlush.argtypes = [ctypes.c_void_p]
        self.xext.XShapeQueryExtension.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_int),
        ]
        self.display = self.x11.XOpenDisplay(None)
        if not self.display:
            raise OSError("Cannot open the X display")
        event_base, error_base = ctypes.c_int(), ctypes.c_int()
        if not self.xext.XShapeQueryExtension(
            self.display, ctypes.byref(event_base), ctypes.byref(error_base)
        ):
            raise OSError("The X server has no SHAPE extension")

        class XRectangle(ctypes.Structure):
            _fields_ = [
                ("x", ctypes.c_short),
                ("y", ctypes.c_short),
                ("width", ctypes.c_ushort),
                ("height", ctypes.c_ushort),
            ]

        self.rectangle = XRectangle
        self.xext.XShapeCombineRectangles.argtypes = [
            ctypes.c_void_p,
            ctypes.c_ulong,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.POINTER(XRectangle),
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
        ]

        window = ctypes.c_ulong
        self.x11.XQueryTree.argtypes = [
            ctypes.c_void_p,
            window,
            ctypes.POINTER(window),
            ctypes.POINTER(window),
            ctypes.POINTER(ctypes.POINTER(window)),
            ctypes.POINTER(ctypes.c_uint),
        ]
        self.x11.XFree.argtypes = [ctypes.c_void_p]

    def _parent(self, window_id: int) -> int | None:
        ctypes = self._ctypes
        root, parent = ctypes.c_ulong(), ctypes.c_ulong()
        children, count = ctypes.POINTER(ctypes.c_ulong)(), ctypes.c_uint()
        if not self.x11.XQueryTree(
            self.display,
            window_id,
            ctypes.byref(root),
            ctypes.byref(parent),
            ctypes.byref(children),
            ctypes.byref(count),
        ):
            return None
        if children:
            self.x11.XFree(children)
        return parent.value if parent.value and parent.value != root.value else None

    def apply(self, window_id: int, width: int, height: int) -> None:
        """Shape the Tk toplevel and the wrapper window Tk puts around it on X11."""
        rects = _capsule_rects(width, height)
        array = (self.rectangle * len(rects))(*(self.rectangle(*rect) for rect in rects))
        shape_bounding, shape_set, unsorted = 0, 0, 0
        targets = [window_id]
        parent = self._parent(window_id)
        if parent is not None:
            targets.append(parent)
        for target in targets:
            self.xext.XShapeCombineRectangles(
                self.display, target, shape_bounding, 0, 0, array, len(rects), shape_set, unsorted
            )
        self.x11.XFlush(self.display)


def _pill_font_path(role: str) -> Any:
    from pathlib import Path

    return Path(__file__).resolve().parent.joinpath(*_PILL_FONT_DIR, _PILL_FACES[role][0])


def _register_bundled_fonts(loader: Callable[[str], Any] | None = None) -> set[str]:
    """Add the pill's static faces to fontconfig for this process; the roles that were added."""

    paths = {role: _pill_font_path(role) for role in _PILL_FACES}
    paths = {role: path for role, path in paths.items() if path.is_file()}
    if not paths:
        return set()
    try:
        import ctypes
        import ctypes.util

        if loader is None:
            name = ctypes.util.find_library("fontconfig") or "libfontconfig.so.1"
            loader = ctypes.CDLL
        else:
            name = "fontconfig"
        fontconfig = loader(name)
        fontconfig.FcConfigGetCurrent.restype = ctypes.c_void_p
        fontconfig.FcConfigAppFontAddFile.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        config = fontconfig.FcConfigGetCurrent()
        return {
            role
            for role, path in paths.items()
            if fontconfig.FcConfigAppFontAddFile(config, str(path).encode())
        }
    except Exception:
        LOG.debug("Could not add the pill's fonts to fontconfig", exc_info=True)
        return set()


def font_file_is_variable(path: Any) -> bool:
    """Whether a TrueType/OpenType file has variations (an fvar table). Unreadable files, and
    collections, count as variable: the caller then doesn't ask for bold."""

    import struct

    try:
        with open(path, "rb") as handle:
            header = handle.read(12)
            if len(header) < 12 or header[:4] == b"ttcf":
                return True
            (tables,) = struct.unpack(">H", header[4:6])
            records = handle.read(16 * tables)
    except OSError:
        return True
    return any(records[i : i + 4] == b"fvar" for i in range(0, len(records), 16))


def _static_bold(family: str, run: Callable[..., Any] | None = None) -> bool:
    """Whether fontconfig's bold for ``family`` is that family's own static bold cut."""

    import subprocess

    run = run or subprocess.run
    try:
        done = run(
            ["fc-match", "-f", "%{family[0]}\n%{file}", f"{family}:weight=bold"],
            capture_output=True,
            text=True,
            timeout=2,
        )
        matched, path = (str(done.stdout or "").split("\n", 1) + [""])[:2]
    except (OSError, subprocess.SubprocessError, ValueError):
        return False
    return matched.strip().casefold() == family.casefold() and not font_file_is_variable(path)


@dataclass(frozen=True, slots=True)
class PillFont:
    family: str
    weight: str  # "normal" or "bold": Tk's two weights


def pill_fonts(
    registered: set[str],
    available: set[str],
    static_bold: Callable[[str], bool],
    default: str = "TkDefaultFont",
) -> dict[str, PillFont]:
    """The pill's fonts by role ("label", "quiet"): the bundled static cuts, else a system face.

    Bold is asked for only from a family whose bold is a real static cut (``static_bold``); a
    variable face, or one without a bold, is used at its regular weight rather than smeared.
    """

    fallback = next((f for f in _PILL_FALLBACK_FAMILIES if f in available), default)
    fonts = {}
    for role in _PILL_FACES:
        if role in registered:
            fonts[role] = PillFont(_PILL_FACES[role][1], "normal")
        elif role == "label":
            bold = next(
                (f for f in _PILL_FALLBACK_FAMILIES if f in available and static_bold(f)), None
            )
            fonts[role] = PillFont(bold, "bold") if bold else PillFont(fallback, "normal")
        else:
            fonts[role] = PillFont(fallback, "normal")
    return fonts


def _run_overlay(state_queue: Any, action_queue: Any) -> None:
    try:
        import tkinter as tk
        from tkinter import font
    except Exception:
        return
    from .question_card import card_content, tk_card

    registered = _register_bundled_fonts()  # before Tk lists the font families
    try:
        root = tk.Tk()
    except Exception:
        return
    root.withdraw()
    root.title("Talkies")

    window = tk.Toplevel(root)
    window.withdraw()
    window.overrideredirect(True)
    window.attributes("-topmost", True)
    with suppress(Exception):
        # Lets compositors treat it like other on-screen displays (no focus, no shadow).
        window.attributes("-type", "notification")
    window.configure(bg=_OSD_BG, takefocus=0)

    fonts = pill_fonts(
        registered,
        set(font.families(root)) if len(registered) < len(_PILL_FACES) else set(),
        _static_bold,
        str(font.nametofont("TkDefaultFont").actual("family")),
    )
    label_face, quiet_face = fonts["label"], fonts["quiet"]
    label_font = font.Font(root, family=label_face.family, size=-15, weight=label_face.weight)
    meta_font = font.Font(root, family=quiet_face.family, size=-15, weight=quiet_face.weight)
    button_font = font.Font(root, family=label_face.family, size=-14, weight=label_face.weight)

    canvas = tk.Canvas(
        window,
        width=_OSD_MIN_WIDTH,
        height=_OSD_HEIGHT,
        bg=_OSD_BG,
        highlightthickness=0,
        borderwidth=0,
        takefocus=0,
    )
    canvas.pack()

    seen_monitors: list[Any] = [-60.0, ([], [])]

    def current_screens() -> tuple[list[tuple[str, Monitor]], list[Monitor]]:
        # Asked again after a while: a monitor plugged in or out moves the pill with it.
        if time.monotonic() - seen_monitors[0] > 10:
            seen_monitors[:] = [time.monotonic(), (x_screens(), x_workareas())]
        return seen_monitors[1]

    def screen_under(point: tuple[float, float]) -> tuple[str, Monitor, Monitor]:
        """The monitor under a point: its name, its rectangle, and its work area."""

        screens, workareas = current_screens()
        size = (window.winfo_screenwidth(), window.winfo_screenheight())
        name, monitor = screen_at(point, screens, size)
        return name, monitor, work_area(monitor, workareas)

    # Map once off-screen so the X window exists before the first real state needs shaping.
    window.geometry("1x1+-10000+-10000")
    window.deiconify()
    window.update_idletasks()
    window.withdraw()
    shaper: _XShape | None
    try:
        shaper = _XShape()
    except Exception:
        LOG.debug("Overlay window shaping is unavailable", exc_info=True)
        shaper = None

    current: dict[str, Any] = {}
    clock_base = 0.0
    hide_after_id: str | None = None
    frame_after_id: str | None = None
    heard = {"level": 0.0, "at": 0.0}  # the last microphone level from the service, and when
    # The words heard so far in this dictation, and the widest their label has been: it only
    # grows while they come, so the pill doesn't twitch with each update.
    words: dict[str, Any] = {"text": "", "floor": 0}
    hovering = False
    mid = _OSD_HEIGHT / 2
    # Where the pill is while it is up: its screen, that screen's area, and its centre x and top.
    # It stays there between states (a meeting's pill doesn't follow the pointer about).
    placed: dict[str, Any] = {}
    # A press on the pill: where, where the window was, and whether it has become a drag.
    drag: dict[str, Any] = {"start": None, "origin": (0, 0), "moved": False, "button": ""}

    def glyph_point(ox: float, oy: float, x: float, y: float) -> tuple[float, float]:
        scale = _OSD_GLYPH / 16
        return ox + x * scale, oy + y * scale

    def draw_mic(ox: float, oy: float, colour: str, body: str) -> None:
        def p(x: float, y: float) -> tuple[float, float]:
            return glyph_point(ox, oy, x, y)

        canvas.create_oval(*p(5.5, 1.5), *p(10.5, 6.5), fill=body, outline="")
        canvas.create_oval(*p(5.5, 4.5), *p(10.5, 9.5), fill=body, outline="")
        canvas.create_rectangle(*p(5.5, 4), *p(10.5, 7), fill=body, outline="")
        canvas.create_arc(
            *p(3, 2.5), *p(13, 12.5), start=180, extent=180, style="arc", outline=colour, width=2
        )
        canvas.create_line(*p(8, 12.5), *p(8, 15.2), fill=colour, width=2)

    def draw_indicator(kind: str, x: int) -> None:
        ox = x + (_OSD_INDICATOR - _OSD_GLYPH) / 2
        oy = mid - _OSD_GLYPH / 2

        def p(gx: float, gy: float) -> tuple[float, float]:
            return glyph_point(ox, oy, gx, gy)

        if kind == "live":
            draw_mic(ox, oy, _OSD_AQUA, _OSD_AQUA)
        elif kind == "handsfree":
            canvas.create_rectangle(*p(3, 7), *p(13, 14.5), fill=_OSD_AQUA, outline="")
            canvas.create_arc(
                *p(5.2, 2.2),
                *p(10.8, 7.8),
                start=0,
                extent=180,
                style="arc",
                outline=_OSD_AQUA,
                width=2,
            )
            canvas.create_line(*p(5.2, 5), *p(5.2, 7.5), fill=_OSD_AQUA, width=2)
            canvas.create_line(*p(10.8, 5), *p(10.8, 7.5), fill=_OSD_AQUA, width=2)
        elif kind == "work":
            cx, cy, r = x + _OSD_INDICATOR / 2, mid, (_OSD_GLYPH - 2.5) / 2
            canvas.create_oval(cx - r, cy - r, cx + r, cy + r, outline=_OSD_SPIN_TRACK, width=2.5)
            canvas.create_arc(
                cx - r,
                cy - r,
                cx + r,
                cy + r,
                start=45,
                extent=90,
                style="arc",
                outline=_OSD_TEXT,
                width=2.5,
                tags=("spinner",),
            )
        elif kind == "done":
            canvas.create_line(
                *p(3.5, 8.4),
                *p(6.5, 11.4),
                *p(12.5, 4.9),
                fill=_OSD_OK,
                width=2.5,
                capstyle="round",
                joinstyle="round",
            )
        elif kind == "error":
            cx, cy, r = x + _OSD_INDICATOR / 2, mid, 4
            canvas.create_oval(cx - r, cy - r, cx + r, cy + r, fill=_OSD_ERROR, outline="")
        elif kind == "quiet":
            draw_mic(ox, oy, _OSD_MUTED, _OSD_MUTED_DIM)
            canvas.create_line(*p(2, 2), *p(14, 14), fill=_OSD_MUTED, width=2, capstyle="round")
        else:
            draw_mic(ox, oy, _OSD_MUTED, _OSD_MUTED)

    def draw_pill(x0: float, y0: float, x1: float, y1: float, **options: Any) -> None:
        radius = (y1 - y0) / 2
        canvas.create_oval(x0, y0, x0 + 2 * radius, y1, outline="", **options)
        canvas.create_oval(x1 - 2 * radius, y0, x1, y1, outline="", **options)
        if x1 - x0 > 2 * radius:
            canvas.create_rectangle(x0 + radius, y0, x1 - radius, y1, outline="", **options)

    def draw_button(action: str, x: int, width: int) -> None:
        # Each item says which button it is part of, for the pointer (button_at).
        tags = ("button", f"act:{action}")
        y0 = mid - _OSD_BUTTON / 2
        draw_pill(
            x, y0, x + width, y0 + _OSD_BUTTON, fill=_OSD_BUTTON_BG, tags=(*tags, f"face:{action}")
        )
        cx = x + width / 2
        if action == "cancel":
            for dx in (-1, 1):
                canvas.create_line(
                    cx - 5,
                    mid - 5 * dx,
                    cx + 5,
                    mid + 5 * dx,
                    fill=_OSD_TEXT,
                    width=2,
                    capstyle="round",
                    tags=tags,
                )
        elif action == "stop":
            canvas.create_rectangle(
                cx - 5, mid - 5, cx + 5, mid + 5, fill=_OSD_TEXT, outline="", tags=tags
            )
        elif action == "pause":
            for dx in (-4, 4):
                canvas.create_rectangle(
                    cx + dx - 1.5,
                    mid - 5,
                    cx + dx + 1.5,
                    mid + 5,
                    fill=_OSD_TEXT,
                    outline="",
                    tags=tags,
                )
        elif action == "resume":
            canvas.create_polygon(
                cx - 3, mid - 6, cx - 3, mid + 6, cx + 6, mid, fill=_OSD_TEXT, tags=tags
            )
        else:
            canvas.create_text(
                cx,
                mid,
                text=_OSD_BUTTON_TEXT.get(action, action),
                font=button_font,
                fill=_OSD_TEXT,
                tags=tags,
            )

    def button_width(action: str) -> int:
        if not action:
            return 0
        if action in {"cancel", "stop"}:
            return _OSD_BUTTON
        text = _OSD_BUTTON_TEXT.get(action, action)
        return max(_OSD_BUTTON, button_font.measure(text) + 2 * _OSD_BUTTON_PAD)

    def meta_text(state: dict[str, Any]) -> str:
        if "next" in state:
            return str(state["next"])  # the cue after this one, in place of the clock
        if state["kind"] in LIVE_KINDS:
            return clock_text(time.time() - clock_base)
        return str(state["detail"])

    def draw(state: dict[str, Any]) -> _OsdLayout:
        canvas.delete("all")
        kind = state["kind"]
        live = kind in LIVE_KINDS
        meta = meta_text(state)
        # Reserve room for a two-digit minute so the clock never pushes into the level bar.
        meta_width = (
            max(meta_font.measure(meta), meta_font.measure("00:00"))
            if live
            else (meta_font.measure(meta) if meta else 0)
        )
        action = state["action"]
        label = live_words_label(state, words["text"]) or state["message"]
        label_width = label_font.measure(label)
        if label != state["message"]:
            # The newest words stay in view: the line is cut from the left.
            label = fit_from_left(label, _OSD_WORDS_MAX, label_font.measure)
            label_width = max(label_font.measure(label), words["floor"])
            words["floor"] = label_width
        layout = _osd_layout(
            label_width,
            level=live,
            meta_width=meta_width,
            button_width=button_width(action),
            side=bool(state["side"]),
        )
        width = layout.width
        canvas.configure(width=width, height=_OSD_HEIGHT)
        if shaper is None:
            # Without window shaping, draw the capsule on a plain dark rectangle.
            canvas.configure(bg=_OSD_BG)
        for x, y, w, h in _capsule_ring(width, _OSD_HEIGHT):
            canvas.create_rectangle(x, y, x + w, y + h, fill=_OSD_EDGE, outline="", width=0)
        draw_indicator(kind, layout.indicator_x)
        canvas.create_text(
            layout.label_x, mid, anchor="w", text=label, font=label_font, fill=_OSD_TEXT
        )
        if layout.level_x is not None:
            x0, y = layout.level_x, mid
            half = _OSD_LEVEL_HEIGHT / 2
            canvas.create_line(
                x0 + half,
                y,
                x0 + _OSD_LEVEL_WIDTH - half,
                y,
                fill=_OSD_TRACK,
                width=_OSD_LEVEL_HEIGHT,
                capstyle="round",
            )
            canvas.create_line(
                x0 + half,
                y,
                x0 + half + 1,
                y,
                fill=_OSD_AQUA,
                width=_OSD_LEVEL_HEIGHT,
                capstyle="round",
                tags=("level",),
            )
        if layout.meta_right is not None:
            canvas.create_text(
                layout.meta_right,
                mid,
                anchor="e",
                text=meta,
                font=meta_font,
                fill=_OSD_META,
                tags=("meta",),
            )
        if layout.button_x is not None:
            draw_button(action, layout.button_x, layout.button_width)
        if layout.side_x is not None:
            draw_button(state["side"], layout.side_x, _OSD_BUTTON)
        return layout

    def animate() -> None:
        nonlocal frame_after_id
        frame_after_id = None
        if not current:
            return
        now = time.time()
        kind = current["kind"]
        if kind == "work":
            for item in canvas.find_withtag("spinner"):
                start = float(canvas.itemcget(item, "start"))
                canvas.itemconfigure(item, start=(start - 18) % 360)
        if kind in LIVE_KINDS:
            for item in canvas.find_withtag("level"):
                x0, y, _x1, _y = canvas.coords(item)
                span = _OSD_LEVEL_WIDTH - _OSD_LEVEL_HEIGHT
                # The microphone as measured, while it is reported; else a speech-like motion.
                live_level = heard["level"] if now - heard["at"] < 0.5 else _osd_level(now)
                canvas.coords(item, x0, y, x0 + max(1.0, span * live_level), y)
            if "next" not in current:
                canvas.itemconfigure("meta", text=clock_text(now - clock_base))
        if kind == "work" or kind in LIVE_KINDS:
            frame_after_id = root.after(_OSD_FRAME_MS, animate)

    def stop_animation() -> None:
        nonlocal frame_after_id
        if frame_after_id is not None:
            root.after_cancel(frame_after_id)
            frame_after_id = None

    def cancel_hide() -> None:
        nonlocal hide_after_id
        if hide_after_id is not None:
            root.after_cancel(hide_after_id)
            hide_after_id = None

    def hide() -> None:
        nonlocal hide_after_id
        hide_after_id = None
        stop_animation()
        current.clear()
        placed.clear()
        words.update(text="", floor=0)
        window.withdraw()

    def schedule_hide(delay_ms: int) -> None:
        nonlocal hide_after_id
        cancel_hide()
        if delay_ms > 0:
            hide_after_id = root.after(delay_ms, hide)

    # A coding agent's question is a card of its own, made for the first one.
    card: list[Any] = []

    def place_card(width: int, height: int) -> tuple[int, int]:
        name, monitor, area = screen_under(window.winfo_pointerxy())
        spot = load_pill_spots().get(name) if name else None
        if spot is not None:
            return spot_origin(area, spot, (width, height))
        return clamp_origin(area, osd_origin(width, monitor, area), (width, height))

    def show(state: dict[str, Any]) -> None:
        nonlocal clock_base
        question = card_content(state)
        if question is not None:
            cancel_hide()
            hide()
            if not card:
                card.extend(tk_card(root, fonts, place_card, action_queue.put))
            card[0](question)
            return
        if card:
            card[1]()
        if state["kind"] == "paused" and state["second_action"]:
            # This pill has no room for two words: the round buttons a voice note has.
            state = {**state, "action": "stop", "second_action": "", "side": "resume"}
        cancel_hide()
        stop_animation()
        if state["status"] == "hidden":
            hide()
            return
        was_live = current.get("kind") in LIVE_KINDS
        if state["kind"] in LIVE_KINDS:
            if state["started_at"] > 0:
                clock_base = state["started_at"]
            elif not was_live:
                clock_base = time.time()
        current.clear()
        current.update(state)
        layout = draw(state)
        x, y = place(layout.width)
        window.geometry(f"{layout.width}x{_OSD_HEIGHT}+{x}+{y}")
        window.update_idletasks()
        if shaper is not None:
            try:
                shaper.apply(int(window.wm_frame(), 16), layout.width, _OSD_HEIGHT)
            except Exception:
                LOG.debug("Could not shape the overlay window", exc_info=True)
        window.deiconify()
        window.lift()
        animate()
        if not hovering:
            schedule_hide(state["auto_hide_ms"])

    def place(width: int) -> tuple[int, int]:
        """Where a pill this wide goes: where it is if it is up, else where it was last put on
        the screen with the pointer, else the default place there."""

        size = (width, _OSD_HEIGHT)
        screens = current_screens()[0]
        if placed and screens and placed["name"] not in {name for name, _m in screens}:
            placed.clear()  # its monitor was unplugged: start again on one that is there
        if placed:
            origin = (placed["cx"] - width / 2, placed["y"])
            return clamp_origin(placed["area"], origin, size)
        name, monitor, area = screen_under(window.winfo_pointerxy())
        spot = load_pill_spots().get(name) if name else None
        if spot is not None:
            x, y = spot_origin(area, spot, size)
        else:
            x, y = osd_origin(width, monitor, area)
        placed.update(name=name, area=area, cx=x + width / 2, y=y)
        return x, y

    def button_at(event: Any) -> str:
        """The action of the button under the pointer, or ""."""

        for item in canvas.find_overlapping(event.x, event.y, event.x, event.y):
            for tag in canvas.gettags(item):
                if tag.startswith("act:"):
                    return tag.removeprefix("act:")
        return ""

    def press(event: Any) -> None:
        drag.update(
            start=(event.x_root, event.y_root),
            origin=(window.winfo_x(), window.winfo_y()),
            moved=False,
            # The action pressed, so a release after the state changed acts on nothing.
            button=button_at(event),
        )

    def move(event: Any) -> None:
        start = drag["start"]
        if start is None or not current:
            return
        point = (event.x_root, event.y_root)
        if not drag["moved"] and not is_drag(start, point):
            return
        drag["moved"] = True
        width = canvas.winfo_width()
        size = (width, _OSD_HEIGHT)
        name, _monitor, area = screen_under(point)
        origin = (drag["origin"][0] + point[0] - start[0], drag["origin"][1] + point[1] - start[1])
        x, y = clamp_origin(area, origin, size)
        placed.update(name=name, area=area, cx=x + width / 2, y=y)
        window.geometry(f"+{x}+{y}")

    def release(event: Any) -> None:
        start, moved, button = drag["start"], drag["moved"], drag["button"]
        drag.update(start=None, moved=False, button="")
        if start is None:
            return
        if moved:
            if placed.get("name"):
                width = canvas.winfo_width()
                origin = (placed["cx"] - width / 2, placed["y"])
                save_pill_spot(
                    placed["name"], pill_spot(placed["area"], origin, (width, _OSD_HEIGHT))
                )
            return
        if button and button == button_at(event):
            action_queue.put(button)

    def back_to_default() -> None:
        """Double-click, or Settings' Reset: the pill goes back to its own place."""

        placed.clear()
        if current:
            show(dict(current))

    def double_click(event: Any) -> None:
        if button_at(event):
            return
        reset_pill_spots()
        back_to_default()

    def hover_button(event: Any, over: bool) -> None:
        for name in {str(current.get("action") or ""), str(current.get("side") or "")} - {""}:
            on = over and name == button_at(event)
            canvas.itemconfigure(f"face:{name}", fill=_OSD_BUTTON_HOVER if on else _OSD_BUTTON_BG)

    def enter(_event: Any) -> None:
        nonlocal hovering
        hovering = True
        # Hold a finished state while the pointer is on it, so Undo stays reachable.
        cancel_hide()

    def leave(_event: Any) -> None:
        nonlocal hovering
        hovering = False
        if current and current.get("auto_hide_ms", 0) > 0:
            schedule_hide(1000)

    # A press that moves is a drag; one that doesn't is a click (the buttons act on release).
    canvas.bind("<ButtonPress-1>", press)
    canvas.bind("<B1-Motion>", move)
    canvas.bind("<ButtonRelease-1>", release)
    canvas.bind("<Double-Button-1>", double_click)
    canvas.tag_bind("button", "<Enter>", lambda e: hover_button(e, True), add="+")
    canvas.tag_bind("button", "<Leave>", lambda e: hover_button(e, False), add="+")
    canvas.tag_bind("button", "<Enter>", lambda _e: canvas.configure(cursor="hand2"), add="+")
    canvas.tag_bind("button", "<Leave>", lambda _e: canvas.configure(cursor=""), add="+")
    window.bind("<Enter>", enter)
    window.bind("<Leave>", leave)

    def poll() -> None:
        drained: list[Any] = []
        while True:
            try:
                item = state_queue.get_nowait()
            except queue.Empty:
                if service_gone():
                    root.destroy()
                    return
                break
            except (EOFError, OSError):
                root.destroy()
                return
            if item == _STOP:
                root.destroy()
                return
            level = level_update(item)
            if level is not None:
                heard["level"], heard["at"] = level, time.time()
                continue
            if pill_reset_update(item):
                back_to_default()
                continue
            drained.append(item)
        try:
            latest, words_changed = take_pill_updates(drained, current, clock_base, words)
            if latest is not None:
                show(latest)
            elif words_changed and current.get("kind") in LIVE_KINDS:
                show(dict(current))
        except Exception:
            LOG.exception("Could not draw the overlay")
        root.after(80, poll)

    root.after(80, poll)
    root.mainloop()


class _NullQueue:
    def put(self, _item: object, *, block: bool = True) -> None:
        return None
