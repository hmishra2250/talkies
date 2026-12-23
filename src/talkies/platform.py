from __future__ import annotations

import contextlib
import os
import sys
from pathlib import Path

IS_MACOS = sys.platform == "darwin"
# Linux on an Intel chip with two kinds of cores: the numbers of the slower ones, "16-27".
SLOWER_CORES = Path("/sys/devices/cpu_atom/cpus")


def python_command(module: str, *args: str, python: str | None = None) -> list[str]:
    """How Talkies starts Python for one of its own modules: isolated (-I), so neither the
    working directory nor PYTHON* variables can put other code ahead of Talkies' own, and
    without writing bytecode when this Python doesn't (the signed app bundle is read-only;
    -I also drops PYTHONDONTWRITEBYTECODE, which says so there)."""

    flags = "-IB" if sys.flags.dont_write_bytecode else "-I"
    return [python or sys.executable, flags, "-m", module, *args]


def slower_cores() -> set[int]:
    """The slower cores of a chip with two kinds, those of them this process may run on. None on a
    chip with one kind, and on macOS, which chooses the cores itself."""

    cores: set[int] = set()
    try:
        for part in SLOWER_CORES.read_text().strip().split(","):
            first, _, last = part.partition("-")
            cores.update(range(int(first), int(last or first) + 1))
        return cores & os.sched_getaffinity(0)
    except (OSError, ValueError, AttributeError):
        return set()


def give_way(niceness: int, *, cool: bool = False) -> None:
    """Run this process below the others. Work that couldn't be put lower is done all the same:
    macOS refuses it to a process that is already at the very lowest.

    ``cool``, for long work that nobody waits for: on the slower cores where there are such, which
    heat the computer less."""

    if hasattr(os, "nice"):
        with contextlib.suppress(OSError):
            os.nice(niceness)
    if cool and len(cores := slower_cores()) >= 4:
        with contextlib.suppress(OSError):
            os.sched_setaffinity(0, cores)
