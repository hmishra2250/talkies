"""Builds are told apart (scripts/build-id.sh), and the Linux source install asks for every
package the .deb depends on."""

from __future__ import annotations

import ast
import os
import plistlib
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import talkies
from talkies import install
from talkies.updater import REPOSITORY

REPO = Path(__file__).resolve().parent.parent
SCRIPTS = REPO / "scripts"
GIT = shutil.which("git")


# The build's identity


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        [GIT, "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
        cwd=repo,
        check=True,
        capture_output=True,
    )


def _build_id(repo: Path, *args: str, env: dict[str, str] | None = None) -> str:
    done = subprocess.run(
        ["bash", str(repo / "scripts/build-id.sh"), *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
        env={"PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin", **(env or {})},
    )
    return done.stdout.strip()


@pytest.mark.skipif(GIT is None, reason="needs git")
def test_each_commit_builds_a_different_identity(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    (repo / "src/talkies").mkdir(parents=True)
    shutil.copy(SCRIPTS / "build-id.sh", repo / "scripts")
    shutil.copy(REPO / "src/talkies/__init__.py", repo / "src/talkies")
    _git(repo, "init", "-q")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "one")
    first = _build_id(repo)
    assert re.fullmatch(rf"{re.escape(talkies.__version__)}\+1\.g[0-9a-f]{{9}}", first), first
    assert _build_id(repo, "--number") == "1"
    (repo / "README").write_text("two\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "two")
    second = _build_id(repo)
    assert second != first and second.startswith(f"{talkies.__version__}+2.g")
    # Uncommitted changes to tracked files: a build of its own, after the commit's.
    (repo / "README").write_text("three\n")
    dirty = _build_id(repo)
    assert dirty.startswith(second + ".dirty") and dirty != second
    assert _build_id(repo, env={"TALKIES_BUILD_ID": "1.2.3+local"}) == "1.2.3+local"
    assert _build_id(repo, "--number", env={"TALKIES_BUILD_NUMBER": "90"}) == "90"


@pytest.mark.skipif(GIT is None, reason="needs git")
def test_a_build_without_the_whole_history_is_numbered_by_hand(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    (repo / "src/talkies").mkdir(parents=True)
    shutil.copy(SCRIPTS / "build-id.sh", repo / "scripts")
    shutil.copy(REPO / "src/talkies/__init__.py", repo / "src/talkies")
    with pytest.raises(subprocess.CalledProcessError) as refused:
        _build_id(repo)  # not a git checkout: its count would order it before every build
    assert "TALKIES_BUILD_NUMBER" in refused.value.stderr
    by_hand = {"TALKIES_BUILD_ID": "0.1.0+500.ci", "TALKIES_BUILD_NUMBER": "500"}
    assert _build_id(repo, env=by_hand) == "0.1.0+500.ci"
    assert _build_id(repo, "--number", env=by_hand) == "500"
    for wrong in (
        {**by_hand, "TALKIES_BUILD_ID": "1.0-"},
        {**by_hand, "TALKIES_BUILD_NUMBER": "5a"},
    ):
        with pytest.raises(subprocess.CalledProcessError):
            _build_id(repo, env=wrong)
    # A shallow clone counts one commit: refused too.
    _git(repo, "init", "-q")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "one")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "two")
    shallow = tmp_path / "shallow"
    _git(tmp_path, "clone", "-q", "--depth", "1", f"file://{repo}", str(shallow))
    with pytest.raises(subprocess.CalledProcessError) as refused:
        _build_id(shallow)
    assert "shallow" in refused.value.stderr


def test_the_packages_carry_the_build_identity() -> None:
    linux = (SCRIPTS / "package-linux.sh").read_text()
    assert 'VERSION="$(scripts/build-id.sh)"' in linux
    # The upgrade check reads talkies-package.json's version; apt reads the control file's.
    assert '"version": "$VERSION",' in linux and "\nVersion: $VERSION\n" in linux
    assert '> "$SITE/talkies/BUILD"' in linux
    mac = (SCRIPTS / "package-macos.sh").read_text()
    assert '"$REPO_ROOT/scripts/build-id.sh"' in mac
    assert '> "$site/site-packages/talkies/BUILD"' in mac
    assert '"$BUILD_ID" "$BUILD_NUMBER"' in mac


def test_the_ubuntu_package_never_names_whoever_committed_last() -> None:
    script = (SCRIPTS / "package-linux.sh").read_text()
    assert "\nMaintainer: $MAINTAINER\n" in script and "git log" not in script
    lines = re.findall(r"^MAINTAINER=.*$", script, re.MULTILINE)
    assert len(lines) == 1

    def maintainer(**environment: str) -> str:
        done = subprocess.run(
            ["bash", "-c", f'{lines[0]}\nprintf %s "$MAINTAINER"'],
            env={"PATH": os.environ["PATH"], **environment},
            capture_output=True,
            text=True,
            check=True,
        )
        return done.stdout

    owner = REPOSITORY.partition("/")[0]
    neutral = f"Talkies <{owner}@users.noreply.github.com>"
    assert maintainer() == maintainer(TALKIES_MAINTAINER="") == neutral
    assert maintainer(TALKIES_MAINTAINER="A B <a@b.invalid>") == "A B <a@b.invalid>"


def test_the_build_is_read_from_the_package(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(talkies, "__file__", str(tmp_path / "__init__.py"))
    assert talkies.build() == talkies.__version__  # a checkout
    (tmp_path / "BUILD").write_text("0.1.0+412.g1a2b3c4d5\n")
    assert talkies.build() == "0.1.0+412.g1a2b3c4d5"
    done = subprocess.run(
        [sys.executable, "-m", "talkies", "--version"],
        capture_output=True,
        text=True,
        check=True,
        env={"PYTHONPATH": str(REPO / "src"), "HOME": str(tmp_path)},
    )
    assert done.stdout.strip() == talkies.__version__


def test_a_new_build_of_the_same_version_sets_the_user_up_again(tmp_path, monkeypatch) -> None:
    import json

    from talkies import package

    prefix = tmp_path / "prefix"
    prefix.mkdir()
    monkeypatch.setattr(package.sys, "prefix", str(prefix))

    def packaged(version: str) -> None:
        (prefix / package.PACKAGE_FILE).write_text(
            json.dumps({"version": version, "command": "/usr/bin/talkies"})
        )

    packaged("0.1.0+411.g0a1b2c3d4")
    assert install.user_setup_needed(tmp_path) == "first"
    install.mark_user_setup(tmp_path)
    assert install.user_setup_needed(tmp_path) is None
    packaged("0.1.0+412.g1a2b3c4d5")
    assert install.user_setup_needed(tmp_path) == "upgraded"


@pytest.mark.skipif(sys.platform != "darwin", reason="compiles the launcher with clang")
def test_talkies_app_names_its_build(tmp_path: Path) -> None:
    from talkies import macos_bundle

    app = macos_bundle.assemble_bundled_app(
        tmp_path / "Talkies.app",
        "Contents/Resources/python/bin/python3.12",
        version="0.1.0",
        build="0.1.0+412.g1a2b3c4d5",
        build_number="412",
    )
    plist = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    assert plist["CFBundleShortVersionString"] == "0.1.0"
    assert plist["CFBundleVersion"] == "412"
    assert plist["TalkiesBuild"] == "0.1.0+412.g1a2b3c4d5"


# The source install's packages


def _deb_depends() -> set[str]:
    script = (SCRIPTS / "package-linux.sh").read_text()
    line = re.search(r"^Depends: (.*)$", script, re.MULTILINE)
    assert line, "package-linux.sh has no Depends line"
    # Its own Python checks HTTPS against Ubuntu's certificates: downloads and updates need them.
    assert "ca-certificates" in line.group(1).split(", ")
    names = set()
    for entry in line.group(1).split(","):
        # "a (>= 1) | b": the first choice, without its version.
        names.add(entry.split("|")[0].split("(")[0].strip())
    return names


def _install_packages() -> set[str]:
    script = (SCRIPTS / "install.sh").read_text()
    listed = re.search(r"^APT_PACKAGES=\(\n(.*?)^\)", script, re.MULTILINE | re.DOTALL)
    assert listed, "install.sh has no APT_PACKAGES list"
    return {line.strip() for line in listed.group(1).splitlines() if line.strip()}


def test_the_source_install_asks_for_every_package_the_deb_depends_on() -> None:
    depends = _deb_depends()
    assert {"gir1.2-gtk-4.0", "gir1.2-adw-1", "gir1.2-webkit-6.0", "bubblewrap"} <= depends
    # libc6 comes with every system the script runs on.
    assert depends - {"libc6"} <= _install_packages()
    assert {"python3-gi-cairo", "gir1.2-gtk-3.0"} <= _install_packages()


def test_both_ways_to_install_bring_a_word_list_where_there_is_none() -> None:
    """Names are told from ordinary words by the system's list (text.common_word). Any language's
    will do, so one that is there is left alone."""

    script = (SCRIPTS / "install.sh").read_text()
    assert "[[ -e /usr/share/dict/words ]] || missing_packages+=(wamerican)\n" in script
    recommends = re.search(r"^Recommends: (.*)$", (SCRIPTS / "package-linux.sh").read_text(), re.M)
    assert recommends and "wamerican | wordlist" in recommends.group(1).split(", ")


def test_the_source_install_looks_for_missing_packages_not_only_commands() -> None:
    script = (SCRIPTS / "install.sh").read_text()
    assert "dpkg-query -W -f='${db:Status-Status}'" in script
    assert 'sudo apt-get install -y "${missing_packages[@]}"' in script


def test_the_source_install_asks_for_the_debs_minimum_versions() -> None:
    script = (SCRIPTS / "package-linux.sh").read_text()
    depends = re.search(r"^Depends: (.*)$", script, re.MULTILINE).group(1)
    minimums = dict(re.findall(r"([\w.+-]+) \(>= ([^)]+)\)", depends))
    minimums.pop("libc6")
    install_script = (SCRIPTS / "install.sh").read_text()
    declared = re.search(r"^declare -A MINIMUM_VERSIONS=\((.*)\)$", install_script, re.MULTILINE)
    assert declared, "install.sh declares no minimum versions"
    assert dict(re.findall(r"\[([^\]]+)\]=(\S+)", declared.group(1))) == minimums


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
def test_the_deb_leaves_out_of_its_import_check_only_what_needs_a_mac() -> None:
    """The .deb's build imports every module. One that needs PyObjC as it loads can't be there,
    and one left out for no reason would go unchecked."""
    mac = {"AppKit", "ApplicationServices", "Foundation", "Quartz", "WebKit", "objc"}
    needs_a_mac = set()
    for source in (REPO / "src/talkies").glob("*.py"):
        for node in ast.parse(source.read_text()).body:
            if isinstance(node, ast.Import):
                names = {alias.name for alias in node.names}
            elif isinstance(node, ast.ImportFrom) and not node.level:
                names = {node.module or ""}
            else:
                continue
            if mac & {name.split(".")[0] for name in names}:
                needs_a_mac.add(source.stem)
    script = (SCRIPTS / "package-linux.sh").read_text()
    left_out = re.search(r"if module\.name not in (\(.*?\)):", script)
    assert left_out, "package-linux.sh no longer says what its import check leaves out"
    assert set(ast.literal_eval(left_out.group(1))) - {"__main__"} == needs_a_mac


def test_doctor_names_only_packages_that_the_installer_brings() -> None:
    from talkies.cli import LINUX_PACKAGES

    assert set(LINUX_PACKAGES.values()) <= _install_packages()


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="install.sh is for Linux")
@pytest.mark.parametrize("healthy", [True, False])
def test_the_installer_says_how_to_answer_gnome_before_it_asks(tmp_path, healthy) -> None:
    """GNOME asks as Talkies starts, and a doctor that finds a fault ended the script without a
    word: no "installed", nothing about the assistants or a new terminal."""

    log = tmp_path / "log"
    talkies = tmp_path / "talkies-local/bin/talkies"
    talkies.parent.mkdir(parents=True)
    commands = {
        "dpkg-query": 'case "$2" in *Version*) echo 9;; *) printf installed;; esac',
        "dpkg": "exit 0",
        "uv": f'case "$1" in export) echo a==1 > "${{!#}}";; tool) echo {tmp_path};; esac',
        "id": "echo adm",
    }
    needed = "ffmpeg pactl xclip xdotool xprop xinput xmodmap systemctl gsettings notify-send sudo"
    commands |= dict.fromkeys(needed.split(), "exit 0")
    for name, body in commands.items():
        (tmp_path / name).write_text(f"#!/bin/bash\n{body}\n")
        (tmp_path / name).chmod(0o755)
    fault = "" if healthy else '[ "$1" = doctor ] && exit 1\n'
    talkies.write_text(f'#!/bin/bash\necho "ran: $1"\necho "$1" >> {log}\n{fault}exit 0\n')
    talkies.chmod(0o755)
    done = subprocess.run(
        ["bash", str(SCRIPTS / "install.sh")],
        env={
            "PATH": f"{tmp_path}:/usr/bin:/bin",
            "HOME": str(tmp_path),
            "XDG_SESSION_TYPE": "wayland",
        },
        capture_output=True,
        text=True,
        timeout=30,
    )
    said = done.stdout
    assert "Allow Remote Interaction" in said.partition("ran: install")[0], done.stderr
    assert "sudo usermod -aG input $USER" in said
    assert log.read_text().split() == ["download-model", "install", "doctor", "mcp"]
    assert "Open a new terminal" in said
    assert ("Talkies is ready" in said) == healthy
    assert ("see each ✗ above" in said) != healthy
    assert done.returncode == (0 if healthy else 1)


def test_the_install_scripts_parse() -> None:
    for name in ("install.sh", "build-id.sh", "package-linux.sh", "package-macos.sh"):
        subprocess.run(["bash", "-n", str(SCRIPTS / name)], check=True)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="install.sh is for Linux")
@pytest.mark.parametrize("offered", ["1.1.7-1", "1.5.0-1"])
def test_an_older_ubuntu_is_turned_away_before_sudo(tmp_path, offered) -> None:
    """Ubuntu 22.04 was asked for a password and given twenty packages first."""

    versions = f"case $2 in python3) v=3.12.3;; *) v={offered};; esac"
    commands = {
        "dpkg-query": "exit 1",  # nothing is installed yet
        "apt-cache": f'{versions}; echo "  Candidate: $v"',
        "dpkg": '[ "$2" != "$4" ] && printf "%s\\n%s\\n" "$2" "$4" | sort -VC',  # only "lt"
        "apt-get": "exit 1",
        "sudo": f"touch {tmp_path / 'asked'}; exit 1",  # and so ends the script
    }
    for name, body in commands.items():
        (tmp_path / name).write_text(f"#!/bin/sh\n{body}\n")
        (tmp_path / name).chmod(0o755)
    done = subprocess.run(
        ["bash", str(SCRIPTS / "install.sh")],
        env={"PATH": f"{tmp_path}:/usr/bin:/bin", "HOME": str(tmp_path)},
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert done.returncode != 0
    old = offered.startswith("1.1")
    assert ("Nothing was installed" in done.stderr) == old
    assert (tmp_path / "asked").exists() != old


def test_packaging_stages_a_private_python_tree_even_through_a_uv_alias(tmp_path):
    source = tmp_path / "python-3.12.16"
    source.mkdir()
    (source / "lib").mkdir()
    (source / "lib" / "original").write_text("keep")
    cache = source / "lib" / "__pycache__"
    cache.mkdir()
    (cache / "abc.cpython-312.opt-1.pyc").write_bytes(b"builder path")
    (source / "current").symlink_to("lib", target_is_directory=True)
    alias = tmp_path / "python-3.12"
    alias.symlink_to(source, target_is_directory=True)
    staged = tmp_path / "staged"
    command = [sys.executable, "-I", str(SCRIPTS / "stage-python.py"), str(alias), str(staged)]
    subprocess.run(command, check=True)
    assert not staged.is_symlink() and (staged / "current").is_symlink()
    assert not (staged / "lib" / "__pycache__").exists()
    assert (cache / "abc.cpython-312.opt-1.pyc").read_bytes() == b"builder path"
    (staged / "current" / "original").unlink()
    assert (source / "lib" / "original").read_text() == "keep"
    for name in ("package-macos.sh", "package-linux.sh"):
        assert "stage-python.py" in (SCRIPTS / name).read_text()


def test_packaging_refuses_external_python_links_before_trimming(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "lib").symlink_to(tmp_path, target_is_directory=True)
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            str(SCRIPTS / "stage-python.py"),
            str(source),
            str(tmp_path / "out"),
        ],
        text=True,
        capture_output=True,
    )
    assert result.returncode == 1 and "outside" in result.stderr
