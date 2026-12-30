"""Optional transcribe.cpp runtime, downloaded only with an explicit model download.

No model or native code is loaded here. Release archives and every installed file are pinned;
checking availability works offline and detects a changed dependent library too.
"""

from __future__ import annotations

import hashlib
import json
import platform
import shutil
import stat
import sys
import tarfile
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path, PurePosixPath

from . import outbound
from .config import data_dir
from .nano import timestamps_settled

_VERSION = "0.6.0"
_RELEASE = "https://github.com/handy-computer/transcribe.cpp/releases/download/v0.6.0"


@dataclass(frozen=True)
class _Asset:
    key: str
    sha256: str
    size: int
    files: dict[str, tuple[int, str]]

    @property
    def root(self) -> str:
        return f"transcribe-native-{self.key}"

    @property
    def url(self) -> str:
        return f"{_RELEASE}/transcribe-native-{_VERSION}-{self.key}.tar.gz"

    @property
    def library(self) -> str:
        return "libtranscribe.dylib" if self.key.startswith("macos-") else "libtranscribe.so"


# Release v0.6.0, including all dependent ggml libraries and redistribution licences.
# Hashes were checked against the published release-asset SHA-256 digests.
_ASSETS = {
    "macos-arm64-metal": _Asset(
        "macos-arm64-metal",
        "fd0449374270bf29e38669dbb503d9ab646b0ee6f04a6fff208f2e76c41bde2a",
        2823711,
        {
            "contract.json": (
                113,
                "3b8503be3b694e566aafa96f43ae55ea3d7427f5a8ef557d1adb1da7074cf80a",
            ),
            "libggml-base.dylib": (
                691520,
                "4ddd148cde174dd8f40c326ec81e1e372acdf719f05a933d7e61b4bc5f0a727c",
            ),
            "libggml-cpu.dylib": (
                934816,
                "de4e9eeb20f2fba16342332fd962edab619e2569e08ab242a194f133f3ef4ddd",
            ),
            "libggml-metal.dylib": (
                6040848,
                "cd8fb672ad573d4f51e7cf026c6ec6529ae08a22e6c4393fbcd7c74b26f8445e",
            ),
            "libggml.dylib": (
                72976,
                "9c8788ee3bf70bce6fcdaac3f7857a21ceb51a75cf7f96bef005d9efc31327e2",
            ),
            "libtranscribe.dylib": (
                2131104,
                "210a84a56b5541a6c7180cd644c97ff0366ed563ec0b1f6f47fe1287e497bea3",
            ),
            "licenses/LICENSE": (
                1083,
                "86a53633b56f6b029d3cb42158bcc7aac0cdff898aceb13e83b93e368bbc4ac6",
            ),
            "licenses/ggml/LICENSE": (
                1078,
                "94f29bbed6a22c35b992c5c6ebf0e7c92f13b836b90f36f461c9cf2f0f1d010d",
            ),
            "licenses/src/third_party/miniz/LICENSE": (
                1162,
                "6f20fa7672b00e2e975c291df737cf227addf3ad32e36fef3fe0f416e4664d3d",
            ),
            "licenses/src/third_party/silero_vad/LICENSE": (
                1075,
                "2e63e9a38b6e8fc0c7bc37ce174caca1862870856c6daf5697cfb785e925520b",
            ),
        },
    ),
    "linux-x86_64-cpu-vulkan": _Asset(
        "linux-x86_64-cpu-vulkan",
        "6c5825c73f98f7413c66450fabb31e9c3213434f9491356aa78e09ea8964da6d",
        22614272,
        {
            "contract.json": (
                119,
                "ea32073a0c68546f4450fdb927a06e807909ed25f3676d870c2b3b67da569e31",
            ),
            "libggml-base.so": (
                857936,
                "7869e9bb3f918e543228b3b192ac228e4a02dd41f31a84a9abd9d8b3cd97930e",
            ),
            "libggml-cpu-alderlake.so": (
                1335368,
                "d44678a4d2b8ecdd2cdb21219fa74bae9da33da0a0558bede2911ed6864a3db3",
            ),
            "libggml-cpu-cannonlake.so": (
                1523784,
                "b7d2fd4e7a0c41b9875ebc5d7019b06c1d76032e35084deef4832e1f03c833f6",
            ),
            "libggml-cpu-cascadelake.so": (
                1536072,
                "836d8d74d354dccfaaa7e76a1cc8a6bc78cfa5ca914c2a31f77ad64b3a8a2fd1",
            ),
            "libggml-cpu-cooperlake.so": (
                1536072,
                "eb3a3688b4da149bbb68f38da0790efeb1b7bd9cbf73bbb237f11762a483fe23",
            ),
            "libggml-cpu-haswell.so": (
                1335368,
                "a0733a2a7fc2921bb93c24f241cf1dab26bcef7b50b83e322ede751d3ff5ad10",
            ),
            "libggml-cpu-icelake.so": (
                1536072,
                "fda61b36a7e3b061fa64e0cf32b65bc1b0b3e915dcfe3705111d2d4f9e3193d8",
            ),
            "libggml-cpu-ivybridge.so": (
                1265736,
                "e668bcb790574ceb819e70e8e200a7022c3ab34eb7bbdeef29532ffbfbbed48a",
            ),
            "libggml-cpu-piledriver.so": (
                1261640,
                "54b06c91eb8b915b28bb4d8502647db48ba70dad85d1425c15c57f0fa9f749ab",
            ),
            "libggml-cpu-sandybridge.so": (
                1249352,
                "5c5a4fcba5c2635ff22d99022e5b62862142b320621b179cf33d235f2b6e62c3",
            ),
            "libggml-cpu-sapphirerapids.so": (
                1818920,
                "37604fb8df5b50751f99b09d23549cfe77efc512527d3bf7eb3ff07465db6f06",
            ),
            "libggml-cpu-skylakex.so": (
                1527880,
                "d0c9e442ff57eeb61e753fa990a4e21f053b744817cd76be8396d3b9eb6f67a4",
            ),
            "libggml-cpu-sse42.so": (
                946248,
                "6bece7bd519ddc86a792867badd23737435485cbf28a5e8dcbfcfd737ac50f1c",
            ),
            "libggml-cpu-x64.so": (
                921672,
                "bb0b773429822a14d9dfc4c522a2aadbb2e3990dbcc6cd2c241612331a2bcb53",
            ),
            "libggml-cpu-zen4.so": (
                1536072,
                "a641dcbdfcee68ff9538869f88e6277ce06bafff581196c2ae9a5f66a8859157",
            ),
            "libggml-vulkan.so": (
                43688072,
                "c41cde31f5145e2b0f926f14afdd29badb4fd001be11b4a981278b00f2eab072",
            ),
            "libggml.so": (
                220776,
                "33d3f90688fc5438b54c9e8068725879eb6a4fd0617d845e601b6f4524f79536",
            ),
            "libtranscribe.so": (
                3130856,
                "3db83a5f0e13455a3523d21933c985b3d6b4984ec4def9f2f8138d4620ffbfcf",
            ),
            "licenses/LICENSE": (
                1083,
                "86a53633b56f6b029d3cb42158bcc7aac0cdff898aceb13e83b93e368bbc4ac6",
            ),
            "licenses/ggml/LICENSE": (
                1078,
                "94f29bbed6a22c35b992c5c6ebf0e7c92f13b836b90f36f461c9cf2f0f1d010d",
            ),
            "licenses/src/third_party/miniz/LICENSE": (
                1162,
                "6f20fa7672b00e2e975c291df737cf227addf3ad32e36fef3fe0f416e4664d3d",
            ),
            "licenses/src/third_party/silero_vad/LICENSE": (
                1075,
                "2e63e9a38b6e8fc0c7bc37ce174caca1862870856c6daf5697cfb785e925520b",
            ),
        },
    ),
    "linux-aarch64-cpu-vulkan": _Asset(
        "linux-aarch64-cpu-vulkan",
        "22f68478b923c78cb3a9bd2e7a014dc3f978397db81cffc379d47c53299184f4",
        18271700,
        {
            "contract.json": (
                119,
                "ea32073a0c68546f4450fdb927a06e807909ed25f3676d870c2b3b67da569e31",
            ),
            "libggml-base.so": (
                857944,
                "9917647b0307f2d2a0754cf045480fd375db7a55033cbaa2518fd8d30a01f94b",
            ),
            "libggml-cpu-armv8.0_1.so": (
                987216,
                "d8006e001a85437e2aacaa132fa1fbe7fe5d593d5fce9be9adf5bc4317108ed0",
            ),
            "libggml-cpu-armv8.2_1.so": (
                987200,
                "cd8028167818e07f7339207411b7519eb869dc7353f655c5864085505daeb184",
            ),
            "libggml-cpu-armv8.2_2.so": (
                987200,
                "289a2433382a947b81c0d410cd91dfe903a2ba7ddfc5987621faa6f57199e4e8",
            ),
            "libggml-cpu-armv8.2_3.so": (
                987192,
                "05fc01039ccb73cbea9f040b6868a9ef2bac05d9ee810ba711a7e3e4ae67cf1b",
            ),
            "libggml-cpu-armv8.6_1.so": (
                987192,
                "671a3ef2a088d3595f78ba2c5629fab30052bc84f6d8b1bdb1f09fc4db0e1236",
            ),
            "libggml-cpu-armv8.6_2.so": (
                987192,
                "0c381e7fef95133349c928f1b22efe5915a9ce168f3fbfcba0e68f161252c65e",
            ),
            "libggml-cpu-armv9.2_1.so": (
                1052728,
                "95efd3d79dcfb32fb585788a48948c30afa094386fa4a32a180aac55d7e26cd7",
            ),
            "libggml-cpu-armv9.2_2.so": (
                1052728,
                "6669af0a3150e8bc87336bdbf5768fdd1e21e40bcd70ed0798fd21f14e6e9096",
            ),
            "libggml-vulkan.so": (
                43655392,
                "0b9d3c3d26daf4b0f73b1aea38a47e2d90af81d6c897f393d496c1fe22802476",
            ),
            "libggml.so": (
                266024,
                "0fc2eee5d550965d0cdb5cb22c1654b03da6dadb9abb5848a1c00c8a9174eabf",
            ),
            "libtranscribe.so": (
                2627120,
                "4a1bcb4ccebdf974f2eabb4c506d6b644bd0c107bb8fbe1e9ae27f57144dc157",
            ),
            "licenses/LICENSE": (
                1083,
                "86a53633b56f6b029d3cb42158bcc7aac0cdff898aceb13e83b93e368bbc4ac6",
            ),
            "licenses/ggml/LICENSE": (
                1078,
                "94f29bbed6a22c35b992c5c6ebf0e7c92f13b836b90f36f461c9cf2f0f1d010d",
            ),
            "licenses/src/third_party/miniz/LICENSE": (
                1162,
                "6f20fa7672b00e2e975c291df737cf227addf3ad32e36fef3fe0f416e4664d3d",
            ),
            "licenses/src/third_party/silero_vad/LICENSE": (
                1075,
                "2e63e9a38b6e8fc0c7bc37ce174caca1862870856c6daf5697cfb785e925520b",
            ),
        },
    ),
}


def _key() -> str | None:
    machine = platform.machine().lower()
    if sys.platform == "darwin" and machine == "arm64":
        return "macos-arm64-metal"
    if sys.platform.startswith("linux"):
        if machine in {"x86_64", "amd64"}:
            return "linux-x86_64-cpu-vulkan"
        if machine in {"aarch64", "arm64"}:
            return "linux-aarch64-cpu-vulkan"
    return None


def _version(value: str) -> tuple[int, ...]:
    try:
        return tuple(map(int, value.split(".")))
    except ValueError:
        return (0,)


def unsupported() -> str | None:
    """Binary compatibility; Linux also needs libstdc++ from its distribution."""
    if _key() is None:
        return "Native Nano needs Apple silicon, or Linux with an x86-64 or ARM64 processor"
    if sys.platform == "darwin":
        if _version(platform.mac_ver()[0]) < (11,):
            return "Native Nano needs macOS 11 or later"
    else:
        libc, version = platform.libc_ver()
        if libc != "glibc" or _version(version) < (2, 27):
            return "Native Nano needs Linux with glibc 2.27 or later"
    return None


def _asset() -> _Asset:
    reason = unsupported()
    if reason:
        raise RuntimeError(reason)
    return _ASSETS[_key()]


def _bundle() -> Path | None:
    from .macos_bundle import running_bundle

    return running_bundle() if sys.platform == "darwin" else None


def _bundle_dir(app: Path) -> Path:
    return app / "Contents/Resources" / f"transcribe-cpp-{_VERSION}-macos-arm64-metal"


def _download_dir() -> Path:
    return data_dir() / "runtimes" / f"transcribe-cpp-{_VERSION}-{_key() or 'unsupported'}"


def runtime_dir() -> Path:
    app = _bundle()
    return _bundle_dir(app) if app is not None else _download_dir()


def runtime_bytes() -> int:
    """Installed bytes, excluding the archive discarded after installation."""
    if _bundle() is not None:
        return 0  # The package carries its signed native code. Only model weights download.
    asset = _ASSETS.get(_key())
    return sum(size for size, _ in asset.files.values()) if asset else 0


def _directories(asset: _Asset) -> set[str]:
    return {
        str(parent)
        for name in asset.files
        for parent in PurePosixPath(name).parents
        if str(parent) != "."
    }


def _fingerprint(folder: Path, asset: _Asset) -> tuple:
    """Include ctime and inode to detect changes even when the original mtime is restored."""
    expected = set(asset.files) | _directories(asset)
    if not stat.S_ISDIR(folder.lstat().st_mode):
        raise ValueError("Native Nano runtime directory is linked or missing")
    entries = []
    for path in [folder, *folder.rglob("*")]:
        info = path.lstat()
        name = path.relative_to(folder).as_posix()
        is_file = name in asset.files
        if name != "." and name not in expected:
            raise ValueError("Unexpected file in Native Nano runtime")
        if is_file:
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError("Native Nano runtime contains a linked library or file")
        elif not stat.S_ISDIR(info.st_mode):
            raise ValueError("Native Nano runtime contains a linked directory")
        entries.append(
            (
                name,
                info.st_dev,
                info.st_ino,
                info.st_size,
                info.st_mtime_ns,
                info.st_ctime_ns,
                info.st_mode,
            )
        )
    if {entry[0] for entry in entries} != expected | {"."}:
        raise ValueError("Native Nano runtime is incomplete")
    return tuple(sorted(entries))


def _verify_files(folder: Path, files: tuple, fingerprint: tuple) -> bool:
    del fingerprint  # Part of the cache key: a file change requires a fresh hash check.
    for name, size, digest in files:
        path = folder / name
        if path.stat().st_size != size:
            return False
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                return False
    return True


_verified = lru_cache(maxsize=8)(_verify_files)


def _valid(folder: Path, asset: _Asset) -> bool:
    try:
        fingerprint = _fingerprint(folder, asset)
        settled = all(timestamps_settled(entry[4], entry[5]) for entry in fingerprint)
        verify = _verified if settled else _verify_files
        return verify(
            folder,
            tuple((name, *value) for name, value in asset.files.items()),
            fingerprint,
        )
    except (OSError, ValueError):
        return False


def _runtime_asset() -> _Asset:
    asset = _asset()
    app = _bundle()
    if app is None:
        return asset
    manifest = _bundle_dir(app).with_name(_bundle_dir(app).name + ".json")
    info = manifest.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 32_768:
        raise ValueError("Invalid bundled native runtime manifest")
    record = json.loads(manifest.read_text("utf-8"))
    if (
        not isinstance(record, dict)
        or record.get("version") != _VERSION
        or record.get("key") != asset.key
    ):
        raise ValueError("Incompatible bundled native runtime")
    files = record["files"]
    if not isinstance(files, dict) or files.keys() != asset.files.keys():
        raise ValueError("Incomplete bundled native runtime manifest")
    checked = {}
    for name, value in files.items():
        size, digest = value
        if (
            type(size) is not int
            or not 0 < size < 128_000_000
            or not isinstance(digest, str)
            or len(digest) != 64
            or any(c not in "0123456789abcdef" for c in digest)
        ):
            raise ValueError("Invalid bundled native runtime digest")
        if not name.endswith(".dylib") and (size, digest) != asset.files[name]:
            raise ValueError("Bundled native runtime metadata changed")
        checked[name] = (size, digest)
    return replace(asset, files=checked)


def runtime_installed() -> bool:
    if unsupported():
        return False
    try:
        return _valid(runtime_dir(), _runtime_asset())
    except (OSError, ValueError, KeyError, TypeError):
        return False


def library_path() -> Path:
    """Verified native library and its dependencies; never downloads or loads native code."""
    folder = runtime_dir()
    if not runtime_installed():
        action = "Reinstall Talkies." if _bundle() is not None else "Download the model again."
        raise RuntimeError(f"Native Nano runtime is missing or damaged. {action}")
    return (folder / _asset().library).absolute()


def _extract(archive: Path, staging: Path, asset: _Asset) -> None:
    seen: set[str] = set()
    allowed_dirs = _directories(asset) | {"."}
    with tarfile.open(archive, "r:gz") as bundle:
        for member in bundle:
            path = PurePosixPath(member.name)
            if path.is_absolute() or ".." in path.parts or "\\" in member.name:
                raise ValueError("Unsafe path in Native Nano archive")
            if not path.parts or path.parts[0] != asset.root:
                raise ValueError("Unexpected root in Native Nano archive")
            relative = PurePosixPath(*path.parts[1:]).as_posix()
            if relative in seen:
                raise ValueError("Duplicate entry in Native Nano archive")
            seen.add(relative)
            if member.isdir() and relative in allowed_dirs:
                (staging / relative).mkdir(parents=True, exist_ok=True)
                continue
            expected = asset.files.get(relative)
            if not member.isfile() or expected is None or member.size != expected[0]:
                raise ValueError("Unexpected content in Native Nano archive")
            destination = staging / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            source = bundle.extractfile(member)
            if source is None:
                raise ValueError("Unreadable file in Native Nano archive")
            with source, destination.open("xb") as target:
                shutil.copyfileobj(source, target)
    if not set(asset.files).issubset(seen):
        raise ValueError("Native Nano archive is incomplete")


def _discard(folder: Path) -> None:
    if folder.is_symlink() or folder.is_file():
        folder.unlink()
    elif folder.exists():
        shutil.rmtree(folder)


def install_runtime(*, terminal: bool = False) -> Path:
    """Explicit, policy-controlled download; interrupted or invalid installs never replace data."""
    del terminal  # Small native archives need no separate installer process.
    if _bundle() is not None:
        library_path()  # Damaged packages must be reinstalled, never repaired with external code.
        return runtime_dir()
    return _install_runtime(_download_dir())


def _install_runtime(folder: Path) -> Path:
    from . import qwen

    asset = _asset()
    folder.parent.mkdir(parents=True, exist_ok=True)
    staging = folder.with_name(folder.name + ".partial")
    previous = folder.with_name(folder.name + ".previous")
    with qwen._install_lock(folder.with_name(folder.name + ".lock")):
        # Recover the old runtime after an interruption between the two renames.
        if not folder.exists() and previous.exists():
            previous.rename(folder)
        if _valid(folder, asset):
            return folder
        _discard(staging)
        staging.mkdir(mode=0o700)
        try:
            archive = staging / "download.tar.gz"
            digest = hashlib.sha256()
            received = 0
            with (
                outbound.download("Native Nano runtime", who="GitHub"),
                outbound.urlopen(asset.url, timeout=60) as source,
                archive.open("xb") as target,
            ):
                while chunk := source.read(1024 * 1024):
                    received += len(chunk)
                    if received > asset.size:
                        raise ValueError("Native Nano archive is larger than the pinned release")
                    target.write(chunk)
                    digest.update(chunk)
            if received != asset.size or digest.hexdigest() != asset.sha256:
                raise ValueError("Native Nano archive failed its SHA-256 integrity check")
            _extract(archive, staging, asset)
            archive.unlink()
            if not _valid(staging, asset):
                raise ValueError("Native Nano runtime failed its file integrity check")
            _discard(previous)
            moved_previous = folder.exists() or folder.is_symlink()
            if moved_previous:
                folder.rename(previous)
            try:
                staging.rename(folder)
            except OSError:
                if moved_previous:
                    previous.rename(folder)
                raise
            _discard(previous)
        except BaseException:
            _discard(staging)
            raise
    return folder


def stage_bundle_runtime(app: Path, *, source: Path, cache: Path, offline: bool = True) -> Path:
    """Build only: verify upstream files before copying them into the unsigned app."""
    asset = _asset()
    if asset.key != "macos-arm64-metal":
        raise RuntimeError("Package native Nano on Apple silicon")
    if not _valid(source, asset):
        if offline:
            raise RuntimeError(
                "Pinned native Nano runtime is not cached. Build once with --online."
            )
        source = _install_runtime(cache)
    destination = _bundle_dir(app)
    shutil.copytree(source, destination)
    # App resources must remain readable when an administrator installs them for all users.
    for path in [destination, *destination.rglob("*")]:
        path.chmod(0o755 if path.is_dir() else 0o644)
    if not _valid(destination, asset):
        raise RuntimeError("Staged native runtime failed verification")
    return destination


def seal_bundle_runtime(app: Path) -> None:
    """Build only: record re-signed binaries before the outer app seal protects this manifest."""
    asset = _asset()
    folder = _bundle_dir(app)
    _fingerprint(folder, asset)  # Require the exact upstream paths and regular, unlinked files.
    files = {}
    for name, expected in asset.files.items():
        path = folder / name
        with path.open("rb") as handle:
            digest = hashlib.file_digest(handle, "sha256").hexdigest()
        value = (path.stat().st_size, digest)
        if not name.endswith(".dylib") and value != expected:
            raise RuntimeError("Native runtime metadata changed before signing")
        files[name] = value
    manifest = folder.with_name(folder.name + ".json")
    with manifest.open("x", encoding="utf-8") as target:
        json.dump({"version": _VERSION, "key": asset.key, "files": files}, target)
        target.write("\n")
