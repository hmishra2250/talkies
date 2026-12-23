"""Compile everything of Talkies' that is Swift, unsigned, into a folder: the window, the
notification helper, and the command-line tools for meeting audio, the calendar and screen
reading. scripts/package-macos.sh puts them in Talkies.app (Contents/Helpers) and signs them; CI
runs it to know they still compile.

    python scripts/build-mac-helpers.py FOLDER [MIN_MACOS]      (MIN_MACOS: 14.2 by default)
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from importlib import resources
from pathlib import Path

from talkies import macos_notify, macos_window
from talkies.systap import compile_command

TOOLS = {"talkies-systap": "systap", "talkies-calendar": "calendar", "talkies-ocr": "ocr"}


def main(folder: Path, min_macos: str = "14.2") -> None:
    folder.mkdir(parents=True, exist_ok=True)
    macos_window.build_into(folder / macos_window.APP_NAME)
    macos_notify.build_into(folder / macos_notify.APP_NAME)
    target = f"arm64-apple-macos{min_macos}"
    native = resources.files("talkies") / "native"
    with tempfile.TemporaryDirectory() as work:
        for name, stem in TOOLS.items():
            source = Path(work, f"{stem}.swift")
            source.write_bytes((native / f"{stem}.swift").read_bytes())
            command = compile_command("swiftc", source, folder / name, target=target)
            subprocess.run(command, check=True)
    print("Built", *sorted(path.name for path in folder.iterdir()), sep="\n  ")


if __name__ == "__main__":
    main(Path(sys.argv[1]), *sys.argv[2:3])
