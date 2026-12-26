"""The one door out of this computer: every path by which Talkies, or a program it starts, can
reach the network or hand your words to something that does, goes through here.

    with outbound.leave(outbound.Trip("sent", "Slack", why="send_to", words=812, items=items)):
        ...  # connect, and send

``leave`` does three things, in this order:

1. It refuses when "Never send anything" is on (``Blocked``, whose text says so to the user).
2. It writes the trip down (ledger.py) before anything leaves. **When it can't, nothing leaves**
   (``NotRecorded``). A record with holes in it would be worse than none, and a refusal costs
   little: dictation needs no network, a rewrite that is refused pastes the words as spoken, and
   a send can be pressed again. Only the first writing counts: a trip whose end can't be written
   has still happened, so that is logged and nothing more.
3. It writes down how the trip ended.

Two things keep the record whole. ``guard`` makes a Talkies process refuse any connection off this
computer while no trip is open, whichever Python library makes it (compiled code that opens a
socket itself is out of its sight). And tests/test_outbound_only.py
reads the source: a module that connects, opens a link or starts a cloud program outside
``leave`` fails the build.

What it can't see is what other programs do next: an assistant that read a transcript, a file you
sync, something you paste yourself. The page says so (web/js/ledger.js).
"""

from __future__ import annotations

import contextlib
import http.client
import ipaddress
import logging
import os
import re
import ssl
import sys
import threading
import time
import tomllib
import urllib.request
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, replace
from typing import Any, TypeVar

from . import ledger
from .config import config_dir
from .platform import settings_page

LOG = logging.getLogger(__name__)
T = TypeVar("T")

# What a trip carries:
SENT = "sent"  # your words, to a service
HANDED = "handed"  # your words, put into another app: they leave when you press Return there
READ = "read"  # your words, read by an assistant through MCP
FETCHED = "fetched"  # nothing of yours: a model, a calendar, an update
OPENED = "opened"  # nothing of yours: a link, opened in your browser
YOURS = (SENT, HANDED, READ)

_REFUSALS = {
    SENT: "Not sent: {switch}",
    HANDED: "Not handed over: {switch}",
    READ: "The user has turned on “Never send anything” in Talkies, so assistants can’t read "
    "from it. They can turn it off in Settings, Privacy",
    FETCHED: "Not downloaded: {switch}",
    OPENED: "Not opened: {switch}",
}


class Blocked(ConnectionError):
    """Nothing left this computer; the text says why, to the user."""


class NotRecorded(Blocked):
    """It couldn't be written down, so it didn't leave."""


@dataclass(frozen=True, slots=True)
class Trip:
    kind: str
    who: str  # where it goes: "Anthropic", "Slack", "Hugging Face", "Claude Code"
    why: str = ""  # a key the page has words for: write_up, ask, chat, edit, rewrite, shadow...
    what: str = ""  # the sort of thing, never the thing: "notes and transcript", "Parakeet v3"
    words: int = 0  # how many of the user's words
    via: str = ""  # the program that carried it: "Claude Code"
    items: tuple[ledger.Item, ...] = ()
    daily: bool = False  # repeated often (a calendar): one row a day, counted


class Going:
    """A trip under way. ``left`` is False until something has gone, where that is known."""

    def __init__(self, trip: Trip, row: int, *, left: bool) -> None:
        self.trip = trip
        self.row = row
        self.left = left
        self.failed = False
        self.stop: Callable[[], None] | None = None  # kills it (a cloud program's run)


# The switch -------------------------------------------------------------------------------------

_switch_seen: tuple[Any, bool] | None = None


def never() -> bool:
    """Whether "Never send anything" is on. Read from config.toml each time (again only when it
    has changed), so that the service, a terminal and an assistant's MCP server all agree. A
    config that can't be read counts as on."""

    global _switch_seen
    path = config_dir() / "config.toml"
    try:
        stat = path.stat()
        seen = (str(path), stat.st_mtime_ns, stat.st_size, stat.st_ino)
        if _switch_seen is not None and _switch_seen[0] == seen:
            return _switch_seen[1]
        with path.open("rb") as handle:
            behavior = tomllib.load(handle).get("behavior")
    except FileNotFoundError:
        return path.is_symlink()  # a link to a file that isn't there says nothing either way
    except (OSError, ValueError) as exc:
        LOG.warning("Couldn't read whether “Never send anything” is on, so nothing leaves: %s", exc)
        return True
    # As load_config has it: anything but a plain false, or a file without it, is on.
    on = behavior is not None and (
        not isinstance(behavior, dict) or behavior.get("never_send", False) is not False
    )
    _switch_seen = (seen, on)
    return on


def switch() -> str:
    """What stopped a trip, and where to change it."""

    return f"“Never send anything” is on ({settings_page()}, Privacy)"


def refusal(kind: str) -> str:
    return _REFUSALS.get(kind, _REFUSALS[SENT]).format(switch=switch())


def check(trip: Trip) -> None:
    """Raise Blocked when the switch is on, and write down that something was stopped."""

    if _staying:  # nothing the user asked for: a model is about to be found on disk (or_here)
        raise Blocked("This part of Talkies works without the network")
    if not never():
        return
    with contextlib.suppress(Exception):  # nothing leaves either way
        ledger.add(**_columns(replace(trip, daily=True)), state=ledger.BLOCKED)
    LOG.info("Stopped by “Never send anything”: %s to %s (%s)", trip.kind, trip.who, trip.why)
    raise Blocked(refusal(trip.kind))


def _columns(trip: Trip) -> dict[str, Any]:
    _unnumbered.update(made for item, made in trip.items if item is None)
    return {
        "kind": trip.kind,
        "who": trip.who,
        "via": trip.via,
        "why": trip.why,
        "what": trip.what,
        "words": trip.words,
        "items": trip.items,
        "daily": trip.daily,
    }


def refused(trip: Trip) -> str:
    """``check`` as an answer: why it can't leave, or "" when it may."""

    try:
        check(trip)
    except Blocked as exc:
        return str(exc)
    return ""


# A trip -----------------------------------------------------------------------------------------

_here = threading.local()  # .open: this thread's trips
_everywhere: list[Going] = []  # trips whose library connects from threads of its own
_running: list[Going] = []  # every trip under way, for stop_all
_lock = threading.Lock()


def _open_trips() -> list[Going]:
    return [*getattr(_here, "open", ()), *_everywhere]


@contextlib.contextmanager
def leave(trip: Trip, *, everywhere: bool = False, left: bool = True) -> Iterator[Going]:
    """Around everything that leaves; see the module. Inside another trip of the same kind to
    the same place, it is part of that one.

    ``everywhere``: connections from any of this process's threads belong to it (a download).
    ``left=False``: the caller says when something has gone, by setting ``left``; until then a
    failure is recorded as nothing sent.
    """

    outer = next(
        (g for g in _open_trips() if (g.trip.kind, g.trip.who) == (trip.kind, trip.who)), None
    )
    if outer is not None:
        yield outer
        return
    check(trip)
    try:
        row = ledger.add(**_columns(trip))
    except Exception as exc:  # noqa: BLE001 - whatever the reason, it isn't written down
        LOG.exception("The record of what left this computer couldn't be written")
        raise NotRecorded(
            "Nothing was sent: Talkies couldn’t write it in its record of what left this "
            f"computer ({exc})"
        ) from exc
    going = Going(trip, row, left=left)
    with _lock:
        _running.append(going)
        if everywhere:
            _everywhere.append(going)
    if not everywhere:
        if not hasattr(_here, "open"):
            _here.open = []
        _here.open.append(going)
    try:
        yield going
    except BaseException:
        _ended(going, ledger.FAILED if going.left else ledger.UNSENT)
        raise
    else:
        done = ledger.FAILED if going.failed else ledger.DONE
        _ended(going, done if going.left else ledger.UNSENT)
    finally:
        with _lock:
            _running.remove(going)
            if everywhere:
                _everywhere.remove(going)
        if not everywhere:
            _here.open.remove(going)


def _ended(going: Going, state: str) -> None:
    try:
        ledger.end(going.row, state)
    except Exception as exc:  # noqa: BLE001 - it is written down that it left; see the module
        LOG.warning("Couldn't record how a trip to %s ended: %s", going.trip.who, exc)


def stop_all() -> None:
    """The switch was just turned on: the cloud programs running now are killed. What they
    have been given already has left, and stays in the record."""

    with _lock:
        running = [going.stop for going in _running if going.stop is not None]
    for stop in running:
        stop()


def words(*texts: object) -> int:
    return sum(len(str(text or "").split()) for text in texts)


def item(row: Any) -> ledger.Item:
    """The reference to a History row."""

    return int(row["id"]), str(row["created_at"] or "")


def recording(started_at: Any) -> ledger.Item:
    """The reference to what is being recorded now, or an edit under way: by its start, until
    ``saved`` gives its number in History."""

    return None, started_at if isinstance(started_at, str) else started_at.isoformat()


_unnumbered: set[str] = set()  # starts of recordings this process wrote trips about


def saved(
    transcript_id: int,
    *,
    started_at: Any,
    get: Callable[[int], Any],
    followed: bool = False,
    found: bool = False,
) -> None:
    """A recording is in History now, as said, or as one to transcribe again: what was sent
    about it before (its rewrite, its chat) points to it. ``followed``: other processes may have
    written about it too (an assistant reading along through MCP). ``found``: by its audio, at
    the start after one that may have given it up as lost. Never raises."""

    def number() -> tuple[int, str]:
        return transcript_id, str(get(transcript_id)["created_at"])

    _number(started_at, followed or found, number, found=found)


def lost(started_at: Any, *, followed: bool = False) -> None:
    """The recording couldn't be saved at all, though words of it may have left: the page says
    so where it would have linked to it. Nothing to do when ``saved`` was called. Never raises."""

    _number(started_at, followed, lambda: (ledger.LOST, recording(started_at)[1]))


def _number(
    started_at: Any, followed: bool, number: Callable[[], tuple[int, str]], *, found: bool = False
) -> None:
    started = recording(started_at)[1]
    if not followed and started not in _unnumbered:
        return  # nothing was sent about it: a dictation doesn't wait for the record
    _unnumbered.discard(started)
    try:
        ledger.link(started, *number(), found=found)
    except Exception as exc:  # noqa: BLE001 - what is in History stays; only the link is missing
        LOG.warning("Couldn't link a trip to its recording: %s", exc)


# Cloud programs (Claude Code, Codex) -------------------------------------------------------------


class About:
    """The gate a cloud program's run passes just before the prompt is written to it
    (llm.cli.run_cli), with what the run is for."""

    def __init__(self, gate: Any, why: str, count: int, what: str, items: Any) -> None:
        self.gate = gate
        self.why, self.words, self.what = why, count, what
        self.items = tuple(items)

    def __call__(self, kill: Callable[[], None]) -> Callable[[], None]:
        return self.gate(kill) if self.gate is not None else lambda: None


def about(
    gate: Any, why: str, *, words: int = 0, what: str = "", items: Iterable[ledger.Item] = ()
) -> About:
    """``gate`` with what the run is for. A run whose gate says nothing is recorded all the
    same, with the words of its whole prompt."""

    return About(gate, why, words, what, items)


def to_company(gate: Any, prompt: str, *, who: str, via: str) -> Trip:
    """The trip a cloud program's run makes."""

    if not isinstance(gate, About):
        return Trip(SENT, who, words=words(prompt), via=via)
    count = gate.words or words(prompt)
    return Trip(SENT, who, gate.why, gate.what, count, via, gate.items)


# Assistants (MCP) --------------------------------------------------------------------------------

READING_ON = 15 * 60.0  # reads of the same thing this close together are one row
_readings: dict[tuple[Any, ...], tuple[int, float]] = {}
_reading = threading.Lock()  # an MCP server may answer two requests at once


def read_by(client: str, what: str, count: int, items: Iterable[ledger.Item] = ()) -> None:
    """An assistant is about to be given ``count`` words. Raises Blocked, and it isn't given
    them. An assistant following a meeting asks every few seconds: that is one row, counted."""

    trip = Trip(READ, client, "read", what, count, "MCP", tuple(items))
    check(trip)
    key = (client, what, trip.items)
    with _reading:
        row, at = _readings.get(key, (0, 0.0))
        try:
            if not row or time.monotonic() - at > READING_ON or not ledger.more(row, count):
                row = ledger.add(**_columns(trip), state=ledger.DONE)
        except Exception as exc:  # noqa: BLE001 - as in leave
            LOG.exception("The record of what left this computer couldn't be written")
            raise NotRecorded(
                "Talkies couldn’t write this reading in its record of what left this computer "
                f"({exc}), so it gave nothing"
            ) from exc
        _readings[key] = (row, time.monotonic())


# Connecting --------------------------------------------------------------------------------------


def _under_way() -> Going:
    trips = _open_trips()
    if not trips:
        raise Blocked("Talkies tried to connect without recording it, so it didn’t")
    return trips[0]


def https(
    host: str, port: int | None = None, *, timeout: float, context: ssl.SSLContext | None = None
) -> http.client.HTTPSConnection:
    """A connection for the trip under way."""

    _under_way()
    return http.client.HTTPSConnection(host, port, timeout=timeout, context=context)


def urlopen(request: Any, *, timeout: float, handlers: Iterable[Any] = ()) -> Any:
    """urllib's urlopen, for the trip under way."""

    _under_way()
    return urllib.request.build_opener(*handlers).open(request, timeout=timeout)


def open_target(target: str, trip: Trip) -> None:
    """Open a link, or an app, in a trip of its own."""

    from .companion import open_target as start

    with leave(trip):
        start(target)


@contextlib.contextmanager
def download(what: str, *, who: str = "Hugging Face", offline: bool = False) -> Iterator[None]:
    """Around a download, or a look at whether there is something to download. With ``offline``
    there is none to record: the caller only looks at what is already here."""

    if offline:
        yield
        return
    with leave(Trip(FETCHED, who, "model", what, daily=True), everywhere=True):
        yield


def or_here(find: Callable[[bool], T], offline: bool) -> tuple[T, bool]:
    """A model to load: ``find(offline)``, which may download one when ``offline`` is off
    (transcription.offline). When nothing may leave, the copy already here is used, so no
    dictation waits for the switch. Returns whether it was found offline too."""

    if not offline:
        try:
            return find(False), False
        except Blocked as exc:
            LOG.info("Loading the speech model from this computer: %s", exc)
    return find(True), True


# This process ------------------------------------------------------------------------------------

_LOOKUPS = frozenset({"socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr"})
_CONNECTING = frozenset({"socket.connect", "socket.sendto", "socket.sendmsg"}) | _LOOKUPS
_guarding = False
_staying = False


def here(host: object) -> bool:
    """Whether an address is on this computer. No host at all is a server's "any address"."""

    if host is None or not isinstance(host, (str, bytes)):
        return True
    name = host.decode("ascii", "replace") if isinstance(host, bytes) else host
    if name in {"", "localhost", "0.0.0.0", "::", os.uname().nodename}:
        return True
    try:
        return ipaddress.ip_address(name.split("%")[0]).is_loopback
    except ValueError:
        return False


def _watch(event: str, args: tuple[Any, ...]) -> None:
    if event not in _CONNECTING:
        return
    if event in _LOOKUPS:
        host = args[0]
    else:
        address = args[1]
        host = address[0] if isinstance(address, tuple) and address else None  # else a path
    if here(host) or (_open_trips() and not _staying):
        return
    LOG.error("Refused a connection to %s: no trip was open for it", host)
    raise Blocked("Talkies stopped a connection it had not recorded")


def guard() -> None:
    """From here on this process refuses to connect off this computer outside a trip, whoever
    asks: Talkies' own code, or a library that looks something up by itself. Libraries are also
    told not to report on themselves, nor to say who you are to Hugging Face."""

    global _guarding
    quieten(os.environ)
    if not _guarding:
        _guarding = True
        sys.addaudithook(_watch)


def stay_here() -> None:
    """``guard``, and no trips either: this process has what it needs on this computer. For the
    one that runs the speech model, which hears everything said (engine_process.py)."""

    global _staying
    _staying = True
    guard()


def quieten(environ: Any) -> None:
    """Every model Talkies downloads is public: your Hugging Face sign-in, which its library
    would send with each request, isn't needed (HF_HUB_DISABLE_IMPLICIT_TOKEN=0 keeps it, for a
    private model of your own). Nor is its telemetry."""

    environ.setdefault("HF_HUB_DISABLE_IMPLICIT_TOKEN", "1")
    environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")


def begin() -> None:
    """The service starts: the record begins now, if there was none, and what an earlier
    Talkies left under way when it stopped is marked so. Never raises."""

    try:
        ledger.settle()
        ledger.about()
    except Exception as exc:  # noqa: BLE001 - dictation doesn't need it; a send will say so
        LOG.error("The record of what left this computer can't be opened: %s", exc)


def clear() -> None:
    """The user empties the record. For the window alone (dashboard.py): no command does it and no
    assistant's tool, so that nothing which sends can also take away that it did."""

    ledger.clear()
    LOG.info("The record of what left this computer was cleared")


def prune(days: int) -> None:
    """Old lines go, after the time the user chose (behavior.left_retention_days). Never raises:
    what couldn't be done now is done the next time."""

    try:
        ledger.prune(days)
    except Exception as exc:  # noqa: BLE001 - nothing waits for this
        LOG.warning("Couldn't remove old lines of the record of what left: %s", exc)


# The page ----------------------------------------------------------------------------------------

_CLIENTS = {
    "claude-code": "Claude Code",
    "claude-ai": "Claude",
    "claude-desktop": "Claude",
    "codex-mcp-client": "Codex",
    "codex": "Codex",
    "cursor-vscode": "Cursor",
    "cursor": "Cursor",
}


def client_name(info: Any) -> str:
    """An MCP client's name for itself, as the page shows it."""

    info = info if isinstance(info, dict) else {}
    name = " ".join(str(info.get("name") or "").split())
    known = _CLIENTS.get(name.lower())
    shown = known or " ".join(str(info.get("title") or "").split()) or name
    return re.sub(r"[^\w .,()&+'’/-]", "", shown)[:60].strip() or "An assistant"


def summary() -> dict[str, Any]:
    """For the window: since when it has been counting, whether anything of yours has left, and
    whether the switch is on."""

    found = ledger.about()
    yours = [p for p in found["places"] if p["kind"] in YOURS and not p["stopped"]]
    return {
        "since": found["since"],
        "because": found["because"],
        "days": found["days"],
        "never": never(),
        "left": sum(p["count"] for p in yours),
        "places": found["places"],
    }


def page(
    get: Callable[[int], Any], title: Callable[[Any], str], *, who: str = "", before: int = 0
) -> dict[str, Any]:
    """A page of the record, each item with its title as History has it now: what carried your
    words, or with ``who`` everything that went to one place, downloads and links too."""

    limit = 100
    kinds = () if who else YOURS
    rows = ledger.trips(who=who, kinds=kinds, before=before, limit=limit + 1)
    more, rows = len(rows) > limit, rows[:limit]
    known: dict[tuple[Any, str], dict[str, Any]] = {}
    for entry in (entry for row in rows for entry in row["items"]):
        key = (entry["id"], entry["made"])
        if key not in known:
            found = get(entry["id"]) if entry["id"] else None
            # Its number may have gone to a later recording since it was deleted.
            here_now = found is not None and str(found.get("created_at")) == entry["made"]
            known[key] = (
                {"title": title(found), "mode": found.get("mode")} if here_now else {"gone": True}
            )
        entry.update(known[key])
        if not entry["id"]:
            entry.pop("gone", None)
            entry["lost" if entry["id"] == ledger.LOST else "unsaved"] = True
    return {**summary(), "trips": rows, "more": more}
