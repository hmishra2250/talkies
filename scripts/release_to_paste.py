#!/usr/bin/env python3
"""How long from letting go of the talk key until the text is in the field.

    python scripts/release_to_paste.py speech.json --tree . --rounds 10
    python scripts/release_to_paste.py speech.json --tree before=../old --tree after=. --out r.json

Linux, X11. Each ``--tree`` (a checkout with its own .venv) runs its real daemon, on a screen
of its own (Xvfb), with sound of its own (a private PulseAudio with one silent output, whose
monitor is the microphone), its own D-Bus and an empty profile. Nothing here reaches the
desktop, the microphone, the speakers, the clipboard or the Talkies of whoever runs it. The
speech is played to that microphone at its natural speed; the talk key is pressed and let go
through XTEST, so xinput, the key listener, ffmpeg, the model, the cleanup, History, xclip and
xdotool all do what they do every day; the text is pasted into a window this script owns,
which says when it arrived.

Several trees take turns on every clip, in a new order each round, so that whatever else the
computer is doing falls on all of them alike. A hot or busy computer can be several times
slower: each dictation is kept with the load and the processor's temperature. On a shared
computer, run it in turns: ``--minutes 2.5 --out r.json --append`` stops in time and adds to
what the turns before measured. ``speech.json`` is what `talkies benchmark` reads: a
list of {"audio": file, "reference": words}; the clips are grouped by length.

What it leaves out, compared with a real key press: the keyboard's own delay (a few ms, more
over Bluetooth), the microphone's and PipeWire's buffers, a compositor drawing the text, apps
slower than a plain text field to take a paste, and people, who don't let go exactly 0.1 s
after the last word.
"""

from __future__ import annotations

import argparse
import contextlib
import ctypes
import fcntl
import functools
import json
import logging
import os
import platform
import queue
import random
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import wave
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

KEY = "Control_R"  # behavior.hold_key's default
SPEAK_AFTER = 0.3  # from the key going down to the first sound: past the start delay
RELEASE_AFTER = 0.1  # from the last sound to the key coming up
FIELD_TIMEOUT = 60.0
HTML = "text/html"

# From the key's release to the text in the field, in order; each ends where the next begins.
STAGES = ("key", "stop", "transcribe", "words", "save", "clipboard", "app")
# finishing.py's own stages, timed inside the daemon.
FINISHING = (
    *("stop_capture", "recognise", "normalise", "edit_by_voice", "expand", "add_details"),
    *("rewrite_for_app", "save", "deliver", "record_timing", "follow_up", "announce"),
)
STAGE_NAMES = {
    "key": "key release noticed",
    "stop": "recorder stopped",
    "transcribe": "speech recognised",
    "words": "words cleaned",
    "save": "saved in History",
    "clipboard": "clipboard ready, paste key sent",
    "app": "the window takes the paste",
}


# ---- numbers ----------------------------------------------------------------------------------


def percentile(values: list[float], share: float) -> float:
    ordered = sorted(values)
    place = (len(ordered) - 1) * share
    low = int(place)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (place - low)


def stages(released: float, trace: list[dict[str, Any]], pasted: float, landed: float) -> dict:
    """Seconds in each of STAGES for one dictation, from the service's trace ({"name", "start",
    "end"}), when the window saw the paste key and when it had the text."""

    first: dict[str, dict[str, Any]] = {}
    for item in trace:
        if item["start"] >= released - 0.005:
            first.setdefault(item["name"], item)
    marks = [
        released,
        first["stop_capture"]["start"],
        first["stop_capture"]["end"],
        first["recognise"]["end"],
        first["save"]["start"],
        first["inject"]["start"],
        pasted,
        landed,
    ]
    return {
        name: round(after - before, 4)
        for name, before, after in zip(STAGES, marks, marks[1:], strict=False)
    }


def bucket(seconds: float) -> str:
    """The length a clip is reported under."""

    for limit, name in ((10, "5 s"), (60, "30 s"), (240, "3 min")):
        if seconds < limit:
            return name
    return "longer"


def summary(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Median, 95th percentile and each stage's share, for every tree, condition and length."""

    groups: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for row in rows:
        groups.setdefault((row["tree"], row["condition"], row["length"]), []).append(row)
    out = []
    for (tree, condition, length), found in sorted(groups.items()):
        totals = [row["total"] for row in found]
        spent = sum(totals)
        slow = [row for row in found if row["total"] >= percentile(totals, 0.95)]
        out.append(
            {
                "tree": tree,
                "condition": condition,
                "length": length,
                "dictations": len(found),
                "median": round(percentile(totals, 0.5), 3),
                "p95": round(percentile(totals, 0.95), 3),
                "worst": round(max(totals), 3),
                "stage_median": {
                    name: round(percentile([row["stages"][name] for row in found], 0.5), 3)
                    for name in STAGES
                },
                "stage_share": {
                    name: round(sum(row["stages"][name] for row in found) / spent, 3)
                    for name in STAGES
                },
                "slowest_stage": max(
                    STAGES, key=lambda name, slow=slow: sum(row["stages"][name] for row in slow)
                ),
                "free_again": round(percentile([row["ready"] for row in found], 0.5), 3),
                "free_again_p95": round(percentile([row["ready"] for row in found], 0.95), 3),
                "word_errors": sum(row["errors"] for row in found),
                "words": sum(row["words"] for row in found),
                "load": round(percentile([row["load"] for row in found], 0.5), 1),
                "temperature": max((row.get("temperature") or 0 for row in found), default=0),
            }
        )
    return out


def table(groups: list[dict[str, Any]]) -> str:
    lines = [
        "| Tree | Condition | Speech | n | Median | p95 | Worst | Free again (median, p95) "
        "| Word errors | Load | Hottest |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for g in groups:
        errors = f"{100 * g['word_errors'] / g['words']:.2f}%" if g["words"] else "-"
        lines.append(
            f"| {g['tree']} | {g['condition']} | {g['length']} | {g['dictations']} "
            f"| {g['median']:.2f} s | {g['p95']:.2f} s | {g['worst']:.2f} s "
            f"| {g['free_again']:.2f} s, {g['free_again_p95']:.2f} s | {errors} | {g['load']} "
            f"| {g['temperature']:.0f} C |"
        )
    lines += ["", "Median ms of each stage (share of all the time spent):", ""]
    lines += ["; ".join(f"{name}: {STAGE_NAMES[name]}" for name in STAGES), ""]
    lines.append("| Tree | Condition | Speech | " + " | ".join(STAGES) + " | slowest 5% waits on |")
    lines.append("|---" * (len(STAGES) + 4) + "|")
    for g in groups:
        cells = " | ".join(
            f"{1000 * g['stage_median'][name]:.0f} ({100 * g['stage_share'][name]:.0f}%)"
            for name in STAGES
        )
        lines.append(
            f"| {g['tree']} | {g['condition']} | {g['length']} | {cells} | {g['slowest_stage']} |"
        )
    return "\n".join(lines)


# ---- inside the daemon ------------------------------------------------------------------------


def service_role(trace_path: str) -> None:
    """The tree's own daemon, with the time each stage starts and ends written down."""

    from talkies import daemon, finishing, injector, live, store

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    out = Path(trace_path).open("a", buffering=1, encoding="utf-8")  # noqa: SIM115 - kept open
    lock = threading.Lock()

    def note(name: str, start: float, end: float) -> None:
        with lock:
            out.write(json.dumps({"name": name, "start": start, "end": end}) + "\n")

    def timed(owner: Any, attribute: str, name: str | Callable[..., str]) -> None:
        function = getattr(owner, attribute, None)
        if function is None:
            return  # another version of Talkies: that part goes untimed

        @functools.wraps(function)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            start = time.monotonic()
            try:
                return function(*args, **kwargs)
            finally:
                note(name(*args) if callable(name) else name, start, time.monotonic())

        setattr(owner, attribute, wrapper)

    for stage in FINISHING:
        timed(finishing, stage, stage)
    timed(live.LiveTranscript, "finish", "live_finish")
    timed(live.LiveTranscript, "_transcribe_chunk", "live_chunk")
    timed(live.LiveWords, "join", "words_wait")
    timed(injector.TextInjector, "inject", "inject")
    timed(injector, "_x11_clipboard", "read_clipboard")
    timed(injector, "_x11_restore", "restore_clipboard")
    timed(injector, "_run", lambda command, **_: "run " + " ".join(command[:2]))
    for method in ("save", "set_status", "update_metadata"):
        timed(store.TranscriptStore, method, f"store_{method}")
    timed(daemon.TalkiesService, "_finish_recording", "finish")
    timed(daemon.TalkiesService, "warm_model", "warm")
    daemon.Daemon().serve()


# ---- the window pasted into -------------------------------------------------------------------


def window_role() -> None:
    """A text field on the private screen. It says when the paste key and the text arrived."""

    import tkinter

    root = tkinter.Tk(className="Bench")
    field = tkinter.Text(root)
    field.pack()

    def say(**event: Any) -> None:
        print(json.dumps({"at": time.monotonic(), **event}), flush=True)

    def changed(_event: Any) -> None:
        if field.edit_modified():
            text = field.get("1.0", "end-1c")
            if text:
                say(text=text)
            field.edit_modified(False)

    def order(*_args: Any) -> None:
        line = sys.stdin.readline().split()
        if not line:
            root.destroy()
            return
        field.delete("1.0", "end")
        root.clipboard_clear()
        root.clipboard_append("something copied earlier")
        if line[0] == "rich":  # as a browser copies: the text and its formatting
            root.clipboard_append("<b>something copied earlier</b>", type=HTML)
        field.focus_force()
        root.update()
        say(ready=True)

    field.bind("<<Modified>>", changed)
    field.bind("<Control-KeyPress-v>", lambda _event: say(paste=True), add="+")
    root.createfilehandler(sys.stdin, tkinter.READABLE, order)
    root.update()
    # There is no window manager here to say which window is in front, and xdotool asks.
    frame = root.wm_frame()
    for name, form, value in (
        ("_NET_SUPPORTED", "32a", "_NET_ACTIVE_WINDOW"),
        ("_NET_ACTIVE_WINDOW", "32x", frame),
    ):
        subprocess.run(["xprop", "-root", "-f", name, form, "-set", name, value], check=True)
    field.focus_force()
    say(up=True)
    root.mainloop()


def as_a_service(env: dict[str, str]) -> list[str]:
    """The start of a command that runs the daemon as systemd runs talkies.service: in a control
    group of its own beside the user's apps, which decides its share of a busy computer. Beside
    this script's other processes it would have to share with each of them."""

    if not shutil.which("systemd-run"):
        return []
    scope = ["systemd-run", "--user", "--scope", "--quiet", "--collect", "--slice=app.slice"]
    return [*scope, "env", "-i", *(f"{name}={value}" for name, value in env.items())]


# ---- a private desktop ------------------------------------------------------------------------


class Key:
    """The talk key on one screen, through XTEST: no process to start as it goes up."""

    def __init__(self, display: str) -> None:
        self._x = ctypes.CDLL("libX11.so.6")
        self._xtst = ctypes.CDLL("libXtst.so.6")
        self._x.XOpenDisplay.restype = ctypes.c_void_p
        self._x.XStringToKeysym.restype = ctypes.c_ulong
        self._display = ctypes.c_void_p(self._x.XOpenDisplay(display.encode()))
        if not self._display:
            raise RuntimeError(f"No X server at {display}")
        keysym = ctypes.c_ulong(self._x.XStringToKeysym(KEY.encode()))
        self._code = self._x.XKeysymToKeycode(self._display, keysym)

    def send(self, down: bool) -> float:
        """Press or let go; when it was sent (time.monotonic)."""

        at = time.monotonic()
        self._xtst.XTestFakeKeyEvent(self._display, self._code, int(down), ctypes.c_ulong(0))
        self._x.XFlush(self._display)
        return at


class Desktop:
    """One tree's daemon with the screen, sound and bus made for it."""

    def __init__(self, label: str, tree: Path, home: Path, options: argparse.Namespace) -> None:
        self.label, self.tree, self.home, self.options = label, tree.resolve(), home, options
        self.trace = home / "trace.jsonl"
        self._processes: list[subprocess.Popen[Any]] = []
        self.daemon: subprocess.Popen[Any] | None = None
        self.python = str(self.tree / ".venv" / "bin" / "python")
        run = home / "run"
        for folder in (home, run, home / "config" / "talkies"):
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.env = {
            **{
                name: value
                for name, value in os.environ.items()
                if not name.startswith(("XDG_", "DBUS_", "PULSE_", "TALKIES_", "WAYLAND", "GNOME"))
            },
            "HOME": str(home),
            "HF_HOME": os.environ.get("HF_HOME") or str(Path.home() / ".cache" / "huggingface"),
            "HF_HUB_OFFLINE": "1",
            "XDG_CONFIG_HOME": str(home / "config"),
            "XDG_DATA_HOME": str(home / "data"),
            "XDG_STATE_HOME": str(home / "state"),
            "XDG_CACHE_HOME": str(home / "cache"),
            "XDG_RUNTIME_DIR": str(run),
            "XDG_SESSION_TYPE": "x11",
            "PULSE_SERVER": f"unix:{run}/pulse.sock",
            "DBUS_SESSION_BUS_ADDRESS": f"unix:path={run}/bus",
            "TALKIES_DASHBOARD_PORT": "0",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        self._config()
        self._screen()
        self._start(["dbus-daemon", "--session", "--nofork", f"--address=unix:path={run}/bus"])
        self._start(
            ["pulseaudio", "-n", "--daemonize=no", "--exit-idle-time=-1", "--use-pid-file=no"]
            + ["-L", f"module-native-protocol-unix socket={run}/pulse.sock"]
            + ["-L", "module-null-sink sink_name=mic rate=48000 channels=1"]
        )
        self._until(lambda: (run / "pulse.sock").exists() and (run / "bus").exists())
        # A microphone never stops: silence at a low latency, under the speech and after it. A
        # silent output left alone hands its monitor two seconds at a time.
        self._start(
            ["pacat", "--playback", "--device=mic", "--latency-msec=20", "--format=s16le"]
            + ["--rate=48000", "--channels=1", "/dev/zero"]
        )
        self.window = self._start(
            [sys.executable, __file__, "--role", "window"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )
        self._events: queue.Queue[dict[str, Any]] = queue.Queue()
        threading.Thread(target=self._read_window, daemon=True).start()
        self.event("up")
        self.key = Key(self.env["DISPLAY"])
        self.start_daemon()

    def _config(self) -> None:
        o = self.options
        lines = [
            "[audio]",
            'microphone = "mic.monitor"',
            "[transcription]",
            f'model = "{o.model}"',
            f'device = "{o.device}"',
            "model_idle_timeout_seconds = 0",
            "[behavior]",
            f'hold_key = "{KEY}"',
            'meeting_detection = "off"',
            *o.setting,
        ]
        (self.home / "config" / "talkies" / "config.toml").write_text("\n".join(lines) + "\n")

    def _screen(self) -> None:
        read, write = os.pipe()
        self._start(
            [self.options.xvfb, "-displayfd", str(write), "-screen", "0", "1280x800x24"]
            + ["-nolisten", "tcp"],
            pass_fds=(write,),
        )
        os.close(write)
        with os.fdopen(read) as answer:
            number = answer.readline().strip()
        if not number:
            raise RuntimeError("Xvfb did not start")
        self.env["DISPLAY"] = f":{number}"

    def _start(self, command: list[str], **more: Any) -> subprocess.Popen[Any]:
        log = (self.home / f"{Path(command[0]).name}.log").open("ab")
        more.setdefault("stdout", log)
        process = subprocess.Popen(command, env=self.env, stderr=log, **more)
        log.close()
        self._processes.append(process)
        return process

    @staticmethod
    def _until(ready: Callable[[], bool], timeout: float = 60.0) -> None:
        deadline = time.monotonic() + timeout
        while not ready():
            if time.monotonic() > deadline:
                raise TimeoutError("The private desktop did not come up; see its logs")
            time.sleep(0.02)

    def _read_window(self) -> None:
        for line in self.window.stdout:
            self._events.put(json.loads(line))

    def event(self, name: str, timeout: float = FIELD_TIMEOUT) -> dict[str, Any]:
        """The window's next event with ``name`` in it."""

        deadline = time.monotonic() + timeout
        while True:
            found = self._events.get(timeout=max(0.01, deadline - time.monotonic()))
            if name in found:
                return found

    def start_daemon(self, *, recycled: bool = False) -> None:
        """Start the daemon (again). ``recycled``: as it restarts itself after half an hour
        unused, without loading the model until the next key press."""

        if self.daemon is not None:
            self.daemon.send_signal(signal.SIGTERM)
            self.daemon.wait(20)
        env = {**self.env, **({"TALKIES_RECYCLED": "1"} if recycled else {})}
        log = (self.home / "daemon.log").open("ab")
        start = log.tell()
        command = [self.python, __file__, "--role", "service", "--trace", str(self.trace)]
        self.daemon = subprocess.Popen(
            [*as_a_service(env), *command],
            env=None if shutil.which("systemd-run") else env,
            stdout=log,
            stderr=log,
            cwd=self.home,
        )
        log.close()

        def up() -> bool:
            if self.daemon.poll() is not None:
                raise RuntimeError(f"The daemon ended: see {self.home / 'daemon.log'}")
            said = (self.home / "daemon.log").read_bytes()[start:]
            return b"Talkies listening" in said and (recycled or b" Loaded " in said)

        self._until(up, 120)
        time.sleep(1.0)  # xinput takes a moment to listen

    def read_trace(self, since: float) -> list[dict[str, Any]]:
        lines = self.trace.read_text(encoding="utf-8").splitlines()
        items = [json.loads(line) for line in lines]
        return [item for item in items if item["end"] >= since]

    def dictate(self, audio: Path, clipboard: str) -> dict[str, Any]:
        """Hold the key, play ``audio`` to the microphone, let go; when everything happened."""

        self.window.stdin.write(clipboard + "\n")
        self.window.stdin.flush()
        self.event("ready")
        self.key.send(True)
        time.sleep(SPEAK_AFTER)
        subprocess.run(
            ["paplay", "--device=mic", "--latency-msec=20", str(audio)], env=self.env, check=True
        )
        time.sleep(RELEASE_AFTER)
        load = os.getloadavg()[0]
        released = self.key.send(False)
        pasted = self.event("paste")["at"]
        landed = self.event("text")

        def finished() -> bool:
            return any(t["name"] == "finish" for t in self.read_trace(released))

        self._until(finished)
        trace = self.read_trace(released)
        done = next(t["end"] for t in trace if t["name"] == "finish")
        return {
            "total": round(landed["at"] - released, 4),
            "stages": stages(released, trace, pasted, landed["at"]),
            "ready": round(done - released, 4),
            "text": landed["text"],
            "load": round(load, 1),
            "trace": [
                {
                    "name": t["name"],
                    "from": round(t["start"] - released, 4),
                    "took": round(t["end"] - t["start"], 4),
                }
                for t in trace
            ],
        }

    def memory(self) -> dict[str, float]:
        """The daemon's resident and private memory (MB) and CPU seconds so far."""

        base = Path(f"/proc/{self.daemon.pid}")
        fields = dict(
            line.split(":", 1) for line in (base / "smaps_rollup").read_text().splitlines()[1:]
        )
        kilobytes = {name: int(value.split()[0]) for name, value in fields.items()}
        ticks = (base / "stat").read_text().rsplit(")", 1)[1].split()
        return {
            "resident_mb": round(kilobytes["Rss"] / 1024),
            "private_mb": round((kilobytes["Private_Clean"] + kilobytes["Private_Dirty"]) / 1024),
            "cpu_seconds": (int(ticks[11]) + int(ticks[12])) / os.sysconf("SC_CLK_TCK"),
        }

    def close(self) -> None:
        for process in filter(None, [self.daemon, *self._processes[::-1]]):
            if process.poll() is None:
                process.terminate()
                with contextlib.suppress(subprocess.TimeoutExpired):
                    process.wait(10)
            if process.poll() is None:
                process.kill()


# ---- the run ----------------------------------------------------------------------------------


@contextlib.contextmanager
def held(lock: Path | None) -> Iterator[None]:
    """Hold ``lock`` (a file others on a shared computer take before using its GPU)."""

    if lock is None:
        yield
        return
    with lock.open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


@contextlib.contextmanager
def busy(processes: int) -> Iterator[None]:
    """Keep ``processes`` cores busy meanwhile, as a build does."""

    spinning = [
        subprocess.Popen([sys.executable, "-c", "while True: pass"]) for _ in range(processes)
    ]
    try:
        if spinning:
            time.sleep(0.5)
        yield
    finally:
        for process in spinning:
            process.kill()
            process.wait()


def temperature() -> float | None:
    """The processor's, in degrees Celsius: near 95 a laptop slows itself down."""

    for zone in Path("/sys/class/thermal").glob("thermal_zone*"):
        with contextlib.suppress(OSError, ValueError):
            if (zone / "type").read_text().strip() == "x86_pkg_temp":
                return int((zone / "temp").read_text()) / 1000
    return None


def earlier(options: argparse.Namespace) -> dict[str, Any]:
    """What --out holds from the turns before, if this run may add to it."""

    if not (options.append and options.out and options.out.exists()):
        return {"rounds": 0, "dictations": []}
    report = json.loads(options.out.read_text(encoding="utf-8"))
    asked = {"model": options.model, "device": options.device, "settings": options.setting}
    if differs := [name for name, value in asked.items() if report[name] != value]:
        raise SystemExit(f"{options.out} was measured with another " + " and ".join(differs))
    return report


def computer() -> dict[str, Any]:
    gpu = ""
    if shutil.which("nvidia-smi"):
        gpu = subprocess.run(
            ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()
    cpu = next(
        (
            line.split(":", 1)[1].strip()
            for line in Path("/proc/cpuinfo").read_text().splitlines()
            if line.startswith("model name")
        ),
        platform.processor(),
    )
    supply = Path("/sys/class/power_supply")
    mains = [p.read_text().strip() == "1" for p in supply.glob("A*/online")]
    return {
        "cpu": cpu,
        "cores": os.cpu_count(),
        "gpu": gpu,
        "system": platform.platform(),
        "on_mains": all(mains) if mains else None,
    }


def clips(manifest: Path, lengths: list[str]) -> dict[str, list[dict[str, Any]]]:
    """The manifest's clips by length."""

    found: dict[str, list[dict[str, Any]]] = {}
    for item in json.loads(manifest.read_text(encoding="utf-8")):
        audio = manifest.parent / item["audio"]
        with contextlib.closing(wave.open(str(audio))) as handle:
            seconds = handle.getnframes() / handle.getframerate()
        found.setdefault(bucket(seconds), []).append(
            {"audio": audio, "reference": item["reference"], "seconds": seconds}
        )
    return {length: found[length] for length in lengths if length in found}


def errors(reference: str, text: str) -> tuple[int, int]:
    """(words wrong, words said), counted as `talkies benchmark` counts them."""

    from talkies.benchmark import _edit_distance, _tokens, error_unit

    unit = error_unit(reference)
    said = _tokens(reference, unit)
    return _edit_distance(said, _tokens(text, unit)), len(said)


def run(options: argparse.Namespace) -> dict[str, Any]:
    trees = []
    for given in options.tree or ["."]:
        label, _, path = given.rpartition("=")
        trees.append((label or Path(path).resolve().name, Path(path)))
    lengths = clips(options.speech, options.length)
    if not lengths:
        raise SystemExit("No clips of the lengths asked for")
    before = earlier(options)
    rows: list[dict[str, Any]] = list(before["dictations"])
    number = before["rounds"]
    order = random.Random(options.seed + number)
    ends = time.monotonic() + 60 * options.minutes if options.minutes else float("inf")
    scratch = Path(tempfile.mkdtemp(prefix="release-to-paste-", dir=options.scratch))
    desktops: list[Desktop] = []
    try:
        with held(options.lock):
            for label, tree in trees:
                desktops.append(Desktop(label, tree, scratch / label, options))
                desktops[-1].dictate(next(iter(lengths.values()))[0]["audio"], "text")  # warm
        idle = {desktop.label: desktop.memory() for desktop in desktops}
        for _ in range(options.rounds):
            if time.monotonic() > ends:  # whole rounds only: every tree has had every clip
                break
            for condition in options.condition:
                for length, choices in lengths.items():
                    clip = choices[number % len(choices)]
                    turns = order.sample(desktops, len(desktops))
                    for desktop in turns:
                        if condition == "reloaded":
                            desktop.start_daemon(recycled=True)
                        time.sleep(options.rest)
                        with (
                            held(options.lock),
                            busy(os.cpu_count() * 2 if condition == "busy" else 0),
                        ):
                            row = desktop.dictate(
                                clip["audio"], "rich" if condition == "rich" else "text"
                            )
                        wrong, said = errors(clip["reference"], row["text"])
                        if not options.keep_text:
                            del row["text"]
                        rows.append(
                            {
                                "tree": desktop.label,
                                "condition": condition,
                                "length": length,
                                "clip": clip["audio"].name,
                                "errors": wrong,
                                "words": said,
                                "temperature": temperature(),
                                **row,
                            }
                        )
                        print(
                            f"{number + 1} {desktop.label} {condition} {length}: "
                            f"{row['total']:.2f} s (load {row['load']})",
                            file=sys.stderr,
                            flush=True,
                        )
            number += 1
    finally:
        for desktop in desktops:
            desktop.close()
        if not options.scratch:
            shutil.rmtree(scratch, ignore_errors=True)
    return {
        "computer": computer(),
        "model": options.model,
        "device": options.device,
        "settings": options.setting,
        "rounds": number,
        "loaded_after_one_dictation": idle,
        "groups": summary(rows),
        "dictations": rows,
    }


def arguments(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("speech", type=Path, nargs="?", help="a `talkies benchmark` manifest")
    parser.add_argument("--tree", action="append", help="[name=]checkout with a .venv (repeat)")
    parser.add_argument("--rounds", type=int, default=10)
    parser.add_argument(
        "--condition",
        nargs="+",
        default=["plain"],
        choices=["plain", "rich", "reloaded", "busy"],
        help="plain; rich: formatted text on the clipboard before; reloaded: the model let go "
        "of since the last dictation; busy: twice as many busy processes as cores",
    )
    parser.add_argument(
        "--length", nargs="+", default=["5 s", "30 s", "3 min"], help="lengths to run"
    )
    parser.add_argument("--model", default="auto")
    parser.add_argument("--device", default="auto")
    parser.add_argument(
        "--setting", action="append", default=[], help="a [behavior] line, as live_words = true"
    )
    parser.add_argument("--rest", type=float, default=2.0, help="seconds before each dictation")
    parser.add_argument("--lock", type=Path, help="a file to flock around each dictation")
    parser.add_argument("--xvfb", default="Xvfb")
    parser.add_argument("--scratch", type=Path, help="keep the profiles and logs in here")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--keep-text", action="store_true", help="the text pasted, in --out")
    parser.add_argument("--out", type=Path, help="write everything measured, as JSON")
    parser.add_argument("--append", action="store_true", help="add to what --out already holds")
    parser.add_argument("--minutes", type=float, help="begin no round after this long")
    parser.add_argument("--role", choices=["window", "service"], help=argparse.SUPPRESS)
    parser.add_argument("--trace", help=argparse.SUPPRESS)
    return parser.parse_args(argv)


def main() -> int:
    options = arguments()
    if options.role == "window":
        window_role()
        return 0
    if options.role == "service":
        service_role(options.trace)
        return 0
    if options.speech is None:
        raise SystemExit("Give a manifest of speech to dictate (see --help)")
    if not sys.platform.startswith("linux"):
        raise SystemExit("Linux only: macOS has one screen and one clipboard, the user's own")
    needed = [options.xvfb, "xdotool", "xclip", "xprop", "xinput", "pulseaudio", "paplay", "pacat"]
    if missing := [name for name in needed if not shutil.which(name)]:
        raise SystemExit("Install first: " + ", ".join(missing))
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))  # so the private desktops end too
    report = run(options)
    if options.out:
        options.out.write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({key: report[key] for key in ("computer", "model", "device", "settings")}))
    print(table(report["groups"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
