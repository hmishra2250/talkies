from __future__ import annotations

import contextlib
import os
import sys
from pathlib import Path

IS_MACOS = sys.platform == "darwin"
# Linux on an Intel chip with two kinds of cores: the numbers of the slower ones, "16-27".
SLOWER_CORES = Path("/sys/devices/cpu_atom/cpus")
NUMPY_THREADS = "OPENBLAS_NUM_THREADS"  # how many numpy does its products with, read as it loads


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


def numpy_on_one_thread() -> None:
    """Load numpy with one thread, unless the user has said how many. Otherwise it starts one for
    every core on Linux, and after each product, however small, they all stay awake for a while in
    case another follows. Each process of Talkies calls this before anything else loads numpy.

    The variable is taken back: a program of the user's that Talkies opens may use numpy too."""

    if IS_MACOS or NUMPY_THREADS in os.environ or "numpy" in sys.modules:
        return
    os.environ[NUMPY_THREADS] = "1"
    try:
        with contextlib.suppress(ImportError):
            import numpy  # noqa: F401
    finally:
        del os.environ[NUMPY_THREADS]
