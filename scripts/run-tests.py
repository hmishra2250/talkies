"""Run the test suite in parallel, one pytest per share of the files, and say what failed.

The tests start services, sockets and helper processes, so they are shared out between whole
pytest processes, each with a temporary folder of its own, rather than between threads. A free
worker takes the next share; the slowest tests are shares by themselves and go first.

    python scripts/run-tests.py [--workers N] [pytest arguments...]
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# One parametrised test that takes as long as many files, run a case at a time.
SLOW = {
    "tests/test_ai_editing.py::test_each_level_cleans_exactly_as_its_switches_do": (
        "none",
        "light",
        "standard",
    )
}
SHARES_PER_WORKER = 3


def shares(files: list[tuple[str, int]], workers: int) -> list[list[str]]:
    """The slow cases by themselves, then the files, largest first, dealt out so that each share
    has some large ones and some small. Every file is in exactly one."""

    alone = [[f"{test}[{case}]"] for test, cases in SLOW.items() for case in cases]
    ordered = [name for name, _size in sorted(files, key=lambda item: (-item[1], item[0]))]
    count = min(len(ordered), workers * SHARES_PER_WORKER)
    return alone + [ordered[start::count] for start in range(count)]


def run(share: list[str], extra: list[str], folder: Path) -> tuple[int, str, float]:
    folder.mkdir()
    # What runs by itself is left out of its file's share.
    out = [] if "::" in share[0] else [f"--deselect={test}" for test in SLOW]
    command = [sys.executable, "-m", "pytest", "-rf", "-p", "no:cacheprovider"]
    command += [f"--basetemp={folder / 'tmp'}", *out, *extra, *share]
    started = time.monotonic()
    done = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, errors="replace")
    return done.returncode, done.stdout + done.stderr, time.monotonic() - started


def main(arguments: list[str]) -> int:
    workers = os.cpu_count() or 2
    if arguments[:1] == ["--workers"]:
        workers, arguments = max(1, int(arguments[1])), arguments[2:]
    # So that many processes' libraries don't each start a thread for every core.
    os.environ.setdefault("OMP_NUM_THREADS", "2")
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "2")
    files = [(f"tests/{p.name}", p.stat().st_size) for p in (ROOT / "tests").glob("test_*.py")]
    planned = shares(files, workers)
    counts: dict[str, int] = {}
    failed = 0
    started = time.monotonic()
    with (
        tempfile.TemporaryDirectory(prefix="talkies-tests-") as work,
        ThreadPoolExecutor(workers) as pool,
    ):
        folders = (Path(work, str(number)) for number in range(len(planned)))
        jobs = pool.map(run, planned, [arguments] * len(planned), folders)
        for share, (code, output, seconds) in zip(planned, jobs, strict=True):
            for number, what in re.findall(
                r"(\d+) (passed|failed|errors?|skipped)", output.rsplit("\n==", 1)[-1][-400:]
            ):
                counts[what] = counts.get(what, 0) + int(number)
            if code != 0:
                failed += 1
                print(f"\n{'=' * 20} {len(share)} files, from {share[0]} (exit {code})\n{output}")
            else:
                print(f"{seconds:6.1f} s  {share[0]}" + (f" + {len(share) - 1}" * (len(share) > 1)))
    said = ", ".join(f"{number} {what}" for what, number in sorted(counts.items()))
    print(f"\n{said or 'no tests ran'} in {time.monotonic() - started:.0f} s, {workers} at a time")
    # A run in which nothing passed is a broken run, whatever pytest said.
    return 1 if failed or not counts.get("passed") else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
