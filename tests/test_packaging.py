"""Builds are told apart (scripts/build-id.sh), and the Linux source install asks for every
package the .deb depends on."""

from __future__ import annotations

import plistlib
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import talkies
from talkies import install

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


def test_the_source_install_looks_for_missing_packages_not_only_commands() -> None:
    script = (SCRIPTS / "install.sh").read_text()
    assert "dpkg-query -W -f='${db:Status-Status}'" in script
    assert 'sudo apt-get install -y "${missing_packages[@]}"' in script


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
def test_the_install_scripts_parse() -> None:
    for name in ("install.sh", "build-id.sh", "package-linux.sh", "package-macos.sh"):
        subprocess.run(["bash", "-n", str(SCRIPTS / name)], check=True)
