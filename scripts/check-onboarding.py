"""Check production setup and everyday workflows with isolated demo profiles.

    python scripts/check-onboarding.py ARTIFACTS [--browser /path/to/chrome]

Requires Node 24 and Chromium. No browser packages, microphone or OS permissions are needed.
This checks the source dashboard. Packaged-app and genuine permission checks remain separate.
"""

from __future__ import annotations

import argparse
import errno
import json
import os
import selectors
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def browser_endpoint(port_file: Path, poll: Callable[[], int | None]) -> tuple[str, str]:
    """Chromium creates DevToolsActivePort before writing the port and socket path."""

    deadline = time.monotonic() + 20
    while poll() is None and time.monotonic() < deadline:
        try:
            lines = port_file.read_text().splitlines()
        except FileNotFoundError:
            lines = []
        if len(lines) >= 2 and lines[0].isdigit() and lines[1].startswith("/devtools/browser/"):
            return lines[0], lines[1]
        time.sleep(0.05)
    raise RuntimeError("Chromium did not expose its local debugging socket")


def remove_work(work: Path) -> None:
    """Chrome's children can briefly finish writing after the browser itself has exited."""

    for attempt in range(5):
        try:
            shutil.rmtree(work)
            return
        except OSError as exc:
            if exc.errno != errno.ENOTEMPTY or attempt == 4:
                raise
            time.sleep(0.1 * 2**attempt)


@contextmanager
def scenario_directory(scenario: str) -> Iterator[Path]:
    work = Path(tempfile.mkdtemp(prefix=f"talkies-{scenario}-"))
    failure: BaseException | None = None
    try:
        yield work
    except BaseException as exc:
        failure = exc
        raise
    finally:
        try:
            remove_work(work)
        except OSError as exc:
            if failure is None:
                raise
            failure.add_note(f"Could not remove the temporary scenario directory {work}: {exc}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--browser", default=os.environ.get("TALKIES_TEST_BROWSER"))
    args = parser.parse_args()
    browser = args.browser or next(
        (
            found
            for name in ("google-chrome", "chromium", "chromium-browser")
            if (found := shutil.which(name))
        ),
        None,
    )
    if not browser:
        parser.error("set --browser to a Chromium executable")
    if not shutil.which("node"):
        parser.error("Node 24 is required")
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    for scenario in ("onboarding", "everyday-mac", "everyday-gnome"):
        with scenario_directory(scenario) as work:
            check_scenario(browser, output, work, scenario)
    print(f"Onboarding and everyday checks passed. Screenshots and summaries in {output}")


def check_scenario(browser: str, output: Path, work: Path, scenario: str) -> None:
    profile = work / "browser"
    profile.mkdir()
    with (
        (output / f"{scenario}-service.log").open("w") as service_error,
        (output / f"{scenario}-browser.log").open("w") as browser_log,
    ):
        service = subprocess.Popen(
            [
                sys.executable,
                "-B",
                str(ROOT / "scripts/demo/serve.py"),
                "--home",
                str(work / "demo"),
                "--empty",
                "--setup" if scenario == "onboarding" else "--everyday",
                "--port",
                "0",
            ],
            cwd=ROOT,
            stdout=subprocess.PIPE,
            stderr=service_error,
            text=True,
        )
        chrome = None
        try:
            assert service.stdout is not None
            # This server prints one bounded JSON record once its local socket is listening.
            with selectors.DefaultSelector() as selector:
                selector.register(service.stdout, selectors.EVENT_READ)
                if not selector.select(timeout=30):
                    raise RuntimeError("The isolated dashboard did not start within 30 seconds")
                url = json.loads(service.stdout.readline())["url"]
            chrome = subprocess.Popen(
                [
                    browser,
                    "--headless=new",
                    "--no-sandbox",
                    "--disable-gpu",
                    "--no-first-run",
                    "--no-default-browser-check",
                    "--remote-debugging-port=0",
                    f"--user-data-dir={profile}",
                    "about:blank",
                ],
                stdout=browser_log,
                stderr=browser_log,
            )
            port, path = browser_endpoint(profile / "DevToolsActivePort", chrome.poll)
            subprocess.run(
                [
                    "node",
                    str(
                        ROOT
                        / "scripts/e2e"
                        / ("onboarding.cjs" if scenario == "onboarding" else "everyday.cjs")
                    ),
                    f"ws://127.0.0.1:{port}{path}",
                    url,
                    str(output),
                    str(work / "demo"),
                    scenario.removeprefix("everyday-"),
                ],
                check=True,
                timeout=120,
            )
        finally:
            for process in (chrome, service):
                if process is not None:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)


if __name__ == "__main__":
    main()
