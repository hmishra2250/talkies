"""What the service does about the calls detection sees, beside starting and stopping (daemon.py):
offers that aren't lost when nobody looks, "Always record", a call that dropped and came back as
one meeting, and the log of all of it (call_log.py).

A call's side of others is recorded only when the user chose so: by clicking Record, or by a
setting ("When a call starts", or the calls named in ``always_record``). Nothing here changes
that; it only asks again, once, and keeps the offer in sight while the call lasts.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import joining, meetings, notefile
from .call_log import CallLog
from .pauses import is_paused
from .platform import settings_page
from .store import _wav_seconds

if TYPE_CHECKING:
    from .daemon import TalkiesService

LOG = logging.getLogger(__name__)

REMIND_AFTER = 120.0  # an offer not taken is made once more, this far into the call
ASK_ALWAYS_AFTER = 6.0  # the pill says "Meeting saved" first
OFFER_HIDE_MS = 20000
# How long detection waits after each failure in a row before it tries again: not at all at first,
# then longer. With the 3 s between two looks at most 15 s of a call are lost once a microphone
# plugged back in would record.
TRY_AGAIN_AFTER = (0.0, 0.0, 0.0, 3.0, 6.0, 12.0)
REASONS_TOLD = 3  # of one call: an error that is worded anew each time isn't told each time
_CHANGING = re.compile(r"0x[0-9a-f]+|\d+", re.IGNORECASE)  # ffmpeg's addresses, a file's time


def named(text: str) -> list[str]:
    """The apps in ``behavior.always_record``, as detection names them ("Zoom, Google Meet").
    Raises ValueError for one it doesn't know, or only ever offers."""

    known = {name.casefold(): name for name in recordable()}
    known |= {"meet": "Google Meet", "teams": "Microsoft Teams"}
    apps: list[str] = []
    for part in text.split(","):
        if not (word := " ".join(part.split())):
            continue
        app = known.get(word.casefold())
        if app is None and word.casefold() in {name.casefold() for name in meetings.ASK_FIRST}:
            raise ValueError(f"{word} calls are only ever offered, never recorded by themselves")
        if app is None:
            raise ValueError(f"No call app is called {word}. Known: {', '.join(recordable())}")
        if app not in apps:
            apps.append(app)
    return apps


def recordable() -> list[str]:
    """Every call service detection knows by name and may record by itself."""

    names = {*meetings.CALL_APPS.values(), *(name for _hints, name in meetings.CALL_TITLES)}
    return sorted((names | {"Google Meet"}) - meetings.ASK_FIRST)


class Retries:
    """What detection does without the user, and does again while it fails: record a call, or
    stop its recording. The user is told once for each reason; the tries go on, further apart."""

    def __init__(self, clock: Callable[[], float]) -> None:
        self.clock = clock
        self.afresh()

    def afresh(self) -> None:
        """Another call."""

        self.failures = 0
        self._next = 0.0
        self._told: set[tuple[str, str]] = set()

    def due(self) -> bool:
        return self.clock() >= self._next

    def failed(self, exc: BaseException) -> bool:
        """It went wrong; whether the user is to be told, as they weren't of this reason yet.
        Waiting for Talkies to be free is no failure, and doesn't come here."""

        self._next = self.clock() + TRY_AGAIN_AFTER[min(self.failures, len(TRY_AGAIN_AFTER) - 1)]
        self.failures += 1
        reason = (type(exc).__name__, _CHANGING.sub("", str(exc)))
        if reason in self._told or len(self._told) >= REASONS_TOLD:
            return False
        self._told.add(reason)
        return True


class CallWatch:
    def __init__(
        self,
        service: TalkiesService,
        path: Path,
        *,
        publish: Callable[[dict[str, Any]], None],
        notify: Callable[..., None],
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.service, self.clock = service, clock
        self.publish, self.notify = publish, notify
        self.log = CallLog(path)
        self.last: joining.PastCall | None = None  # the last call recorded, once saved
        self.joins: list[tuple[int, int]] = []  # (first, second), to join once both rest
        self.asking = ""  # the app "Always record" is offered for now
        self._ask_at: tuple[str, float] | None = None  # to be asked, once the pill is free
        self._offered: tuple[Any, float] | None = None  # (calendar match, when)
        self._owed: Any = None  # an offer that has to wait for a dictation to end
        self._reminded = False
        self._held_up = False  # told that a paused dictation is in the way
        self._handled = False  # recorded, or the user stopped a recording of it
        self._joining = threading.Lock()
        self.starts, self.stops = (Retries(lambda: self.clock()) for _ in range(2))

    # ---- what may be recorded without asking -------------------------------------------------

    def always(self, app: str) -> bool:
        try:
            return app in named(self.service.config.behavior.always_record)
        except ValueError:  # written into config.toml by hand
            return any(
                app.casefold() == part.strip().casefold()
                for part in self.service.config.behavior.always_record.split(",")
                if app not in meetings.ASK_FIRST
            )

    def always_from_now(self) -> dict[str, Any]:
        """ "Always record Zoom calls": the pill's button. Only what was just asked."""

        app, self.asking = self.asking, ""
        if not app:
            raise ValueError(
                f"Choose which calls to always record in {settings_page()}, under Meetings"
            )
        apps = named(self.service.config.behavior.always_record)
        self.service._set_value("always_record", ", ".join(dict.fromkeys([*apps, app])))
        LOG.info("Always recording %s calls from now on", app)
        self.publish(
            {
                "kind": "done",
                "message": f"Recording all {app} calls",
                "detail": f"Set in {settings_page()}",
            }
        )
        return {"ok": True, "app": app}

    # ---- a call from its start to its end ----------------------------------------------------

    def looked(self, waiting: Any) -> None:
        """After every look: what is seen but not counted yet, for the log."""

        watcher = self.service.meeting_watcher
        if watcher.current is not None:
            return
        seen = watcher.waiting
        if seen is not None:
            self.log.seen(seen.app)
        elif waiting is not None:
            self.log.dropped()
        strangers = getattr(watcher.signs, "strangers", None)
        if strangers is not None:
            others = [(_app_name(user.app_id), meetings.why_not(user)) for user in strangers()]
            self.log.strangers(others)

    def started(self) -> None:
        self._offered, self._owed, self._reminded, self._handled = None, None, False, False
        self._held_up = False
        self.starts.afresh()

    def got_a_name(self, app: str) -> bool:
        """The browser that may have been in a call is in one of ``app``. Whether the user has
        recorded it already: then it goes on, or stays stopped, as they left it."""

        if self._handled:
            self.log.decided(app, "recording", "you")
        return self._handled

    def failed(self, command: str, exc: BaseException) -> bool:
        """Detection's own start or stop of a recording went wrong; whether to tell the user."""

        if command != "record_meeting":
            return self.stops.failed(exc)
        call = self.service.meeting_watcher.current
        if call is not None:
            # Not the error itself, which can name a device: the list keeps apps and times.
            why = str(getattr(exc, "title", "the recording couldn’t start"))
            self.log.decided(call.app, "failed", why.replace("The ", "the ", 1))
        return self.starts.failed(exc)

    def offered(self, app: str, match: Any) -> None:
        self._offered = (match, self.clock())
        self.log.decided(app, "offered")

    def owe(self, app: str, match: Any) -> None:
        """A dictation is running: the offer is made when it ends, not dropped."""

        self._owed = (match,)
        self.log.decided(app, "waiting", "a dictation was running")

    def recording(self, app: str, *, by_user: bool) -> None:
        """A meeting recording began while this call was on."""

        was_offered, self._handled, self._owed = self._offered is not None, True, None
        if not by_user:
            self.log.decided(app, "recording")
        elif was_offered and app in recordable():
            self.log.taken(app)
        else:
            self.log.decided(app, "recording", "you")

    def ended(self, event: Any, active: Any) -> None:
        """The call is over. ``active``: the recording of it, about to be stopped."""

        self.log.ended(event.signal.app, event.evidence, event.seconds)
        if active is None or active.mode != "meeting":
            return
        look = getattr(self.service.meeting_watcher.signs, "last_view", None)
        now = datetime.now().astimezone()
        active.call["ended"] = {
            "at": now.isoformat(timespec="seconds"),
            "app": event.signal.app,
            "evidence": event.evidence,
            "seconds": round(event.seconds, 1),
            "room": joining.room_of(event.signal),
            "window": bool(look is not None and look.window),
        }

    def tick(self) -> None:
        """Whatever waits for a quiet moment. Called after every look, on detection's thread."""

        service = self.service
        call = service.meeting_watcher.current
        free = service.active is None and not service._finishing
        if call is not None and free and not self._handled:
            if self._owed is not None:
                (match,), self._owed = self._owed, None
                service._offer_call(call.app, match)
            elif (
                self._offered is not None
                and not self._reminded
                and self.clock() - self._offered[1] >= REMIND_AFTER
            ):
                self._reminded = True
                LOG.info("Call still on and not recorded: offering %s again", call.app)
                service._offer_call(call.app, self._offered[0], again=True)
        if call is not None and not self._handled and not self._held_up and self.unrecorded():
            active = service.active
            if active is not None:
                self._held_up = True
                what = "voice note" if active.mode == "note" else "dictation"
                self.notify(
                    f"The {call.app} call isn’t being recorded",
                    f"A paused {what} is in the way. End it, and Talkies can record the call.",
                )
        if free and call is None and self._ask_at and self.clock() >= self._ask_at[1]:
            app, self._ask_at = self._ask_at[0], None
            self._offer_always(app)
        if free and self.joins:
            threading.Thread(target=self.join_waiting, name="talkies-join", daemon=True).start()

    def _offer_always(self, app: str) -> None:
        if self.always(app) or not self.log.ask_always(app):
            return
        self.asking = app
        self.log.asked_always(app)
        self.notify(
            f"Always record {app} calls?",
            f"Choose Always on the pill, or any time in {settings_page()}, under Meetings.",
        )
        # The label beside Always says which: the whole question left the pill no room.
        self.publish(
            {
                "kind": "info",
                "message": f"{app} calls",
                "detail": "Record them all?",
                "action": "always_record",
                "auto_hide_ms": OFFER_HIDE_MS,
            }
        )

    def unrecorded(self) -> dict[str, str] | None:
        """The call that is on and not being recorded, for the menu bar, tray and window: it
        stays there as long as the call does, whatever became of the offer."""

        service = self.service
        call = service.meeting_watcher.current
        # A dictation under way ends in a moment; one that is paused may wait all through the call.
        active = service.active
        busy = active is not None and (active.mode == "meeting" or not is_paused(active))
        if call is None or busy or service.config.behavior is None:
            return None
        if service.config.behavior.meeting_detection == "off" or self._handled:
            return None
        return {"app": call.app} | ({"behind": active.mode} if active is not None else {})

    # ---- one call, one meeting ---------------------------------------------------------------

    def on_during(self, active: Any, call: Any) -> None:
        """A call is on while ``active`` records a meeting. What follows the recording is told, for
        its side may be silent from the start. Not of a browser that only may be in a call."""

        if active is None or active.mode != "meeting" or call.guess:
            return
        only = getattr(self.service.recorder, "_system_audio_app", "")
        if meetings.left_out(call, only):
            self.notify(
                f"The others on the {call.app} call aren’t being recorded",
                f"“Record audio from one app” is set to {meetings.app_called(only)}. Stop, change "
                f"that in {settings_page()}, under Meetings, then record again.",
                urgency="critical",
            )
        at = _wav_seconds(active.path) or 0.0
        for following in (active.live, active.speakers):
            if following is not None:
                following.call_began(at)

    def began(self, active: Any, call: Any) -> None:
        """A meeting recording begins during ``call``. Whether that is the last call, back again,
        is asked once this one is saved (facts): the last one may still be being transcribed."""

        if call is not None:
            active.call["began"] = {"app": call.app, "room": joining.room_of(call)}
            self.on_during(active, call)
            if self._was_private(active, call):
                active.private = True

    def _was_private(self, active: Any, call: Any) -> bool:
        """Whether ``call`` may be a private one, back again. An assistant could read it from its
        first word, so it isn't left until the two are joined, or the user says they are one."""

        past = [
            self._past(one.call["ended"], 0, {})
            for one in list(self.service._finishing)  # not saved yet
            if one.mode == "meeting" and one.private and one.call.get("ended")
        ]
        if self.last is not None:
            row = self.service.store.get(self.last.transcript_id)
            if row is not None and _private(row):
                past.append(self.last)
        room = joining.room_of(call)
        return any(
            joining.same_call(
                last, call.app, room, "", (active.started_at - last.ended).total_seconds()
            )
            is not False
            for last in past
        )

    def facts(self, active: Any, metadata: dict[str, Any]) -> dict[str, Any]:
        """What the saved meeting keeps of its call: when it ended and on what evidence, and the
        call it may be the rest of, with ``same`` when something says it is."""

        out: dict[str, Any] = {}
        began, last = active.call.get("began"), self.last
        if began and last is not None:
            same = joining.same_call(
                last,
                began["app"],
                began["room"],
                joining.event_key(metadata.get("calendar")),
                (active.started_at - last.ended).total_seconds(),
            )
            if same is not False:
                out["follows"] = {
                    "id": last.transcript_id,
                    "ended": last.ended.isoformat(timespec="seconds"),
                    "began": active.started_at.isoformat(timespec="seconds"),
                    **({"same": True} if same else {}),
                }
        if ended := active.call.get("ended"):
            out["call_ended"] = {key: ended[key] for key in ("at", "evidence", "seconds")}
        return out

    @staticmethod
    def _past(ended: dict[str, Any], number: int, metadata: dict[str, Any]) -> joining.PastCall:
        return joining.PastCall(
            transcript_id=number,
            app=ended["app"],
            ended=datetime.fromisoformat(ended["at"]),
            room=ended["room"],
            event=joining.event_key(metadata.get("calendar")),
            evidence=ended["evidence"],
            window_open=ended["window"],
        )

    def saved(self, active: Any, transcript_id: int, metadata: dict[str, Any], ok: bool) -> None:
        """The meeting is in History."""

        self.last = None
        ended = active.call.get("ended")
        follows = metadata.get("follows") or {}
        if ok and follows.get("same"):
            self.joins.append((int(follows["id"]), transcript_id))
        if not ok or not ended:
            return
        # Joined onto the one before, this one is that one from then on.
        kept = int(follows["id"]) if follows.get("same") else transcript_id
        self.last = self._past(ended, kept, metadata)
        if self.log.ask_always(ended["app"]):
            self._ask_at = (ended["app"], self.clock() + ASK_ALWAYS_AFTER)

    def recover(self) -> None:
        """Joins a quit came before: Talkies restarts when it has been idle for a while."""

        for row in self.service.store.search(limit=20, mode="meeting"):
            follows = json.loads(str(row.get("metadata_json") or "{}")).get("follows") or {}
            if follows.get("same") and row.get("status") == "saved":
                self.joins.append((int(follows["id"]), int(row["id"])))
        self.joins.sort()

    def join_waiting(self) -> None:
        """Join the parts whose turn it is, once nothing works on either."""

        if not self._joining.acquire(blocking=False):
            return
        try:
            for first, second in list(self.joins):
                if self._busy(first, second):
                    return
                try:
                    self.join(first, second, automatic=True)
                except ValueError as exc:
                    LOG.info("Left meetings %d and %d apart: %s", first, second, exc)
                    # Still offered on its page, with the reason when it is tried there.
                    self._not_same(second)
                self.joins.remove((first, second))
        finally:
            self._joining.release()

    def _not_same(self, second: int) -> None:
        row = self.service.store.get(second)
        follows = json.loads(str((row or {}).get("metadata_json") or "{}")).get("follows")
        if row is not None and follows:
            follows.pop("same", None)
            self.service.store.update_metadata(second, {"follows": follows})

    def _busy(self, *ids: int) -> bool:
        service = self.service
        with service._writing_lock:
            at_work = (
                service._writing_up | service._separating | service._retrying | service._deleting
            )
        return bool(at_work & set(ids))

    def part_before(self, second: int) -> int:
        """The meeting the user asks to join ``second`` with: the call just before it."""

        row = self.service.store.get(second)
        follows = json.loads(str((row or {}).get("metadata_json") or "{}")).get("follows") or {}
        if not follows.get("id"):
            raise ValueError("No call ended just before this one")
        return int(follows["id"])

    def join(self, first: int, second: int, *, automatic: bool = False) -> dict[str, Any]:
        """Join the meeting ``second`` onto ``first``: one row, one recording, one note."""

        service = self.service
        ids = {first, second}
        with service._writing_lock:
            if ids & (
                service._writing_up | service._separating | service._retrying | service._deleting
            ):
                raise ValueError(
                    "Talkies is still working on one of them: try again when that’s done"
                )
            service._retrying |= ids  # nothing deletes or transcribes them meanwhile
        try:
            gone, kept = service.store.get(second), service.store.get(first)
            joining.check(kept, gone)
            assert gone is not None and kept is not None
            if _private(gone) and not _private(kept):
                # Before their words meet: what is being sent of the first stops here.
                service.set_private(True, transcript_id=first)
            with service._voices_lock:
                row = joining.join(service.store, first, second, automatic=automatic)
        finally:
            with service._writing_lock:
                service._retrying -= ids
        note_error = service._sync_note(first)
        if note_error:
            LOG.warning("Joined, but the note of #%d wasn't updated", first)
        self._remove_files(gone, keep_note=not automatic)
        if automatic:
            self.log.noted("Joined with the part before it dropped")
            try:
                service.analysis.joined(first, second)
            except Exception:  # the meeting is whole without its notes
                LOG.exception("Could not queue the analysis of a joined meeting")
        if self.last is not None and self.last.transcript_id == second:
            self.last = None
        return {
            "ok": True,
            "transcript_id": first,
            "item": row,
            **({"note_error": note_error} if note_error else {}),
        }

    def _remove_files(self, gone: dict[str, Any], *, keep_note: bool) -> None:
        """The second part's recording and note. Joined by the user, its note stays: they may
        have written in it since."""

        in_use = self.service.store.files_in_use()
        if keep_note and gone.get("note_path"):
            in_use = in_use | {str(gone["note_path"])}
        for path in notefile.delete_meeting_assets(gone, in_use=in_use):
            LOG.warning("Joined, but %s couldn't be removed", path.name)


def _private(row: dict[str, Any]) -> bool:
    return bool(json.loads(str(row.get("metadata_json") or "{}")).get("private"))


def _app_name(app_id: str) -> str:
    """An app for the log: a browser's name, else the last word of a bundle id or program."""

    if app_id in meetings.BROWSERS:
        return meetings.BROWSERS[app_id]
    return app_id.rsplit(".", 1)[-1] or "An app"
