"""Whether an installed Talkies runs on this Mac, for CI's job on the oldest macOS GitHub still has.

    "$(uv tool dir)/talkies-local/bin/python" scripts/check-older-mac.py

Something that only a newer macOS has is found when its module loads, which the tests on the newest
macOS can't show. So with the Python that Talkies was installed with: every module is imported, the
real service starts on an empty history and answers its window, and `talkies doctor` comes to its
end. It gets a home folder of its own, and nothing that records, types, or asks for a permission
(scripts/demo/serve.py takes that out). It is no test of a packaged Talkies.app.
"""

from __future__ import annotations

import json
import os
import pkgutil
import platform
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

DEMO = Path(__file__).resolve().parent / "demo"
IMPORTS = """
import importlib, sys
for name in sys.argv[1:]:
    print(name, flush=True)
    importlib.import_module(name)
"""
# What doctor can't find on a computer that has only the package.
NOT_HERE = ("Talkies.app", "no other Fn dictation app running")


def modules() -> list[str]:
    import talkies

    found = pkgutil.walk_packages(talkies.__path__, "talkies.")
    return [one.name for one in found if not one.name.endswith("__main__")]


def unloaded(names: list[str], env: dict[str, str] | None = None) -> str:
    """What went wrong importing ``names``, in a process of its own: a missing system function can
    end it without a Python error. Empty when nothing did."""

    done = subprocess.run(
        [sys.executable, "-c", IMPORTS, *names], env=env, capture_output=True, text=True
    )
    if done.returncode == 0:
        return ""
    last = (done.stdout.split() or ["Python itself"])[-1]
    return f"{last} doesn't load (exit {done.returncode})\n{done.stderr[-4000:]}"


def unwell(said: str) -> list[str]:
    """The lines of doctor's answer that are wrong here."""

    lines = said.splitlines()
    bad = [line for line in lines if line.startswith(("✗", "The checks stopped"))]
    bad = [line for line in bad if line[2:] not in NOT_HERE]
    return bad if any(line.startswith("Daemon: ") for line in lines) else [*bad, "It didn't finish"]


def served(home: Path, env: dict[str, str]) -> str:
    """Start the service, ask it for its page and its health, and stop it: its build."""

    # A copy, so that it finds the Talkies installed and not the one in this checkout.
    demo = shutil.copytree(DEMO, home / "scripts" / "demo")
    command = [sys.executable, str(demo / "serve.py"), "--empty", "--port", "0"]
    with (home / "service.log").open("w+") as log:
        service = subprocess.Popen(
            [*command, "--home", str(home)], env=env, stdout=subprocess.PIPE, stderr=log, text=True
        )
        try:
            assert service.stdout is not None
            first = service.stdout.readline()  # empty when it ended
            if not first:
                log.seek(0)
                raise SystemExit(f"The service didn't start:\n{log.read()[-4000:]}")
            url = json.loads(first)["url"].split("?")[0]
            with urllib.request.urlopen(url, timeout=30) as page:
                assert b"js/boot.js" in page.read(), "the window's page isn't there"
            asked = urllib.request.Request(f"{url}api/health", headers={"X-Talkies-Token": "demo"})
            with urllib.request.urlopen(asked, timeout=30) as answer:
                health = json.load(answer)
            assert health["ok"], health
            return str(health.get("build"))
        finally:
            service.terminate()
            service.wait(timeout=30)


def main() -> None:
    import talkies

    print(f"macOS {platform.mac_ver()[0]}, {platform.machine()}: {Path(talkies.__file__).parent}")
    with tempfile.TemporaryDirectory() as temporary:
        home = Path(temporary).resolve()
        env = {**os.environ, "HOME": str(home), "HF_HUB_OFFLINE": "1"}
        for name, place in {
            "XDG_CONFIG_HOME": "config",
            "XDG_STATE_HOME": "state",
            "XDG_DATA_HOME": "data",
            "XDG_RUNTIME_DIR": "run",
        }.items():
            env[name] = str(home / place)
            (home / place).mkdir(mode=0o700)
        names = modules()
        if problem := unloaded(names, env):
            raise SystemExit(problem)
        print(f"{len(names)} modules load")
        print(f"The service starts and answers: build {served(home, env)}")
        doctor = subprocess.run(
            [sys.executable, "-m", "talkies", "doctor"], env=env, capture_output=True, text=True
        )
        print(doctor.stdout)
        if bad := unwell(doctor.stdout):
            raise SystemExit(f"talkies doctor: {'; '.join(bad)}\n{doctor.stderr[-4000:]}")


if __name__ == "__main__":
    main()
