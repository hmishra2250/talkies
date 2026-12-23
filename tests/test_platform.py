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
