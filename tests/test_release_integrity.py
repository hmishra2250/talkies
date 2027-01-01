"""Release files must agree before any GitHub draft is changed."""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BUILD = "0.2.1+42.gabcdef123"


def checksums(folder: Path) -> None:
    lines = []
    for path in sorted(folder.iterdir()):
        if path.name != "SHA256SUMS.txt":
            lines.append(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n")
    (folder / "SHA256SUMS.txt").write_text("".join(lines))


@pytest.fixture
def release_files(tmp_path: Path) -> Path:
    folder = tmp_path / "release"
    folder.mkdir()
    for name in (
        f"Talkies-{BUILD}-arm64.dmg",
        f"talkies_{BUILD}_amd64.deb",
        "talkies_local-0.2.1-py3-none-any.whl",
        "Talkies-constraints.txt",
        "THIRD-PARTY-LICENCES-mac.txt",
        "THIRD-PARTY-LICENCES-ubuntu.txt",
        "sbom.cdx.json",
    ):
        (folder / name).write_text("release asset\n")
    checksums(folder)
    return folder


def check(folder: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-I", ROOT / "scripts/check-release.py", folder],
        text=True,
        capture_output=True,
    )


def test_release_assets_match_and_are_all_verified(release_files: Path) -> None:
    done = check(release_files)
    assert done.returncode == 0, done.stderr
    assert BUILD in done.stdout


@pytest.mark.parametrize(
    "tag,accepted", [("v0.2.1", True), ("v0.2.1-preview.1", True), ("v0.2.2", False)]
)
def test_release_packages_belong_to_the_tag(release_files: Path, tag: str, accepted: bool) -> None:
    done = subprocess.run(
        [sys.executable, "-I", ROOT / "scripts/check-release.py", release_files, tag],
        text=True,
        capture_output=True,
    )
    assert (done.returncode == 0) is accepted


@pytest.mark.parametrize(
    "name",
    [
        f"Talkies-{BUILD}-arm64.dmg",
        f"talkies_{BUILD}_amd64.deb",
        "Talkies-constraints.txt",
        "talkies_local-0.2.1-py3-none-any.whl",
        "THIRD-PARTY-LICENCES-mac.txt",
        "THIRD-PARTY-LICENCES-ubuntu.txt",
        "sbom.cdx.json",
        "SHA256SUMS.txt",
    ],
)
def test_missing_release_asset_is_refused(release_files: Path, name: str) -> None:
    (release_files / name).unlink()
    assert check(release_files).returncode != 0


@pytest.mark.parametrize("kind", ["adhoc", "mismatch", "dirty", "duplicate"])
def test_untested_or_ambiguous_package_is_refused(release_files: Path, kind: str) -> None:
    mac = release_files / f"Talkies-{BUILD}-arm64.dmg"
    if kind == "adhoc":
        mac.rename(mac.with_name(f"Talkies-{BUILD}-arm64-adhoc.dmg"))
    elif kind == "mismatch":
        mac.rename(mac.with_name("Talkies-0.2.1+43.gdef-arm64.dmg"))
    elif kind == "dirty":
        for path in list(release_files.glob("*.dmg")) + list(release_files.glob("*.deb")):
            path.rename(path.with_name(path.name.replace(BUILD, BUILD + ".dirty20261231")))
    else:
        mac.with_name("Talkies-0.2.1+43.gdef-arm64.dmg").write_bytes(mac.read_bytes())
    checksums(release_files)
    assert check(release_files).returncode != 0


def test_checksum_detects_changed_and_unlisted_files(release_files: Path) -> None:
    package = release_files / f"talkies_{BUILD}_amd64.deb"
    package.write_text("changed after checking")
    assert check(release_files).returncode != 0
    checksums(release_files)
    (release_files / "extra.txt").write_text("not in the checksum list")
    assert check(release_files).returncode != 0


@pytest.mark.parametrize("name", ["everyday-mac-summary.json", "everyday-mac.png"])
def test_a_file_that_isnt_part_of_a_release_is_refused(release_files: Path, name: str) -> None:
    (release_files / name).write_text("from the tests of the same run")
    checksums(release_files)
    done = check(release_files)
    assert done.returncode != 0 and name in done.stderr


def test_checksums_cannot_name_files_outside_the_release(release_files: Path) -> None:
    outside = release_files.parent / "outside"
    outside.write_text("external")
    sums = release_files / "SHA256SUMS.txt"
    with sums.open("a") as handle:
        handle.write(f"{hashlib.sha256(outside.read_bytes()).hexdigest()}  ../outside\n")
    assert check(release_files).returncode != 0


def test_symlinked_release_asset_is_refused(release_files: Path) -> None:
    file = release_files / "sbom.cdx.json"
    outside = release_files.parent / "outside"
    outside.write_text(file.read_text())
    file.unlink()
    file.symlink_to(outside)
    assert check(release_files).returncode != 0


def test_signing_is_required_for_a_tag_even_when_no_secrets_exist(tmp_path: Path) -> None:
    env = {
        k: v
        for k, v in os.environ.items()
        if k
        not in (
            "CERTIFICATE",
            "CERTIFICATE_PASSWORD",
            "APPLE_ID",
            "APPLE_TEAM_ID",
            "APPLE_APP_PASSWORD",
        )
    }
    done = subprocess.run(
        ["bash", ROOT / "scripts/release-keychain.sh", tmp_path / "unused-keychain"],
        env={**env, "GITHUB_REF_TYPE": "tag"},
        text=True,
        capture_output=True,
    )
    assert done.returncode != 0 and "signing" in done.stderr.lower()
    assert not (tmp_path / "unused-keychain").exists()


def test_release_mode_refuses_an_adhoc_image_before_mounting(tmp_path: Path) -> None:
    done = subprocess.run(
        ["bash", ROOT / "scripts/check-dmg.sh", "--release", tmp_path / "Talkies-adhoc.dmg"],
        text=True,
        capture_output=True,
    )
    assert done.returncode != 0
    assert "ad hoc" in done.stderr.lower()


def test_a_renamed_adhoc_image_cannot_pass_the_release_check(tmp_path: Path) -> None:
    tools = tmp_path / "bin"
    tools.mkdir()
    programs = {
        "hdiutil": """if [[ "$1" == attach ]]; then
  while [[ "$1" != -mountpoint ]]; do shift; done
  mkdir -p "$2/Talkies.app"
  ln -s /Applications "$2/Applications"
fi""",
        "codesign": """if [[ "$1" == --display ]]; then
  printf 'Signature=adhoc\nTeamIdentifier=not set\n'
fi""",
        "spctl": "echo source=Notarized Developer ID",
    }
    for name, program in programs.items():
        path = tools / name
        path.write_text("#!/bin/bash\n" + program + "\n")
        path.chmod(0o755)
    done = subprocess.run(
        [
            "bash",
            ROOT / "scripts/check-dmg.sh",
            "--release",
            tmp_path / f"Talkies-{BUILD}-arm64.dmg",
        ],
        env={**os.environ, "PATH": f"{tools}:{os.environ['PATH']}"},
        text=True,
        capture_output=True,
    )
    assert done.returncode != 0
    assert "Developer ID Application signature" in done.stderr
