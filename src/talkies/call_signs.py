"""What shows that a call goes on, or that it is over.

A call app that lets go of the microphone says little: some do it on every mute. So the end of
a call was only believed after 15 seconds without it, and a call joined or continued muted
could be missed or cut off. This looks at what else there is to see, best evidence first:

    closed      the app quit
    left        the page says so: "Rejoin" on Google Meet, or its lobby again (macOS)
    window      the app's meeting window closed (Zoom, which has one with a known title)
    sound       the app plays nothing any more, either: a call plays its silences too
    microphone  only the microphone was let go

The first two are certain and count at once; a window or the sound must stay gone for a couple
of seconds (a headset connecting stops both for a moment); the microphone alone keeps the long
wait. While the call's sound still plays, the call goes on, muted.

Nothing here reads more than detection does: window titles of the call's own app, whether it
plays or records, never what. Titles are compared and dropped, never logged or kept.
"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import meetings
from .meetings import MeetingSignal, MicUser
from .platform import IS_MACOS

LOG = logging.getLogger(__name__)

CLOSED, LEFT, WINDOW, SOUND, MICROPHONE = "closed", "left", "window", "sound", "microphone"

# Its sound alone keeps a muted call going, but not for ever: Firefox plays on in silence after
# a call, and any app might. Seconds of digital silence on the call's side of the recording
# before it stops counting, and with nothing recorded, seconds it counts at all.
QUIET_SECONDS = {"browser": 60.0, "app": 120.0}
UNHEARD_SECONDS = {"browser": 120.0, "app": 1800.0}
# Chromium's streams have no names, so one that played during the call can be another tab's:
# it counts this long after a window last showed the call.
UNSEEN_SECONDS = 300.0


@dataclass(frozen=True, slots=True)
class View:
    """The app of a call that no longer records from the microphone, as it looks now. None
    where the computer can't say."""

    alive: bool = True
    page: str | None = None  # Meet's own controls: active, prejoin or ended
    window: bool | None = None  # whether its meeting window is open
    playing: bool | None = None  # whether the call's sound still plays


class CallSigns:
    """MeetingWatcher's eyes: one look at the computer, asked whether there is a call, whether
    the current one goes on, and what shows it is over."""

    def __init__(
        self,
        *,
        users: Callable[[], list[MicUser]] | None = None,
        view: Callable[[MeetingSignal], View] | None = None,
        quiet: Callable[[], bool | None] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._list = users
        self._view_of = view
        # Whether the call's side of the recording is digitally silent now; None: not recording.
        self.quiet = quiet
        self.clock = clock
        self.users: list[MicUser] = []  # as the last look found them
        self.blind = False  # whether the last look failed
        self._call: MeetingSignal | None = None  # the call the rest is about
        self._window_seen = False
        self._title_seen = 0.0  # when a browser's window last showed the call
        self._quiet_since: float | None = None
        self.last_view = View()  # of the current call's app, as it looked last
        self._streams: set[int] = set()  # Linux: what played during the call, by index

    # ---- the watcher's questions ---------------------------------------------------------

    def sense(self) -> MeetingSignal | None:
        try:
            self.users = list(self._list() if self._list else meetings.microphone_users())
        except Exception as exc:
            # Blind, no call is ever seen: said in the log, once each time it begins and ends.
            if not self.blind:
                LOG.warning("Can't tell what uses the microphone: %s", type(exc).__name__)
            self.users, self.blind = [], True
            return None
        if self.blind:
            LOG.info("Can tell what uses the microphone again")
            self.blind = False
        return meetings.current_meeting(self.users)

    def steady(self, call: MeetingSignal) -> bool:
        """Whether the call's app still records from the microphone, asked the cheap way: no
        window is read, so it can be asked every second."""

        return meetings.still_recording(call)

    def holds(self, call: MeetingSignal) -> bool:
        """Whether the call goes on: its app records, or it is muted and still plays."""

        self._about(call)
        recording = meetings.still_capturing(call, self.users)
        view = self._look(call)
        if view.window:
            self._window_seen = True
        if recording:
            self._quiet_since = None
            return True
        return self._goes_on_muted(call, view)

    def over(self, call: MeetingSignal) -> set[str]:
        """What shows that the call, whose app let go of the microphone, is over."""

        self._about(call)
        view = self._look(call)
        if not view.alive:
            return {CLOSED}
        if view.page in ("prejoin", "ended"):
            return {LEFT}
        signs = {MICROPHONE}
        if view.window is False and self._window_seen:
            signs.add(WINDOW)
        # Alone in a call and muted, nothing plays either: an open meeting window says it is on.
        if view.playing is False and not view.window:
            signs.add(SOUND)
        return signs

    def strangers(self) -> list[MicUser]:
        """Who else recorded from the microphone at the last look: no call, as far as seen."""

        return [
            user
            for user in self.users
            if meetings.classify(user) is None and meetings._maybe(user) is None
        ]

    # ---- the evidence --------------------------------------------------------------------

    def _about(self, call: MeetingSignal) -> None:
        if self._call is not None and self._call == call:
            return
        self._call, self._window_seen, self._quiet_since = call, False, None
        self._title_seen, self._streams = self.clock(), set()

    def _goes_on_muted(self, call: MeetingSignal, view: View) -> bool:
        now = self.clock()
        if not view.alive or view.page in ("prejoin", "ended"):
            return False
        if view.page == "active":
            return True
        if not view.playing or (view.window is False and self._window_seen):
            return False
        kind = "browser" if call.app_id in meetings.BROWSERS else "app"
        if kind == "browser" and (IS_MACOS or now - self._title_seen > UNSEEN_SECONDS):
            # On a Mac every tab plays through one process: a video after the call would keep
            # it going. There the page itself says whether the call is on.
            return False
        quiet = self.quiet() if self.quiet is not None else None
        if quiet is False:
            self._quiet_since = None
            return True
        if self._quiet_since is None:
            self._quiet_since = now
        limits = UNHEARD_SECONDS if quiet is None else QUIET_SECONDS
        return now - self._quiet_since < limits[kind]

    def _look(self, call: MeetingSignal) -> View:
        look = self._view_of or (self._mac_view if IS_MACOS else self._linux_view)
        try:
            self.last_view = look(call)
        except Exception:  # noqa: BLE001 - not knowing leaves the microphone's long wait
            LOG.debug("Could not look at the call's app", exc_info=True)
            self.last_view = View()
        return self.last_view

    def _titled(self, call: MeetingSignal, titles: tuple[str, ...]) -> bool | None:
        """Whether the app's meeting window is open, from its windows' titles. None for apps
        without one, and for no titles at all: that is what a failed look returns too."""

        if call.app_id in meetings.BROWSERS:
            if meetings.classify(MicUser(call.pid, call.app_id, titles, "active")) is not None:
                self._title_seen = self.clock()
            return None
        known = meetings.CALL_WINDOWS.get(call.app)
        if known is None or not titles:
            return None
        return any(known.search(title) for title in titles)

    def _mac_view(self, call: MeetingSignal) -> View:
        owner = call.owner or call.pid
        if not _alive(owner):
            return View(alive=False)
        page = None
        if call.app_id in meetings.BROWSERS or call.app in meetings.CALL_WINDOWS:
            titles = meetings._ax_window_titles(owner)
            window = self._titled(call, titles)
            if call.app_id in meetings.BROWSERS and any(
                meetings.MEET_WINDOW.search(title) for title in titles
            ):
                page = meetings._ax_meet_state(owner)
        else:
            window = None
        return View(True, page, window, meetings._macos_plays({owner, call.mic or owner}))

    def _linux_view(self, call: MeetingSignal) -> View:
        owner = call.owner or call.pid
        if not _alive(owner):
            return View(alive=False)
        window = None
        if call.app_id in meetings.BROWSERS or call.app in meetings.CALL_WINDOWS:
            window = self._titled(call, meetings._linux_window_titles({owner, call.pid}))
        streams = meetings._linux_playing(owner)
        if streams is None:
            return View(True, None, window, None)
        if any(user.pid == call.pid and not user.muted for user in self.users):
            self._streams |= streams.keys()  # playing while it records: the call's
            return View(True, None, window, bool(streams))
        # Firefox names each stream after its tab, and makes new ones when a tab is muted.
        called = [self._is_call(call, name) for name in streams.values()]
        if call.title and self._is_call(call, call.title) and any(streams.values()):
            named = not all(name in ("Playback", "AudioStream", "") for name in streams.values())
            if named:
                return View(True, None, window, any(called))
        own = streams.keys() & self._streams if self._streams else streams.keys()
        return View(True, None, window, bool(own))

    @staticmethod
    def _is_call(call: MeetingSignal, title: str) -> bool:
        return meetings.classify(MicUser(call.pid, call.app_id, (title,))) is not None


def _alive(pid: int) -> bool:
    if pid <= 0:
        return True  # unknown
    if not IS_MACOS:
        return Path(f"/proc/{pid}").exists()
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # another user's (avconferenced, say), and there
    return True
