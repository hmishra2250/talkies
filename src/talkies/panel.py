"""The small panel over any app: what was just said, what is recording, what is next, and any of it
pasted where the user is (macos_panel.py shows it, web/js/panel.js draws it).

The app in front, and the field the keyboard is in there, are read as the panel's key is pressed,
before the panel has the keyboard. What is chosen goes back to that field by the checks a held
dictation goes through (landing.py). Where it can't go, it is copied and the pill says why.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from concurrent.futures import Future
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from . import calendars, finding, landing, macos_pasteboard, place
from .finishing import app_label
from .hotkeys import _shortcut_parts
from .injector import CopiedMeanwhile, Destination, InjectionError, NotWhereStarted, window_app_name
from .platform import IS_MACOS
from .store import is_private

if TYPE_CHECKING:
    from .daemon import TalkiesService

LOG = logging.getLogger("talkies.daemon")

NEWEST = 9  # as many as ⌘1 to ⌘9 reach
LOOKED_AT = 40  # rows read for them: some are discarded, failed or empty
AHEAD = timedelta(minutes=60)  # a meeting later than this isn't what is next

# With Control and Command held, these are Talkies' other keys, or macOS' own in every app: full
# screen, lock the screen, look a word up.
TAKEN = {
    "v": "pastes the last dictation",
    "c": "copies the last dictation",
    "m": "pastes the meeting so far",
    "l": "shows the live panel",
    "f": "makes a window full screen",
    "q": "locks the screen",
    "d": "looks up a word",
}
KEY_NAME = "Find what you said"
LETTERS = {
    "panel_key": "opens the panel of what you said",
    "pause_key": "pauses a recording",
    "agent_key": "goes to a waiting agent",
}

PASSWORD = "What’s typed there is hidden, as a password is"
MOVED = "The keyboard had moved"
NO_FIELD = "No text field to paste into"
NOWHERE = "No app to paste into"

# The marks an answer has for its sources ("[L3]"), which mean nothing in another app.
_MARKS = re.compile(r"\s*\[(?:[LM]\d+|no source)\]")


def check_letter(service: Any, letter: str, own: str) -> None:
    """ValueError when ⌃⌘ and ``letter`` already do something: one of Talkies' own shortcuts, the
    other setting that is a letter (``own`` is the one being changed), a transform or a mode."""

    does = dict(TAKEN)
    for setting, what in LETTERS.items():
        if setting != own and (other := getattr(service.config.behavior, setting)):
            does[other.lower()] = what
    if letter in does:
        raise ValueError(f"⌃⌘{letter.upper()} already {does[letter]}")
    for name, binding in service.modes.keys(service.config.transform_keys).items():
        if _same_keys(f"Control+Super+{letter}", binding):
            raise ValueError(f"{name} already has ⌃⌘{letter.upper()}")


class Panel:
    _name = ""  # of the app it was opened over

    def __init__(self, service: TalkiesService) -> None:
        self._service = service
        self._target: str | None = None
        self._place: Future[Destination] | None = None
        self._answer = ""  # the last one given to a question about the meetings

    # ---- its key ---------------------------------------------------------------------------------

    @property
    def key(self) -> str:
        """The key that opens it with Control and Command held; "" for none. One the user gave a
        transform or a mode before there was a panel stays theirs."""

        config = self._service.config
        key = config.behavior.panel_key
        if not IS_MACOS or not key:
            return ""
        used = self._service.modes.keys(config.transform_keys).values()
        return "" if any(_same_keys(f"Control+Super+{key}", other) for other in used) else key

    def checked_key(self, key: str) -> str:
        """``key`` as Settings gives it, or ValueError saying what has it already."""

        key = key.lower()
        if not key:
            return ""
        if not (key.isascii() and key.isalnum()):
            raise ValueError("The panel’s key is a letter or a digit")
        check_letter(self._service, key, "panel_key")
        return key

    def apply_key(self) -> None:
        """Tell the listener, which only the Mac's has: at its start and after every change."""

        setter = getattr(self._service.hotkeys, "set_panel_key", None)
        if setter is not None:
            setter(self.key or None)

    # ---- opened ----------------------------------------------------------------------------------

    def toggle(self) -> dict[str, Any]:
        """Its key was pressed: the menu bar app shows it, or hides it. It is asked first, as the
        field is read on a thread of its own and nobody waits for that."""

        if not IS_MACOS:
            return {"ok": False, "error": "The panel is only on a Mac"}
        self.came_from()
        try:
            from .macos_app import post_toggle_panel

            post_toggle_panel()
        except Exception as exc:  # noqa: BLE001 - the panel is a courtesy, as the window is
            LOG.warning("Couldn't reach the menu bar app for the panel: %s", exc)
            return {"ok": False, "error": "Couldn't reach Talkies in the menu bar"}
        return {"ok": True}

    def came_from(self) -> None:
        injector = self._service.injector
        self._target = injector.capture_target()
        self._name = app_label(window_app_name(self._target)) if self._target else ""
        self._place = landing.note_start(injector, self._target) if self._target else None

    def view(self) -> dict[str, Any]:
        """What it shows before anything is typed."""

        read = self._place.result() if self._place and self._place.done() else None
        event = self._next()
        return {
            "ok": True,
            "service": self._service.status(),
            "items": newest(self._service.store),
            "into": self._name,
            "refused": PASSWORD if read is not None and secure(read) else "",
            "next": {
                "title": event.title.strip(),
                "start": event.start.isoformat(timespec="seconds"),
                "link": calendars.join_link(event) is not None,
            }
            if event
            else None,
        }

    def find(self, typed: str) -> dict[str, Any]:
        """What the palette finds, without the words of what is private."""

        found = finding.find(self._service.store, typed)
        for group in ("titled", "said"):
            found[group] = [_hidden(row) if row.get("private") else row for row in found[group]]
        return {"ok": True, **found}

    def snippets(self) -> dict[str, Any]:
        """Only the spoken names, requested explicitly by the panel's second step."""

        return {"ok": True, "triggers": sorted(self._service.config.snippets, key=str.casefold)}

    def copy_pin(self, request: dict[str, Any]) -> dict[str, Any]:
        """Resolve the full current text from the pin identity, never from caller-supplied text."""

        text = self._service.store.pinned_text(
            request.get("id"), request.get("created_at"), request.get("shown")
        )
        self._copy(text, private=True)
        return {"ok": True, "copied": True}

    def _snippet(self, trigger: str) -> str:
        name = " ".join(trigger.split()).casefold()
        text = next(
            (text for key, text in self._service.config.snippets.items() if key.casefold() == name),
            None,
        )
        if text is None:
            raise ValueError("That snippet is no longer there. Open Snippets again.")
        if not text.strip():
            raise ValueError("That snippet has no text to copy")
        return text

    def copy_snippet(self, trigger: str) -> dict[str, Any]:
        """Resolve the current text at copy time, regardless of any draft in the window."""

        self._copy(self._snippet(trigger), private=True)
        return {"ok": True, "copied": True}

    def adapt_snippet(self, trigger: str, shown: object, text: object) -> dict[str, Any]:
        """Copy one reviewed variation without saving it or replacing the spoken shortcut."""

        if self._snippet(trigger) != shown:
            raise ValueError("The saved snippet changed. Reopen it before copying.")
        if not isinstance(text, str) or not text.strip() or len(text) > 4000 or "\0" in text:
            raise ValueError("Use 1 to 4,000 characters of plain text for this copy.")
        self._copy(text, private=True)
        return {"ok": True, "copied": True}

    # ---- what is next ----------------------------------------------------------------------------

    def _next(self) -> calendars.Event | None:
        """The next meeting, from what was read of the calendar last: never a read of its own."""

        if not self._service.config.behavior.calendar_names:
            return None
        now = datetime.now().astimezone()
        coming = calendars.upcoming(self._service.calendar.cached_events() or (), now, within=AHEAD)
        return coming[0] if coming else None

    def join(self, start: str) -> dict[str, Any]:
        """Open the call shown as next and record it, as the pill's Join does a minute before."""

        from .daemon import CalendarOffer

        event = self._next()
        if event is None or event.start.isoformat(timespec="seconds") != start:
            return {"ok": False, "error": "That meeting isn’t the next one any more"}
        self._service._offer = CalendarOffer(event, "join_meeting", "offer", time.monotonic())
        return self._service.join_meeting()

    # ---- pasted ----------------------------------------------------------------------------------

    def keep_answer(self, answer: dict[str, Any]) -> dict[str, Any]:
        """Remember an answer about the meetings, so that it can be pasted: the page only ever
        names what to paste, and never hands over text of its own."""

        self._answer = _MARKS.sub("", str(answer.get("answer") or "")).replace("**", "").strip()
        return answer

    def paste(self, request: dict[str, Any]) -> dict[str, Any]:
        """Paste ``transcript_id`` ("text", or "heard": as it was heard) or the last answer
        ("answer") into the app the panel was opened over; with ``copy``, only copy it."""

        what = str(request.get("what") or "text")
        if what == "answer":
            text, private = self._answer, False
        else:
            item = self._service.store.get(int(request["transcript_id"]))
            if item is None or item["status"] == "cancelled":
                return {"ok": False, "error": "It was discarded"}
            private = is_private(item)
            heard = str(item.get("raw_text") or "") if what == "heard" else ""
            text = heard.strip() or str(item["text"] or "")
        if not text.strip():
            return {"ok": False, "error": "There are no words to paste"}
        if request.get("copy"):
            self._copy(text, private)
            return {"ok": True, "copied": True}
        target, read, self._place = self._target, self._place, None
        try:
            self._put(text, target, read)
        except NotWhereStarted as exc:
            why = str(exc) if exc.verdict not in WHY else WHY[exc.verdict]
            self._copy(text, private)
            self._service._say_now({"kind": "info", "message": "Copied, not pasted", "detail": why})
            return {"ok": True, "copied": True, "why": why}
        except InjectionError as exc:
            LOG.warning("The panel couldn't paste: %s", exc)
            theirs = isinstance(exc, CopiedMeanwhile)
            detail = "Something else was copied" if theirs else "It’s in History"
            self._service._say_now({"kind": "error", "message": "Couldn’t paste", "detail": detail})
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "pasted": True}

    def _put(self, text: str, target: str | None, read: Future[Destination] | None) -> None:
        """The checks of "Ask me where" (landing.py): into the very field, where that can be told
        from another; else into the app, unless it shows something that takes no text."""

        injector = self._service.injector
        if not target:
            raise NotWhereStarted(NOWHERE)
        start = landing.started(read, target)
        if secure(start) or secure(injector.capture_place(target)):
            raise NotWhereStarted(PASSWORD)
        self._service._typed = None  # spoken edits act on a fresh dictation only
        if landing.recognisable(injector, start):
            landing.paste_where_started(injector, text, start, submit=False, back=True)
        else:
            landing.paste_into_app(injector, text, target, submit=False, strict=False)

    def _copy(self, text: str, private: bool) -> None:
        """As copying from History does: what is private stays on this Mac."""

        if IS_MACOS and private:
            if not macos_pasteboard.copy_this_mac_only(text):
                raise ValueError("Couldn't copy this private item on this Mac alone")
        else:
            self._service.injector.inject(text, paste=False)


WHY = {
    place.MOVED: MOVED,
    place.UNKNOWN: NO_FIELD,
    NOWHERE: NOWHERE,
    PASSWORD: PASSWORD,
}


def _same_keys(one: str, other: str) -> bool:
    try:
        return _shortcut_parts(one) == _shortcut_parts(other)
    except ValueError:
        return False


def secure(found: Destination) -> bool:
    """Whether the keyboard is in a password field: by what the field says it is, or because
    macOS hides the keys typed now from every app but the one in front."""

    if not IS_MACOS:
        return False
    try:
        import Quartz

        from .context import _secure

        if found.field is not None and _secure(found.field):
            return True
        session = Quartz.CGSessionCopyCurrentDictionary()
        return bool(session and session.get("kCGSSessionSecureInputPID"))
    except Exception:  # noqa: BLE001 - not known to be one, as for every other paste
        LOG.debug("Could not tell whether this is a password field", exc_info=True)
        return False


def newest(store: Any) -> list[dict[str, Any]]:
    """The last dictations that have words, newest first. What was discarded is not among them."""

    rows = store.search(mode="dictation", include_discarded=False, limit=LOOKED_AT)
    with_words = [
        row for row in rows if row["status"] != "failed" and str(row["text"] or "").strip()
    ]
    shown = [finding._row(row, ()) for row in with_words[:NEWEST]]
    return [_hidden(row) if row.get("private") else row for row in shown]


def _hidden(row: dict[str, Any]) -> dict[str, Any]:
    """A private item's row: that it is there, when and where it was said, and none of it."""

    return {**row, "title": "", "begins": "", "found": None}


COMMANDS: dict[str, Callable[[Any, dict[str, Any]], dict[str, Any]]] = {
    "panel_view": lambda service, _request: service.panel.view(),
    "panel_find": lambda service, request: service.panel.find(str(request.get("query") or "")),
    "panel_snippets": lambda service, _request: service.panel.snippets(),
    "panel_adapt_snippet": lambda service, request: service.panel.adapt_snippet(
        str(request.get("trigger") or ""), request.get("shown"), request.get("text")
    ),
    "panel_copy_pin": lambda service, request: service.panel.copy_pin(request),
    "panel_copy_snippet": lambda service, request: service.panel.copy_snippet(
        str(request.get("trigger") or "")
    ),
}
