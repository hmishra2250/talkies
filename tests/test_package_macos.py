"""The relocatable Talkies.app (scripts/package-macos.sh): a launcher that finds the Python inside
the bundle, and the window and meeting helper found in the bundle's Contents/Helpers.

Pure except the test that compiles a launcher, which only runs on macOS.
"""

from __future__ import annotations

import hashlib
import os
import plistlib
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from talkies import macos_bundle, macos_window, systap

pytestmark = pytest.mark.macos

ON_MAC = sys.platform == "darwin" and shutil.which("clang") is not None
BUNDLED = "Contents/Resources/python/bin/python3.12"


def _fake_bundle(root: Path) -> tuple[Path, Path]:
    app = root / "Talkies.app"
    python = app / BUNDLED
    python.parent.mkdir(parents=True)
    python.write_text("")
    (app / "Contents/Helpers").mkdir()
    return app, python


def test_a_development_launcher_is_unchanged() -> None:
    # The fingerprint covers the launcher source: any change would rebuild and re-sign every
    # installed Talkies.app, and macOS would forget its permissions.
    source = macos_bundle.launcher_source("/opt/py/bin/python")
    assert hashlib.sha256(source.encode()).hexdigest() == (
        "876f4867403d29b52ca79a0427efbb209c905e939eec259a582584c62af572b2"
    )
    assert "PYTHON_IN_BUNDLE" not in source and "@" not in source


def test_the_bundled_launcher_finds_python_next_to_itself() -> None:
    source = macos_bundle.launcher_source(BUNDLED, in_bundle=True)
    assert f'PYTHON_IN_BUNDLE = "{BUNDLED}";' in source
    assert "static const char *PYTHON = NULL;" in source
    assert "_NSGetExecutablePath" in source and "/Contents/Helpers:" in source
    assert 'setenv("PYTHONNOUSERSITE", "1", 1);' in source
    assert 'setenv("PYTHONDONTWRITEBYTECODE", "1", 1);' in source
    assert 'unsetenv("PYTHONHOME");' in source and 'unsetenv("PYTHONPATH");' in source
    # Found before the arguments are built, and a failure stops the launch.
    assert source.index("if (!use_bundled_python())") < source.index("args[n++] = (char *)PYTHON")
    assert "@" not in source
    with pytest.raises(ValueError):
        macos_bundle.launcher_source("/abs/python", in_bundle=True)


def test_running_bundle_is_only_the_relocatable_app(tmp_path) -> None:
    app, python = _fake_bundle(tmp_path)
    assert macos_bundle.running_bundle(str(python)) == app
    assert macos_bundle.running_bundle(str(python.with_name("python3"))) == app
    # A development install: the uv tool environment's Python, outside any bundle.
    tool = tmp_path / ".local/share/uv/tools/talkies-local/bin/python"
    assert macos_bundle.running_bundle(str(tool)) is None
    # A Python elsewhere in some app is not Talkies' embedded one.
    assert macos_bundle.running_bundle(str(app / "Contents/MacOS/bin/python")) is None
    assert macos_bundle.running_bundle("python3") is None


def test_bundled_helpers_are_found_only_when_present(tmp_path) -> None:
    app, python = _fake_bundle(tmp_path)
    assert macos_bundle.bundled_helper("talkies-systap", str(python)) is None
    (app / "Contents/Helpers/talkies-systap").write_text("")
    assert macos_bundle.bundled_helper("talkies-systap", str(python)) == (
        app / "Contents/Helpers/talkies-systap"
    )
    assert macos_bundle.bundled_helper("talkies-systap", sys.executable) is None


def _run_python_from(monkeypatch, python: Path) -> None:
    monkeypatch.setattr(sys, "executable", str(python))


def _no_builds(monkeypatch) -> None:
    def refuse(*_args, **_kwargs):
        raise AssertionError("a bundled helper is never rebuilt")

    monkeypatch.setattr(subprocess, "run", refuse)


def test_the_window_in_the_bundle_comes_first(monkeypatch, tmp_path) -> None:
    app, python = _fake_bundle(tmp_path)
    monkeypatch.setattr(macos_window, "IS_MACOS", True)
    monkeypatch.delenv("TALKIES_WEB_WINDOW", raising=False)
    monkeypatch.setattr(macos_window, "data_dir", lambda: tmp_path / "data")
    _run_python_from(monkeypatch, python)
    # Not in the bundle: the data folder, where a development install builds it.
    assert macos_window.app_path() == tmp_path / "data/bin" / macos_window.APP_NAME
    window = app / "Contents/Helpers" / macos_window.APP_NAME
    (window / "Contents/MacOS").mkdir(parents=True)
    (window / "Contents/MacOS" / macos_window.EXECUTABLE).write_text("")
    assert macos_window.app_path() == window
    _no_builds(monkeypatch)
    assert macos_window.build(force=True) == window


def test_the_notification_helper_in_the_bundle_comes_first(monkeypatch, tmp_path) -> None:
    from conftest import REAL_NOTIFY_APP_PATH

    from talkies import macos_notify

    app, python = _fake_bundle(tmp_path)
    monkeypatch.setattr(macos_notify, "app_path", REAL_NOTIFY_APP_PATH)
    monkeypatch.setattr(macos_notify, "IS_MACOS", True)
    monkeypatch.setattr(macos_notify, "data_dir", lambda: tmp_path / "data")
    _run_python_from(monkeypatch, python)
    assert macos_notify.app_path() == tmp_path / "data/bin" / macos_notify.APP_NAME
    # Packaged: the copy signed inside the app, never the data folder's (the user's to write).
    helper = app / "Contents/Helpers" / macos_notify.APP_NAME
    (helper / "Contents/MacOS").mkdir(parents=True)
    (helper / "Contents/MacOS" / macos_notify.EXECUTABLE).write_text("")
    assert macos_notify.app_path() == helper
    assert macos_notify.executable_path() == helper / "Contents/MacOS" / macos_notify.EXECUTABLE
    _no_builds(monkeypatch)
    assert macos_notify.build(force=True) == helper


def test_a_developer_id_build_keeps_library_validation() -> None:
    script = (Path(__file__).parents[1] / "scripts/package-macos.sh").read_text()
    assert 'if [[ "$SIGN_ID" == - ]]; then\n  LIBRARY_VALIDATION=' in script
    assert "\nLIBRARY_VALIDATION=''" not in script and "  LIBRARY_VALIDATION=''" in script
    assert "$LIBRARY_VALIDATION" in script
    assert 'Helpers/Talkies Notifications.app"' in script  # signed as a whole


def test_a_disk_image_signed_ad_hoc_says_so_and_is_never_taken_for_an_update() -> None:
    from talkies.updater import ASSETS

    script = (Path(__file__).parents[1] / "scripts/package-macos.sh").read_text()
    name = re.search(r'^DMG="\$DIST/(.+)"$', script, re.MULTILINE)
    assert name is not None

    def named(identity: str) -> str:
        command = f'BUILD_ID=0.1.0+412.g1a2b3c4d5 SIGN_ID="{identity}"; echo "{name[1]}"'
        return subprocess.run(
            ["bash", "-euo", "pipefail", "-c", command], capture_output=True, text=True, check=True
        ).stdout.strip()

    signed = named("Developer ID Application: Someone (ABCDE12345)")
    assert signed == "Talkies-0.1.0+412.g1a2b3c4d5-arm64.dmg"
    assert ASSETS["app"].fullmatch(signed)
    assert named("-") == "Talkies-0.1.0+412.g1a2b3c4d5-arm64-adhoc.dmg"
    assert not ASSETS["app"].fullmatch(named("-"))


def test_the_bundle_carries_the_calendar_reader_and_may_read_calendars() -> None:
    script = (Path(__file__).parents[1] / "scripts/package-macos.sh").read_text()
    assert "<key>com.apple.security.personal-information.calendars</key><true/>" in script


def test_the_calendar_helper_in_the_bundle_comes_first(monkeypatch, tmp_path) -> None:
    from talkies import calendars

    app, python = _fake_bundle(tmp_path)
    monkeypatch.setattr(calendars, "data_dir", lambda: tmp_path / "data")
    monkeypatch.setattr(calendars, "IS_MACOS", True)
    _run_python_from(monkeypatch, python)
    assert calendars.helper_path() == tmp_path / "data/bin" / calendars.HELPER_NAME
    helper = app / "Contents/Helpers" / calendars.HELPER_NAME
    helper.write_text("")
    assert calendars.helper_path() == helper
    _no_builds(monkeypatch)
    assert calendars.build_helper(force=True) == helper


def test_the_meeting_helper_in_the_bundle_comes_first(monkeypatch, tmp_path) -> None:
    app, python = _fake_bundle(tmp_path)
    monkeypatch.setattr(systap, "supported", lambda version=None: True)
    monkeypatch.setattr(systap, "data_dir", lambda: tmp_path / "data")
    _run_python_from(monkeypatch, python)
    assert systap.helper_path() == tmp_path / "data/bin" / systap.HELPER_NAME
    helper = app / "Contents/Helpers" / systap.HELPER_NAME
    helper.write_text("")
    assert systap.helper_path() == helper
    _no_builds(monkeypatch)
    assert systap.build(force=True) == helper


def test_the_helper_targets_the_oldest_supported_macos() -> None:
    command = systap.compile_command(
        "swiftc", Path("s.swift"), Path("out"), target="arm64-apple-macos14.2"
    )
    assert command == ["swiftc", "-O", "-target", "arm64-apple-macos14.2", "s.swift", "-o", "out"]
    # A development build is compiled for the Mac it runs on, as before.
    assert systap.compile_command("swiftc", Path("s.swift"), Path("out")) == [
        "swiftc",
        "-O",
        "s.swift",
        "-o",
        "out",
    ]


@pytest.mark.skipif(not ON_MAC, reason="compiles the launcher with clang")
def test_the_assembled_launcher_runs_the_python_inside_the_app(tmp_path) -> None:
    app = macos_bundle.assemble_bundled_app(
        tmp_path / "Copied Somewhere" / "Talkies.app", BUNDLED, version="9.9.9", min_macos="14.2"
    )
    plist = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    assert plist["CFBundleShortVersionString"] == "9.9.9"
    assert plist["LSMinimumSystemVersion"] == "14.2"
    assert plist["TalkiesPython"] == BUNDLED
    assert "NSAppleEventsUsageDescription" in plist
    assert "NSAudioCaptureUsageDescription" in plist
    assert "NSCalendarsFullAccessUsageDescription" in plist
    # A stand-in Python that reports what the launcher gave it.
    report = tmp_path / "report.txt"
    python = app / BUNDLED
    python.parent.mkdir(parents=True)
    python.write_text(
        "#!/bin/sh\n"
        f'{{ echo "$0"; echo "$@"; echo "$PATH"; echo "$PYTHONNOUSERSITE";'
        f' echo "${{PYTHONPATH-unset}}"; echo "$TALKIES_APP_BUNDLE"; }} > "{report}"\n'
    )
    python.chmod(0o755)
    env = {"PATH": "/usr/bin:/bin", "PYTHONPATH": "/somewhere/else", "HOME": str(tmp_path)}
    done = subprocess.run(
        [str(app / "Contents/MacOS/Talkies"), "--background", "-psn_0_1"],
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
        start_new_session=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    lines = report.read_text().splitlines()
    real = Path(os.path.realpath(app))
    assert lines[0] == str(real / BUNDLED)
    assert lines[1] == "-IB -m talkies app --background"  # isolated, no bytecode written
    assert lines[2] == f"{real}/Contents/Helpers:/usr/bin:/bin"
    assert lines[3] == "1"
    assert lines[4] == "unset"
    assert lines[5] == str(real)


def test_native_nano_runtime_is_signed_before_manifest_and_outer_seal() -> None:
    script = (Path(__file__).parents[1] / "scripts/package-macos.sh").read_text()
    stage = script.index("stage_bundle_runtime(Path")
    libraries = script.index('xargs -0 -n 64 -P 8 "${SIGN[@]}"')
    manifest = script.index("seal_bundle_runtime(Path")
    outer = script.index('"${SIGN[@]}" --identifier dev.talkies.app')
    verify = script.index("codesign --verify --strict --deep")
    load = script.index("library = ctypes.CDLL(str(library_path()))")
    assert stage < libraries < manifest < outer < verify < load
    assert 'XDG_CONFIG_HOME="$BUILD/native-config"' in script
    assert 'XDG_DATA_HOME="$BUILD/native-data"' in script
    assert 'offline=sys.argv[4] != "true"' in script
