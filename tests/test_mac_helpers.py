"""scripts/build-mac-helpers.py and scripts/open-mac-app.sh: every Swift file in
src/talkies/native is built, signed and checked, and a release is opened once. codesign, hdiutil
and open are pretend ones, so this runs anywhere and opens nothing."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
NATIVE = ROOT / "src/talkies/native"
TEAM = "ABCDE12345"

pytestmark = pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")


@pytest.fixture
def script():
    path = ROOT / "scripts/build-mac-helpers.py"
    spec = importlib.util.spec_from_file_location("build_mac_helpers", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _executable(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(0o755)


def test_every_swift_file_is_a_helper_under_the_name_talkies_looks_for(script) -> None:
    helpers = script.helpers()
    assert set(helpers) == {path.stem for path in NATIVE.glob("*.swift")}
    code = "\n".join(path.read_text() for path in (ROOT / "src/talkies").glob("*.py"))
    looked_for = set(re.findall(r'^HELPER_NAME = "(.+)"$', code, re.MULTILINE))
    tools = {name for stem, name in helpers.items() if stem not in script.APPS}
    assert tools == looked_for
    # A new tool says how to see that it runs, without a device or a permission.
    assert tools <= set(script.STARTS)


def test_the_build_and_the_check_of_a_disk_image_use_that_list() -> None:
    build = (ROOT / "scripts/package-macos.sh").read_text()
    checked = build.index('scripts/build-mac-helpers.py --check "$APP"')
    assert build.index('scripts/build-mac-helpers.py "$APP/Contents/Helpers"') < checked
    assert build.index('--entitlements "$ENTITLEMENTS" "$APP"') < checked
    assert checked < build.index('step "Notarizing Talkies.app"')
    image = (ROOT / "scripts/check-dmg.sh").read_text()
    assert '"$HERE/build-mac-helpers.py" --check "$APP" ||' in image


@pytest.fixture
def app(script, tmp_path, monkeypatch) -> Path:
    """A Talkies.app with every helper, and a codesign that reads each signature from a file
    beside what is signed: <name>.signature."""

    _executable(
        tmp_path / "bin/codesign",
        f"#!{sys.executable} -IS\n"
        "import json, pathlib, plistlib, sys\n"
        "signed = json.loads(pathlib.Path(sys.argv[-1] + '.signature').read_text())\n"
        "if '--verify' in sys.argv:\n"
        "    sys.exit(signed.get('broken'))\n"
        "if '--entitlements' in sys.argv:\n"
        "    sys.stdout.buffer.write(plistlib.dumps(signed['entitled']))\n"
        "else:\n"
        "    print(f\"CodeDirectory v=1 flags=0x1({signed['flags']}) hashes=1\", file=sys.stderr)\n"
        "    print(f\"TeamIdentifier={signed['team']}\", file=sys.stderr)\n",
    )
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}")
    app = tmp_path / "Talkies.app"
    helpers = app / "Contents/Helpers"
    sign(app)
    for stem, name in script.helpers().items():
        if stem in script.APPS:
            (helpers / name).mkdir(parents=True)
            sign(helpers / name, entitled={})
        else:
            answer = {"calendar": '{"status":"denied"}', "mic": "%064000d"}.get(stem, "denied")
            _executable(helpers / name, f"#!/bin/sh\nprintf '{answer}' 0\n")
            sign(helpers / name)
    return app


def sign(path: Path, *, flags="runtime", team=TEAM, entitled=None, broken=None) -> None:
    if entitled is None:
        keys = ("device.audio-input", "personal-information.calendars", "automation.apple-events")
        entitled = {f"com.apple.security.{key}": True for key in keys}
    signature = {"flags": flags, "team": team, "entitled": entitled, "broken": broken}
    Path(f"{path}.signature").write_text(json.dumps(signature))


def test_an_app_with_every_helper_signed_passes(script, app, capsys) -> None:
    assert script.wrong_with(app) == []
    assert script.main(["--check", str(app)]) == 0
    assert "talkies-systap" in capsys.readouterr().out


def test_a_missing_helper_fails(script, app, capsys) -> None:
    (app / "Contents/Helpers/talkies-systap").unlink()
    assert script.main(["--check", str(app)]) == 1
    assert "talkies-systap is missing (native/systap.swift)" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("signature", "said"),
    [
        ({"flags": "adhoc,linker-signed", "team": "not set"}, "isn't signed with the app"),
        ({"flags": "none"}, "isn't signed with the app"),  # without the hardened runtime
        ({"team": "ZZZZZ99999"}, "isn't signed with the app"),
        ({"broken": "code object is not signed at all"}, "code object is not signed at all"),
        ({"entitled": {}}, "com.apple.security.device.audio-input"),
    ],
)
def test_a_helper_not_signed_as_the_app_is_fails(script, app, signature, said) -> None:
    sign(app / "Contents/Helpers/talkies-ocr", **signature)
    (wrong,) = script.wrong_with(app)
    assert wrong.startswith("talkies-ocr") and said in wrong


def test_a_window_signed_by_the_linker_alone_fails(script, app) -> None:
    window = script.APPS["window"].APP_NAME
    sign(app / "Contents/Helpers" / window, flags="adhoc,linker-signed", entitled={})
    (wrong,) = script.wrong_with(app)
    assert wrong.startswith(window)


def test_an_app_that_may_not_use_the_microphone_fails(script, app) -> None:
    sign(app, entitled={"com.apple.security.personal-information.calendars": True})
    assert (
        "Talkies.app isn't entitled to com.apple.security.device.audio-input"
        in script.wrong_with(app)
    )


def test_a_helper_that_doesnt_start_or_answers_something_else_fails(script, app) -> None:
    ocr = app / "Contents/Helpers/talkies-ocr"
    _executable(ocr, "#!/bin/sh\necho 'dyld: Library not loaded' >&2\nexit 134\n")
    (wrong,) = script.wrong_with(app)
    assert "ended 134" in wrong and "Library not loaded" in wrong
    _executable(ocr, "#!/bin/sh\necho something else\n")
    (wrong,) = script.wrong_with(app)
    assert "something else" in wrong


def test_the_microphone_helper_must_give_two_whole_seconds(script) -> None:
    arguments, expected = script.STARTS["talkies-mic"]
    assert arguments == ["--test", "tone", "--seconds", "2"]
    assert expected(bytes(2 * 16_000 * 2)) and not expected(bytes(63_998))


# ---- opening a release -----------------------------------------------------------------------


@pytest.fixture
def opening(tmp_path):
    """``opening(answers)`` runs open-mac-app.sh on a pretend disk image whose app gives these
    answers to `talkies status`, one a time and the last for good ("" is no answer)."""

    bin_ = tmp_path / "bin"
    calls = tmp_path / "calls"

    def run(answers: list[str], **environment: str) -> subprocess.CompletedProcess[str]:
        lines = "".join(f"{answer}\n" for answer in answers)
        (tmp_path / "answers").write_text(lines)
        python = "Talkies.app/Contents/Resources/python/bin/python3.12"
        _executable(
            tmp_path / "image" / python,
            f"""#!/bin/bash
echo "$*" >> "{calls}"
if [[ "$5" == transcribe && "$HEARS" == yes ]]; then
    clip="$(basename "$8" .flac)"
    sed -n "s/^$clip //p" "$SPEECH/said.txt"
    exit
fi
n=$(grep -c ' status$' "{calls}")
said="$(sed -n "${{n}}p" "{tmp_path}/answers")"
[ "$n" -le {len(answers)} ] || said="$(tail -n 1 "{tmp_path}/answers")"
[ -n "$said" ] || {{ echo "Talkies isn't running."; exit 1; }}
echo "$said"
""",
        )
        _executable(
            bin_ / "hdiutil",
            f"""#!/bin/bash
[ "$1" = attach ] || exit 0
while [ "$1" != -mountpoint ]; do shift; done
cp -R "{tmp_path}/image/." "$2"
""",
        )
        _executable(bin_ / "ditto", '#!/bin/bash\ncp -R "$1" "$2"\n')
        _executable(bin_ / "open", f'#!/bin/bash\necho "open $1" >> "{calls}"\n')
        _executable(bin_ / "sleep", "#!/bin/bash\n")
        return subprocess.run(
            ["bash", str(ROOT / "scripts/open-mac-app.sh"), str(tmp_path / "Talkies.dmg")],
            env={
                "PATH": f"{bin_}:/usr/bin:/bin",
                "HOME": str(tmp_path / "home"),
                "TMPDIR": str(tmp_path),
                "TALKIES_OPEN_APP": str(tmp_path / "Installed.app"),
                "GITHUB_ACTIONS": "true",
                "RUNNER_ENVIRONMENT": "github-hosted",
                **environment,
            },
            capture_output=True,
            text=True,
            timeout=60,
        )

    run.calls = calls  # type: ignore[attr-defined]
    return run


def test_a_release_is_opened_until_it_answers(opening, tmp_path) -> None:
    result = opening(["", "", "idle"])
    assert result.returncode == 0, result.stderr
    assert "It answers: idle" in result.stdout and "Still answering: idle" in result.stdout
    calls = opening.calls.read_text().splitlines()
    assert calls[0] == f"open {tmp_path / 'Installed.app'}"
    assert calls[1:] == ["-I -B -m talkies status"] * 4


def test_a_release_that_never_answers_or_stops_again_fails(opening, tmp_path) -> None:
    log = tmp_path / "home/Library/Logs/talkies/daemon.log"
    log.parent.mkdir(parents=True)
    log.write_text("why it stopped\n")
    silent = opening([""])
    assert silent.returncode == 1 and "didn't answer within 90 s" in silent.stderr
    assert "why it stopped" in silent.stderr
    opening.calls.unlink()
    shutil.rmtree(tmp_path / "Installed.app")
    stopped = opening(["idle", ""])
    assert stopped.returncode == 1 and "it started, then stopped" in stopped.stderr


def test_a_release_has_to_write_down_what_is_said(opening, tmp_path) -> None:
    speech = str(ROOT / "tests/data/speech")
    heard = opening(["idle"], SPEECH=speech, HEARS="yes")
    assert heard.returncode == 0, heard.stderr
    calls = opening.calls.read_text().splitlines()
    assert calls[-3] == "-I -B -m talkies download-model whisper:small.en"
    assert calls[-2:] == [
        f"-I -B -m talkies transcribe --model whisper:small.en {speech}/{clip}.flac"
        for clip in ("5764-299665-0027", "2300-131720-0040")
    ]
    shutil.rmtree(tmp_path / "Installed.app")
    deaf = opening(["idle"], SPEECH=speech)
    assert deaf.returncode == 1 and "it doesn't write down what is said" in deaf.stderr


@pytest.mark.parametrize("runner", ["", "self-hosted"])
def test_nothing_is_opened_on_anyones_own_computer(opening, tmp_path, runner) -> None:
    result = opening(["idle"], RUNNER_ENVIRONMENT=runner)
    assert result.returncode == 1 and "only runs on a GitHub runner" in result.stderr
    assert not opening.calls.exists() and not (tmp_path / "Installed.app").exists()
