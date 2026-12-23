"""What call detection saw and what Talkies did about it, so "it got confused" has an answer.

One entry per call, or per app that used the microphone without looking like one: the app's
name, when, what was done and why, and what showed that it was over. Never a title, a person or
a word. The last few are kept in a file only the user can read (state_dir()/calls.json) and
shown under Settings, Meetings, in plain words; every change is a line in the log too.

Beside them it counts the offers the user said yes to, for "Always record Zoom calls".
"""

from __future__ import annotations

import json
import logging
import os
import threading
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

LOG = logging.getLogger(__name__)

KEPT = 30  # entries
KEPT_DAYS = 14
# An app without a call title is worth a line in Settings once it used the microphone this long:
# a call Talkies missed looks like that, and so does a voice search.
STRANGER_SECONDS = 60.0
ACCEPTED_ENOUGH = 2  # offers taken for an app before "Always record" is offered

# How a call ended, by the sign that showed it (call_signs.py).
ENDINGS = {
    "closed": "the app closed",
    "left": "you left the call",
    "window": "its window closed",
    "sound": "its sound stopped",
    "microphone": "it let go of the microphone",
}


def _now() -> datetime:
    return datetime.now().astimezone()


class CallLog:
    def __init__(self, path: Path, *, now: Callable[[], datetime] = _now) -> None:
        self.path = path
        self.now = now
        self._lock = threading.RLock()  # the detection thread writes, the window's reads
        self.entries: list[dict[str, Any]] = []  # oldest first
        self.accepted: dict[str, int] = {}
        self.asked: list[str] = []  # apps "Always record" was offered for: once each
        self._open: dict[str, Any] | None = None  # the call going on now
        self._strangers: dict[str, dict[str, Any]] = {}  # app -> its entry
        self._read()

    # ---- what happened -------------------------------------------------------------------

    def seen(self, app: str) -> None:
        """A call app uses the microphone; not counted as a call yet."""

        with self._lock:
            if self._open is not None and self._open["app"] == app:
                return
            self._open = {"app": app, "at": self._stamp(), "what": "seen"}
            LOG.info("Call seen: %s", app)

    def dropped(self) -> None:
        """It let go before it counted: a sound check, or a call that wasn't joined."""

        with self._lock:
            entry, self._open = self._open, None
            if entry is None:
                return
            seconds = self._since(entry["at"])
            LOG.info("Call dropped: %s, after %.0f s: too short to count", entry["app"], seconds)
            self._add({**entry, "what": "short", "seconds": round(seconds)})

    def decided(self, app: str, what: str, why: str = "") -> None:
        """What was done about a call that counts: "offered", "recording" (by Talkies),
        "waiting" (it will record once Talkies is free), "failed" (it couldn't, and tries
        again) or "ignored", and why."""

        with self._lock:
            entry = self._current(app)
            if (entry["what"], entry.get("why", "")) == (what, why):
                return
            if entry["what"] == "recording" and what != "recording":
                return  # what was recorded stays so
            entry.update(what=what, why=why)
            if what == "recording":
                entry.setdefault("recorded", self._stamp())
            LOG.info("Call %s: %s%s", what, app, f" ({why})" if why else "")
            self._add(entry)

    def taken(self, app: str) -> int:
        """The user records a call Talkies only offered; how many times they have, for it."""

        with self._lock:
            self.accepted[app] = self.accepted.get(app, 0) + 1
            self.decided(app, "recording", "you")
            return self.accepted[app]

    def ended(self, app: str, evidence: str, seconds: float) -> None:
        with self._lock:
            entry = self._current(app)
            entry.update(ended=self._stamp(), evidence=evidence)
            self._open = None
            LOG.info(
                "Call ended: %s, %.1f s after it was last seen, as %s",
                app,
                seconds,
                ENDINGS.get(evidence, evidence or "it was gone"),
            )
            self._add(entry)

    def noted(self, text: str) -> None:
        """Something more about the last call: continued, joined with the one before."""

        with self._lock:
            LOG.info("Call: %s", text)
            if self.entries:
                self.entries[-1]["note"] = text
                self._write()

    def strangers(self, apps: list[tuple[str, str]]) -> None:
        """The apps that record from the microphone now and show no call, each with why it isn't
        taken for one: noted when that changes, and kept once one has gone on for a while."""

        now = dict(reversed(apps))  # an app's first, when it is there twice
        with self._lock:
            for app in [app for app in self._strangers if app not in now]:
                entry = self._strangers.pop(app)
                entry["ended"] = self._stamp()
                seconds = self._since(entry["at"])
                LOG.info("Not a call: %s used the microphone for %.0f s", app, seconds)
                if self._holds(entry):
                    self._add(entry)
            for app, why in now.items():
                entry = self._strangers.get(app)
                if entry is None:
                    entry = {"app": app, "at": self._stamp(), "what": "stranger", "why": ""}
                    self._strangers[app] = entry
                if entry["why"] != why:
                    entry["why"] = why
                    LOG.info("Not a call: %s uses the microphone (%s)", app, why)
                    if self._holds(entry):
                        self._write()
                if not self._holds(entry) and self._since(entry["at"]) >= STRANGER_SECONDS:
                    self._add(entry)

    def _holds(self, entry: dict[str, Any]) -> bool:
        return any(kept is entry for kept in self.entries)

    # ---- "Always record" -----------------------------------------------------------------

    def ask_always(self, app: str) -> bool:
        """Whether to offer to always record this app's calls: enough offers taken, and not
        asked before."""

        with self._lock:
            return self.accepted.get(app, 0) >= ACCEPTED_ENOUGH and app not in self.asked

    def asked_always(self, app: str) -> None:
        with self._lock:
            if app not in self.asked:
                self.asked.append(app)
                self._write()

    # ---- in plain words ------------------------------------------------------------------

    def recent(self, limit: int = 6) -> list[dict[str, str]]:
        """The last calls, newest first: {"at": ISO time, "text": a sentence}."""

        with self._lock:
            shown = [{"at": e["at"], "text": self.describe(e)} for e in reversed(self.entries)]
        return shown[:limit]

    def describe(self, entry: dict[str, Any]) -> str:
        app, what, why = entry["app"], entry.get("what"), entry.get("why") or ""
        when = self._clock(entry["at"])
        over = bool(entry.get("ended"))
        if what == "stranger":
            lasted = self._lasted(entry)
            return f"{app} used the microphone at {when}{lasted}: Talkies saw no call in it"
        if what == "short":
            return f"{app} used the microphone at {when} for a moment: not counted as a call"
        if what == "offered":
            text = "offered, not recorded" if over else "offered, not recorded yet"
        elif what == "recording":
            text = "you recorded it" if why == "you" else "recorded by itself"
            started = self._clock(entry.get("recorded") or entry["at"])
            if started != when:
                text += f" from {started}"
        elif what == "waiting":
            text = "not recorded: Talkies was busy" if over else "recorded once Talkies is free"
        else:
            text = f"not recorded: {why}" if why else "not recorded"
        ending = ENDINGS.get(entry.get("evidence") or "")
        if over and what == "recording" and ending:
            text += f", until {self._clock(entry['ended'])}, when {ending}"
        note = entry.get("note")
        return f"{app} call at {when}: {text}" + (f". {note}" if note else "")

    def _lasted(self, entry: dict[str, Any]) -> str:
        if not entry.get("ended"):
            return ""
        seconds = (_time(entry["ended"]) - _time(entry["at"])).total_seconds()
        minutes = round(seconds / 60)
        return f" for {minutes} minute{'' if minutes == 1 else 's'}" if minutes else ""

    def _clock(self, stamp: str) -> str:
        at, today = _time(stamp).astimezone(), self.now().date()
        clock = at.strftime("%H:%M")
        if at.date() == today:
            return clock
        if at.date() == today - timedelta(days=1):
            return f"{clock} yesterday"
        return f"{clock} on {at.day} {at.strftime('%b')}"

    # ---- the file ------------------------------------------------------------------------

    def _stamp(self) -> str:
        return self.now().isoformat(timespec="seconds")

    def _since(self, stamp: str) -> float:
        return (self.now() - _time(stamp)).total_seconds()

    def _current(self, app: str) -> dict[str, Any]:
        if self._open is None or self._open["app"] != app:
            self._open = {"app": app, "at": self._stamp(), "what": "seen"}
        return self._open

    def _add(self, entry: dict[str, Any]) -> None:
        if not self._holds(entry):
            self.entries.append(entry)
        oldest = self.now() - timedelta(days=KEPT_DAYS)
        self.entries = [e for e in self.entries if _time(e["at"]) >= oldest][-KEPT:]
        self._write()

    def _read(self) -> None:
        try:
            kept = json.loads(self.path.read_text(encoding="utf-8"))
            entries = [e for e in kept.get("calls") or [] if e.get("app") and _time(e["at"])]
            accepted = {str(app): int(n) for app, n in (kept.get("accepted") or {}).items()}
            asked = [str(app) for app in kept.get("asked") or []]
        except FileNotFoundError:
            return
        except (OSError, ValueError, TypeError, AttributeError, KeyError):
            LOG.warning("Couldn't read the log of calls; starting a new one")
            return
        for entry in entries:
            if not entry.get("ended") and entry.get("what") != "short":
                entry["ended"] = entry["at"]  # Talkies quit during it
        self.entries, self.accepted, self.asked = entries[-KEPT:], accepted, asked

    def _write(self) -> None:
        kept = {"calls": self.entries, "accepted": self.accepted, "asked": self.asked}
        temporary = self.path.with_suffix(".tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as out:
                json.dump(kept, out)
            temporary.replace(self.path)
        except OSError as exc:  # the log is a help, never a reason to miss a call
            LOG.warning("Couldn't keep the log of calls: %s", exc)


def _time(stamp: Any) -> datetime:
    return datetime.fromisoformat(str(stamp))
