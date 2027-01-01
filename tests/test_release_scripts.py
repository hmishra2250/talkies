"""What the release workflow runs (scripts/release-*.sh, licences.py, run-tests.py), with a
pretend gh: nothing here reaches GitHub or a keychain."""

from __future__ import annotations

import hashlib
import importlib.util
import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from talkies import __version__

ROOT = Path(__file__).parents[1]
pytestmark = pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
CHECK_DEB = "Install it over the older one, have it hear, and remove it, in a clean Ubuntu"
SECRETS = ("CERTIFICATE", "CERTIFICATE_PASSWORD", "APPLE_ID", "APPLE_TEAM_ID", "APPLE_APP_PASSWORD")


def _script(name: str, *arguments: object, **environment: str) -> subprocess.CompletedProcess[str]:
    clean = {k: v for k, v in os.environ.items() if k not in {*SECRETS, "GITHUB_ACTIONS"}}
    return subprocess.run(
        ["bash", str(ROOT / "scripts" / name), *map(str, arguments)],
        env={**clean, **environment},
        capture_output=True,
        text=True,
    )


def _module(name: str):
    spec = importlib.util.spec_from_file_location(
        name.replace("-", "_"), ROOT / "scripts" / f"{name}.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def files(tmp_path) -> Path:
    folder = tmp_path / "files"
    folder.mkdir()
    for name in (
        "Talkies-0.1.0+9.gabc-arm64.dmg",
        "talkies_0.1.0+9.gabc_amd64.deb",
        "talkies_local-0.1.0-py3-none-any.whl",
        "Talkies-constraints.txt",
        "THIRD-PARTY-LICENCES-mac.txt",
        "THIRD-PARTY-LICENCES-ubuntu.txt",
        "sbom.cdx.json",
    ):
        (folder / name).write_text("package")
    (folder / "SHA256SUMS.txt").write_text(
        "".join(
            f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n"
            for path in sorted(folder.iterdir())
        )
    )
    return folder


@pytest.fixture
def github(tmp_path):
    """``github(state)`` runs release-draft.sh with a gh that knows a release in that state:
    None for no release, "true" for a draft, "false" for one already published."""

    said = tmp_path / "said"
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    gh = bin_ / "gh"
    gh.write_text(
        '#!/bin/bash\n[[ "$*" == *"--json assets"* ]] && { printf "%s\\n" $ASSETS; exit; }\n'
        '[[ "$2" == view ]] && { [[ -n "$STATE" ]] && echo "$STATE"; exit; }\n'
        f'printf "%s\\n" "$*" >> "{said}"\n'
    )
    gh.chmod(0o755)

    def run(state: str | None, tag: str, folder: Path, assets: str = "") -> tuple[int, str]:
        said.write_text("")
        about = {"STATE": state or "", "ASSETS": assets, "PATH": f"{bin_}:{os.environ['PATH']}"}
        done = _script("release-draft.sh", tag, folder, "notes.md", **about)
        return done.returncode, said.read_text()

    return run


@pytest.mark.parametrize(
    ("tag", "accepted"),
    [
        (f"v{__version__}", True),
        (f"v{__version__}-preview.3", True),
        ("v99.0.0", False),
        (f"v{__version__}-", False),
        (__version__, False),
        ("v" + __version__.replace(".", "x"), False),
    ],
)
def test_a_release_tag_names_the_version_in_the_code(tag, accepted) -> None:
    assert (_script("release-tag.sh", tag).returncode == 0) is accepted


def test_a_new_release_is_only_ever_a_draft(github, files) -> None:
    code, said = github(None, "v0.1.0", files)
    assert code == 0 and said.startswith("release create v0.1.0 --draft --verify-tag --title")
    assert "--prerelease" not in said and "arm64.dmg" in said
    code, said = github(None, "v0.1.0-preview.3", files)
    assert code == 0 and "--draft --verify-tag --prerelease --title Talkies 0.1.0 preview 3" in said


def test_a_draft_gets_the_new_files_and_keeps_its_notes(github, files) -> None:
    code, said = github("true", "v0.1.0", files)
    assert code == 0 and said.startswith("release upload v0.1.0 --clobber")
    assert "notes" not in said


def test_a_draft_loses_the_packages_of_an_earlier_build(github, files) -> None:
    """The tag was moved to a fixed commit: the updater takes the first package it finds."""

    old = ["Talkies-0.1.0+8.gold-arm64.dmg", "talkies_0.1.0+8.gold_amd64.deb"]
    kept = ["Talkies-0.1.0+9.gabc-arm64.dmg", "SHA256SUMS.txt", "added-by-hand.pdf"]
    code, said = github("true", "v0.1.0", files, " ".join([*old, *kept]))
    assert code == 0
    *deleted, upload = said.splitlines()
    assert deleted == [f"release delete-asset v0.1.0 {name} --yes" for name in old]
    assert upload.startswith("release upload v0.1.0 --clobber")


def test_a_published_release_is_never_touched(github, files) -> None:
    assert github("false", "v0.1.0", files) == (1, "")


def _step(name: str) -> str:
    """The script of one step of release.yml, which can only be run on GitHub as a whole."""

    lines = (ROOT / ".github/workflows/release.yml").read_text().splitlines()
    at = lines.index(f"      - name: {name}")
    at = lines.index("        run: |", at) + 1
    script = []
    for line in lines[at:]:
        if not line.startswith(" " * 10):
            break
        script.append(line[10:])
    return "\n".join(script)


def test_nothing_is_drafted_before_the_mac_app_was_opened() -> None:
    draft = (ROOT / ".github/workflows/release.yml").read_text().split("\n  draft:\n")[1]
    assert "    needs: [macos, opens, linux]\n" in draft
    for job in ("macos", "opens", "linux"):
        assert f"needs.{job}.result == 'success'" in draft


def test_a_draft_takes_only_the_packages_of_its_run() -> None:
    """ci.yml runs as part of the release, and its screenshots and logs are of the same run."""

    draft = (ROOT / ".github/workflows/release.yml").read_text().split("\n  draft:\n")[1]
    downloads = draft.split("uses: actions/download-artifact@")[1:]
    names = [step.split("      - ")[0].split("name: ")[1].split("\n")[0] for step in downloads]
    assert names == ["mac", "ubuntu"]


@pytest.fixture
def published(tmp_path):
    """``published(releases, tag)`` runs release-older-deb.sh with a gh that knows these published
    releases, newest first, and their files. Gives the exit code and what was fetched."""

    bin_, answers, folder = tmp_path / "bin", tmp_path / "answers", tmp_path / "older"
    bin_.mkdir()
    answers.mkdir()
    gh = bin_ / "gh"
    gh.write_text(
        f"""#!/bin/bash
case "$2" in
  list) [[ "$*" == *--exclude-drafts* ]] && cat "{answers}/list" ;;
  view) cat "{answers}/$3" ;;
  download) grep amd64.deb "{answers}/$3" | while read -r name; do touch "${{@: -1}}/$name"; done ;;
esac
"""
    )
    gh.chmod(0o755)

    def run(releases: dict[str, list[str]] | None, tag: str) -> tuple[int, list[str]]:
        shutil.rmtree(folder, ignore_errors=True)
        (answers / "list").unlink(missing_ok=True)
        for name, files in (releases or {}).items():
            (answers / name).write_text("".join(f"{file}\n" for file in files))
        if releases is not None:
            (answers / "list").write_text("".join(f"{name}\n" for name in releases))
        path = f"{bin_}:{os.environ['PATH']}"
        done = _script("release-older-deb.sh", tag, folder, PATH=path)
        return done.returncode, sorted(file.name for file in folder.iterdir())

    return run


def test_the_package_released_before_is_fetched_to_be_brought_up_to_date(published) -> None:
    new, old = "talkies_0.3.0+20.gabc_amd64.deb", "talkies_0.2.1+9.gabc_amd64.deb"
    releases = {
        "v0.3.0": [new],  # its own, when the workflow is run again
        "v0.2.2": ["Talkies-0.2.2-arm64.dmg"],
        "v0.2.1": ["SHA256SUMS.txt", old],
        "v0.1.0": ["talkies_0.1.0+1.gabc_amd64.deb"],
    }
    assert published(releases, "v0.3.0") == (0, [old])
    assert published({"v0.2.2": ["SHA256SUMS.txt"]}, "v0.3.0") == (0, [])  # none has one
    assert published({}, "v0.3.0") == (0, [])
    assert published(None, "v0.3.0")[0] != 0  # GitHub didn't answer: not the same as none


@pytest.mark.parametrize("older", ["", "talkies_0.2.1+9.gabc_amd64.deb"])
def test_the_new_package_is_installed_over_the_older_one(tmp_path, older) -> None:
    dist, bin_ = tmp_path / "dist", tmp_path / "bin"
    (dist / "older").mkdir(parents=True)
    bin_.mkdir()
    new = "talkies_0.3.0+20.gabc_amd64.deb"
    (dist / new).touch()
    if older:
        (dist / "older" / older).touch()
    docker = bin_ / "docker"
    docker.write_text('#!/bin/bash\nprintf "%s\\n" "$@"\n')
    docker.chmod(0o755)
    done = subprocess.run(
        ["bash", "-eo", "pipefail", "-c", _step(CHECK_DEB)],
        cwd=tmp_path,
        env={**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "PWD": str(tmp_path)},
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
    given = done.stdout.splitlines()
    packages = given[given.index("/check-deb.sh") + 1 :]
    assert packages == [f"/debs/{new}", *([f"/debs/older/{older}"] if older else [])]
    for mounted in ("scripts/check-deb.sh", "scripts/hears.py", "tests/data/speech"):
        assert (ROOT / mounted).exists()
        assert any(one.startswith(f"{tmp_path}/{mounted}:/") for one in given)


SAID = "A man wishing to go to a certain place comes to where the road divides."
STATION = (
    "We were more interested in the technical condition of the station than in the commercial part."
)
WHISPER = SAID.replace("to where the road", "toward a road")


@pytest.mark.parametrize(
    ("heard", "second", "fails", "passes"),
    [
        (SAID, STATION, "", True),
        (WHISPER, STATION, "", True),
        (WHISPER, STATION.replace("station", "nation"), "", False),
        ("A man wishing to go to a certain", STATION, "", False),
        ("", STATION, "", False),
        (SAID, "", "", False),
        (SAID, SAID, "", False),
        (SAID, STATION, "download-model", False),
        (SAID, STATION, "transcribe", False),
    ],
)
def test_a_package_has_to_write_down_both_sentences(tmp_path, heard, second, fails, passes) -> None:
    talkies, asked = tmp_path / "talkies", tmp_path / "asked"
    talkies.write_text(
        f"""#!/bin/bash
echo "${{HF_HUB_OFFLINE:-0}} $*" >> "{asked}"
[[ "$1" != "{fails}" ]] || exit 1
case "$4" in
    */5764-299665-0027.flac) echo "{heard}" ;;
    */2300-131720-0040.flac) echo "{second}" ;;
esac
"""
    )
    talkies.chmod(0o755)
    speech = ROOT / "tests/data/speech"
    done = subprocess.run(
        [sys.executable, "-I", ROOT / "scripts/hears.py", speech, "a-model", talkies],
        env={k: v for k, v in os.environ.items() if k != "HF_HUB_OFFLINE"},
        capture_output=True,
        text=True,
    )
    assert (done.returncode == 0) is passes, done.stderr
    calls = asked.read_text().splitlines()
    assert calls[0] == "0 download-model a-model"
    # Offline, so that another model isn't fetched for one that doesn't load.
    clips = ["5764-299665-0027", "2300-131720-0040"]
    count = {"download-model": 0, "transcribe": 1, "": 2}[fails]
    assert calls[1:] == [
        f"1 transcribe --model a-model {speech}/{name}.flac" for name in clips[:count]
    ]


PACKAGED = """\
import subprocess
import sys
from pathlib import Path

from talkies import cli, install, package

for module in (cli, install):
    module.IS_MACOS = False
package.info = lambda: {"version": "0.1.0+9.gabc", "command": "/usr/bin/talkies"}


def refused(*_args, **_options):  # as in a container, where nobody is logged in
    raise subprocess.CalledProcessError(1, ["systemctl", "--user", "daemon-reload"])


cli.install = refused
cli._terminal = lambda _command: ["true"]
cli._fetch_model = lambda model: print("Ready:", model) or 0
lines = Path(SPEECH, "said.txt").read_text("utf-8").splitlines()
said = dict(line.split(" ", 1) for line in lines)
cli._transcribe_files = lambda args: print(*(said[path.stem] for path in args.files)) or 0
sys.exit(cli.main(sys.argv[1:]))
"""


def test_a_package_nobody_has_set_up_yet_hears_too(tmp_path) -> None:
    """As check-deb.sh runs it: the talkies command itself, by a user it has never seen."""

    speech = ROOT / "tests/data/speech"
    program, talkies = tmp_path / "packaged.py", tmp_path / "talkies"
    program.write_text(PACKAGED.replace("SPEECH", repr(str(speech))))
    talkies.write_text(f'#!/bin/bash\nexec "{sys.executable}" "{program}" "$@"\n')
    talkies.chmod(0o755)
    kept = {key: value for key, value in os.environ.items() if not key.startswith("XDG_")}
    done = subprocess.run(
        [sys.executable, "-I", ROOT / "scripts/hears.py", speech, "a-model", talkies],
        env={**kept, "HOME": str(tmp_path), "PYTHONPATH": str(ROOT / "src")},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert "0 words wrong in total" in done.stdout and "Setting up" not in done.stdout


def test_a_release_without_checksums_is_not_drafted(github, files) -> None:
    (files / "SHA256SUMS.txt").unlink()
    assert github(None, "v0.1.0", files) == (1, "")


def test_a_changed_release_never_reaches_github(github, files) -> None:
    (files / "talkies_0.1.0+9.gabc_amd64.deb").write_text("changed after checking")
    assert github(None, "v0.1.0", files) == (1, "")


def test_packages_cannot_be_drafted_under_another_version(github, files) -> None:
    assert github(None, "v0.2.0", files) == (1, "")


def test_without_signing_secrets_the_build_is_ad_hoc_and_with_some_it_stops(tmp_path) -> None:
    keychain = tmp_path / "keychain"
    none = _script("release-keychain.sh", keychain)
    assert (none.returncode, none.stdout) == (0, "")
    some = _script("release-keychain.sh", keychain, CERTIFICATE="invented", APPLE_ID="invented")
    assert some.returncode == 1 and some.stdout == ""
    assert "CERTIFICATE_PASSWORD APPLE_TEAM_ID APPLE_APP_PASSWORD" in some.stderr
    # All of them, on someone's own machine: its keychains are left alone.
    every = _script("release-keychain.sh", keychain, **dict.fromkeys(SECRETS, "invented"))
    assert every.returncode == 1 and every.stdout == ""
    assert not keychain.exists()


def test_the_notes_say_how_to_install_each_file_and_that_a_mac_build_is_not_signed(tmp_path):
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    shutil.copy(ROOT / "scripts/release-notes.sh", repo / "scripts")
    git = ["git", "-c", "user.name=T", "-c", "user.email=t@example.invalid", "-C", str(repo)]
    commit = [*git, "commit", "-q", "--allow-empty", "--no-gpg-sign", "-m"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*commit, "An old change"], check=True)
    subprocess.run([*git, "tag", "v0.1.0"], check=True)
    subprocess.run([*commit, "Lists read better"], check=True)
    subprocess.run([*git, "tag", "v0.2.0"], check=True)
    files = tmp_path / "files"
    files.mkdir()

    subprocess.run([*git, "tag", "v0.2.1"], check=True)

    def notes(tag: str = "v0.2.0") -> str:
        command = ["bash", repo / "scripts/release-notes.sh", tag, files]
        return subprocess.run(command, capture_output=True, text=True, check=True).stdout

    (files / "Talkies-0.2.0+2.gabc-arm64.dmg").write_text("")
    signed = notes()
    assert "- Lists read better" in signed and "An old change" not in signed
    assert "Talkies-0.2.0+2.gabc-arm64.dmg" in signed
    assert "Open Anyway" not in signed and "Ubuntu" not in signed
    (files / "Talkies-0.2.0+2.gabc-arm64.dmg").rename(
        files / "Talkies-0.2.0+2.gabc-arm64-adhoc.dmg"
    )
    (files / "talkies_0.2.0+2.gabc_amd64.deb").write_text("")
    adhoc = notes()
    assert "not signed by a developer registered with Apple" in adhoc and "Open Anyway" in adhoc
    assert "sudo apt install ./talkies_0.2.0+2.gabc_amd64.deb" in adhoc
    assert "pip" not in adhoc
    (files / "talkies_local-0.2.0-py3-none-any.whl").write_text("")
    python = notes()
    assert (
        "\ntalkies-env/bin/python -m pip install -c Talkies-constraints.txt "
        "./talkies_local-0.2.0-py3-none-any.whl\n" in python
    )
    assert "sudo apt install ./talkies_0.2.0+2.gabc_amd64.deb" in python  # still the package

    # Notes somebody wrote for the version take the place of the commits' subjects, also in a
    # preview of it.
    written = repo / "docs/releases/0.2.0.md"
    written.parent.mkdir(parents=True)
    written.write_text("# Talkies 0.2.0\n\nLists are better.\n\n## Known limits\n\n- None.\n")
    for tag in ("v0.2.0", "v0.2.0-preview.1"):
        ours = notes(tag)
        assert ours.startswith("Lists are better.\n\n## Known limits\n\n- None.\n\n## Installing\n")
        assert "- Lists read better" not in ours and "sudo apt install" in ours
    assert "- Lists read better" in notes("v0.2.1")  # another version's aren't used


def test_the_licence_list_names_each_package_and_library_and_reports_the_unknown(tmp_path) -> None:
    licences = _module("licences")
    site = tmp_path / "site-packages"
    for name, metadata in {
        "alpha-1.0": "Name: alpha\nVersion: 1.0\nLicense-Expression: MIT\nHome-page: https://a.invalid",
        "beta-2.0": "Name: beta\nVersion: 2.0\nClassifier: License :: OSI Approved :: BSD License",
        "gamma-3.0": "Name: gamma\nVersion: 3.0",
        "talkies_local-0.1.0": "Name: talkies-local\nVersion: 0.1.0",
    }.items():
        info = site / f"{name}.dist-info"
        (info / "licenses").mkdir(parents=True)
        (info / "METADATA").write_text(f"Metadata-Version: 2.4\n{metadata}\n\nAbout it.\n")
    (site / "alpha-1.0.dist-info/licenses/LICENSE").write_text("Do as you like, says alpha.")
    libs = site / "av.libs"
    libs.mkdir()
    for name in ("libavcodec-1a2b3c4d.so.62.28.103", "libdav1d.7.dylib", "libmystery.so.1"):
        (libs / name).write_text("")
    fonts = site / "talkies/web/fonts"
    fonts.mkdir(parents=True)
    (fonts / "FunnelDisplay-OFL.txt").write_text("The font may be used freely.")
    output = tmp_path / "licences.txt"
    assert licences.write(site, output) == ["av.libs/libmystery.so.1"]
    text = output.read_text()
    assert "alpha 1.0: MIT (https://a.invalid)" in text and "Do as you like, says alpha." in text
    assert "beta 2.0: BSD License" in text and "gamma 3.0: not stated" in text
    assert "libavcodec-1a2b3c4d.so.62.28.103: FFmpeg, LGPL" in text and "dav1d, BSD-2" in text
    assert "talkies-local" not in text
    assert "Funnel Display: OFL-1.1" in text and "The font may be used freely." in text

    runtime = tmp_path / "runtime/licenses"
    (runtime / "ggml").mkdir(parents=True)
    (runtime / "ggml/LICENSE").write_text("As is, says ggml.")
    licences.add(output, "Native runtime", runtime)
    assert output.read_text().startswith(text)
    assert "Native runtime: ggml/LICENSE" in output.read_text()
    assert "As is, says ggml." in output.read_text()
    with pytest.raises(SystemExit, match="No licences"):
        licences.add(output, "Nothing", tmp_path / "missing")


def test_the_mac_package_lists_the_licences_of_what_it_adds_later() -> None:
    script = (ROOT / "scripts/package-macos.sh").read_text()
    staged = script.index("stage_bundle_runtime(Path")
    assert staged < script.index("scripts/licences.py --add") < script.index("SIGN=(codesign")


def test_an_install_from_source_gets_the_library_versions_in_uv_lock(tmp_path) -> None:
    uv = shutil.which("uv")
    if uv is None:
        pytest.skip("needs uv")
    said = tmp_path / "said"
    # The real uv reads the lock; the install itself is only written down, with its constraints.
    fake = tmp_path / "bin/uv"
    fake.parent.mkdir()
    fake.write_text(
        f'#!/bin/bash\n[[ "$1" == tool ]] || exec "{uv}" --offline "$@"\n'
        f'echo "$*" > "{said}"\n'
        'while [[ $# -gt 0 ]]; do [[ "$1" != --constraints ]] || '
        f'cat "$2" >> "{said}"; shift; done\n'
    )
    fake.chmod(0o755)
    path = f"{fake.parent}:{os.environ['PATH']}"
    done = _script("install-tool.sh", "--managed-python", PATH=path)
    assert done.returncode == 0, done.stderr
    command, *constraints = said.read_text().splitlines()
    assert command.startswith("tool install --force --managed-python --python 3.12")
    held = {
        p["name"]: p["version"] for p in tomllib.loads((ROOT / "uv.lock").read_text())["package"]
    }
    assert f"huggingface-hub=={held['huggingface-hub']}" in {c.split(" ;")[0] for c in constraints}
    assert not any(c.startswith(("talkies", "-e", ".")) for c in constraints)
    for script in ("install.sh", "install-macos.sh"):
        text = (ROOT / "scripts" / script).read_text()
        assert "\nscripts/install-tool.sh" in text and "uv tool install" not in text
    assert "ffmpeg" not in text  # a Mac records and reads files without the program


@pytest.mark.parametrize("script", ["install-macos.sh", "install.sh"])
@pytest.mark.parametrize("downloads", [True, False])
def test_a_download_that_fails_does_not_stop_an_install(tmp_path, script, downloads) -> None:
    """The model is offered again in setup; without the app there is no setup."""

    if script == "install.sh":
        known = subprocess.run(["bash", "-c", "declare -A x"], capture_output=True, check=False)
        if known.returncode:
            pytest.skip("needs a newer bash than macOS has")
    said = tmp_path / "said"
    scripts, tools = tmp_path / "repo/scripts", tmp_path / "bin"
    tool = tmp_path / "tools/talkies-local/bin/talkies"
    for folder in (scripts, tools, tool.parent):
        folder.mkdir(parents=True)
    shutil.copy(ROOT / "scripts" / script, scripts / script)
    pretend = {
        scripts / "install-tool.sh": "",
        tool: f'echo "$*" >> "{said}"\n[ "$1" != download-model ] || exit {int(not downloads)}\n'
        + f'[ "$1" != doctor ] || exit {int(not downloads)}',  # it misses the model
        tools / "uv": f'echo "{tmp_path / "tools"}"',
        tools / "uname": "echo " + ("Darwin" if script == "install-macos.sh" else "Linux"),
        tools / "dpkg-query": "printf installed",
    }
    quiet = "xcode-select sleep curl sudo dpkg apt-get apt-cache ffmpeg pactl xclip xdotool xprop"
    for name in [*quiet.split(), "xinput", "xmodmap", "systemctl", "gsettings", "notify-send"]:
        pretend[tools / name] = ""
    for path, does in pretend.items():
        path.write_text(f"#!/bin/sh\n{does}\n")
        path.chmod(0o755)
    done = subprocess.run(
        ["bash", str(scripts / script)],
        env={**os.environ, "PATH": f"{tools}:{os.environ['PATH']}", "HOME": str(tmp_path)},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    ran = [line.split()[0] for line in said.read_text().splitlines()]
    assert ran == ["download-model", "install", "doctor", "mcp"]
    assert said.read_text().splitlines()[-1] == "mcp install"  # which asks for each assistant
    assert ("setup" in done.stderr) is not downloads


@pytest.mark.parametrize(
    ("chip", "macos", "installs", "says"),
    [
        ("arm64", "14.2", "--constraints", ""),
        ("arm64", "13.7.1", "", "needs macOS 14 or later"),
        ("x86_64", "13.7.1", "talkies-local .", "An Intel Mac"),
    ],
)
def test_an_install_from_source_fits_the_mac_it_is_on(
    tmp_path, chip, macos, installs, says
) -> None:
    """uv.lock's libraries have no builds for an Intel Mac, nor for macOS 13 on Apple silicon."""

    said = tmp_path / "said"
    said.touch()
    for name, answer in {
        "uname": f'[[ "$1" == -m ]] && echo {chip} || echo Darwin',
        "sw_vers": f"echo {macos}",
        "uv": f'[[ "$1" == export ]] && echo "numpy==1" > "${{@: -1}}" || echo "$*" >> "{said}"',
    }.items():
        fake = tmp_path / "bin" / name
        fake.parent.mkdir(exist_ok=True)
        fake.write_text(f"#!/bin/bash\n{answer}\n")
        fake.chmod(0o755)
    path = f"{tmp_path / 'bin'}:{os.environ['PATH']}"
    done = _script("install-tool.sh", "--managed-python", PATH=path)
    assert (done.returncode == 0) == bool(installs), done.stderr
    assert installs in said.read_text() and says in done.stderr
    assert bool(said.read_text()) == bool(installs)
    assert ("--constraints" in said.read_text()) == (chip == "arm64" and bool(installs))


def test_a_release_still_carries_the_wheel_and_its_constraints(tmp_path) -> None:
    """The README sends people to them, and the workflow must not lose them unnoticed."""

    uv = shutil.which("uv")
    if uv is None:
        pytest.skip("needs uv")
    workflow = (ROOT / ".github/workflows/release.yml").read_text()
    assert "run: scripts/release-wheel.sh dist" in workflow
    for file in ("dist/talkies_local-*.whl", "dist/Talkies-constraints.txt"):
        assert f"\n            {file}\n" in workflow
    # The real uv reads the lock. Building and installing are pretend: a wheel by name only, and
    # an environment whose pip is written down and whose talkies answers ``version``.
    said = tmp_path / "said"
    fake = tmp_path / "bin/uv"
    fake.parent.mkdir()
    fake.write_text(f"""#!/bin/bash
case "$1" in
  build) while [[ "$1" != --out-dir ]]; do shift; done
    mkdir -p "$2"; touch "$2/talkies_local-{__version__}-py3-none-any.whl" ;;
  venv) for env; do :; done
    mkdir -p "$env/bin"
    printf '#!/bin/bash\\necho "$*" >> "{said}"\\n' > "$env/bin/python"
    printf '#!/bin/bash\\necho {tmp_path.name}\\n' > "$env/bin/talkies"
    [[ -e "{tmp_path}/old" ]] || printf '#!/bin/bash\\necho {__version__}\\n' > "$env/bin/talkies"
    chmod +x "$env"/bin/* ;;
  *) exec "{uv}" --offline "$@" ;;
esac
""")
    fake.chmod(0o755)
    path = f"{fake.parent}:{os.environ['PATH']}"
    made = tmp_path / "dist"
    done = _script("release-wheel.sh", made, PATH=path)
    assert done.returncode == 0, done.stderr
    wheel = f"talkies_local-{__version__}-py3-none-any.whl"
    assert {file.name for file in made.iterdir()} == {wheel, "Talkies-constraints.txt"}
    install, check = said.read_text().splitlines()
    assert install.startswith("-m pip install") and check == "-m pip check"
    assert f"-c {made}/Talkies-constraints.txt {made}/{wheel}" in install
    named = (made / "Talkies-constraints.txt").read_text()
    assert "huggingface-hub==" in named and "talkies" not in named and "#" not in named
    # A wheel of another version than its name says is not released.
    (tmp_path / "old").touch()
    refused = _script("release-wheel.sh", made, PATH=path)
    assert refused.returncode == 1 and "talkies --version says" in refused.stderr


def test_the_test_runner_gives_every_file_to_exactly_one_share() -> None:
    runner = _module("run-tests")
    files = [(f"tests/test_{number}.py", number * 100) for number in range(23)]
    for workers in (1, 3, 40):
        planned = runner.shares(files, workers)
        whole = [name for share in planned for name in share if "::" not in name]
        assert sorted(whole) == sorted(name for name, _size in files)
        assert all(share for share in planned)
    # The slow test it splits is still there, with the cases it lists.
    for test in runner.SLOW:
        file, name = test.split("::")
        assert f"def {name}(" in (ROOT / file).read_text()
