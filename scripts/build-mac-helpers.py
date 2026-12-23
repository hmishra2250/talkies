"""Talkies' own Mac programs: the window, the notification helper, and the command-line tools for
the microphone, meeting audio, the calendar and screen reading. Each is one Swift file in
src/talkies/native, and that folder is the only list of them: a file added there is built, signed
and checked without being named anywhere else.

    python scripts/build-mac-helpers.py FOLDER [MIN_MACOS]     compile them, unsigned (14.2)
    python scripts/build-mac-helpers.py --check TALKIES.APP    each is there, signed and starts

scripts/package-macos.sh does both: into Talkies.app (Contents/Helpers), then again once the app
is signed. scripts/check-dmg.sh checks the ones in a finished disk image, and CI compiles them.
"""

from __future__ import annotations

import plistlib
import re
import subprocess
import sys
import tempfile
from importlib import resources
from pathlib import Path

from talkies import macos_notify, macos_window
from talkies.systap import compile_command

APPS = {"window": macos_window, "notify": macos_notify}  # the rest are command-line tools
# What the app and its tools ask macOS for. The hardened runtime refuses a program these without
# asking the user, and then a recording is silent or a meeting has no name.
NEEDS = {
    "com.apple.security.device.audio-input",
    "com.apple.security.personal-information.calendars",
}
PERMISSIONS = {b"authorized", b"denied", b"undetermined", b"unknown"}
# How a tool is started to see that it runs, and what it must answer. None of these opens a
# device, asks for a permission or reads anything of the user's.
STARTS = {
    "talkies-mic": (["--test", "tone", "--seconds", "2"], lambda said: len(said) == 64_000),
    "talkies-systap": (["--preflight"], lambda said: said.strip() in PERMISSIONS),
    "talkies-calendar": (["status"], lambda said: b'"status"' in said),
    "talkies-ocr": (["--preflight"], lambda said: said.strip() in PERMISSIONS),
}


def helpers() -> dict[str, str]:
    """Each Swift file's name, and what it is called in Contents/Helpers."""

    files = (resources.files("talkies") / "native").iterdir()
    stems = sorted(file.name[: -len(".swift")] for file in files if file.name.endswith(".swift"))
    if not stems:
        raise SystemExit("There are no Swift files in talkies/native")
    return {
        stem: APPS[stem].APP_NAME if stem in APPS else f"talkies-{stem}"  # type: ignore[attr-defined]
        for stem in stems
    }


def build(folder: Path, min_macos: str = "14.2") -> None:
    folder.mkdir(parents=True, exist_ok=True)
    native = resources.files("talkies") / "native"
    with tempfile.TemporaryDirectory() as work:
        for stem, name in helpers().items():
            if stem in APPS:
                APPS[stem].build_into(folder / name)  # type: ignore[attr-defined]
                continue
            source = Path(work, f"{stem}.swift")
            source.write_bytes((native / f"{stem}.swift").read_bytes())
            target = f"arm64-apple-macos{min_macos}"
            command = compile_command("swiftc", source, folder / name, target=target)
            subprocess.run(command, check=True)
    print("Built", *helpers().values(), sep="\n  ")


def _signature(path: Path) -> tuple[str, str, set[str]]:
    """The flags and team of the signature on ``path``, and what it is entitled to."""

    shown = subprocess.run(
        ["codesign", "--display", "--verbose=2", str(path)], capture_output=True, text=True
    ).stderr
    flags = re.search(r"flags=\S*\((.*?)\)", shown)
    team = re.search(r"^TeamIdentifier=(.*)$", shown, re.MULTILINE)
    entitled = subprocess.run(
        ["codesign", "--display", "--entitlements", "-", "--xml", str(path)], capture_output=True
    ).stdout
    return (
        flags[1] if flags else "",
        team[1] if team else "",
        {key for key, value in plistlib.loads(entitled).items() if value} if entitled else set(),
    )


def wrong_with(app: Path) -> list[str]:
    """What is wrong with the helpers in ``app``, a signed Talkies.app; nothing, if all is well."""

    _, team, entitled = _signature(app)
    wrong = [f"Talkies.app isn't entitled to {key}" for key in sorted(NEEDS - entitled)]
    for stem, name in helpers().items():
        path = app / "Contents/Helpers" / name
        if not path.exists():
            wrong.append(f"{name} is missing (native/{stem}.swift)")
            continue
        verified = subprocess.run(
            ["codesign", "--verify", "--deep", "--strict", str(path)],
            capture_output=True,
            text=True,
        )
        flags, signer, has = _signature(path)
        if verified.returncode != 0:
            wrong.append(f"{name}: {verified.stderr.strip()}")
        # The linker signs what swiftc makes, and that passes for a signature until Apple's
        # notary or the hardened runtime is asked: it has neither the runtime nor the team.
        elif "linker-signed" in flags or "runtime" not in flags or signer != team:
            wrong.append(f"{name} isn't signed with the app ({flags or 'no flags'}; {signer})")
        elif stem not in APPS and has != entitled:
            wrong.append(f"{name} isn't entitled to what the app is: {sorted(has ^ entitled)}")
        elif name in STARTS:
            arguments, expected = STARTS[name]
            try:
                ran = subprocess.run([str(path), *arguments], capture_output=True, timeout=30)
            except (OSError, subprocess.TimeoutExpired) as error:
                wrong.append(f"{name} doesn't run: {error}")
                continue
            if ran.returncode != 0 or not expected(ran.stdout):
                said = (ran.stderr or ran.stdout)[-300:].decode(errors="replace").strip()
                wrong.append(f"{name} {' '.join(arguments)} ended {ran.returncode}: {said}")
    return wrong


def main(arguments: list[str]) -> int:
    if arguments[:1] != ["--check"]:
        build(Path(arguments[0]), *arguments[1:2])
        return 0
    wrong = wrong_with(Path(arguments[1]))
    if wrong:
        print("The helpers in Talkies.app aren't right:", *wrong, sep="\n  ", file=sys.stderr)
        return 1
    print("Helpers, each signed with the app:", ", ".join(helpers().values()))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
