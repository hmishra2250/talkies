"""Where a dictation's words will go, shown while it records: the app's own icon on the pill.

It follows Settings, "If you move while it's transcribing" (behavior.paste_where). Pasting where the
user is, the icon changes with the app in front. Going back to where it started, it stays. Asking,
it stays too, faint once another app is in front, with "Will ask" beside it.

"No text field" is said only when it is certain: the keyboard is in a list, a button or the like of
an ordinary Mac window. A web page or a chat app may take what is typed wherever the keyboard is, a
spreadsheet's cell takes text, and most other things don't say what they are: nothing is said of
those. It is no promise either way, and changes nothing about the paste.

Not for a voice note, a meeting, Command Mode, a correction, or an answer to an agent, and not when
dictations are only copied.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from . import app_icons, landing
from .finishing import app_label
from .injector import TERMINAL_APPS, window_app_name
from .platform import IS_MACOS
from .text import APP_CATEGORIES

if TYPE_CHECKING:
    from .daemon import TalkiesService
    from .injector import Destination
    from .recording import ActiveRecording

LOG = logging.getLogger(__name__)

# Between two looks at which app is in front. On the Mac that is one question to the window server
# (0.3 ms of one core); on Linux a program is started for it.
EVERY = 0.4 if IS_MACOS else 2.0
LOOKS_BEFORE_THE_FIELD = 3  # while "No text field" shows, the field is read again every third time

NO_FIELD, WILL_ASK = "No text field", "Will ask"
# What an ordinary window has that takes no text. Not a table or a cell: a spreadsheet's do.
_NO_TEXT = frozenset(
    {
        "AXBrowser",
        "AXButton",
        "AXCheckBox",
        "AXList",
        "AXOutline",
        "AXPopUpButton",
        "AXRadioButton",
        "AXSlider",
    }
)
_DEEPEST = 40  # controls in one another, up to the window


def in_front(service: TalkiesService) -> tuple[str | None, str | None]:
    """The app in front as the injector names it, and its name."""

    if IS_MACOS:
        from .macos import frontmost_app

        return frontmost_app()
    target = service.injector.capture_target()
    return target, window_app_name(target)


def _can_tell(app: str | None) -> bool:
    chat = (app or "").strip().casefold() in APP_CATEGORIES["messages"]
    return IS_MACOS and not chat and app not in TERMINAL_APPS


def takes_no_text(found: Destination, app: str | None) -> bool:
    """Whether the keyboard is certainly in something that takes no text."""

    if not _can_tell(app) or found.field is None or found.writable or found.terminal:
        return False
    from .context import _get

    element: Any = found.field
    if str(_get(element, "AXRole") or "") not in _NO_TEXT:
        return False
    for _ in range(_DEEPEST):
        element = _get(element, "AXParent")
        role = str(_get(element, "AXRole") or "") if element is not None else ""
        if role in {"AXWindow", "AXSheet", "AXApplication"}:
            return True
        if not role or role == "AXWebArea":
            return False
    return False


def wanted(service: TalkiesService, active: ActiveRecording) -> bool:
    return (
        active.mode == "dictation"
        and active.question is None
        and not active.correct
        and service.config.behavior.paste
    )


class Whereto:
    """Looks which app is in front for as long as one dictation records, on its own thread."""

    def __init__(
        self,
        service: TalkiesService,
        active: ActiveRecording,
        publish: Callable[[dict[str, Any]], None],
    ) -> None:
        self._service, self._active, self._publish = service, active, publish
        self._front: str | None = None
        self._start: str | None = active.target_window_id
        self._note = ""
        self._looks = 0
        self.target: dict[str, str] = {}  # as the pill draws it

    def start(self) -> None:
        threading.Thread(target=self._run, name="talkies-whereto", daemon=True).start()

    def look(self) -> bool:
        """One look, and the pill told when something changed. Whether to go on."""

        active = self._active
        if self._service.active is not active or not wanted(self._service, active):
            return False
        if active.pauses.since is not None:
            return True  # the paused pill has no icon: the user is elsewhere for now
        front, name = in_front(self._service)
        if front is None:
            return True  # between two apps, or not told
        follows = self._service.config.behavior.paste_where == landing.FOLLOW
        moved = front != self._front
        self._front = front
        self._looks += 1
        if follows or front == self._start:
            if moved or (self._note == NO_FIELD and self._looks % LOOKS_BEFORE_THE_FIELD == 0):
                self._note = NO_FIELD if self._no_text(front, name) else ""
                self._show(name)
        elif moved:
            asks = self._service.config.behavior.paste_where == landing.ASK
            self._note = WILL_ASK if asks else ""
            self._show(active.app_name)
        return True

    def _no_text(self, front: str, name: str | None) -> bool:
        if not _can_tell(name):
            return False
        try:
            found = None
            if front == self._start and self._active.place is not None and self._looks == 1:
                found = landing.started(self._active.place, front)  # read already
            found = found or self._service.injector.capture_destination(front)
            return takes_no_text(found, name)
        except Exception:  # noqa: BLE001 - not known, and then nothing is said
            LOG.debug("The field in front could not be read", exc_info=True)
            return False

    def _show(self, name: str | None) -> None:
        picture = app_icons.icon(name) if name else None
        target = {}
        if picture is not None:  # without one there is nothing small to draw
            target = {
                "name": app_label(name) or name,
                "icon": str(picture),
                "note": self._note,
            }
        if target == self.target:
            return
        self.target = target
        service, active = self._service, self._active
        with service._pill_lock:
            opening = active.hearing is None or active.hearing.waiting
            if service.active is active and active.pauses.since is None and not opening:
                self._publish(service._recording_state())

    def _run(self) -> None:
        try:
            while self.look():
                time.sleep(EVERY)
        except Exception:  # noqa: BLE001 - the pill without the icon is as it always was
            LOG.warning("Can't tell where the words will go", exc_info=True)


def begin(
    service: TalkiesService, active: ActiveRecording, publish: Callable[[dict[str, Any]], None]
) -> None:
    if wanted(service, active):
        active.whereto = Whereto(service, active, publish)
        active.whereto.start()


def shown(active: ActiveRecording) -> dict[str, Any]:
    """What a recording's state on the pill has of this."""

    target = active.whereto.target if active.whereto is not None else {}
    return {"target": target} if target and active.mode == "dictation" else {}
