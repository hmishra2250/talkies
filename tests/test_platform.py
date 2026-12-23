from __future__ import annotations

import os
import subprocess
import sys

import pytest

from talkies import platform


@pytest.mark.skipif(not hasattr(os, "nice"), reason="no priorities here")
def test_work_goes_on_when_the_system_refuses_a_lower_priority(monkeypatch) -> None:
    asked = []

    def refuse(by: int) -> int:
        asked.append(by)
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(os, "nice", refuse)
    platform.give_way(10)
    assert asked == [10]


@pytest.mark.skipif(not hasattr(os, "setpriority"), reason="no priorities here")
def test_a_process_already_at_the_lowest_priority_can_give_way() -> None:
    code = (
        "import os; from talkies.platform import give_way;"
        "os.setpriority(os.PRIO_PROCESS, 0, 20); give_way(10);"
        "print(os.getpriority(os.PRIO_PROCESS, 0) >= 19)"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert (done.stdout.strip(), done.returncode) == ("True", 0), done.stderr[-500:]


def _cores(monkeypatch, tmp_path, listed: str | None, mine: set[int]) -> list[set[int]]:
    """A Linux computer with these slower cores: what give_way asked for."""

    file, asked = tmp_path / "cpus", []
    if listed is not None:
        file.write_text(listed)
    monkeypatch.setattr(platform, "SLOWER_CORES", file)
    monkeypatch.setattr(os, "nice", lambda _by: 0, raising=False)
    monkeypatch.setattr(os, "sched_getaffinity", lambda _pid: mine, raising=False)
    monkeypatch.setattr(
        os, "sched_setaffinity", lambda _pid, cores: asked.append(set(cores)), raising=False
    )
    return asked


def test_work_nobody_waits_for_runs_on_the_slower_cores(monkeypatch, tmp_path) -> None:
    asked = _cores(monkeypatch, tmp_path, "16-19,22,24-25\n", set(range(28)))
    platform.give_way(10)
    assert asked == []  # only when it is asked for
    platform.give_way(10, cool=True)
    assert asked == [{16, 17, 18, 19, 22, 24, 25}]


@pytest.mark.parametrize(
    ("listed", "mine"),
    [
        (None, set(range(8))),  # one kind of core
        ("\n", set(range(8))),
        ("6-7\n", set(range(8))),  # too few of them to do it on
        ("16-27\n", set(range(16))),  # kept off them by whoever started Talkies
    ],
)
def test_and_on_any_core_where_there_are_no_slower_ones(
    monkeypatch, tmp_path, listed, mine
) -> None:
    asked = _cores(monkeypatch, tmp_path, listed, mine)
    platform.give_way(10, cool=True)
    assert asked == []


def test_and_is_done_where_the_cores_cannot_be_chosen(monkeypatch, tmp_path) -> None:
    _cores(monkeypatch, tmp_path, "16-27\n", set(range(28)))

    def refuse(_pid: int, _cores: set[int]) -> None:
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(os, "sched_setaffinity", refuse, raising=False)
    platform.give_way(10, cool=True)
