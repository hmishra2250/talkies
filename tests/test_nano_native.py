"""Native runtime integrity, offline discovery and atomic installation; no native code runs."""

from __future__ import annotations

import contextlib
import hashlib
import io
import os
import tarfile
from dataclasses import replace
from pathlib import Path

import pytest

from talkies import nano_native as native


def _archive(asset, contents, *, extra=()):
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w:gz") as bundle:
        for name, content in contents.items():
            member = tarfile.TarInfo(f"{asset.root}/{name}")
            member.size = len(content)
            bundle.addfile(member, io.BytesIO(content))
        for member, content in extra:
            bundle.addfile(member, io.BytesIO(content))
    return output.getvalue()


@pytest.fixture
def runtime(monkeypatch, tmp_path):
    monkeypatch.setattr(native.sys, "platform", "darwin")
    monkeypatch.setattr(native.platform, "machine", lambda: "arm64")
    monkeypatch.setattr(native.platform, "mac_ver", lambda: ("15.0", (), ""))
    monkeypatch.setattr(native, "data_dir", lambda: tmp_path)
    key = native._key()
    contents = {
        "libtranscribe.dylib": b"native-library",
        "libggml.dylib": b"dependent-library",
        "contract.json": b'{"version":"0.6.0"}',
        "licenses/LICENSE": b"the licence",
    }
    asset = replace(
        native._ASSETS[key],
        files={
            name: (len(content), hashlib.sha256(content).hexdigest())
            for name, content in contents.items()
        },
    )
    archive = _archive(asset, contents)
    asset = replace(asset, size=len(archive), sha256=hashlib.sha256(archive).hexdigest())
    monkeypatch.setitem(native._ASSETS, key, asset)
    native._verified.cache_clear()
    events = []

    @contextlib.contextmanager
    def download(what, *, who):
        events.append((what, who))
        yield

    def urlopen(url, *, timeout):
        assert events, "network must be inside outbound.download"
        assert url == asset.url
        assert timeout == 60
        return io.BytesIO(archive)

    monkeypatch.setattr(native.outbound, "download", download)
    monkeypatch.setattr(native.outbound, "urlopen", urlopen)
    yield asset, contents, archive, events
    native._verified.cache_clear()


def test_install_validates_all_files_and_reuses_offline(runtime, monkeypatch):
    asset, contents, _, events = runtime
    assert not native.runtime_installed()
    assert native.runtime_bytes() == sum(map(len, contents.values()))
    folder = native.install_runtime(terminal=True)
    assert folder == native.runtime_dir()
    assert native.runtime_installed()
    assert native.library_path() == (folder / asset.library).absolute()
    assert len(events) == 1
    assert not (folder / "download.tar.gz").exists()
    for name, content in contents.items():
        assert (folder / name).read_bytes() == content
    monkeypatch.setattr(native.outbound, "urlopen", lambda *_a, **_kw: pytest.fail("offline"))
    assert native.install_runtime() == folder
    assert native.runtime_installed()
    assert len(events) == 1


@pytest.mark.parametrize("damage", ["changed", "missing", "extra", "symlink", "hardlink"])
def test_runtime_rejects_changed_dependency_after_successful_check(runtime, tmp_path, damage):
    native.install_runtime()
    assert native.runtime_installed()
    library = native.runtime_dir() / "libggml.dylib"
    previous = library.stat()
    if damage == "changed":
        library.write_bytes(b"x" * previous.st_size)
        os.utime(library, ns=(previous.st_atime_ns, previous.st_mtime_ns))
    elif damage == "missing":
        library.unlink()
    elif damage == "extra":
        (library.parent / "libevil.dylib").write_bytes(b"extra")
    else:
        outside = tmp_path / "outside-library"
        library.rename(outside)
        if damage == "symlink":
            library.symlink_to(outside)
        else:
            os.link(outside, library)
    assert not native.runtime_installed()
    with pytest.raises(RuntimeError, match="missing or damaged"):
        native.library_path()


def test_runtime_rejects_linked_root(runtime, tmp_path):
    native.install_runtime()
    folder = native.runtime_dir()
    outside = tmp_path / "outside-runtime"
    folder.rename(outside)
    folder.symlink_to(outside, target_is_directory=True)
    assert not native.runtime_installed()


@pytest.mark.parametrize("bad_bytes", [b"broken", b"x" * 10000])
def test_bad_download_preserves_existing_install(runtime, monkeypatch, bad_bytes):
    folder = native.runtime_dir()
    folder.mkdir(parents=True)
    (folder / "old").write_bytes(b"keep me")
    monkeypatch.setattr(native.outbound, "urlopen", lambda *_a, **_kw: io.BytesIO(bad_bytes))
    with pytest.raises(ValueError, match="SHA-256|larger"):
        native.install_runtime()
    assert (folder / "old").read_bytes() == b"keep me"
    assert not folder.with_name(folder.name + ".partial").exists()


def test_outbound_policy_can_refuse_download(runtime, monkeypatch):
    @contextlib.contextmanager
    def blocked(*_a, **_kw):
        raise RuntimeError("Nothing may leave")
        yield

    monkeypatch.setattr(native.outbound, "download", blocked)
    monkeypatch.setattr(native.outbound, "urlopen", lambda *_a, **_kw: pytest.fail("network"))
    with pytest.raises(RuntimeError, match="Nothing may leave"):
        native.install_runtime()
    assert not native.runtime_dir().exists()
    assert not native.runtime_dir().with_name(native.runtime_dir().name + ".partial").exists()


@pytest.mark.parametrize(
    "name,kind",
    [
        ("../escape", tarfile.REGTYPE),
        ("/escape", tarfile.REGTYPE),
        ("wrong-root/file", tarfile.REGTYPE),
        ("{root}/../escape", tarfile.REGTYPE),
        ("{root}/extra.so", tarfile.REGTYPE),
        ("{root}/libggml.dylib", tarfile.REGTYPE),
        ("{root}/linked", tarfile.SYMTYPE),
        ("{root}/linked", tarfile.LNKTYPE),
        ("{root}/pipe", tarfile.FIFOTYPE),
    ],
)
def test_archive_rejects_unsafe_or_unlisted_entries(runtime, tmp_path, name, kind):
    asset, contents, _, _ = runtime
    member = tarfile.TarInfo(name.format(root=asset.root))
    member.type = kind
    member.linkname = "../../escape"
    content = b"bad" if kind == tarfile.REGTYPE else b""
    member.size = len(content)
    archive = tmp_path / "bad.tar.gz"
    archive.write_bytes(_archive(asset, contents, extra=[(member, content)]))
    staging = tmp_path / "stage"
    staging.mkdir()
    with pytest.raises(ValueError):
        native._extract(archive, staging, asset)
    assert not (tmp_path / "escape").exists()


def test_archive_requires_every_pinned_file(runtime, tmp_path):
    asset, contents, _, _ = runtime
    archive = tmp_path / "bad.tar.gz"
    archive.write_bytes(_archive(asset, {k: v for k, v in contents.items() if k != asset.library}))
    staging = tmp_path / "stage"
    staging.mkdir()
    with pytest.raises(ValueError, match="incomplete"):
        native._extract(archive, staging, asset)


def test_failed_replacement_rolls_back_existing_folder(runtime, monkeypatch):
    folder = native.runtime_dir()
    folder.mkdir(parents=True)
    (folder / "old").write_bytes(b"keep me")
    original = Path.rename

    def rename(path, target):
        if path.name.endswith(".partial"):
            raise OSError("replace failed")
        return original(path, target)

    monkeypatch.setattr(Path, "rename", rename)
    with pytest.raises(OSError, match="replace failed"):
        native.install_runtime()
    assert (folder / "old").read_bytes() == b"keep me"
    assert not folder.with_name(folder.name + ".partial").exists()
    assert not folder.with_name(folder.name + ".previous").exists()


def test_recovers_previous_runtime_after_interrupted_rename(runtime, monkeypatch):
    folder = native.install_runtime()
    folder.rename(folder.with_name(folder.name + ".previous"))
    monkeypatch.setattr(native.outbound, "urlopen", lambda *_a, **_kw: pytest.fail("offline"))
    assert native.install_runtime() == folder
    assert native.runtime_installed()


@pytest.mark.parametrize(
    "system,machine,mac,libc,expected",
    [
        ("darwin", "arm64", "11.0", ("", ""), None),
        ("darwin", "arm64", "10.15", ("", ""), "macOS 11"),
        ("darwin", "x86_64", "15.0", ("", ""), "Apple silicon"),
        ("linux", "x86_64", "", ("glibc", "2.27"), None),
        ("linux", "aarch64", "", ("glibc", "2.39"), None),
        ("linux", "arm64", "", ("glibc", "2.39"), None),
        ("linux", "x86_64", "", ("glibc", "2.26"), "glibc 2.27"),
        ("linux", "x86_64", "", ("musl", "1.2"), "glibc 2.27"),
        ("linux", "i686", "", ("glibc", "2.39"), "x86-64 or ARM64"),
        ("win32", "AMD64", "", ("", ""), "Apple silicon"),
    ],
)
def test_platform_binary_requirements(monkeypatch, system, machine, mac, libc, expected):
    monkeypatch.setattr(native.sys, "platform", system)
    monkeypatch.setattr(native.platform, "machine", lambda: machine)
    monkeypatch.setattr(native.platform, "mac_ver", lambda: (mac, (), ""))
    monkeypatch.setattr(native.platform, "libc_ver", lambda: libc)
    if expected is None:
        assert native.unsupported() is None
        assert native.runtime_bytes() > 0
    else:
        assert expected in native.unsupported()
        assert not native.runtime_installed()
        with pytest.raises(RuntimeError, match=expected):
            native.install_runtime()


def test_pinned_archive_still_checks_every_extracted_library(runtime, monkeypatch):
    asset, contents, _, _ = runtime
    altered = dict(contents)
    altered[asset.library] = b"x" * len(contents[asset.library])
    archive = _archive(asset, altered)
    # A release digest alone cannot replace the separately pinned file checks.
    monkeypatch.setitem(
        native._ASSETS,
        asset.key,
        replace(asset, size=len(archive), sha256=hashlib.sha256(archive).hexdigest()),
    )
    monkeypatch.setattr(native.outbound, "urlopen", lambda *_a, **_kw: io.BytesIO(archive))
    with pytest.raises(ValueError, match="file integrity"):
        native.install_runtime()
    assert not native.runtime_dir().exists()


def test_interrupted_download_preserves_previous_runtime(runtime, monkeypatch):
    folder = native.runtime_dir()
    folder.mkdir(parents=True)
    (folder / "old").write_bytes(b"preserved")

    class Interrupted(io.BytesIO):
        def read(self, _size=-1):
            raise OSError("connection interrupted")

    monkeypatch.setattr(native.outbound, "urlopen", lambda *_a, **_kw: Interrupted())
    with pytest.raises(OSError, match="interrupted"):
        native.install_runtime()
    assert (folder / "old").read_bytes() == b"preserved"
    assert not folder.with_name(folder.name + ".partial").exists()
