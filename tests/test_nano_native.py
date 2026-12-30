"""Native runtime integrity, offline discovery and atomic installation; no native code runs."""

from __future__ import annotations

import contextlib
import hashlib
import io
import os
import tarfile
import time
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


def test_runtime_rechecks_a_library_rewritten_within_one_filesystem_tick(runtime, monkeypatch):
    asset, *_ = runtime
    folder = native.install_runtime()
    # Model a filesystem that reports the same timestamps for two rapid writes.
    fingerprint = native._fingerprint(folder, asset)
    now = max(entry[5] for entry in fingerprint) + 100_000_000
    monkeypatch.setattr(time, "time_ns", lambda: now)
    monkeypatch.setattr(native, "_fingerprint", lambda *_: fingerprint)
    assert native.runtime_installed()
    library = folder / "libggml.dylib"
    library.write_bytes(b"x" * library.stat().st_size)
    assert not native.runtime_installed()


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


def test_bundle_uses_post_sign_hashes_and_never_user_runtime(runtime, monkeypatch, tmp_path):
    asset, _, _, events = runtime
    source = native.install_runtime()
    app = tmp_path / "Talkies.app"
    app.joinpath("Contents/Resources").mkdir(parents=True)
    folder = native.stage_bundle_runtime(app, source=source, cache=tmp_path / "build-cache")
    assert folder != source and len(events) == 1
    assert folder.stat().st_mode & 0o777 == 0o755
    assert (folder / asset.library).stat().st_mode & 0o777 == 0o644
    # Signing appends/replaces native code signature bytes.
    library = folder / asset.library
    library.write_bytes(library.read_bytes() + b"package signing identity")
    assert not native._valid(folder, asset)
    native.seal_bundle_runtime(app)
    monkeypatch.setattr(native, "_bundle", lambda: app)
    monkeypatch.setattr(native.outbound, "urlopen", lambda *_a, **_kw: pytest.fail("network"))
    assert native.runtime_installed()
    assert native.runtime_dir() == folder
    assert native.runtime_bytes() == 0
    assert native.library_path() == library
    assert native.install_runtime() == folder
    assert native._valid(source, asset)  # The user's runtime is untouched.
    library.write_bytes(b"x" * library.stat().st_size)
    assert not native.runtime_installed()
    with pytest.raises(RuntimeError, match="Reinstall Talkies"):
        native.install_runtime()
    assert native._valid(source, asset)  # A valid external copy cannot hide bundle damage.


@pytest.mark.parametrize(
    "damage", ["missing", "linked", "wrong-files", "wrong-version", "non-object"]
)
def test_bundle_rejects_missing_or_invalid_hash_manifest(runtime, monkeypatch, tmp_path, damage):
    import json

    source = native.install_runtime()
    app = tmp_path / "Talkies.app"
    app.joinpath("Contents/Resources").mkdir(parents=True)
    folder = native.stage_bundle_runtime(app, source=source, cache=tmp_path / "cache")
    native.seal_bundle_runtime(app)
    manifest = folder.with_name(folder.name + ".json")
    record = json.loads(manifest.read_text())
    if damage == "missing":
        manifest.unlink()
    elif damage == "linked":
        outside = tmp_path / "external-manifest"
        manifest.rename(outside)
        manifest.symlink_to(outside)
    elif damage == "wrong-files":
        record["files"]["untrusted.dylib"] = record["files"]["libggml.dylib"]
        manifest.write_text(json.dumps(record))
    elif damage == "wrong-version":
        record["version"] = "unrecognized"
        manifest.write_text(json.dumps(record))
    else:
        manifest.write_text("[]")
    monkeypatch.setattr(native, "_bundle", lambda: app)
    assert not native.runtime_installed()
    with pytest.raises(RuntimeError, match="Reinstall Talkies"):
        native.library_path()


def test_offline_package_cannot_download_uncached_native_code(runtime, monkeypatch, tmp_path):
    monkeypatch.setattr(native.outbound, "urlopen", lambda *_a, **_kw: pytest.fail("network"))
    with pytest.raises(RuntimeError, match="--online"):
        native.stage_bundle_runtime(
            tmp_path / "Talkies.app", source=tmp_path / "absent", cache=tmp_path / "cache"
        )
    assert not (tmp_path / "cache").exists()


def test_online_package_stages_only_pinned_files_in_build_folder(runtime, tmp_path):
    app = tmp_path / "Talkies.app"
    app.joinpath("Contents/Resources").mkdir(parents=True)
    build = tmp_path / "build-cache"
    folder = native.stage_bundle_runtime(
        app, source=tmp_path / "absent", cache=build, offline=False
    )
    assert native._valid(folder, runtime[0]) and native._valid(build, runtime[0])
    assert not native._download_dir().exists()


def test_sealing_bundle_keeps_original_licence_and_contract_pins(runtime, tmp_path):
    source = native.install_runtime()
    app = tmp_path / "Talkies.app"
    app.joinpath("Contents/Resources").mkdir(parents=True)
    folder = native.stage_bundle_runtime(app, source=source, cache=tmp_path / "cache")
    (folder / "licenses/LICENSE").write_bytes(b"changed licence")
    with pytest.raises(RuntimeError, match="metadata changed"):
        native.seal_bundle_runtime(app)


def test_packaged_interpreter_discovers_bundle_and_refuses_external_fallback(
    runtime, monkeypatch, tmp_path
):
    source = native.install_runtime()
    app = tmp_path / "Talkies.app"
    python = app / "Contents/Resources/python/bin/python3.12"
    python.parent.mkdir(parents=True)
    python.write_bytes(b"bundled interpreter")
    monkeypatch.setattr(native.sys, "executable", str(python))
    assert native._bundle() == app
    assert native.runtime_dir() == native._bundle_dir(app)
    assert native.runtime_dir() != source
    assert not native.runtime_installed()
    with pytest.raises(RuntimeError, match="Reinstall Talkies"):
        native.install_runtime()
    assert native._valid(source, runtime[0])
