"""The service's loop: what it sees to between requests can fail without ending Talkies."""

from __future__ import annotations

import sqlite3
from typing import Any

import pytest

from talkies import daemon as daemon_module
from talkies.config import Config
from talkies.daemon import Daemon, TalkiesService

JOBS = (
    "prune_audio_if_due",
    "prune_left_if_due",
    "rank_microphones_if_due",
    "release_alternate_if_idle",
    "shadow.stop_if_idle",
    "meaning.tick",
    "ready_search_if_idle",
    "remains.tick",
    "updates.check_if_due",
    "switch_to_downloaded_model",
    "check_recording",
    "first_run.recovery.check",
    "questions.tick",
    "release_idle_model",
)


@pytest.fixture
def loop(monkeypatch) -> tuple[Daemon, list[str], set[str]]:
    """A service whose jobs only say that they were done, or fail."""

    daemon = Daemon(TalkiesService(Config()))
    done: list[str] = []
    failing: set[str] = set()

    def job(name: str) -> Any:
        def do(*_args: object) -> None:
            done.append(name)
            if name in failing:
                raise sqlite3.OperationalError("database is locked")

        return do

    for name in JOBS:
        owner: Any = daemon.service
        *path, last = name.split(".")
        for part in path:
            owner = getattr(owner, part)
        monkeypatch.setattr(owner, last, job(name))
    return daemon, done, failing


@pytest.mark.parametrize("name", JOBS)
def test_a_job_that_fails_ends_neither_talkies_nor_the_jobs_after_it(loop, name) -> None:
    daemon, done, failing = loop
    failing.add(name)
    daemon._between_requests()
    assert done == list(JOBS)


def test_a_job_that_goes_on_failing_is_logged_once_a_minute(loop, monkeypatch, caplog) -> None:
    daemon, _done, failing = loop
    clock = [100.0]
    monkeypatch.setattr(daemon_module.time, "monotonic", lambda: clock[0])
    failing.update({"meaning.tick", "questions.tick"})
    for _ in range(5):
        daemon._between_requests()
        clock[0] += 1.0
    assert len(caplog.records) == 2 and "locked" in caplog.text  # each once, with its reason
    clock[0] += 60.0
    daemon._between_requests()
    assert len(caplog.records) == 4


@pytest.mark.parametrize("fails", [False, True])
def test_a_restart_asked_for_in_setup_ends_the_loop_and_a_failing_one_does_not(
    loop, monkeypatch, fails
) -> None:
    daemon, done, _failing = loop

    def ends(_service: object) -> bool:
        if fails:
            raise RuntimeError("couldn't look")
        return True

    daemon.running = True
    monkeypatch.setattr(daemon_module.window_home, "ends_now", ends)
    daemon._between_requests()
    assert daemon.running is fails and done == list(JOBS)
