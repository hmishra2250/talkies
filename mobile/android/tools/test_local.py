#!/usr/bin/env python3
"""Compile and run the recording library and draft validation tests on a host JVM."""

from __future__ import annotations

import argparse
import os
import subprocess
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--tools-dir", type=Path, default=Path.home() / ".cache/talkies/android-tools"
    )
    args = parser.parse_args()
    tools = args.tools_dir.expanduser().resolve()
    java_home = Path(os.environ.get("JAVA_HOME", tools / "jdk/Contents/Home"))
    android = tools / "android-35.jar"
    output = PROJECT / "build/host-tests"
    output.mkdir(parents=True, exist_ok=True)
    sources = [
        PROJECT / "shared/src/main/java/com/talkies/mobile/Library.java",
        PROJECT / "shared/src/main/java/com/talkies/mobile/AudioGap.java",
        PROJECT / "app/src/main/java/com/talkies/mobile/Draft.java",
        PROJECT / "app/src/main/java/com/talkies/mobile/NativeDraft.java",
        PROJECT / "tests/LibraryTest.java",
        PROJECT / "tests/com/talkies/mobile/AudioGapTest.java",
        PROJECT / "tests/com/talkies/mobile/AutomaticDraftLibraryTest.java",
        PROJECT / "tests/com/talkies/mobile/DraftTest.java",
        PROJECT / "tests/com/talkies/mobile/NativeDraftTest.java",
    ]
    subprocess.run(
        [
            str(java_home / "bin/javac"),
            "--release",
            "8",
            "-encoding",
            "UTF-8",
            "-cp",
            str(android),
            "-d",
            str(output),
            *map(str, sources),
        ],
        check=True,
    )
    for name in (
        "LibraryTest",
        "AudioGapTest",
        "DraftTest",
        "NativeDraftTest",
        "AutomaticDraftLibraryTest",
    ):
        subprocess.run(
            [
                str(java_home / "bin/java"),
                "-cp",
                os.pathsep.join(map(str, [output, android])),
                "com.talkies.mobile." + name,
            ],
            check=True,
        )


if __name__ == "__main__":
    main()
