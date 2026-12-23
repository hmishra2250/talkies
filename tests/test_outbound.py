"""The record of what left this computer (outbound.py, ledger.py), and "Never send anything".

What each path does is checked on the path itself: a fake ``claude``, a small server on this
computer, the MCP server, the service. That no path was forgotten is test_outbound_only.py's."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from test_ai_editing import _dictate, _metadata, _no_local_model
from test_destinations import ITEM, Recorder, _saved_meeting, _send, server  # noqa: F401
from test_llm import claude_result, fake_cli
from test_mcp import live, run
from test_service import _live_meeting, _saved, _wait_written, _write_wav, service

from talkies import calendars, destinations, ledger, mcp, outbound, speech_model, transcriber
from talkies.config import Config, config_dir, save_setting
from talkies.daemon import TalkiesService
from talkies.llm import ClaudeCLI, ProviderError, SendingOff
from talkies.store import TranscriptStore, meeting_title
from talkies.transforms import NOT_RECORDED, SENDING_OFF, Rewrite

SENT = outbound.Trip("sent", "Slack", "send_to", "notes", 12, items=((3, "2026-12-01T10:00:00"),))


def never(on: bool = True) -> None:
    config_dir().mkdir(parents=True, exist_ok=True)
    save_setting("behavior", "never_send", on)


def unwritable(monkeypatch) -> None:
    def full(*_args: Any, **_kwargs: Any) -> int:
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(ledger, "add", full)


def states(**filters: Any) -> list[tuple[str, str, str]]:
    return [(t["who"], t["why"], t["state"]) for t in ledger.trips(**filters)]


# A trip -----------------------------------------------------------------------------------------


def test_a_trip_is_written_down_before_it_goes_and_then_how_it_ended() -> None:
    with outbound.leave(SENT):
        (going,) = ledger.trips()  # a second process looking meanwhile sees it
        assert going["state"] == "going"
    (trip,) = ledger.trips()
    assert (trip["who"], trip["why"], trip["what"], trip["words"]) == (
        "Slack", "send_to", "notes", 12,
    )  # fmt: skip
    assert trip["state"] == "done" and trip["items"] == [{"id": 3, "made": "2026-12-01T10:00:00"}]
    with pytest.raises(RuntimeError), outbound.leave(SENT):
        raise RuntimeError("cut off")
    with pytest.raises(RuntimeError), outbound.leave(SENT, left=False):
        raise RuntimeError("no such host")
    assert [t["state"] for t in ledger.trips()] == ["unsent", "failed", "done"]


def test_a_trip_inside_another_to_the_same_place_is_part_of_it() -> None:
    with outbound.download("the model"), outbound.download("one of its files"):
        pass
    assert [t["what"] for t in ledger.trips()] == ["the model"]
    with outbound.download("the model", offline=True):  # only looks at what is here
        pass
    assert [t["times"] for t in ledger.trips()] == [1]
    with outbound.download("the model"):  # again today: counted, not listed twice
        pass
    assert [t["times"] for t in ledger.trips()] == [2]


def test_with_the_switch_on_nothing_goes_and_what_was_stopped_is_listed() -> None:
    never()
    for _ in range(3):
        with (
            pytest.raises(outbound.Blocked, match="Not sent: “Never send anything” is on"),
            outbound.leave(SENT),
        ):
            pytest.fail("it went")
    (trip,) = ledger.trips()
    assert trip["state"] == "blocked" and trip["times"] == 3
    found = outbound.summary()
    assert found["never"] is True and found["left"] == 0
    never(False)
    with outbound.leave(SENT):
        pass
    assert outbound.summary()["left"] == 1


def test_what_cant_be_written_down_doesnt_go(monkeypatch) -> None:
    unwritable(monkeypatch)
    with (
        pytest.raises(outbound.NotRecorded, match="Nothing was sent.*disk is full"),
        outbound.leave(SENT),
    ):
        pytest.fail("it went")


def test_a_trip_whose_end_cant_be_written_has_still_happened(monkeypatch) -> None:
    def locked(*_args: Any) -> None:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(ledger, "end", locked)
    with outbound.leave(SENT):
        pass
    assert [t["state"] for t in ledger.trips()] == ["going"]


def test_settings_that_cant_be_read_count_as_never() -> None:
    assert outbound.never() is False  # no settings yet: as Talkies comes
    never(False)
    path = config_dir() / "config.toml"
    path.write_text("[behavior\nnever_send = ", encoding="utf-8")
    assert outbound.never() is True
    with pytest.raises(outbound.Blocked), outbound.leave(SENT):
        pytest.fail("it went")


def test_a_talkies_that_stopped_halfway_leaves_no_trip_going() -> None:
    gone = subprocess.Popen([sys.executable, "-c", ""])
    gone.wait()
    row = ledger.add(kind="sent", who="Anthropic")
    mine = ledger.add(kind="sent", who="OpenAI")
    with ledger.connect() as db:
        db.execute("UPDATE trips SET pid = ? WHERE id = ?", (gone.pid, row))
    outbound.begin()
    assert {t["id"]: t["state"] for t in ledger.trips()} == {row: "unknown", mine: "going"}


def test_a_damaged_record_is_set_aside_and_a_new_one_says_since_when() -> None:
    ledger.add(kind="sent", who="Slack")
    ledger.path().write_bytes(b"not a database at all" * 100)
    outbound.begin()
    found = ledger.about()
    assert found["because"] == "damaged" and found["places"] == [] and found["since"]
    assert [p.name for p in ledger.path().parent.glob("left.damaged-*")]
    with outbound.leave(SENT):
        pass
    assert len(ledger.trips()) == 1


# Emptying it ------------------------------------------------------------------------------------


def aged(days: float, who: str = "Slack", *, zone: timezone | None = None, **trip: Any) -> int:
    """A line last added to ``days`` days ago."""

    row = ledger.add(**{"kind": "sent", "who": who, "state": "done", **trip})
    at = (datetime.now().astimezone(zone) - timedelta(days=days)).isoformat(timespec="seconds")
    with ledger.connect() as db:
        db.execute("UPDATE trips SET at = ?, until = ? WHERE id = ?", (at, at, row))
    return row


def begun(days: float) -> str:
    since = (datetime.now().astimezone() - timedelta(days=days)).isoformat(timespec="seconds")
    with ledger.connect() as db:
        db.execute("UPDATE meta SET value = ? WHERE key = 'since'", (since,))
    return since


def kept() -> set[str]:
    return {trip["who"] for trip in ledger.trips()}


def test_clearing_takes_every_line_but_a_send_under_way() -> None:
    ledger.path().parent.mkdir(parents=True, exist_ok=True)
    aside = ledger.path().with_name("left.damaged-20261201-100000.sqlite3")
    aside.write_bytes(b"what was left of it")
    began = begun(20)
    aged(5, "hooks.example.com", items=((7, "2026-12-01T10:00:00"),))
    gone = subprocess.Popen([sys.executable, "-c", ""])
    gone.wait()
    cut_off = ledger.add(kind="sent", who="Notion")  # by a Talkies that stopped
    with ledger.connect() as db:
        db.execute("UPDATE trips SET pid = ? WHERE id = ?", (gone.pid, cut_off))
    with outbound.leave(SENT):
        outbound.clear()
        assert states() == [("Slack", "send_to", "going")]
    (trip,) = ledger.trips()
    assert trip["state"] == "done" and trip["items"] == [{"id": 3, "made": "2026-12-01T10:00:00"}]
    found = outbound.summary()
    assert found["because"] == "cleared" and found["since"] > began and found["left"] == 1
    assert not aside.exists()
    # Gone from the file as well, not only from the list.
    assert b"hooks.example.com" not in ledger.path().read_bytes()
    with ledger.connect() as db:
        assert db.execute("SELECT count(*) FROM items").fetchone() == (1,)


def test_a_download_counted_all_day_keeps_only_the_one_under_way() -> None:
    for _ in range(3):
        with outbound.download("the model"):
            pass
    with outbound.download("the model"):
        outbound.clear()
    assert [t["times"] for t in ledger.trips()] == [1]


def test_an_assistant_reading_on_after_the_record_was_cleared_is_a_line_again() -> None:
    outbound.read_by("Claude Code", "live_meeting", 20)
    outbound.clear()
    outbound.read_by("Claude Code", "live_meeting", 5)
    (trip,) = ledger.trips()
    assert (trip["words"], trip["times"]) == (5, 1)


def test_old_lines_go_and_the_date_moves_with_them() -> None:
    began = begun(200)
    aged(100, "Notion")
    aged(89, "Slack")
    ledger.prune(0)  # always, as Talkies comes
    assert kept() == {"Notion", "Slack"} and ledger.about()["since"] == began
    ledger.prune(120)  # none is that old: the record still tells of all 200 days
    assert ledger.about()["since"] == began and ledger.about()["because"] == ""
    ledger.prune(90)
    found = outbound.summary()
    assert kept() == {"Slack"} and found["left"] == 1
    assert found["since"] == ledger.first_day(90) > began
    assert (found["because"], found["days"]) == ("kept", 90)
    # Kept longer from now on, or always: what went doesn't come back, nor does the date.
    ledger.prune(365)
    ledger.prune(0)
    assert ledger.about()["since"] == ledger.first_day(90)


def test_the_date_follows_every_day_once_lines_have_gone(monkeypatch) -> None:
    begun(200)
    aged(100)
    ledger.prune(90)
    today = ledger.first_day(90)
    monkeypatch.setattr(ledger, "first_day", lambda days, first=ledger.first_day: first(days - 1))
    assert ledger.about()["days"] == 0  # past midnight, not yet looked at: a date, still true
    ledger.prune(90)  # nothing to remove today
    found = ledger.about()
    assert found["since"] > today and found["days"] == 90


def test_a_date_covers_all_of_its_day() -> None:
    """The page says a date, not a time: no line of that day may be gone."""

    begun(200)
    first = datetime.fromisoformat(ledger.first_day(30))
    assert (first.hour, first.minute, first.second) == (0, 0, 0)
    for who, at in (("on the day", first), ("before it", first - timedelta(seconds=1))):
        row = aged(0, who)
        with ledger.connect() as db:
            db.execute("UPDATE trips SET until = ? WHERE id = ?", (at.isoformat(), row))
    ledger.prune(30)
    assert kept() == {"on the day"}


def test_a_line_from_another_time_zone_goes_by_its_time() -> None:
    begun(200)
    first = datetime.fromisoformat(ledger.first_day(30))
    for hours in (-11, 13):
        zone = timezone(timedelta(hours=hours))
        for who, at in (
            ("after", first + timedelta(hours=1)),
            ("before", first - timedelta(hours=1)),
        ):
            row = aged(0, f"{who} {hours}")
            with ledger.connect() as db:
                until = at.astimezone(zone).isoformat()
                db.execute("UPDATE trips SET until = ? WHERE id = ?", (until, row))
    ledger.prune(30)
    assert kept() == {"after -11", "after 13"}


def test_clearing_counts_until_lines_from_after_it_go() -> None:
    begun(5)
    outbound.clear()
    since = begun(5)
    aged(40)  # a clock that was wrong: the date never moves back for it
    ledger.prune(30)
    found = ledger.about()
    assert (found["since"], found["because"], found["places"]) == (since, "cleared", [])


def test_a_damaged_record_goes_when_its_lines_would_have() -> None:
    aged(1)
    old, new = (
        ledger.path().with_name(f"left.damaged-{day}-100000.sqlite3")
        for day in ("20260101", "20261220")
    )
    for aside, days in ((old, 60), (new, 2)):
        aside.write_bytes(b"what was left of it")
        os.utime(aside, (time.time() - days * 86400,) * 2)
    ledger.prune(30)
    assert not old.exists() and new.exists()


@pytest.mark.parametrize("days", [0, -1, True, "30", 2.5, None, 10**9])
def test_a_time_that_isnt_a_number_of_days_keeps_everything(days) -> None:
    aged(4000)
    outbound.prune(days)
    assert len(ledger.trips()) == 1


def test_a_record_that_cant_be_changed_is_left_whole(monkeypatch) -> None:
    begun(200)
    aged(100)

    def full(*_args: Any, **_kwargs: Any) -> None:
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(ledger, "_say", full)
    outbound.prune(30)  # says so in the log, and tries again in an hour
    with pytest.raises(sqlite3.OperationalError):
        outbound.clear()
    assert len(ledger.trips()) == 1 and ledger.about()["because"] == ""


def test_nothing_but_the_window_clears_the_record(tmp_path, monkeypatch) -> None:
    source = Path(outbound.__file__).parent
    calls = {
        (path.name, name)
        for path in source.rglob("*.py")
        for name in ("outbound.clear(", "ledger.clear(")
        if name in path.read_text(encoding="utf-8")
    }
    assert calls == {("dashboard.py", "outbound.clear("), ("outbound.py", "ledger.clear(")}
    assert "/api/left" not in (source / "mcp.py").read_text(encoding="utf-8")
    instance = service(tmp_path, monkeypatch)
    aged(1)
    for command in ("clear_left", "left", "clear"):
        assert instance.handle({"command": command})["ok"] is False
    assert len(ledger.trips()) == 1


def test_the_service_looks_once_an_hour_and_gives_a_slip_an_hour(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    asked: list[int] = []
    pruned = threading.Event()
    monkeypatch.setattr(outbound, "prune", lambda days: (asked.append(days), pruned.set()))
    instance.prune_left_if_due()  # always, as Talkies comes: nothing to look for
    assert instance.handle({"command": "set_option", "key": "left_retention_days", "value": 30})[
        "ok"
    ]
    now = time.monotonic()
    instance.prune_left_if_due(now=now + 3500)
    assert asked == []
    instance.prune_left_if_due(now=now + 3700)
    assert pruned.wait(10) and asked == [30]
    instance.prune_left_if_due(now=now + 3800)
    assert asked == [30]


def test_a_record_that_cant_be_opened_doesnt_stop_the_service(monkeypatch) -> None:
    ledger.path().mkdir(parents=True)  # a folder where the file should be
    outbound.begin()
    with pytest.raises(outbound.NotRecorded), outbound.leave(SENT):
        pytest.fail("it went")


def test_the_record_is_the_owners_alone() -> None:
    ledger.add(kind="sent", who="Slack")
    assert ledger.path().stat().st_mode & 0o777 == 0o600


# This process -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("event", "args", "passes"),
    [
        ("socket.connect", (None, ("192.0.2.1", 443)), False),
        ("socket.connect", (None, ("2001:db8::1", 443, 0, 0)), False),
        ("socket.getaddrinfo", ("huggingface.co", 443, 0, 0, 0), False),
        ("socket.sendto", (None, ("192.0.2.1", 53)), False),
        ("socket.gethostbyname", ("huggingface.co",), False),
        ("socket.gethostbyaddr", (os.uname().nodename,), True),
        ("socket.connect", (None, ("127.0.0.1", 8765)), True),
        ("socket.connect", (None, ("::1", 8765, 0, 0)), True),
        ("socket.connect", (None, "/run/user/1000/talkies.sock"), True),
        ("socket.getaddrinfo", ("localhost", 80, 0, 0, 0), True),
        ("socket.getaddrinfo", (None, 0, 0, 0, 0), True),
        ("open", ("/etc/hosts", "r", 0), True),
    ],
)
def test_the_guard_refuses_what_leaves_unless_a_trip_is_open(event, args, passes) -> None:
    if passes:
        return outbound._watch(event, args)
    with pytest.raises(outbound.Blocked):
        outbound._watch(event, args)
    with outbound.leave(SENT):
        outbound._watch(event, args)
        other: list[BaseException] = []

        def elsewhere() -> None:
            try:
                outbound._watch(event, args)
            except outbound.Blocked as exc:
                other.append(exc)

        thread = threading.Thread(target=elsewhere)
        thread.start()
        thread.join()
        assert other, "another thread's connection isn't part of this trip"
    with outbound.download("a model"):  # its library connects from threads of its own
        thread = threading.Thread(target=lambda: outbound._watch(event, args))
        thread.start()
        thread.join()


@pytest.mark.parametrize("name", ["nano_worker", "qwen_worker"])
def test_a_speech_models_own_process_has_no_network(name) -> None:
    script = f"""
import socket, sys
from talkies import {name} as worker
worker.stay_here()
a, b = socket.socketpair()
server = socket.create_server(("127.0.0.1", 0))
socket.create_connection(server.getsockname(), 2).close()
for connect in (
    lambda: socket.create_connection(("192.0.2.1", 9), 2),
    lambda: socket.getaddrinfo("huggingface.co", 443),
):
    try:
        connect()
    except ConnectionError as exc:
        print(exc)
"""
    done = subprocess.run(
        [sys.executable, "-c", script],
        env={**os.environ, "PYTHONPATH": "src"}, capture_output=True, text=True, timeout=60,
        cwd=Path(__file__).parents[1],
    )  # fmt: skip
    assert done.stdout.count("may not use the network") == 2, done.stderr


def test_every_talkies_process_refuses_an_unrecorded_connection(tmp_path: Path) -> None:
    """In a process of its own, since a guard can't be taken off: a plain socket, urllib, and the
    library faster-whisper asks for a missing tokenizer, all refused before a packet leaves."""

    script = """
import socket, time, urllib.request
from talkies import outbound
outbound.guard()
def refused(connect):
    try:
        connect()
    except Exception as exc:
        while exc is not None:
            if isinstance(exc, outbound.Blocked): return True
            exc = getattr(exc, "reason", None) or exc.__cause__ or exc.__context__
    return False
assert refused(lambda: socket.create_connection(("192.0.2.1", 9), 2))
assert refused(lambda: urllib.request.urlopen("http://192.0.2.1/", timeout=2))
from huggingface_hub import constants, hf_hub_download
time.sleep = lambda _seconds: None  # its waits between tries
assert constants.HF_HUB_DISABLE_TELEMETRY and constants.HF_HUB_DISABLE_IMPLICIT_TOKEN
try:
    hf_hub_download("openai/whisper-tiny", "tokenizer.json")
except Exception as exc:
    print(type(exc).__name__)
else:
    raise SystemExit("it was downloaded")
"""
    env = {**os.environ, "HF_HUB_CACHE": str(tmp_path / "hub"), "PYTHONPATH": "src"}
    for name in ("HF_HUB_OFFLINE", "HF_HUB_DISABLE_TELEMETRY", "HF_HUB_DISABLE_IMPLICIT_TOKEN"):
        env.pop(name, None)
    done = subprocess.run(
        [sys.executable, "-c", script],
        env=env, capture_output=True, text=True, timeout=60, cwd=Path(__file__).parents[1],
    )  # fmt: skip
    assert done.returncode == 0, done.stderr
    assert "no trip was open" in done.stderr  # refused by the guard, not by a missing network


# Cloud programs ---------------------------------------------------------------------------------


def test_a_cloud_programs_run_is_recorded_and_its_words_are_not(tmp_path, monkeypatch) -> None:
    executable, record = fake_cli(tmp_path, monkeypatch, "claude", FAKE_OUT=claude_result())
    gate = outbound.about(None, "ask", items=[(4, "2026-12-01T10:00:00")])
    ClaudeCLI(executable).complete("Answer.", "the Falcon budget is 42,000", timeout=30, gate=gate)
    (trip,) = ledger.trips()
    assert (trip["who"], trip["via"], trip["why"], trip["words"], trip["state"]) == (
        "Anthropic", "Claude Code", "ask", 5, "done",
    )  # fmt: skip
    assert trip["items"] == [{"id": 4, "made": "2026-12-01T10:00:00"}]
    assert b"Falcon" not in ledger.path().read_bytes()
    # One whose caller says nothing of it is recorded all the same.
    ClaudeCLI(executable).complete("Answer.", "three more words", timeout=30)
    assert ledger.trips()[0]["words"] == 3
    monkeypatch.setenv("FAKE_EXIT", "1")
    monkeypatch.setenv("FAKE_OUT", "")
    with pytest.raises(ProviderError):
        ClaudeCLI(executable).complete("Answer.", "three more words", timeout=30)
    assert ledger.trips()[0]["state"] == "failed"  # it was given the prompt
    # Its telemetry and update checks are off, which no settings file could say for the user.
    env = __import__("talkies.llm.cli", fromlist=["child_env"]).child_env(executable)
    assert env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] == "1"


@pytest.mark.parametrize("why", ["switch", "record"])
def test_a_cloud_program_is_given_nothing_when_nothing_may_go(tmp_path, monkeypatch, why) -> None:
    executable, record = fake_cli(tmp_path, monkeypatch, "claude", FAKE_OUT=claude_result())
    released: list[bool] = []
    if why == "switch":
        never()
    else:
        unwritable(monkeypatch)
    with pytest.raises(SendingOff):
        ClaudeCLI(executable).complete(
            "s", "secret", timeout=30, gate=lambda _kill: lambda: released.append(True)
        )
    assert not record.exists()  # the fake writes this once it has read its whole input
    assert released == ([] if why == "switch" else [True])


def test_turning_the_switch_on_stops_what_is_being_sent(tmp_path, monkeypatch) -> None:
    executable, record = fake_cli(
        tmp_path, monkeypatch, "claude", FAKE_OUT=claude_result(), FAKE_SLEEP="20"
    )
    instance = service(tmp_path, monkeypatch)
    provider = ClaudeCLI(executable)
    thread = threading.Thread(target=lambda: provider.complete("s", "a question", timeout=30))
    thread.start()
    for _ in range(500):
        if record.exists():
            break
        time.sleep(0.01)
    assert instance.handle({"command": "set_option", "key": "never_send", "value": True})["ok"]
    thread.join(10)
    assert not thread.is_alive()  # killed: it would have run for 20 seconds
    assert ledger.trips()[0]["state"] == "failed"  # it had the prompt: it says so


@pytest.mark.parametrize("why", ["switch", "record", "damage"])
def test_a_dictation_is_never_lost_to_the_record(tmp_path, monkeypatch, why) -> None:
    """A rewrite that may not be sent pastes the words as spoken. With the record damaged, a new
    one is begun and the rewrite goes."""

    executable, record = fake_cli(
        tmp_path, monkeypatch, "claude", FAKE_OUT=claude_result("Rewritten.")
    )
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.edit_provider = "claude-cli"
    instance.config.transforms = {"Mail": "Make it polite"}
    monkeypatch.setattr("talkies.daemon.cloud_editor", lambda *_a, **_k: ClaudeCLI(executable))
    _no_local_model(monkeypatch)
    if why == "switch":
        never()
    elif why == "record":
        unwritable(monkeypatch)
    else:
        ledger.path().parent.mkdir(parents=True, exist_ok=True)
        ledger.path().write_bytes(b"\0garbage" * 500)
    done = _dictate(instance, monkeypatch, "send me the file", app="Mail")
    assert done["ok"]
    kept = _metadata(instance, done["transcript_id"])["transform"]
    if why == "damage":
        assert instance.injector.value == done["text"] == "Rewritten."
        assert ledger.trips()[0]["items"][0]["id"] == done["transcript_id"]
    else:
        assert instance.injector.value == done["text"] and "end me the file" in done["text"]
        assert kept["fallback"] == (SENDING_OFF if why == "switch" else NOT_RECORDED)
        assert not record.exists()


def test_a_dictation_is_saved_though_its_trip_cant_be_linked(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(ledger, "link", lambda *_a, **_k: 1 / 0)
    instance = _rewriting(tmp_path, monkeypatch)
    done = _dictate(instance, monkeypatch, "send me the file", app="Mail")
    assert done["ok"] and instance.injector.value == "Rewritten."
    assert instance.store.get(done["transcript_id"])["text"] == "Rewritten."
    assert ledger.trips()[0]["items"][0]["id"] is None


def test_a_dictation_nothing_was_sent_about_never_waits_for_the_record(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr(ledger, "connect", lambda: pytest.fail("the record was opened"))
    done = _dictate(service(tmp_path, monkeypatch), monkeypatch, "hello there")
    assert done["ok"] and done["text"]


# A dictation whose rewrite left, and which then can't be saved. The words have gone all the same.


def _rewriting(tmp_path: Path, monkeypatch) -> Any:
    """A service that rewrites dictations into Mail with a (fake) Claude Code."""

    executable, _record = fake_cli(
        tmp_path, monkeypatch, "claude", FAKE_OUT=claude_result("Rewritten.")
    )
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.edit_provider = "claude-cli"
    instance.config.transforms = {"Mail": "Make it polite"}
    monkeypatch.setattr("talkies.daemon.cloud_editor", lambda *_a, **_k: ClaudeCLI(executable))
    return instance


def _failing_saves(instance: Any, monkeypatch, times: int) -> None:
    save, left = instance.store.save, [times]

    def full(**row: Any) -> int:
        if left[0]:
            left[0] -= 1
            # Before the save, not after it: the trip is in the record by now.
            assert [trip["state"] for trip in ledger.trips()] == ["done"]
            raise sqlite3.OperationalError("database or disk is full")
        return save(**row)

    monkeypatch.setattr(instance.store, "save", full)


def test_a_rewrite_that_left_is_listed_though_the_dictation_couldnt_be_saved(
    tmp_path, monkeypatch
) -> None:
    instance = _rewriting(tmp_path, monkeypatch)
    _failing_saves(instance, monkeypatch, times=2)  # nor once it was pasted
    done = _dictate(instance, monkeypatch, "send me the file", app="Mail")
    assert done["ok"] and instance.injector.value == "Rewritten."
    assert instance.store.recent(5) == []
    page = outbound.page(instance.store.get, meeting_title)
    (trip,) = page["trips"]
    assert (trip["who"], trip["why"], trip["state"]) == ("Anthropic", "rewrite", "done")
    assert page["left"] == 1 and trip["words"] >= 4
    (item,) = trip["items"]
    assert item["lost"] is True and "gone" not in item and "unsaved" not in item
    # The next one is its own: saved, and linked to its own row.
    again = _dictate(instance, monkeypatch, "send me the other file", app="Mail")
    ours = [trip["items"][0]["id"] for trip in ledger.trips()]
    assert again["ok"] and ours == [again["transcript_id"], ledger.LOST]
    # Its sound is there, and comes back at the next start: the record points to that.
    _write_wav(Path(done["audio_path"]), seconds=2)
    started = TalkiesService(Config())
    (back,) = [row for row in started.store.recent(5) if row["status"] == "failed"]
    ours = [trip["items"][0]["id"] for trip in ledger.trips()]
    assert ours == [again["transcript_id"], back["id"]]
    assert "lost" not in outbound.page(started.store.get, meeting_title)["trips"][1]["items"][0]


def test_a_rewrite_that_left_points_to_the_dictation_saved_after_the_paste(
    tmp_path, monkeypatch
) -> None:
    instance = _rewriting(tmp_path, monkeypatch)
    _failing_saves(instance, monkeypatch, times=1)
    done = _dictate(instance, monkeypatch, "send me the file", app="Mail")
    assert done["ok"] and instance.injector.value == "Rewritten."
    (row,) = instance.store.recent(5)
    assert (row["status"], row["text"]) == ("pasted", "Rewritten.")
    (trip,) = outbound.page(instance.store.get, meeting_title)["trips"]
    assert trip["items"][0]["id"] == row["id"] and trip["items"][0]["title"]


def test_a_rewrite_that_came_back_empty_points_to_the_audio_kept(tmp_path, monkeypatch) -> None:
    instance = _rewriting(tmp_path, monkeypatch)
    rewrite = instance._rewrite_for_app

    def blank(*args: Any, **options: Any) -> Rewrite:
        rewrite(*args, **options)
        return Rewrite("  ", {"seconds": 0.1}, None)

    monkeypatch.setattr(instance, "_rewrite_for_app", blank)
    done = _dictate(instance, monkeypatch, "send me the file", app="Mail")
    assert done["ok"] is False and "Rewrite returned no text" in done["error"]
    assert ledger.trips()[0]["items"][0]["id"] == done["transcript_id"]


def test_a_recording_found_after_a_crash_gets_what_was_sent_about_it(tmp_path, monkeypatch) -> None:
    service(tmp_path, monkeypatch)
    began = datetime(2026, 12, 1, 9, 30, 15, 250_000).astimezone()
    crashed = outbound.Trip("sent", "Anthropic", "chat", items=(outbound.recording(began),))
    other = outbound.recording(began.replace(minute=31))
    for trip in (crashed, replace(crashed, items=(other,))):
        with outbound.leave(trip):
            pass
    audio = tmp_path / "data" / "talkies" / "recordings" / "2026-12-01_09-30-15-250000-meeting.wav"
    _write_wav(audio, seconds=2)
    instance = TalkiesService(Config())
    (row,) = instance.store.recent(5)
    assert [trip["items"][0]["id"] for trip in ledger.trips()] == [None, row["id"]]


def test_an_edit_points_to_its_row_and_one_cancelled_to_none(tmp_path, monkeypatch) -> None:
    instance = _rewriting(tmp_path, monkeypatch)
    instance.injector.copy_selection = lambda: "send report pls"
    done = instance.handle({"command": "transform", "name": "make it formal"})
    assert done["ok"] and ledger.trips()[0]["items"][0]["id"] == done["transcript_id"]
    assert "left" not in _metadata(instance, done["transcript_id"])
    monkeypatch.setenv("FAKE_EXIT", "1")
    monkeypatch.setenv("FAKE_OUT", "")
    assert not instance.handle({"command": "transform", "name": "make it formal"})["ok"]
    (failed, _first) = outbound.page(instance.store.get, meeting_title)["trips"]
    assert failed["state"] == "failed" and failed["items"][0]["unsaved"] is True


def test_an_edit_that_was_held_back_left_all_the_same(tmp_path, monkeypatch) -> None:
    instance = _rewriting(tmp_path, monkeypatch)
    instance.injector.copy_selection = lambda: "do not send the report to Priya on 14 March"
    monkeypatch.setenv("FAKE_OUT", claude_result("Sure! I sent the report to Tom on 15 April."))
    done = instance.handle({"command": "transform", "name": "make it formal"})
    assert done["status"] == "held"
    (trip,) = ledger.trips()
    assert trip["state"] == "done" and trip["items"][0]["id"] == done["transcript_id"]


def test_a_rewrite_asked_for_again_is_about_its_dictation(tmp_path, monkeypatch) -> None:
    instance = _rewriting(tmp_path, monkeypatch)
    done = _dictate(instance, monkeypatch, "send me the file", app="Mail")
    number = done["transcript_id"]
    monkeypatch.setenv("FAKE_EXIT", "1")
    monkeypatch.setenv("FAKE_OUT", "")
    request = {"command": "transform_transcript", "transcript_id": number, "action": "retry"}
    assert not instance.handle(request)["ok"]  # sent again, and no answer: it left all the same
    assert [trip["items"][0]["id"] for trip in ledger.trips()] == [number, number]
    assert [trip["state"] for trip in ledger.trips()] == ["failed", "done"]


def test_a_write_up_says_nothing_was_sent_rather_than_that_it_was(tmp_path, monkeypatch) -> None:
    pills: list[dict[str, Any]] = []
    executable, record = fake_cli(tmp_path, monkeypatch, "claude", FAKE_OUT=claude_result())
    instance = service(tmp_path, monkeypatch)
    meeting = _saved(instance, "meeting", "We ship on Friday.")
    monkeypatch.setattr("talkies.daemon.publish", pills.append)
    monkeypatch.setattr("talkies.daemon.cli_provider", lambda *_a, **_k: ClaudeCLI(executable))
    instance.config.behavior.notes_provider = "claude-cli"
    never()
    refused = instance.handle({"command": "write_up", "transcript_id": meeting})
    assert refused["ok"] is False and "Never send anything" in refused["error"]
    assert pills == [] and not record.exists()  # never "Transcript sent to Anthropic"
    never(False)
    assert instance.handle({"command": "write_up", "transcript_id": meeting})["ok"]
    _wait_written(instance)
    trip = ledger.trips()[0]
    assert (trip["why"], trip["state"]) == ("write_up", "done")
    assert trip["items"][0]["id"] == meeting


# Sending to other tools --------------------------------------------------------------------------


def test_a_send_is_recorded_without_its_secrets(tmp_path, monkeypatch, server: Recorder) -> None:  # noqa: F811
    instance, meeting = _saved_meeting(tmp_path, monkeypatch)
    url = f"{server.url}/hook/q9-secret"
    hook = destinations.save({"kind": "webhook", "name": "n8n", "url": url})
    request = {"transcript_id": meeting, "destination": hook.id, "parts": ["transcript"]}
    assert _send(instance, **request)["ok"]
    (trip,) = ledger.trips()
    assert (trip["who"], trip["via"], trip["what"], trip["state"]) == (
        "127.0.0.1", "n8n", "transcript", "done",
    )  # fmt: skip
    assert trip["words"] >= 2 and trip["items"][0]["id"] == meeting
    assert b"q9-secret" not in ledger.path().read_bytes()

    never()
    refused = _send(instance, **request)
    assert refused["ok"] is False and "Never send anything" in refused["error"]
    assert len(server.requests) == 1
    never(False)
    instance.handle({"command": "set_private", "transcript_id": meeting, "private": True})
    assert not instance.handle({"command": "send_preview", **request})["ok"]
    assert len(ledger.trips()) == 2  # a private item is refused before it is a trip


def test_a_send_that_couldnt_connect_sent_nothing(server: Recorder) -> None:  # noqa: F811
    hook = destinations.save({"kind": "webhook", "name": "n8n", "url": f"{server.url}/hook/x"})
    server.close()
    with pytest.raises(destinations.SendError, match="Couldn't reach"):
        destinations.deliver(destinations.build(hook, ITEM, ["notes"]))
    assert states() == [("127.0.0.1", "send_to", "unsent")]


# Fetching, opening and handing over ---------------------------------------------------------------


def test_a_calendar_address_is_recorded_by_its_host_alone(monkeypatch) -> None:
    asked: list[str] = []

    class Answer:
        def __enter__(self):
            return self

        def __exit__(self, *_exc: Any) -> None:
            return None

        def read(self, _limit: int) -> bytes:
            return b"BEGIN:VCALENDAR\nEND:VCALENDAR"

    def urlopen(request: Any, **_kwargs: Any) -> Answer:
        asked.append(request.full_url)
        return Answer()

    monkeypatch.setattr(outbound, "urlopen", urlopen)
    address = "https://calendar.example.com/private-abc123/basic.ics"
    for _ in range(2):
        calendars.fetch(address)
    (trip,) = ledger.trips()
    assert (trip["kind"], trip["who"], trip["times"]) == ("fetched", "calendar.example.com", 2)
    assert b"abc123" not in ledger.path().read_bytes()
    assert outbound.summary()["left"] == 0  # nothing of the user's
    never()
    with pytest.raises(calendars.CalendarError, match="Never send anything"):
        calendars.fetch(address)
    assert len(asked) == 2


def test_a_connection_needs_a_trip() -> None:
    with pytest.raises(outbound.Blocked):
        outbound.https("example.com", timeout=1)
    with pytest.raises(outbound.Blocked):
        outbound.urlopen("https://example.com", timeout=1)


def test_no_model_is_downloaded_with_the_switch_on(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(speech_model, "on_disk", lambda _name: False)
    instance = service(tmp_path, monkeypatch)
    never()
    refused = instance.handle({"command": "download_model"})
    assert refused["ok"] is False and refused["error"].startswith("Not downloaded: ")
    with pytest.raises(outbound.Blocked):
        speech_model.fetch("small.en")


def test_loading_a_model_uses_the_one_here_when_nothing_may_go(monkeypatch) -> None:
    """transcription.offline off lets a model be fetched as it loads. With the switch on, or a
    record that can't be written, the copy that is here loads, and dictation goes on."""

    looked: list[bool] = []

    def find(offline: bool) -> str:
        with outbound.download("the speech model", offline=offline):
            looked.append(offline)
            return "/models/here"

    assert outbound.or_here(find, False) == ("/models/here", False)
    never()
    assert outbound.or_here(find, False) == ("/models/here", True)
    never(False)
    unwritable(monkeypatch)
    assert outbound.or_here(find, False) == ("/models/here", True)
    assert looked == [False, True, True]


def test_a_whisper_folder_without_its_tokenizer_isnt_completed_online(tmp_path) -> None:
    with pytest.raises(transcriber.TranscriptionError, match="tokenizer.json"):
        transcriber.whisper_tokenizer(str(tmp_path), offline=True)
    (tmp_path / "tokenizer.json").write_text("{}")
    transcriber.whisper_tokenizer(str(tmp_path), offline=True)


def test_handing_a_meeting_to_an_assistant_is_recorded_and_can_be_stopped(
    tmp_path, monkeypatch
) -> None:
    opened: list[str] = []
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    monkeypatch.setattr("talkies.daemon.open_target", opened.append)
    monkeypatch.setattr("talkies.daemon.window_app_name", lambda _target: "Claude")
    monkeypatch.setattr(
        "talkies.daemon.assistant_target", lambda name, _text: (f"{name}://open", False)
    )
    instance = _live_meeting(tmp_path, monkeypatch)
    before = instance.injector.value
    never()
    for command in ({"command": "ask", "assistant": "chatgpt"}, {"command": "paste_context"}):
        assert "Not handed over" in instance.handle(command)["error"]
    assert opened == [] and instance.injector.value == before
    never(False)
    assert instance.handle({"command": "ask", "assistant": "chatgpt"})["ok"]
    assert instance.handle({"command": "paste_context"})["ok"]
    assert states(limit=2) == [("Claude", "hand_over", "done"), ("ChatGPT", "hand_over", "done")]
    assert ledger.trips()[0]["items"][0]["id"] is None  # still being recorded
    finished = instance.handle({"command": "stop"})
    assert ledger.trips()[0]["items"][0]["id"] == finished["transcript_id"]


# Assistants, through MCP --------------------------------------------------------------------------

HELLO = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {"protocolVersion": "2025-06-18", "clientInfo": {"name": "claude-code"}},
}


def _ask(tool: str, **arguments: Any) -> dict[str, Any]:
    params = {"name": tool, "arguments": arguments}
    return {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": params}


def _prompt(name: str, **arguments: Any) -> dict[str, Any]:
    params = {"name": name, "arguments": arguments}
    return {"jsonrpc": "2.0", "id": 3, "method": "prompts/get", "params": params}


@pytest.fixture(autouse=True)
def fresh_readings(monkeypatch) -> None:
    monkeypatch.setattr(outbound, "_readings", {})


def test_what_an_assistant_reads_is_recorded(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    meeting = _saved(instance, "meeting", "We ship on Friday.")
    private = _saved(instance, "meeting", "The price is low.", private=True)
    replies = run([HELLO, _ask("get_transcript", id=meeting)], store=instance.store)
    assert "ship on Friday" in replies[1]["result"]["content"][0]["text"]
    (trip,) = ledger.trips()
    assert (trip["kind"], trip["who"], trip["via"], trip["what"]) == (
        "read", "Claude Code", "MCP", "get_transcript",
    )  # fmt: skip
    assert trip["words"] >= 4 and trip["items"][0]["id"] == meeting
    assert b"Friday" not in ledger.path().read_bytes()
    assert run([_ask("get_transcript", id=private)], store=instance.store)[0]["result"]["isError"]
    assert len(ledger.trips()) == 1


@pytest.mark.parametrize("why", ["switch", "record"])
def test_an_assistant_is_given_nothing_when_nothing_may_go(tmp_path, monkeypatch, why) -> None:
    instance = service(tmp_path, monkeypatch)
    meeting = _saved(instance, "meeting", "We ship on Friday.")
    if why == "switch":
        never()
    else:
        unwritable(monkeypatch)
    asks = [_ask("get_transcript", id=meeting), _ask("search_transcripts", query="ship")]
    replies = run(
        [*asks, _prompt("catch_up"), _prompt("week")],
        store=instance.store,
        request=lambda _payload: {"ok": True, "text": "We ship on Friday."},
    )
    assert "Friday" not in json.dumps(replies)
    assert replies[0]["result"]["isError"]
    given = [reply["result"]["messages"][0]["content"]["text"] for reply in replies[2:]]
    for text in (replies[0]["result"]["content"][0]["text"], *given):
        assert ("“Never send anything”" if why == "switch" else "couldn’t write") in text


def test_the_weeks_calls_are_recorded_with_each_meeting_given(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    meetings = {_saved(instance, "meeting", f"Meeting {n}. We ship on Friday.") for n in range(3)}
    _saved(instance, "meeting", "The price is low.", private=True)
    (reply,) = run([_prompt("week")], store=instance.store)
    assert "Catch me up" in reply["result"]["messages"][0]["content"]["text"]
    (trip,) = ledger.trips()
    assert (trip["kind"], trip["what"]) == ("read", "week") and trip["words"]
    assert {item["id"] for item in trip["items"]} == meetings
    run([_prompt("week", days=1)], store=TranscriptStore(tmp_path / "empty.sqlite3"))
    assert len(ledger.trips()) == 1  # no calls, nothing given


ASKED = _ask("ask_user_by_voice", question="Ship today?")


def _answering(*states: dict[str, Any]) -> tuple[list[str], Any]:
    """The daemon's side of a question (questions.py): what it was asked, and its answers."""

    asked: list[str] = []
    left = [{"state": "waiting"}, *states]

    def request(payload: dict[str, Any]) -> dict[str, Any]:
        asked.append(payload["command"])
        return {"ok": True, "id": 1, "reason": None, "answer": None, **left.pop(0)}

    return asked, request


def _ask_by_voice(request: Any) -> dict[str, Any]:
    # Not through run(): the end of its input is the client leaving, which withdraws a question.
    talkies = mcp.Server(request=request, allow_asking=lambda: True)
    talkies.dispatch("initialize", HELLO["params"])
    return talkies.dispatch("tools/call", ASKED["params"])


def test_an_answer_the_user_speaks_to_an_assistant_is_recorded(monkeypatch) -> None:
    monkeypatch.setattr(mcp, "ASK_POLL_SECONDS", 0)
    _asked, request = _answering({"state": "answered", "answer": "yes, after lunch"})
    assert "yes, after lunch" in json.dumps(_ask_by_voice(request))
    (trip,) = ledger.trips()
    assert (trip["who"], trip["what"], trip["words"]) == ("Claude Code", "ask_user_by_voice", 3)
    assert b"lunch" not in ledger.path().read_bytes()
    _asked, request = _answering({"state": "no_answer", "reason": "declined"})
    _ask_by_voice(request)
    assert len(ledger.trips()) == 1  # declined: nothing was given


def test_no_question_is_shown_with_the_switch_on(monkeypatch) -> None:
    monkeypatch.setattr(mcp, "ASK_POLL_SECONDS", 0)
    listing = {"jsonrpc": "2.0", "id": 4, "method": "tools/list"}
    never(False)
    save_setting("behavior", "mcp_ask_by_voice", True)
    assert "ask_user_by_voice" in json.dumps(run([listing]))
    never()
    asked, request = _answering({"state": "answered", "answer": "yes, after lunch"})
    hello, tools, refused = run([HELLO, listing, ASKED], request=request)
    assert "ask_user_by_voice" not in json.dumps([hello, tools])
    text = refused["result"]["content"][0]["text"]
    assert refused["result"]["isError"] and "“Never send anything”" in text
    assert asked == []  # refused before the daemon hears of it


def test_an_answer_isnt_given_when_the_switch_went_on_meanwhile(monkeypatch) -> None:
    monkeypatch.setattr(mcp, "ASK_POLL_SECONDS", 0)
    _asked, answer = _answering({"state": "answered", "answer": "yes, after lunch"})

    def request(payload: dict[str, Any]) -> dict[str, Any]:
        if payload["command"] == "voice_answer":
            never()
        return answer(payload)

    reply = _ask_by_voice(request)
    assert reply["isError"] and "lunch" not in json.dumps(reply)
    assert [trip["state"] for trip in ledger.trips()] == ["blocked"]


def test_two_readings_at_once_are_both_counted_on_one_row() -> None:
    start = threading.Barrier(8)

    def read() -> None:
        start.wait(10)
        outbound.read_by("Codex", "live_meeting", 5)

    threads = [threading.Thread(target=read) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(20)
    (trip,) = ledger.trips()
    assert (trip["times"], trip["words"]) == (8, 40)


def test_following_a_meeting_is_one_row_and_nothing_new_isnt_a_reading() -> None:
    answers = [live(), live(), live(segments=[]), {"ok": True, "active": False}]
    asks = [_ask("live_meeting") for _ in answers]
    run([HELLO, *asks[:2]], request=lambda _p: answers.pop(0))
    (trip,) = ledger.trips()
    assert trip["times"] == 2 and trip["items"][0]["made"] == "2026-12-06T14:00:00-05:00"
    words = trip["words"]
    outbound.read_by("Codex", "live_meeting", 3)
    assert words > 10 and [t["who"] for t in ledger.trips()] == ["Codex", "Claude Code"]


def test_a_clients_own_name_is_shown_plainly() -> None:
    assert outbound.client_name({"name": "claude-code", "version": "2"}) == "Claude Code"
    assert outbound.client_name({"name": "x", "title": "My  <b>agent</b>"}) == "My bagent/b"
    assert outbound.client_name(None) == outbound.client_name({"name": ""}) == "An assistant"


# The page ----------------------------------------------------------------------------------------


def test_the_page_names_items_as_history_has_them_now(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    first = outbound.page(instance.store.get, meeting_title)
    assert first["trips"] == [] and first["left"] == 0 and first["since"]
    meeting = _saved(instance, "meeting", "We ship.", title="Weekly")
    row = instance.store.get(meeting)
    items = (outbound.item(row), (meeting, "2020-01-01T00:00:00"), (None, "2026-12-01T09:00:00"))
    for who in ("Slack", "Anthropic"):
        with outbound.leave(outbound.Trip("sent", who, items=items)):
            pass
    page = outbound.page(instance.store.get, meeting_title)
    assert [trip["who"] for trip in page["trips"]] == ["Anthropic", "Slack"]
    named, gone, recording = page["trips"][0]["items"]
    assert named["title"] == "Weekly" and named["mode"] == "meeting"
    assert gone["gone"] is True and "title" not in gone  # its number is another meeting's now
    assert recording["unsaved"] is True
    only = outbound.page(instance.store.get, meeting_title, who="Slack")
    assert [trip["who"] for trip in only["trips"]] == ["Slack"] and only["more"] is False
    assert page["left"] == 2 and {place["who"] for place in page["places"]} == {
        "Slack", "Anthropic",
    }  # fmt: skip


def test_the_window_asks_for_the_record(tmp_path, monkeypatch) -> None:
    from urllib.error import HTTPError
    from urllib.request import Request, urlopen

    from talkies.dashboard import start_dashboard

    instance = service(tmp_path, monkeypatch)
    dictated = _saved(instance, "dictation", "Thanks for the draft.")
    with outbound.leave(
        outbound.Trip("sent", "Slack", items=(outbound.item(instance.store.get(dictated)),))
    ):
        pass
    with outbound.download("the speech model"):
        pass
    handle = start_dashboard(instance, port=0, token="k" * 43)

    def ask(query: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        request = Request(
            f"{handle.url}api/left?{query}",
            data=None if body is None else json.dumps(body).encode(),
            headers={
                "X-Talkies-Token": "k" * 43,
                "Content-Type": "application/json",
                "Origin": handle.url.rstrip("/"),
            },
        )
        with urlopen(request, timeout=30) as response:
            return json.loads(response.read())

    try:
        assert "trips" not in ask("summary=1") and ask("summary=1")["left"] == 1
        (trip,) = ask("")["trips"]  # your words; a download is under its own heading
        assert trip["who"] == "Slack" and trip["items"][0]["title"] == "Dictation"
        assert [t["what"] for t in ask("who=Hugging%20Face")["trips"]] == ["the speech model"]
        with pytest.raises(HTTPError, match="400"):
            ask("", {"action": "forget"})
        assert len(ledger.trips()) == 2
        cleared = ask("", {"action": "clear"})
        assert (cleared["trips"], cleared["left"], cleared["because"]) == ([], 0, "cleared")
        assert ledger.trips() == []
        ledger.path().unlink()
        ledger.path().mkdir()
        assert ask("")["unreadable"] and ask("")["ok"]
        with pytest.raises(HTTPError, match="500"):  # said, not passed over
            ask("", {"action": "clear"})
    finally:
        handle.shutdown()


# The tests themselves ----------------------------------------------------------------------------


def test_no_test_can_send_anything() -> None:
    """conftest's guard: a socket the usual way, one under Python's own wrappers, and a real
    program, each refused, and noted even if the code swallowed it."""

    import _socket

    import conftest

    with pytest.raises(AssertionError):
        _socket.socket(_socket.AF_INET, _socket.SOCK_STREAM).connect(("192.0.2.1", 9))
    assert conftest._left == ["('192.0.2.1', 9)"]
    if conftest.REAL_PROGRAMS:
        with pytest.raises(AssertionError):
            subprocess.run([sorted(conftest.REAL_PROGRAMS)[0], "--version"], check=False)
        assert len(conftest._left) == 2
    conftest._left.clear()
