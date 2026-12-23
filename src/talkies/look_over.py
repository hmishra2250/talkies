"""Look a long dictation over before it goes to an agent: in blocks, in the words it was said in.

After a hands-free dictation of LONG_SECONDS or more the pill offers it, beside what became of the
words; with ``behavior.look_over`` at "always", or in a mode that says so, the words wait for it and
nothing is pasted before. The card (macos_look.py, web/js/look.js) is over the app in front, which
keeps its place: blocks are left out, moved and joined there, and what is left is pasted into the
app the words were for. The window has the same view for any long dictation or voice note.

The page names sentences by their numbers and never sends text: what is pasted is cut from History's
own row (blocks.py), so every word is the user's, and History keeps all of them whatever was left
out, with the shorter version beside them (LOOKED). How the page left a recording is kept for as
long as Talkies runs: Esc, or another dictation, takes nothing away.

A dictation that has been pasted already is changed where it stands when that can be checked, as a
spoken edit is (TextInjector.replace_typed); where it can't, the new text is only copied, or the
words would be there twice.
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import time
from collections.abc import Callable, Sequence
from concurrent.futures import Future
from datetime import datetime
from itertools import accumulate
from typing import TYPE_CHECKING, Any

from . import blocks, cues, finishing, landing, place, second_thoughts, while_talking
from .injector import (
    AccessibilityRequired,
    Destination,
    EditRefused,
    InjectionError,
    NotWhereStarted,
    window_app_name,
)
from .panel import NOWHERE, WHY, Panel
from .platform import IS_MACOS
from .store import is_private

if TYPE_CHECKING:
    from .daemon import TalkiesService
    from .finishing import Finish, Saved, Words

LOG = logging.getLogger("talkies.daemon")

OFFER, ALWAYS, OFF = "offer", "always", "off"
LONG_SECONDS = 60.0  # of speaking: from here on a dictation is offered, or waits
OFFER_MS = 10_000  # how long the pill offers it: there is a decision to take
THERE_TWICE = "The first is still there"  # why it was only copied
LOOKED = "looked_over"  # in a row's metadata: the version that was pasted or copied from here
KEPT = 50  # recordings whose card is kept as it was left


class LookOver:
    def __init__(self, service: TalkiesService) -> None:
        self._service = service
        self._from = Panel(service)  # the app it was opened over, and pasting there
        self.offered: int | None = None  # the last the pill offered, or that waits
        self._until = 0.0  # when the offer is over (time.monotonic)
        self._left: dict[int, dict[str, Any]] = {}  # how the card was left, by recording

    # ---- after a dictation (finishing.py) --------------------------------------------------------

    def suits(self, run: Finish, words: Words) -> bool:
        """Whether this dictation is one to look over: long, hands-free, more than one block, and
        for an app (an answer to an agent goes to it at once)."""

        active = run.active
        if run.mode != "dictation" or run.cancelled or active.question is not None:
            return False
        if not active.hands_free or (active.recorded or 0.0) < LONG_SECONDS or not words.text:
            return False
        found = cues.in_blocks(words.said, words.metadata, words.metadata.get("segments"))
        return len(found) > 1 or bool(_changes(found))

    def first(self, run: Finish, words: Words) -> bool:
        """Whether it waits to be looked over, with nothing pasted before."""

        chosen = run.profile.look_over and self.shows
        return chosen and not self._service.newer(run.active) and self.suits(run, words)

    def offer(self, run: Finish, words: Words, saved: Saved) -> dict[str, Any]:
        """What the pill has for it beside "Pasted in Slack": nothing, or its button."""

        self.offered = None
        offers = self._service.config.behavior.look_over != OFF
        if not offers or saved.transcript_id is None or self._service.newer(run.active):
            return {}
        if not (self.shows and self.suits(run, words)):
            return {}
        self.offered = saved.transcript_id
        self._until = time.monotonic() + OFFER_MS / 1000 + 1
        return {"second_action": "look_over", "auto_hide_ms": OFFER_MS}

    def held(
        self, run: Finish, words: Words, transcript_id: int | None, start: Destination | None
    ) -> landing.Held:
        """A dictation that waits to be looked over, and where it goes then."""

        start = start or Destination(run.active.target_window_id)
        return landing.Held(
            transcript_id,
            words.text,
            start,
            place.MOVED,
            app=run.active.app_name,
            named=not landing.recognisable(self._service.injector, start),
            look=True,
        )

    def ask(self, waiting: landing.Held) -> None:
        """The card for one that waits, over a pill that has the way back to it."""

        self.offered = waiting.transcript_id
        self._service._say(
            {
                "kind": "held",
                "message": f"“{landing.first_words(waiting.text)}”",
                "detail": "Not pasted yet",
                "action": "look_over",
                "second_action": "paste_back" if waiting.can_return else "paste_here",
                "auto_hide_ms": landing.HELD_PILL_MS,
            }
        )
        self.open()

    @property
    def near(self) -> int | None:
        """The recording whose card may be asked for any moment, for the menu bar app to have its
        page ready (macos_look.py). Polled: nothing here may take long."""

        waits = self._held(self.offered) is not None
        return self.offered if waits or time.monotonic() < self._until else None

    @property
    def shows(self) -> bool:
        """Whether there is a card to look it over on: on a Mac, or in the window elsewhere."""

        return IS_MACOS or bool(self._service.dashboard_url)

    def open(self) -> dict[str, Any]:
        """The pill's button, or a dictation that waits: the card comes up over the app in front,
        which is read first, before the card has the keyboard."""

        transcript_id = self.offered
        if transcript_id is None:
            return {"ok": False, "error": "Nothing to look over"}
        self._from.came_from()
        if not IS_MACOS:
            from .daemon import show_window

            show_window(f"look-{transcript_id}", self._service.dashboard_url)
            return {"ok": True}
        try:
            from .macos_app import post_look_over

            post_look_over(transcript_id)
        except Exception as exc:  # noqa: BLE001 - the words are in History, and the pill says so
            LOG.warning("Couldn't reach the menu bar app for the card: %s", exc)
            return {"ok": False, "error": "Couldn't reach Talkies in the menu bar"}
        return {"ok": True}

    # ---- the card --------------------------------------------------------------------------------

    def view(self, transcript_id: int) -> dict[str, Any]:
        """The blocks of a recording, and what can be done with them from here."""

        row, metadata = self._row(transcript_id)
        said, copied = _parts(row, metadata)
        found = cues.in_blocks(said, metadata, _timed(row, metadata))
        pieces = _sentences(found)
        held = self._held(transcript_id)
        way, into = self._way(transcript_id, held)
        left = self._left.get(transcript_id)
        numbers = accumulate((len(one.sentences) for one in found), initial=0)
        return {
            "ok": True,
            "id": transcript_id,
            "mode": row["mode"],
            "created_at": row["created_at"],
            "seconds": row.get("duration_seconds"),
            "stamp": _stamp(row),
            "play": bool(row.get("audio_path")) and any(one.start is not None for one in pieces),
            "way": way,  # "paste", "replace" what was pasted, or "copy"
            "into": into,
            # The app the whole of it was pasted into, where it stays when this is only copied.
            "there": finishing.app_label(str(row.get("app_name") or ""))
            if row["status"] == "pasted"
            else "",
            "waits": held is not None,
            "copies": len(metadata.get("copied") or []) if copied else 0,
            "sentences": [
                {"text": text, "title": title, "start": one.start, "end": one.end}
                for one in pieces
                for text, title in [cues.sentence_shown(one, metadata)]
            ],
            "blocks": list(numbers)[:-1],  # the sentence each begins with
            "changes": [
                {"old": one.old, "new": one.new, "sure": one.sure} for one in _changes(found)
            ],
            "left": left["as"] if left and left["stamp"] == _stamp(row) else None,
        }

    def keep(self, request: dict[str, Any]) -> dict[str, Any]:
        """How the card stands, after each thing done on it: opened again, it is as it was left.
        ``rows``: [{"of": [sentences], "gone": [those left out], "out": the whole block}]."""

        transcript_id = int(request["transcript_id"])
        self._left.pop(transcript_id, None)
        if rows := request.get("rows"):
            kept = {
                "rows": [
                    {
                        "of": [int(number) for number in one["of"]],
                        "gone": [int(number) for number in one.get("gone") or ()],
                        "out": bool(one.get("out")),
                    }
                    for one in rows
                ],
                "both": [int(number) for number in request.get("both") or ()],
            }
            self._left[transcript_id] = {"stamp": str(request["stamp"]), "as": kept}
            for oldest in list(self._left)[:-KEPT]:
                del self._left[oldest]
        return {"ok": True}

    def paste(self, request: dict[str, Any]) -> dict[str, Any]:
        """Paste what was left, or with ``copy`` only copy it. ``order``: a list for each
        block, in the order they are to be in, with the numbers of its sentences."""

        transcript_id = int(request["transcript_id"])
        try:
            return self._paste(transcript_id, request)
        except ValueError as exc:
            if transcript_id == self.offered:  # from the card, which has gone: the pill says it
                self._say("error", "Not pasted", str(exc))
            raise

    def _paste(self, transcript_id: int, request: dict[str, Any]) -> dict[str, Any]:
        row, metadata = self._row(transcript_id)
        if request.get("stamp") != _stamp(row):
            raise ValueError("It was changed in History meanwhile. Open it again")
        text = _arranged(row, metadata, request.get("order"))
        private = is_private(row)
        held, offered = self._held(transcript_id), self.offered
        way, _into = self._way(transcript_id, held)
        if request.get("copy") or way == "copy":
            self._from._copy(text, private)
            self._note(transcript_id, row, text, "copied")
            self._done(held)
            if transcript_id == offered and not request.get("copy"):  # the card, which has gone
                typed = self._service._typed
                there = typed is not None and typed.transcript_id == transcript_id
                self._say("done", "Copied", THERE_TWICE if there else "Copied")
            return {"ok": True, "copied": True}
        try:
            if way == "replace":
                self._replace(text)
            else:
                self._put(text, held)
        except (NotWhereStarted, EditRefused) as exc:
            why = THERE_TWICE if way == "replace" else str(exc)
            if isinstance(exc, NotWhereStarted):
                why = WHY.get(exc.verdict, why)
            self._from._copy(text, private)
            self._note(transcript_id, row, text, "copied")
            self._done(held)
            self._say("info", "Copied, not pasted", why)
            return {"ok": True, "copied": True, "why": why}
        except InjectionError as exc:
            LOG.warning("What was looked over couldn't be pasted: %s", exc)
            allow = isinstance(exc, AccessibilityRequired)
            self._say(
                "error", "Couldn’t paste", "Allow Accessibility" if allow else "Saved in history"
            )
            return {"ok": False, "error": str(exc)}
        self._pasted(text, transcript_id, way)
        self._note(transcript_id, row, text, "pasted")
        self._done(held)
        return {"ok": True, "pasted": True}

    def leave(self) -> dict[str, Any]:
        """Esc on the card: a dictation that waited stays in History, and only there."""

        held = self._held(self.offered)
        self.offered = None
        return self._service.leave_held() if held is not None else {"ok": True}

    # ---- the parts -------------------------------------------------------------------------------

    def _row(self, transcript_id: int) -> tuple[dict[str, Any], dict[str, Any]]:
        row = self._service.store.get(transcript_id)
        if row is None or row["status"] == "cancelled":
            raise ValueError("It was discarded")
        if row["mode"] not in {"dictation", "note"} or not str(row["text"] or "").strip():
            raise ValueError("There are no words to look over")
        try:
            metadata = json.loads(str(row.get("metadata_json") or "{}"))
        except json.JSONDecodeError:
            metadata = {}
        return row, metadata if isinstance(metadata, dict) else {}

    def _held(self, transcript_id: int | None) -> landing.Held | None:
        held = self._service._held
        waits = held is not None and held.look and held.transcript_id == transcript_id
        return held if waits else None

    def _way(self, transcript_id: int, held: landing.Held | None) -> tuple[str, str]:
        """How the words get there, and the name of the app they get to."""

        if held is not None:
            can = IS_MACOS or held.can_return
            return "paste" if can else "copy", finishing.app_label(held.app)
        if transcript_id != self.offered or not IS_MACOS:
            return "copy", ""  # from the window, which is itself in front
        typed = self._service._typed
        app = finishing.app_label(window_app_name(typed.target)) if typed else self._from._name
        if typed is None or typed.transcript_id != transcript_id or _terminal(typed.target):
            return "copy", app
        return "replace", app

    def _replace(self, text: str) -> None:
        typed = self._service._typed
        if typed is None:
            raise EditRefused("The dictation is no longer the last one")
        self._service._edit_watch.set()  # what is changed here is no fix to learn from
        self._service.injector.replace_typed(
            typed.versions[-1], text, target=typed.target, field=typed.field
        )
        typed.versions.append(text)

    def _put(self, text: str, held: landing.Held | None) -> None:
        start = held.start if held else None
        if start is None or not start.target:
            raise NotWhereStarted(NOWHERE)
        read: Future[Destination] = Future()
        read.set_result(start)
        self._from._put(text, start.target, read)

    def _pasted(self, text: str, transcript_id: int, way: str) -> None:
        service = self._service
        finishing.note_on_row(service.store.set_delivery, transcript_id, "pasted")
        if way == "paste":
            finishing.remember_paste(service, text, transcript_id)
        count = finishing.words_label(len(text.split()))
        target = service._typed.target if service._typed else None
        app = finishing.app_label(window_app_name(target)) if target else ""
        detail = f"→ {app}" if app else ""
        if way == "replace":
            detail = "Put in its place"
        undo = {"action": "undo_paste"} if way == "paste" else {}
        service._say_now({"kind": "done", "message": count, "detail": detail, **undo})

    def _note(self, transcript_id: int, row: dict[str, Any], text: str, how: str) -> None:
        """History shows the version that was used beside the whole, when it isn't the whole."""

        store = self._service.store
        try:
            if text.split() == str(row["text"]).split():
                store.update_metadata(transcript_id, {}, drop=(LOOKED,))
                return
            now = datetime.now().astimezone().isoformat(timespec="seconds")
            store.update_metadata(transcript_id, {LOOKED: {"text": text, "how": how, "at": now}})
        except (OSError, sqlite3.Error) as exc:  # it was pasted all the same
            LOG.warning("The shorter version couldn't be kept in History: %s", exc)

    def _done(self, held: landing.Held | None) -> None:
        self.offered = None
        if held is not None and self._service._held is held:
            self._service._held = None

    def _say(self, kind: str, message: str, detail: str) -> None:
        self._service._say_now({"kind": kind, "message": message, "detail": detail})


def _terminal(target: str | None) -> bool:
    from .injector import TERMINAL_APPS

    if IS_MACOS:
        return window_app_name(target) in TERMINAL_APPS
    from .injector import active_window_paste_shortcut

    return active_window_paste_shortcut(target) != "ctrl+v"


def _parts(row: dict[str, Any], metadata: dict[str, Any]) -> tuple[str, str]:
    """The words said, and what was copied while they were (while_talking.py)."""

    return while_talking.split(str(row["text"]), metadata.get("copied"))


def used(row: dict[str, Any] | None) -> str:
    """The version of a recording that was pasted or copied once it had been looked over."""

    metadata = json.loads(str(row.get("metadata_json") or "{}")) if row else {}
    record = metadata.get(LOOKED)
    text = record.get("text") if isinstance(record, dict) else None
    if not isinstance(text, str) or not text.strip():
        raise ValueError("There is no shorter version of it")
    return text


def _timed(row: dict[str, Any], metadata: dict[str, Any]) -> list[dict[str, Any]]:
    found = metadata.get("segments")
    return found if isinstance(found, list) else []


def _stamp(row: dict[str, Any]) -> str:
    """Changes with the text: the numbers of its blocks mean nothing after."""

    return hashlib.sha256(str(row["text"]).encode()).hexdigest()[:16]


def _sentences(found: Sequence[blocks.Block]) -> list[blocks.Sentence]:
    return [sentence for one in found for sentence in one.sentences]


def _changes(found: Sequence[blocks.Block]) -> list[second_thoughts.Change]:
    return second_thoughts.changes([one.text for one in _sentences(found)])


def _arranged(row: dict[str, Any], metadata: dict[str, Any], order: Any) -> str:
    """The text of the sentences in ``order``: a line between two blocks, a space in one. What was
    copied while talking follows, whatever was left out: the numbers point to it."""

    said, copied = _parts(row, metadata)
    found = cues.in_blocks(said, metadata, _timed(row, metadata))
    pieces = _sentences(found)
    if not isinstance(order, list) or not order:
        raise ValueError("There is nothing left to paste")
    groups = [[int(number) for number in group] for group in order]
    numbers = [number for group in groups for number in group]
    if len(set(numbers)) != len(numbers) or not set(numbers) <= set(range(len(pieces))):
        raise ValueError("Those aren’t its sentences")
    if numbers == list(range(len(pieces))) and len(groups) == 1:
        return said + copied
    heads: dict[int, str] = {}  # the cue of a sentence whose heading was left out with the first
    first = 0
    for one in found:
        after = first + len(one.sentences)
        if metadata.get("cues") and first not in numbers:
            heads |= dict.fromkeys(range(first, after), f"{one.title}\n")
        first = after
    return (
        "\n\n".join(
            heads.get(group[0], "") + " ".join(pieces[n].text for n in group)
            for group in groups
            if group
        )
        + copied
    )


READS = {"/api/look": "look_view"}  # ?id=12
WRITES = {
    # {"transcript_id", "stamp", "order": [[0], [2, 3]]}; {"copy": true} only copies.
    "/api/look/paste": ("look_paste", ("transcript_id", "stamp", "order", "copy")),
    "/api/look/keep": ("look_keep", ("transcript_id", "stamp", "rows", "both")),
    "/api/look/leave": ("look_leave", ()),
}


def _view(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    try:
        wanted = int(str(request.get("id") or ""))
    except ValueError:
        raise ValueError("Which recording?") from None
    return service.look.view(wanted)


COMMANDS: dict[str, Callable[[Any, dict[str, Any]], dict[str, Any]]] = {
    "look_view": _view,
    "look_keep": lambda service, request: service.look.keep(request),
    "look_leave": lambda service, _request: service.look.leave(),
}
