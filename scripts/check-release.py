"""Check complete release assets and their checksums before drafting on GitHub.

The Mac job must run check-dmg.sh --release on the actual image. This portable
check validates its build identity and the bytes received by the drafting job.
"""

from __future__ import annotations

import hashlib
import re
import sys
from pathlib import Path


def check(folder: Path, tag: str | None = None) -> str:
    paths = list(folder.iterdir())
    if any(path.is_symlink() or not path.is_file() for path in paths):
        raise ValueError("release assets must be regular files")
    files = {path.name: path for path in paths}
    required = {
        "SHA256SUMS.txt",
        "Talkies-constraints.txt",
        "THIRD-PARTY-LICENCES-mac.txt",
        "THIRD-PARTY-LICENCES-ubuntu.txt",
        "sbom.cdx.json",
    }
    missing = required - files.keys()
    if missing:
        raise ValueError("missing release files " + ", ".join(sorted(missing)))
    if any(path.stat().st_size == 0 for path in paths):
        raise ValueError("release assets must not be empty")
    packages = {}
    for kind, pattern in (
        ("Mac", r"Talkies-([0-9][A-Za-z0-9.+~]*)-arm64\.dmg"),
        ("Ubuntu", r"talkies_([0-9][A-Za-z0-9.+~]*)_amd64\.deb"),
        ("Python", r"talkies_local-([0-9][A-Za-z0-9.+]*)-py3-none-any\.whl"),
    ):
        matches = [match for name in files if (match := re.fullmatch(pattern, name))]
        if len(matches) != 1:
            raise ValueError(f"expected exactly one {kind} package")
        packages[kind] = matches[0][1]
        required.add(matches[0][0])
    if any("adhoc" in name for name in files):
        raise ValueError("ad hoc Mac packages are for local testing")
    unexpected = files.keys() - required
    if unexpected:
        raise ValueError("unexpected release files " + ", ".join(sorted(unexpected)))
    build = packages["Mac"]
    if ".dirty" in build or build != packages["Ubuntu"]:
        raise ValueError("Mac and Ubuntu packages must have the same clean build")
    if build.split("+", 1)[0] != packages["Python"]:
        raise ValueError("Python package version differs from the desktop packages")
    if tag is not None and tag.split("-", 1)[0] != "v" + packages["Python"]:
        raise ValueError("release tag version differs from the packages")

    listed = set()
    for line in files["SHA256SUMS.txt"].read_text().splitlines():
        match = re.fullmatch(r"([0-9a-fA-F]{64}) [ *]([^/\\]+)", line)
        if not match:
            raise ValueError("invalid SHA256SUMS.txt entry")
        digest, name = match.groups()
        if name in listed or name not in files or name == "SHA256SUMS.txt":
            raise ValueError("duplicate or unexpected checksum entry " + name)
        with files[name].open("rb") as handle:
            actual = hashlib.file_digest(handle, "sha256").hexdigest()
        if actual != digest.lower():
            raise ValueError("checksum differs for " + name)
        listed.add(name)
    if listed != files.keys() - {"SHA256SUMS.txt"}:
        raise ValueError("SHA256SUMS.txt must cover every release asset")
    return build


if __name__ == "__main__":
    try:
        build = check(Path(sys.argv[1]), sys.argv[2] if len(sys.argv) == 3 else None)
    except (IndexError, OSError, ValueError) as exc:
        sys.exit(f"check-release failed — {exc}")
    print(f"Talkies {build} release files and checksums verified")
