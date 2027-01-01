"""The requests behind Home and first-run setup: the dashboard's paths and what each one does.

They are here rather than in the daemon's long list of commands because they belong together and
to one page. The daemon asks ``run`` for a command it finds in ``COMMANDS``, outside its lock on
recordings: setup must answer while the first is being transcribed. The one that starts a recording
(Home's next meeting) does it as the pill's buttons do, through what takes that lock itself.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any

from . import (
    agent_todos,
    answerers,
    brief,
    calendars,
    clients,
    clips,
    connections,
    corrections,
    day,
    did,
    look_over,
    meeting_recall,
    next_call,
    notes_here,
    own_todos,
    panel,
    receipt,
    retention,
    share,
    sound_check,
    things,
    window_proof,
    words,
    written,
    year,
)
from .config import runtime_dir, write_private_file
from .looking import Looking
from .platform import IS_MACOS, in_words

# What the page asks for: path -> daemon command.
READS = {
    "/api/setup": "setup_status",
    # What was done with the dictation just made in setup (did.py): ?id=12.
    "/api/setup/did": "setup_did",
    "/api/home": "home_recall",
    "/api/home/pins": "home_pins",
    # Every to-do of the same meetings, done ones too: the list Home's few open (todos.js).
    "/api/todos": "home_todos",
    # A day as it was said, and an update made of it (day.js): ?first=2026-12-23&days=1.
    "/api/day": "home_day",
    # A year of talking, counted (year.js): ?year=2026, else the one to look back on.
    "/api/year": "home_year",
    # What here could answer a question about meetings, for when nothing does (answerers.js).
    "/api/answerers": "answerers",
    # The panel over any app (panel.py), and what it finds: ?query=launch.
    "/api/panel": "panel_view",
    "/api/panel/find": "panel_find",
    "/api/panel/snippets": "panel_snippets",
}
# What it does: path -> (daemon command, the body's fields that are passed on).
WRITES = {
    # {"step"} was gone through, or {"state": "started" | "done"}.
    "/api/setup": ("setup_mark", ("step", "state")),
    # The talk key and the microphone's level now ({"meter": true} opens the microphone).
    "/api/setup/live": ("setup_live", ("meter", "key", "words")),
    # Ask macOS only after the user chooses the permission's button in setup.
    "/api/setup/access": ("setup_access", ("key",)),
    "/api/setup/reveal-app": ("setup_reveal_app", ()),
    "/api/setup/paste": ("setup_ask_to_paste", ()),
    "/api/setup/prompts": ("setup_prompts", ()),
    "/api/setup/tones": ("setup_tones", ()),
    "/api/setup/restart": ("restart_service", ()),
    # What to keep: {"preset", "days"}, or one kind's days ({"setting", "days"}), and
    # {"confirmed"} once told what it deletes now.
    "/api/retention": ("set_retention", ("preset", "setting", "days", "confirmed")),
    # The update of a day, as the user left it: {"text"}.
    "/api/day/copy": ("copy_update", ("text",)),
    "/api/check/copy": ("copy_checked", ("transcript_id", "shown", "detail", "written")),
    # An action item on Home, ticked or not: {"meeting_id", "text", "done"}; and {"at"}, when it
    # was done, for a tick put back (⌘Z), with the assistant that did it. One added by hand
    # (own_todos.py) by its number: {"own"}.
    "/api/home/action": (
        "tick_action",
        ("meeting_id", "text", "done", "at", "own", "done_by", "done_note"),
    ),
    "/api/home/pin": ("home_pin", ("id", "pinned")),
    # The day one is due, {"day": "2026-12-31"}, or "" for none: {"meeting_id", "text", "day"}.
    "/api/todos/due": ("set_due", ("meeting_id", "text", "day", "own")),
    # The next meeting on Home, recorded and, with "join", its call opened: {"uid", "start"}.
    "/api/home/next": ("home_next", ("uid", "start", "join")),
    # Start one of the programs /api/answerers lists, or with "get" open its maker's page: {"id"}.
    "/api/answerers": ("answerer_open", ("id", "get")),
    # The to-do list as text, to paste elsewhere: the open ones, or {"done": true}.
    "/api/todos/copy": ("copy_todos", ("done",)),
    # The panel shown or hidden; a row of it pasted ({"what": "heard"}, "answer") or copied
    # ({"copy": true}); and the call it says is next, by when it starts.
    "/api/panel": ("panel", ()),
    "/api/panel/paste": ("panel_paste", ("transcript_id", "what", "copy")),
    "/api/panel/join": ("panel_join", ("start",)),
    "/api/panel/pins/copy": ("panel_copy_pin", ("id", "created_at", "shown")),
    "/api/panel/snippets/copy": ("panel_copy_snippet", ("trigger",)),
    "/api/panel/snippets/adapt": ("panel_adapt_snippet", ("trigger", "shown", "text")),
    # What the banner says of a damaged settings file or history was read: {"short"}, its name.
    "/api/troubles/seen": ("trouble_seen", ("short",)),
}
PAGE = 500  # the most rows one search gives
ENDS_WITHIN_SECONDS = 60.0  # longer than Talkies takes to let go of everything
TOLD_SECONDS = 5.0  # longer than the window waits between two looks (POLL_MS in core.js)
BY_ITSELF, WITHIN_SECONDS = 3, 600.0  # the most restarts nobody asked for, and in how long
RECORDING = "Talkies is recording or transcribing: restart it when that’s done"


def _setup_status(service: Any, _request: dict[str, Any]) -> dict[str, Any]:
    from .macos_bundle import launched_app

    status = service.first_run.status()
    if IS_MACOS and launched_app():
        status["can_reveal_app"] = True
    return status


def _setup_reveal_app(_service: Any, _request: dict[str, Any]) -> dict[str, Any]:
    """Show the actual responsible app, never a path supplied by the dashboard."""
    from .companion import show_file
    from .macos_bundle import launched_app

    if not IS_MACOS or not (app := launched_app()):
        raise ValueError("Open the installed Talkies app to check its permissions.")
    show_file(app)
    return {"ok": True}


def _setup_mark(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    step, state = request.get("step"), request.get("state")
    return {
        "ok": True,
        **service.first_run.progress.mark(
            step=str(step) if step else None, state=str(state) if state else None
        ),
    }


def _setup_did(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    item = service.store.get(int(request.get("id") or 0))
    if item is None:
        raise ValueError("That dictation isn’t in History any more")
    spoken = service.config.transcription.language or ""
    return {
        "ok": True,
        **did.with_dictation(
            item,
            typing_wpm=service.config.behavior.typing_wpm,
            language="" if spoken == "auto" else spoken,
        ),
    }


def _setup_live(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    return service.first_run.live(
        meter=request.get("meter") is True,
        key=request.get("key") is True,
        words=request.get("words") is True,
    )


def _setup_access(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    key = request.get("key")
    if key not in ("input_monitoring", "accessibility"):
        raise ValueError("Choose Input Monitoring or Accessibility")
    if not IS_MACOS:
        raise ValueError("These permissions are available on macOS")
    from .macos import request_permission

    request_permission(key)
    return service.first_run.status()


def _ask_to_paste(service: Any, _request: dict[str, Any]) -> dict[str, Any]:
    return service.first_run.ask_to_paste()


def _setup_tones(service: Any, _request: dict[str, Any]) -> dict[str, Any]:
    return service.first_run.preview_tones()


def _setup_prompts(service: Any, _request: dict[str, Any]) -> dict[str, Any]:
    return service.first_run.preview_prompts()


def busy_with(service: Any) -> str:
    """What a restart would cut short, as the page says it; "" when there is nothing."""

    # Under the lock a recording starts and ends with: between the two it is in neither place
    # that ``idle`` looks. Never waited for: whoever has it is starting or ending one.
    if not service._capture_lock.acquire(blocking=False):
        return RECORDING
    try:
        if not service.idle:
            return RECORDING
    finally:
        service._capture_lock.release()
    if service._retrying:
        return "Talkies is transcribing a recording again: restart it when that’s done"
    if service.download.running:
        return "The speech model is still downloading: restart Talkies when it’s here"
    if service.meaning.download.running:
        return "The model for Ask is still downloading: restart Talkies when it’s here"
    if service._writing_up or service._separating:
        return "Talkies is still working on a meeting: restart it when that’s done"
    if service.files.busy:
        return "Talkies is still transcribing a file: restart it when that’s done"
    if service.takeout.running:
        return "Talkies is still taking everything out: restart it when that’s done"
    if service.questions.waiting:
        return "A coding agent is waiting for your answer: restart Talkies after it"
    return ""


def cut_short(service: Any) -> list[str]:
    """What quitting now would cut short, a sentence for each, as the user is asked about it."""

    said = []
    active = service.active
    if active is not None:
        what = {"meeting": "A meeting", "note": "A voice note"}.get(active.mode, "A dictation")
        said.append(f"{what} is being recorded. It would end here, and not be transcribed.")
    if service._finishing:
        said.append("What you said last is still being transcribed. It would not be pasted.")
    if service._edits:
        said.append("A model is still editing your text. That would be lost.")
    if service._writing_up:
        said.append("A meeting’s notes are still being written. They would be lost.")
    if service._separating:
        said.append("Talkies is still telling a meeting’s voices apart. That would be lost.")
    if service._retrying:
        said.append("A recording is still being transcribed again.")
    if service.files.busy:
        said.append("A file is still being transcribed.")
    if service.download.running or service.meaning.download.running:
        said.append("A model is still downloading.")
    if service.takeout.running:
        said.append("Talkies is still taking everything out.")
    if service.questions.waiting:
        said.append("A coding agent is waiting for your answer.")
    if active is not None or service._finishing:
        said.append("The sound is kept: Try again in History transcribes it later.")
    return said


def _app_running() -> bool:
    """Whether the Mac's menu bar app is there: it starts the service again when it ends."""

    if not IS_MACOS:
        return False
    from .macos_app import app_running

    return app_running()


def _restart(service: Any, _request: dict[str, Any]) -> dict[str, Any]:
    if why := busy_with(service):
        raise ValueError(why)
    if not _app_running():  # nothing would start Talkies again
        raise ValueError("Run “talkies restart” in a terminal")
    service.restart_requested = True
    return {"ok": True}


def _once_more() -> bool:
    """Whether Talkies may restart by itself once more, which is noted. Were macOS to go on telling
    the new process no, it would never end: then the window has a button for it."""

    path, now = runtime_dir() / "own-restarts.json", time.time()
    try:
        kept = json.loads(path.read_text(encoding="utf-8"))
        lately = [at for at in kept if 0 <= now - at < WITHIN_SECONDS]
    except (OSError, ValueError, TypeError):
        lately = []
    if len(lately) >= BY_ITSELF:
        return False
    write_private_file(path, json.dumps([*lately, now]) + "\n")
    return True


def start_again(service: Any, now: float | None = None) -> None:
    """Restart by itself, for a permission macOS tells only a new process. The window is told
    first (``starting_again`` in /api/health): for some seconds it finds nobody there, which looks
    like a fault right after the user did as asked. It waits while something is under way."""

    current = time.monotonic() if now is None else now
    if not service.starting_again:
        if _app_running() and _once_more():  # without the app nothing would start Talkies again
            service.starting_again = current
    elif current - service.starting_again >= TOLD_SECONDS and not busy_with(service):
        service.restart_requested = True


def ends_now(service: Any) -> bool:
    """Whether the service is to end for the restart asked for a moment ago (in setup, or by
    start_again). Something begun since is not cut short, and the restart is dropped: it would
    otherwise come by itself when a meeting ends, long after. The page says that Talkies didn't
    restart. Once it is to end, no recording begins: it would be cut off."""

    if not service.restart_requested:
        return False
    if service._capture_lock.acquire(blocking=False):
        try:
            if not busy_with(service):
                service._held_until = time.monotonic() + ENDS_WITHIN_SECONDS
                return True
        finally:
            service._capture_lock.release()
    service.restart_requested = False
    return False


def _set_retention(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    setting = str(request.get("setting") or "")
    days = request.get("days", retention.DEFAULT_DAYS)
    preset = str(request.get("preset") or "")
    result = retention.save(
        retention.one_setting(setting, days) if setting else retention.settings_for(preset, days),
        store=service.store,
        behavior=service.config.behavior,
        set_option=service.set_option,
        confirmed=request.get("confirmed") is True,
    )
    if result["saved"] and not setting:
        service.first_run.progress.mark(step="keep")
    return {"ok": True, **result, "retention": retention.current(service.config.behavior)}


def _home_recall(service: Any, _request: dict[str, Any]) -> dict[str, Any]:
    # All of the period, however many meetings that is. With none in it, the last few before: Home
    # says something else to someone who never recorded one.
    rows = service.store.written_since(meeting_recall.period())
    recalled = meeting_recall.recall(
        rows or service.store.written_since(None, limit=5),
        own=own_todos.items(own_todos.rows(service.store), private=True),
    )
    return {
        "ok": True,
        **recalled,
        "next": _next_meeting(service),
        "ended": meeting_recall.ended(rows),
        "to_retry": service.store.to_retry(),
        "to_copy": service.store.to_copy(),
        "pins": service.store.home_pins(),
    }


def _home_pin(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    return {
        "ok": True,
        "pins": service.store.set_home_pin(request.get("id"), request.get("pinned")),
    }


def _home_pins(service: Any, _request: dict[str, Any]) -> dict[str, Any]:
    return {"ok": True, "pins": service.store.home_pins()}


def _next_meeting(service: Any) -> dict[str, Any] | None:
    """The calendar's next meeting, within the hour, with the line of its brief worth reading
    now. None without a calendar, while a meeting records, or when none is near."""

    coming = service._upcoming if service.config.behavior.calendar_names else None
    if not coming or (service.active is not None and service.active.mode == "meeting"):
        return None
    event = coming["event"]
    try:
        if datetime.fromisoformat(event["end"]) <= datetime.now().astimezone():
            return None
    except (KeyError, ValueError):
        return None
    line = None
    if made := coming.get("brief") or next_call.last_time(service, coming):
        line = meeting_recall.worth_knowing(service._shown_brief(made), event)
    return {
        **{key: event.get(key) or "" for key in ("title", "start", "end", "uid")},
        "people": [person["name"] for person in event.get("attendees") or []],
        "call": bool(event.get("link")),
        "line": line,
    }


def _start_next(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    """Home's Record, or Join and record: what the pill offers as a meeting starts, whenever the
    user asks for it here."""

    from .daemon import CalendarOffer  # which imports this module

    uid, start = str(request.get("uid") or ""), str(request.get("start") or "")
    for event in service.calendar.cached_events() or []:
        if event.uid == uid and event.start.isoformat(timespec="seconds") == start:
            break
    else:
        raise ValueError("That meeting is no longer in your calendar")
    # Answered here, so the pill doesn't offer it as well.
    service._offered.update(service._offer_key(kind, event) for kind in ("join", "record"))
    if request.get("join") is True:
        service._offer = CalendarOffer(event, "join_meeting", "offer", time.monotonic())
        return service.join_meeting()
    return service.start("meeting", event=calendars.Match(event, "offer"))


def _answerers(service: Any, _request: dict[str, Any]) -> dict[str, Any]:
    return {"ok": True, "found": answerers.found(service.config.behavior)}


def _open_answerer(_service: Any, request: dict[str, Any]) -> dict[str, Any]:
    if request.get("get"):
        answerers.get(str(request.get("id") or ""))
        return {"ok": True, "say": "It opened in your browser"}
    return {"ok": True, "say": answerers.start(str(request.get("id") or ""))}


def _home_todos(service: Any, _request: dict[str, Any]) -> dict[str, Any]:
    since = meeting_recall.period()
    own = own_todos.items(own_todos.rows(service.store), since=since, private=True)
    items = meeting_recall.todos(service.store.written_since(since), since=since, own=own)
    items = agent_todos.with_ticked(service.store, items)
    return {"ok": True, "items": window_proof.grouped(items), "days": meeting_recall.RECENT_DAYS}


def _all(store: Any, period: Looking) -> list[dict[str, Any]]:
    """Every row of a period: the store gives no more than a page at a time."""

    rows: list[dict[str, Any]] = []
    while True:
        last = {"before_id": rows[-1]["id"], "before_at": rows[-1]["created_at"]} if rows else {}
        page = store.search(limit=PAGE, looked=period, include_discarded=False, **last)
        rows += page
        if len(page) < PAGE:
            return rows


def _home_day(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    days = min(31, max(1, int(request.get("days") or 1)))
    today = datetime.now().astimezone().date()
    try:
        first = date.fromisoformat(str(request.get("first") or today.isoformat()))
    except ValueError:
        raise ValueError("That is no day Talkies can read") from None
    period = Looking(since=first, until=first + timedelta(days=days))
    rows = _all(service.store, period)
    until = day.between(first, days)[1]
    since = meeting_recall.period(until)
    own = own_todos.items(own_todos.rows(service.store), since=since, until=until)
    said = day.said(rows, service.store.written_since(since), first=first, days=days, own=own)
    # The nearest day with anything on it, each way: past an empty weekend at one press.
    near = {
        "before": day.dated(service.store.said_next_to(first, before=True)),
        "after": day.dated(service.store.said_next_to(first + timedelta(days=days))),
    }
    return {"ok": True, "today": today.isoformat(), **near, **said}


def _home_year(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    now = datetime.now().astimezone()
    asked = str(request.get("year") or "")
    which = int(asked) if asked.isdigit() and len(asked) == 4 else year.shown(now.date())
    return {
        "ok": True,
        **year.of(
            service.store.spoken(now),
            service.store.meeting_times(now),
            which,
            today=now.date(),
            typing_wpm=service.config.behavior.typing_wpm,
        ),
    }


def _copy_update(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    text = str(request.get("text") or "").strip()
    if not text:
        raise ValueError("There is nothing to copy")
    service.injector.inject(text, paste=False)
    return {"ok": True, "chars": len(text)}


def tick_action(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    if request.get("own"):
        return own_todos.tick(service, request)
    meeting_id = int(request.get("meeting_id") or 0)
    text = str(request.get("text") or "").strip()
    done = request.get("done", True) is not False
    # From the look to the save under the lock a write-up begins with: one that began in between
    # would lose the tick, or be lost to it.
    with service._writing_lock:
        row = service.store.get(meeting_id)
        if row is None or row.get("mode") != "meeting":
            raise ValueError("That meeting is no longer in History")
        if refused := service._assistant_refusal(request, row):
            raise ValueError(refused)
        if meeting_id in service._writing_up:
            raise ValueError("Talkies is writing this meeting up: try again when that’s done")
        metadata = json.loads(str(row.get("metadata_json") or "{}"))
        summary = brief.tick(str(metadata.get("summary") or ""), text, done)
        if summary is None:
            raise ValueError("Its write-up has changed since: open the meeting to see it")
        # When, for the update of the day it was done (day.py), and who did, when it was an
        # assistant (agent_todos.py).
        ticked, ticked_by = (
            {**kept} if isinstance(kept := metadata.get(key), dict) else {}
            for key in ("ticked", "ticked_by")
        )
        was, was_by = ticked.pop(text, None), ticked_by.pop(text, None)
        if done:
            if by := own_todos.done_by(request):
                ticked_by[text] = by
            at = request.get("at")
            when = datetime.fromisoformat(str(at)) if at else datetime.now()
            ticked[text] = when.astimezone().isoformat(timespec="seconds")
        kept_by = {"ticked_by": ticked_by} if ticked_by or "ticked_by" in metadata else {}
        service.store.update_metadata(meeting_id, {"summary": summary, "ticked": ticked, **kept_by})
    # Outside it: this reads the newest write-up itself, under the note's own lock.
    note_error = service._sync_note(meeting_id)
    more = {key: value for key, value in (("at", was), ("note_error", note_error)) if value}
    return {"ok": True, "done": done, **more, **(was_by or {})}


COMMANDS: dict[str, Callable[[Any, dict[str, Any]], dict[str, Any]]] = {
    "setup_status": _setup_status,
    "setup_mark": _setup_mark,
    "setup_live": _setup_live,
    "setup_access": _setup_access,
    "setup_reveal_app": _setup_reveal_app,
    "setup_did": _setup_did,
    "setup_ask_to_paste": _ask_to_paste,
    "setup_prompts": _setup_prompts,
    "setup_tones": _setup_tones,
    "restart_service": _restart,
    "trouble_seen": lambda service, request: service.trouble_seen(str(request.get("short") or "")),
    "set_retention": _set_retention,
    "home_recall": _home_recall,
    "home_pin": _home_pin,
    "home_pins": _home_pins,
    "home_todos": _home_todos,
    "home_day": _home_day,
    "home_year": _home_year,
    "copy_update": _copy_update,
    "copy_checked": written.copy_checked,
    "home_next": _start_next,
    "tick_action": tick_action,
    "set_due": window_proof.set_due,
    "answerers": _answerers,
    "answerer_open": _open_answerer,
    "proofs": window_proof.proofs,
    "copy_todos": window_proof.copy_todos,
    **panel.COMMANDS,
    **agent_todos.COMMANDS,  # asked by an assistant or a terminal, never by the page
}
# The pages with a module of their own.
for _page in (
    words,
    things,
    look_over,
    share,
    sound_check,
    corrections,
    notes_here,
    next_call,
    own_todos,
    receipt,
    clients,
    clips,
    connections,
):
    READS |= _page.READS
    WRITES |= _page.WRITES
    COMMANDS |= _page.COMMANDS

LIMITS = {**things.LIMITS, **corrections.LIMITS}  # the most a page may send, where that is much


def run(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    try:
        return COMMANDS[str(request["command"])](service, request)
    except (ValueError, TypeError, RuntimeError, OSError) as exc:
        return {"ok": False, "error": in_words(exc)}
