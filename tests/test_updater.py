"""Updates (updater.py, update_flow.py) against a pretend GitHub on this computer: nothing is
asked unless the user asks, and a download that can't be checked isn't used."""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import plistlib
import queue
import shutil
import subprocess
import sys
import threading
from collections import Counter
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from talkies import companion, ledger, outbound, update_flow, updater
from talkies.config import save_setting

TEAM = "ABCDE12345"
OLD, NEW = "0.1.0+400.g0a0a0a0a0", "0.1.0+412.g1b1b1b1b1"
DMG, DEB = f"Talkies-{NEW}-arm64.dmg", f"talkies_{NEW}_amd64.deb"


class Held:
    """A file the server sends half of, and the rest once it is let ``go``."""

    def __init__(self) -> None:
        self.half, self.go = threading.Event(), threading.Event()


class GitHub:
    """A release server: ``files`` by path, and every request it was sent."""

    def __init__(self) -> None:
        self.held: dict[str, Held] = {}
        self.files: dict[str, bytes] = {}
        self.redirects: dict[str, str] = {}
        self.status: dict[str, int] = {}
        self.requests: list[tuple[str, dict[str, str]]] = []
        github = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                github.requests.append((self.path, dict(self.headers)))
                path = self.path.split("?")[0]
                if path in github.redirects:
                    self.send_response(302)
                    self.send_header("Location", github.redirects[path])
                    self.end_headers()
                    return
                body = github.files.get(path)
                self.send_response(github.status.get(path, 200 if body is not None else 404))
                self.send_header("Content-Length", str(len(body or b"")))
                self.end_headers()
                body = body or b""
                if held := github.held.get(path):
                    self.wfile.write(body[: len(body) // 2])
                    self.wfile.flush()
                    held.half.set()
                    held.go.wait()
                    body = body[len(body) // 2 :]
                with contextlib.suppress(ConnectionError):  # whoever asked was killed
                    self.wfile.write(body)

            def log_message(self, *_args: object) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    @property
    def source(self) -> updater.Source:
        return updater.source({"TALKIES_UPDATE_API": f"{self.base}/releases"})

    def publish(self, *releases: dict) -> None:
        self.files["/releases"] = json.dumps(list(releases)).encode()

    def release(self, tag: str = "v0.1.1", files: dict[str, bytes] | None = None, **more) -> dict:
        """A release holding ``files``, with their checksums unless ``sums`` gives others."""

        files = {DMG: b"disk image", DEB: b"package"} if files is None else dict(files)
        sums = more.pop("sums", None)
        if sums is None:
            sums = "".join(f"{hashlib.sha256(v).hexdigest()}  {k}\n" for k, v in files.items())
        if sums:
            files[updater.CHECKSUMS] = sums.encode()
        assets = []
        for name, body in files.items():
            self.files[f"/{tag}/{name}"] = body
            assets.append(
                {
                    "name": name,
                    "size": len(body),
                    "state": "uploaded",
                    "digest": f"sha256:{hashlib.sha256(body).hexdigest()}",
                    "browser_download_url": f"{self.base}/{tag}/{name}",
                }
            )
        return {
            "tag_name": tag,
            "name": f"Talkies {tag}",
            "body": "Faster notes.\r\n",
            "html_url": f"{updater.RELEASES_PAGE}/tag/{tag}",
            "draft": False,
            "prerelease": False,
            "published_at": "2026-12-23T00:00:00Z",
            "assets": assets,
            **more,
        }


@pytest.fixture
def github() -> Iterator[GitHub]:
    server = GitHub()
    yield server
    for held in server.held.values():
        held.go.set()
    server.server.shutdown()
    server.server.server_close()


@pytest.fixture(autouse=True)
def own_folders(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.delenv("TALKIES_UPDATE_API", raising=False)


def deb(build: str = OLD) -> updater.Install:
    return updater.Install("deb", build)


def mac(app: Path | None = None, build: str = OLD) -> updater.Install:
    return updater.Install("app", build, app or Path("/nowhere/Talkies.app"))


# --- which is newer -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("candidate", "current", "newer"),
    [
        (NEW, OLD, True),
        (OLD, NEW, False),
        (OLD, OLD, False),
        ("0.2.0+1.gabc", "0.1.0+999.gabc", True),
        ("v0.10.0", "0.9.3", True),
        ("v1.0", "1.0.0+5.gabc", None),
        ("v0.1.0-preview.3", "0.1.0", None),  # a source install doesn't say which commit
        ("v0.1.0", "0.2.0+3.gabc", False),
        ("0.1.0+412.gabc.dirty20261223", "0.1.0+400.gabc", True),
        ("nightly", "0.1.0", None),
    ],
)
def test_builds_are_ordered_by_version_then_commit(candidate, current, newer) -> None:
    assert updater.is_newer(candidate, current) is newer


def test_the_newest_release_with_a_file_for_this_install_wins(github) -> None:
    older = github.release("v0.1.1", {f"talkies_{OLD}_amd64.deb": b"old"})
    newer = github.release("v0.1.2", {DEB: b"new"})
    preview = github.release("v0.3.0-preview.1", {"talkies_0.3.0+500.gc_amd64.deb": b"p"})
    preview["prerelease"] = True
    draft = {**github.release("v9.0.0"), "draft": True}
    listed = updater.parse_releases([older, draft, preview, {"tag_name": "demo"}, None, newer])
    assert [r.tag for r in listed] == ["v0.1.1", "v0.3.0-preview.1", "v0.1.2"]
    assert updater.newest(listed, "deb").tag == "v0.1.2"
    assert updater.newest(listed, "deb", previews=True).tag == "v0.3.0-preview.1"
    # Until there is a full release, previews are what there is.
    assert updater.newest([r for r in listed if r.preview], "deb").preview
    assert updater.newest([], "deb") is None


# --- what is sent, and to whom --------------------------------------------------------------------


def test_a_check_says_nothing_about_the_user_or_their_version(github) -> None:
    github.publish(github.release())
    found = updater.check(deb(), github.source)
    assert (found.state, found.build) == ("available", NEW)
    [(path, headers)] = github.requests
    assert path == "/releases"
    assert headers["User-Agent"] == "Talkies"
    assert set(headers) == {"Accept-Encoding", "Host", "User-Agent", "Accept", "Connection"}
    assert OLD not in json.dumps(headers)


def test_only_github_is_asked() -> None:
    real = updater.source({})
    assert real.api == "https://api.github.com/repos/hmishra2250/talkies/releases?per_page=30"
    assert real.allows("https://release-assets.githubusercontent.com/x")
    for wrong in (
        "http://github.com/x",
        "https://github.com.example.net/x",
        "https://evilgithubusercontent.com/x",
        "https://user@github.com/x",
        "file:///etc/passwd",
        "https://[broken",
    ):
        assert not real.allows(wrong), wrong
    # The test server is on this computer, or it isn't used at all.
    for wrong in ("https://updates.example.net/", "http://10.0.0.8/", "http://127.0.0.1.evil.net"):
        with pytest.raises(updater.UpdateError):
            updater.source({"TALKIES_UPDATE_API": wrong})


def test_a_redirect_elsewhere_is_refused(github) -> None:
    github.publish(github.release())
    github.redirects[f"/v0.1.1/{DEB}"] = "http://updates.example.net/talkies.deb"
    found = updater.check(deb(), github.source)
    with pytest.raises(updater.Refused, match="updates.example.net"):
        updater.download(found.release, deb(), github.source)
    assert list(updater.updates_dir().iterdir()) == []


@pytest.mark.parametrize(
    ("status", "says"), [(403, "limiting"), (429, "limiting"), (500, "answered 500")]
)
def test_an_answer_that_isnt_a_list_is_explained(github, status, says) -> None:
    github.publish()
    github.status["/releases"] = status
    with pytest.raises(updater.UpdateError, match=says):
        updater.check(deb(), github.source)


def test_no_network_and_nonsense_are_explained(github) -> None:
    github.files["/releases"] = b"<html>"
    with pytest.raises(updater.UpdateError, match="couldn’t be read"):
        updater.check(deb(), github.source)
    github.files["/releases"] = b'{"message": "hello"}'
    with pytest.raises(updater.UpdateError, match="wasn’t a list"):
        updater.check(deb(), github.source)
    nobody = updater.source({"TALKIES_UPDATE_API": "http://127.0.0.1:9/releases"})
    with pytest.raises(updater.UpdateError, match="Couldn’t reach GitHub"):
        updater.check(deb(), nobody)


# --- the download is checked ----------------------------------------------------------------------


def test_a_package_is_downloaded_and_checked(github) -> None:
    github.publish(github.release())
    found = updater.check(deb(), github.source)
    seen: list[int] = []
    file = updater.download(
        found.release, deb(), github.source, progress=lambda done, _total: seen.append(done)
    )
    assert file.read_bytes() == b"package" and file.name == DEB
    assert file.stat().st_mode & 0o777 == 0o600
    assert seen == [len(b"package")]
    assert updater.install_command("deb", file) == f"sudo apt install {file}"
    # Asked for again (Talkies restarted): the checked copy is used, not fetched twice.
    before = len(github.requests)
    assert updater.download(found.release, deb(), github.source) == file
    assert [path for path, _ in github.requests[before:]] == ["/v0.1.1/SHA256SUMS.txt"]


def _tampered(github: GitHub, how: str) -> dict:
    if how == "no checksums":
        return github.release(sums="")
    if how == "not listed":
        return github.release(sums=f"{'0' * 64}  something-else.deb\n")
    if how == "wrong checksum":
        return github.release(sums=f"{'0' * 64}  {DEB}\n")
    made = github.release()
    if how == "swapped file":  # as long as the real one
        github.files[f"/v0.1.1/{DEB}"] = b"PACKAGE"
        for asset in made["assets"]:
            asset.pop("digest")
    elif how == "longer file":
        github.files[f"/v0.1.1/{DEB}"] = b"package and more"
    elif how == "cut short":
        github.files[f"/v0.1.1/{DEB}"] = b"pack"
    elif how == "no size":
        for asset in made["assets"]:
            asset["size"] = 0
    return made


@pytest.mark.parametrize(
    ("how", "says"),
    [
        ("no checksums", "has no SHA256SUMS.txt"),
        ("not listed", "doesn’t list"),
        ("wrong checksum", "different checksums"),
        ("swapped file", "doesn’t match its checksum"),
        ("longer file", "isn’t the size"),
        ("cut short", "isn’t the size"),
        ("no size", "no usable size"),
    ],
)
def test_a_download_that_cant_be_checked_is_refused_and_removed(github, how, says) -> None:
    github.publish(_tampered(github, how))
    found = updater.check(deb(), github.source)
    with pytest.raises(updater.Refused, match=says):
        updater.download(found.release, deb(), github.source)
    folder = updater.updates_dir()
    assert not folder.exists() or list(folder.iterdir()) == []


def test_a_file_that_isnt_on_disk_as_it_was_sent_is_refused(github) -> None:
    github.publish(github.release())
    found = updater.check(deb(), github.source)

    def scribble(_done: int, _total: int) -> None:
        (part,) = updater.updates_dir().glob(".*.part")
        part.write_bytes(b"something longer than the package")

    with pytest.raises(updater.Refused, match="doesn’t match its checksum"):
        updater.download(found.release, deb(), github.source, progress=scribble)
    assert list(updater.updates_dir().iterdir()) == []


@pytest.mark.parametrize("instead", [b"another file", None])
def test_only_the_file_that_was_checked_gets_the_name(github, monkeypatch, instead) -> None:
    github.publish(github.release())
    found = updater.check(mac(), github.source, team=TEAM)
    monkeypatch.setattr(updater, "verify_app", lambda *_args: NEW)

    @contextlib.contextmanager
    def mounted(image: Path) -> Iterator[Path]:
        yield image.parent
        image.unlink()
        if instead:
            image.write_bytes(instead)

    monkeypatch.setattr(updater, "mounted", mounted)
    with pytest.raises(updater.UpdateError, match="moved or replaced"):
        updater.download(found.release, mac(), github.source, team=TEAM)
    assert list(updater.updates_dir().iterdir()) == []


@pytest.mark.skipif(sys.platform != "darwin", reason="hdiutil is macOS's")
def test_macos_opens_the_disk_image_while_the_download_is_still_held(
    github, tmp_path, monkeypatch
) -> None:
    """The other tests replace ``mounted``. The image is made as scripts/package-macos.sh does."""

    inside = tmp_path / "volume/Talkies.app"
    inside.mkdir(parents=True)
    (inside / "hello").write_text("from the image")
    image = tmp_path / DMG
    made = subprocess.run(
        ["/usr/bin/hdiutil", "create", "-quiet", "-volname", "Talkies test", "-srcfolder"]
        + [str(inside.parent), "-fs", "HFS+", "-format", "ULMO", str(image)],
        check=False,
    )
    if made.returncode != 0:
        pytest.skip("hdiutil couldn't make an image here")
    seen: list[str] = []
    monkeypatch.setattr(
        updater, "verify_app", lambda app, *_args: seen.append((app / "hello").read_text())
    )
    github.publish(github.release(files={DMG: image.read_bytes()}))
    found = updater.check(mac(), github.source, team=TEAM)
    file = updater.download(found.release, mac(), github.source, team=TEAM)
    assert seen == ["from the image"]
    assert list(file.parent.iterdir()) == [file] and file.read_bytes() == image.read_bytes()


def test_a_finished_file_stays_until_a_newer_one_is_in_its_place(github) -> None:
    """The user has been told where it is, and may be about to install it."""

    def offered(made: dict) -> updater.Release:
        github.publish(made)
        return updater.check(deb(), github.source).release

    first = updater.download(offered(github.release()), deb(), github.source)
    name = "talkies_0.1.0+420.g2c2c2c2c2_amd64.deb"
    later = {"tag": "v0.1.2", "files": {name: b"a newer package"}}

    with pytest.raises(updater.Refused, match="different checksums"):
        sums = f"{'0' * 64}  {name}\n"
        updater.download(offered(github.release(**later, sums=sums)), deb(), github.source)
    release = offered(github.release(**later))
    with pytest.raises(updater.UpdateError, match="stopped"):
        updater.download(release, deb(), github.source, stopped=lambda: True)
    github.files[f"/v0.1.2/{name}"] = b"another package"  # as long as the real one
    with pytest.raises(updater.Refused, match="doesn’t match its checksum"):
        updater.download(release, deb(), github.source)
    github.status[f"/v0.1.2/{name}"] = 500
    with pytest.raises(updater.UpdateError, match="answered 500"):
        updater.download(release, deb(), github.source)
    assert first.read_bytes() == b"package" and list(first.parent.iterdir()) == [first]

    github.status.clear()
    second = updater.download(offered(github.release(**later)), deb(), github.source)
    assert second.read_bytes() == b"a newer package" and list(second.parent.iterdir()) == [second]


@pytest.mark.parametrize("wrong", ["a file", "read-only", "its lock"])
def test_a_folder_it_cant_write_in_is_said_and_nothing_is_asked(github, wrong) -> None:
    if wrong != "a file" and os.geteuid() == 0:
        pytest.skip("root may write anywhere")
    github.publish(github.release())
    found = updater.check(deb(), github.source)
    asked, trips = len(github.requests), ledger.trips()
    folder = updater.updates_dir()
    locked = folder.with_name("updates.lock")
    if wrong == "a file":
        folder.write_text("not a folder")
    elif wrong == "read-only":
        folder.mkdir(mode=0o500)
    else:
        locked.touch(mode=0o400)
    with pytest.raises(updater.UpdateError, match="can’t write in .*/updates: "):
        updater.download(found.release, deb(), github.source)
    # Nothing left, so the record has no line that says something did, and then failed.
    assert (len(github.requests), ledger.trips()) == (asked, trips)


@pytest.mark.parametrize("how", ["no checksums", "checksums elsewhere", "package elsewhere"])
def test_what_is_refused_before_github_is_asked_isnt_in_the_record(github, how) -> None:
    made = _tampered(github, how)
    for asset in made["assets"]:
        if how == ("checksums" if asset["name"] == updater.CHECKSUMS else "package") + " elsewhere":
            asset["browser_download_url"] = "https://example.com/file"
    github.publish(made)
    found = updater.check(deb(), github.source)
    asked, trips = len(github.requests), ledger.trips()
    with pytest.raises(updater.Refused, match="has no SHA256SUMS.txt|example.com isn’t where"):
        updater.download(found.release, deb(), github.source)
    assert (len(github.requests), ledger.trips()) == (asked, trips)


def test_a_full_disk_is_said_before_the_download(github, monkeypatch) -> None:
    github.publish(github.release())
    found = updater.check(deb(), github.source)
    monkeypatch.setattr(
        updater.shutil, "disk_usage", lambda _path: shutil._ntuple_diskusage(10, 9, 1)
    )
    with pytest.raises(updater.UpdateError, match="isn’t room"):
        updater.download(found.release, deb(), github.source)
    assert f"/v0.1.1/{DEB}" not in [path for path, _ in github.requests]


# --- one download at a time, whoever asked --------------------------------------------------------

# `talkies update --yes`, as an installed package runs it.
TERMINAL = """
import argparse, sys
from talkies import update_flow, updater
updater.TIMEOUT = None  # the server holds the file for as long as the test takes
flags = argparse.Namespace(check=False, yes=True, previews=False, install=None)
sys.exit(update_flow.command(flags, install=updater.Install("deb", sys.argv[1])))
"""
ALREADY = "Talkies is already being downloaded"


@pytest.fixture
def terminal(github, monkeypatch) -> Iterator[Callable[[], subprocess.Popen]]:
    monkeypatch.setenv("TALKIES_UPDATE_API", github.source.api)
    started: list[subprocess.Popen] = []

    def start() -> subprocess.Popen:
        started.append(
            subprocess.Popen(
                [sys.executable, "-c", TERMINAL, OLD],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
        )
        return started[-1]

    yield start
    for process in started:
        process.kill()  # does nothing to one that has ended
        process.communicate()


@pytest.fixture
def held(github) -> Held:
    """The package of the one release there is, which arrives half and then waits."""

    github.publish(github.release())
    github.held[f"/v0.1.1/{DEB}"] = made = Held()
    return made


def _asked_for_the_package(github: GitHub) -> int:
    return [path for path, _ in github.requests].count(f"/v0.1.1/{DEB}")


def test_of_two_at_the_same_moment_one_downloads_and_the_other_is_told(
    github, terminal, held
) -> None:
    ended: queue.Queue[tuple[int, str, str]] = queue.Queue()

    def follow(process: subprocess.Popen) -> None:
        out, err = process.communicate()
        ended.put((process.returncode, out, err))

    for process in [terminal(), terminal()]:
        threading.Thread(target=follow, args=(process,), daemon=True).start()
    # The file is held, so whichever ends now is the one that was refused.
    code, out, err = ended.get(timeout=120)
    assert (code, err) == (1, f"talkies: {ALREADY}\n") and "Downloaded" not in out
    assert held.half.wait(120)
    (part,) = updater.updates_dir().iterdir()  # the other one's, as it was
    assert part.name.endswith(".part")
    held.go.set()
    code, out, err = ended.get(timeout=120)
    assert (code, err) == (0, "") and "checked against the release's checksum" in out
    (file,) = updater.updates_dir().iterdir()
    assert (file.name, file.read_bytes()) == (DEB, b"package")
    assert _asked_for_the_package(github) == 1
    # The refused one asked GitHub for nothing but the list, and the record says so.
    made: Counter[str] = Counter()  # its line is one of its own when the download began in between
    for trip in ledger.trips():
        assert trip["state"] == "done"
        made[trip["why"]] += trip["times"]
    assert made == {"update": 2, "update_download": 1}


def test_a_second_one_that_is_stopped_leaves_the_first_alone(
    github, service, terminal, held
) -> None:
    first = terminal()
    assert held.half.wait(120)
    (part,) = updater.updates_dir().iterdir()
    was = part.stat()
    window = service()
    _do(window, "update_check")
    _do(window, "update_download")
    assert (window.state, window.summary()["error"]) == ("available", ALREADY)
    _do(window, "update_cancel")
    assert os.path.samestat(part.stat(), was)
    held.go.set()
    out, err = first.communicate(timeout=120)
    assert (first.returncode, err) == (0, "") and "checked against" in out
    (file,) = updater.updates_dir().iterdir()
    assert (file.name, file.read_bytes()) == (DEB, b"package")
    # Now the window may, and finds it there, checked.
    _do(window, "update_download")
    assert window.state == "ready" and window.snapshot()["command"].endswith(DEB)
    assert _asked_for_the_package(github) == 1


def test_stop_still_stops_the_first_when_a_second_was_refused(
    github, service, terminal, held, monkeypatch
) -> None:
    monkeypatch.setattr(updater, "TIMEOUT", None)
    window = service()
    _do(window, "update_check")
    window.handle({"command": "update_download"})
    assert held.half.wait(120)
    second = terminal()
    assert second.communicate(timeout=120)[1] == f"talkies: {ALREADY}\n"
    window.handle({"command": "update_cancel"})
    held.go.set()
    window.wait(120)
    assert (window.state, window.summary()["error"]) == ("available", "")
    assert list(updater.updates_dir().iterdir()) == []
    third = terminal()
    assert "checked against" in third.communicate(timeout=120)[0] and third.returncode == 0


def test_what_a_killed_download_left_is_cleared_by_the_next(github, terminal, held) -> None:
    first = terminal()
    assert held.half.wait(120)
    first.kill()
    first.communicate(timeout=120)
    (part,) = updater.updates_dir().iterdir()
    assert part.name.endswith(".part")
    held.go.set()
    second = terminal()
    assert "checked against" in second.communicate(timeout=120)[0] and second.returncode == 0
    (file,) = updater.updates_dir().iterdir()
    assert (file.name, file.read_bytes()) == (DEB, b"package")


# --- the Mac app must be from the same developer --------------------------------------------------


def test_an_app_signed_ad_hoc_never_downloads_a_new_one(github) -> None:
    github.publish(github.release())
    found = updater.check(mac(), github.source, team=None)
    assert found.state == "available" and "Developer ID" in found.by_hand
    with pytest.raises(updater.Refused, match="Developer ID"):
        updater.download(found.release, mac(), github.source, team=None)
    assert [path for path, _ in github.requests] == ["/releases"]


def test_an_ad_hoc_build_in_the_release_is_not_offered_to_a_signed_app(github) -> None:
    github.publish(github.release(files={f"Talkies-{NEW}-arm64-adhoc.dmg": b"x", DEB: b"y"}))
    found = updater.check(mac(), github.source, team=TEAM)
    assert found.state == "available" and "no signed Mac app" in found.by_hand


def test_the_requirement_names_talkies_apple_and_the_team() -> None:
    wanted = updater.team_requirement(TEAM)
    assert 'identifier "dev.talkies.app" and anchor apple generic' in wanted
    assert f'certificate leaf[subject.OU] = "{TEAM}"' in wanted
    assert "1.2.840.113635.100.6.1.13" in wanted  # Developer ID Application
    for wrong in ("", "not set", 'X" or anchor apple or "'):
        with pytest.raises(updater.Refused):
            updater.team_requirement(wrong)


def _app(path: Path, build: str = NEW, says: str = "new") -> Path:
    (path / "Contents/MacOS").mkdir(parents=True)
    (path / "Contents/Info.plist").write_bytes(
        plistlib.dumps({"CFBundleIdentifier": "dev.talkies.app", "TalkiesBuild": build})
    )
    (path / "Contents/MacOS/Talkies").write_text(says)
    return path


def _signed(monkeypatch, verdict: bool = True) -> list[tuple]:
    asked: list[tuple] = []
    monkeypatch.setattr(
        updater,
        "_meets",
        lambda app, team, identifier, how: asked.append((team, identifier, how)) or verdict,
    )
    return asked


def test_another_developers_app_is_refused(tmp_path, monkeypatch) -> None:
    app = _app(tmp_path / "Talkies.app")
    _signed(monkeypatch, False)
    with pytest.raises(updater.Refused, match=f"isn’t signed by the developer.*{TEAM}"):
        updater.verify_app(app, TEAM, NEW)


def test_an_older_signed_app_passed_off_as_the_new_one_is_refused(tmp_path, monkeypatch) -> None:
    asked = _signed(monkeypatch)
    with pytest.raises(updater.Refused, match="not 0.1.0\\+412"):
        updater.verify_app(_app(tmp_path / "Talkies.app", OLD), TEAM, NEW)
    assert asked == [(TEAM, "dev.talkies.app", ("--deep", "--strict"))]
    with pytest.raises(updater.Refused, match="no Talkies.app"):
        updater.verify_app(tmp_path / "Nothing.app", TEAM, NEW)


@pytest.mark.skipif(sys.platform != "darwin", reason="codesign is macOS's")
def test_codesign_gives_an_ad_hoc_app_no_team(tmp_path) -> None:
    app = _app(tmp_path / "Talkies.app")
    shutil.copy("/usr/bin/true", app / "Contents/MacOS/Talkies")
    with (app / "Contents/Info.plist").open("wb") as handle:
        plistlib.dump(
            {
                "CFBundleIdentifier": "dev.talkies.app",
                "CFBundleExecutable": "Talkies",
                "TalkiesBuild": NEW,
            },
            handle,
        )
    subprocess.run(
        ["codesign", "--force", "--sign", "-", "--identifier", "dev.talkies.app", str(app)],
        check=True,
        capture_output=True,
    )
    assert updater.team_of(app) is None
    with pytest.raises(updater.Refused, match="isn’t signed by the developer"):
        updater.verify_app(app, TEAM, NEW)


# --- putting the new app in place -----------------------------------------------------------------


@pytest.fixture
def swap(tmp_path, monkeypatch):
    """An installed app, a "disk image" (a folder, copied by hand) and what the swap did."""

    app = _app(tmp_path / "Applications/Talkies.app", OLD, "old")
    volume = tmp_path / "volume"
    _app(volume / "Talkies.app")
    image = tmp_path / DMG
    image.write_bytes(b"disk image")
    _signed(monkeypatch)

    class Mounted:
        def __enter__(self) -> Path:
            return volume

        def __exit__(self, *_args) -> None:
            pass

    monkeypatch.setattr(updater, "mounted", lambda _image: Mounted())

    def run(command, timeout=300):
        assert command[0] == "/usr/bin/ditto"
        shutil.copytree(command[1], command[2])
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(updater, "_run", run)
    opened: list[str] = []
    closed: list[str] = []  # the Talkies window, a process of its own

    def go(outcome: str = "quit", current: str = OLD) -> str:
        return updater.install_app(
            image,
            app,
            TEAM,
            current=current,
            quit_app=lambda: outcome,
            quit_window=lambda: closed.append(outcome) or "quit",
            launch=lambda path: opened.append((path / "Contents/MacOS/Talkies").read_text()),
        )

    go.app, go.image, go.opened, go.closed = app, image, opened, closed
    return go


def test_the_new_app_takes_the_old_ones_place_and_opens(swap) -> None:
    assert swap() == NEW
    assert swap.opened == ["new"] and swap.closed == ["quit"]
    assert [item.name for item in swap.app.parent.iterdir()] == ["Talkies.app"]
    assert not swap.image.exists()


@pytest.mark.parametrize(("outcome", "says"), [("busy", "is busy"), ("stuck", "didn’t quit")])
def test_a_busy_talkies_is_left_as_it_is(swap, outcome, says) -> None:
    with pytest.raises(updater.UpdateError, match=says):
        swap(outcome)
    assert (swap.app / "Contents/MacOS/Talkies").read_text() == "old"
    assert [item.name for item in swap.app.parent.iterdir()] == ["Talkies.app"]
    assert swap.opened == [] and swap.closed == []
    assert swap.image.exists()  # to try again with


def test_an_older_app_is_never_put_in(swap) -> None:
    with pytest.raises(updater.Refused, match="isn’t newer"):
        swap(current="0.1.0+413.gffff")
    assert (swap.app / "Contents/MacOS/Talkies").read_text() == "old"


def test_the_old_app_comes_back_when_the_new_one_wont_go_in(swap, monkeypatch) -> None:
    rename = Path.rename

    def refuse(self: Path, target: Path) -> Path:
        if self.name.startswith(".Talkies-new-"):
            raise OSError("no")
        return rename(self, target)

    monkeypatch.setattr(Path, "rename", refuse)
    with pytest.raises(updater.UpdateError, match="couldn’t be put in place"):
        swap()
    assert swap.opened == ["old"]
    assert [item.name for item in swap.app.parent.iterdir()] == ["Talkies.app"]


# --- how this Talkies was installed ---------------------------------------------------------------


def test_each_kind_of_install_is_told_apart(tmp_path, monkeypatch) -> None:
    here = tmp_path / "checkout/src/talkies/updater.py"
    assert updater.this_install(tmp_path, here).kind == "other"
    checkout = tmp_path / "checkout"
    (checkout / ".git").mkdir(parents=True)
    (checkout / "pyproject.toml").write_text("")
    found = updater.this_install(tmp_path, here)
    assert (found.kind, found.path) == ("source", checkout)
    assert found.command == f"git -C {checkout} pull && uv sync"

    def receipt(requirement: str) -> str:
        (tmp_path / "uv-receipt.toml").write_text(f"[tool]\nrequirements = [{requirement}]\n")
        install = updater.this_install(tmp_path, here)
        assert install.kind == "uv"
        return install.command

    assert receipt(f'{{ name = "talkies-local", directory = "{checkout}" }}') == (
        f"cd {checkout} && git pull && ./install.sh"
    )
    assert receipt('{ name = "talkies-local", git = "https://example.invalid/t" }') == (
        "uv tool upgrade talkies-local && talkies install"
    )
    # A downloaded wheel, or a folder that is gone: nothing to pull from.
    assert receipt('{ name = "talkies-local", path = "/tmp/talkies.whl" }') == ""
    assert receipt('{ name = "talkies-local", directory = "/nowhere" }') == ""

    monkeypatch.setattr(updater.package, "info", lambda: {"version": NEW})
    assert updater.this_install(tmp_path, here).kind == "deb"
    monkeypatch.setattr(updater.macos_bundle, "running_bundle", lambda: tmp_path / "Talkies.app")
    assert updater.this_install(tmp_path, here).kind == "app"


# --- the service's side ---------------------------------------------------------------------------


class Clock:
    def __init__(self) -> None:
        self.now = 1_800_000_000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def service(github, monkeypatch):
    monkeypatch.setenv("TALKIES_UPDATE_API", github.source.api)
    clock, told, on = Clock(), [], {"value": False}

    def make(install: updater.Install | None = None) -> update_flow.Updates:
        made = update_flow.Updates(
            lambda: on["value"],
            lambda title, body: told.append(title),
            install=lambda: install or deb(),
            now=clock,
        )
        made.clock, made.told, made.on = clock, told, on
        return made

    return make


def _do(updates: update_flow.Updates, command: str, **more) -> dict:
    answer = updates.handle({"command": command, **more})
    updates.wait()
    return answer


def test_nothing_is_asked_until_the_user_asks(github, service) -> None:
    updates = service()
    assert updates.check_if_due() is False
    updates.clock.now += 30 * update_flow.DAY
    assert updates.check_if_due() is False
    _do(updates, "update_status")
    assert updates.summary()["state"] == "idle"
    assert github.requests == []


def test_the_daily_check_is_once_a_day_and_tells_once(github, service) -> None:
    github.publish(github.release())
    updates = service()
    updates.on["value"] = True
    assert updates.check_if_due() is True
    updates.wait()
    assert updates.summary()["state"] == "available"
    assert updates.told == ["Talkies v0.1.1 is out"]
    assert updates.check_if_due() is False
    # Talkies restarted within the day: not due yet, and nothing was downloaded.
    updates.clock.now += update_flow.DAY - 60
    assert service().check_if_due() is False
    updates.clock.now += 120
    again = service()
    assert again.check_if_due() is True
    again.wait()
    assert len(updates.told) == 1
    assert [path for path, _ in github.requests] == ["/releases", "/releases"]


def test_a_daily_check_without_a_network_says_nothing_and_waits_a_day(github, service) -> None:
    github.publish()
    github.status["/releases"] = 500
    updates = service()
    updates.on["value"] = True
    assert updates.check_if_due() is True
    updates.wait()
    assert updates.summary()["state"] == "idle" and updates.summary()["error"] == ""
    assert updates.told == [] and updates.check_if_due() is False


def test_the_window_checks_downloads_and_gets_the_command(github, service) -> None:
    github.publish(github.release())
    updates = service()
    answer = _do(updates, "update_check", source="menu")
    assert answer["started"] and answer["update"]["state"] == "checking"
    shown = updates.snapshot()
    assert shown["state"] == "available" and shown["shown_at"] == updates.clock.now
    assert shown["release"]["notes"] == "Faster notes."
    assert shown["release"]["size"] == len(b"package") and shown["command"] == ""
    assert "notes" not in updates.summary()
    assert _do(updates, "update_install")["started"] is False  # nothing downloaded yet
    # The menu says "Update Available…" now: choosing it shows this, and asks nothing again.
    updates.clock.now += 60
    assert _do(updates, "update_check", source="menu")["started"] is False
    assert updates.summary()["shown_at"] == updates.clock.now
    assert [path for path, _ in github.requests] == ["/releases"]
    assert _do(updates, "update_download")["started"] is True
    ready = updates.snapshot()
    assert ready["state"] == "ready" and ready["percent"] == 100
    assert ready["command"].startswith("sudo apt install ") and ready["command"].endswith(DEB)
    # A package is the administrator's to install, never Talkies'.
    _do(updates, "update_install")
    assert updates.state == "ready" and "command" in updates.snapshot()["error"]


def test_what_github_was_asked_is_in_the_record_of_what_left(github, service) -> None:
    data = b"the package"
    name = f"talkies_{NEW}_amd64.deb"
    github.publish(github.release(files={name: data}))
    updates = service()
    _do(updates, "update_check")
    _do(updates, "update_check")
    _do(updates, "update_download")
    assert updates.summary()["state"] == "ready", updates.summary()
    made = [(t["kind"], t["why"], t["state"], t["times"]) for t in ledger.trips()]
    # A look is one row a day, counted; a download is one row, its checksums included.
    assert made == [("fetched", "update_download", "done", 1), ("fetched", "update", "done", 2)]


def test_never_send_anything_stops_updates_and_says_so(github, service) -> None:
    github.publish(github.release(files={f"talkies_{NEW}_amd64.deb": b"the package"}))
    updates = service()
    _do(updates, "update_check")
    asked = len(github.requests)
    save_setting("behavior", "never_send", True)
    _do(updates, "update_download")
    assert updates.summary()["state"] == "available"
    assert "GitHub wasn’t asked: “Never send anything” is on" in updates.summary()["error"]
    assert list(updater.updates_dir().parent.glob("updates*")) == []  # not a folder, nor a lock
    _do(updates, "update_check")
    assert updates.summary()["state"] == "failed" and "is on" in updates.summary()["error"]
    # The daily check doesn't try, so the record doesn't fill with what was stopped.
    stopped = [trip["times"] for trip in ledger.trips()]
    updates.on["value"] = True
    updates.clock.now += 2 * update_flow.DAY
    assert updates.check_if_due() is False
    assert [trip["times"] for trip in ledger.trips()] == stopped
    assert len(github.requests) == asked


def test_the_release_page_is_opened_by_the_service_and_written_down(
    github, service, monkeypatch
) -> None:
    opened: list[str] = []
    monkeypatch.setattr(companion, "open_target", opened.append)
    github.publish(github.release(files={f"talkies_{NEW}_amd64.deb": b"the package"}))
    updates = service()
    _do(updates, "update_check")
    assert _do(updates, "update_page")["ok"] is True
    assert opened == [updates.snapshot()["release"]["page"]]
    assert opened[0].startswith(updater.RELEASES_PAGE)
    trip = ledger.trips()[0]
    assert (trip["kind"], trip["who"], trip["why"]) == (outbound.OPENED, "GitHub", "update_page")
    save_setting("behavior", "never_send", True)
    answer = _do(updates, "update_page")
    assert answer["ok"] is False and "Not opened" in answer["error"] and len(opened) == 1


def test_a_refused_download_says_why_and_can_be_tried_again(github, service) -> None:
    github.publish(_tampered(github, "wrong checksum"))
    updates = service()
    _do(updates, "update_check")
    _do(updates, "update_download")
    assert updates.state == "available" and "different checksums" in updates.summary()["error"]
    github.publish(github.release())
    _do(updates, "update_check")
    _do(updates, "update_download")
    assert updates.state == "ready" and updates.summary()["error"] == ""


def test_a_failed_check_is_shown_when_the_user_asked(github, service) -> None:
    github.publish()
    github.status["/releases"] = 500
    updates = service()
    _do(updates, "update_check")
    assert updates.state == "failed" and "answered 500" in updates.summary()["error"]


def test_an_install_that_doesnt_finish_leaves_the_download_ready(service, monkeypatch) -> None:
    updates = service(mac())
    updates.state, updates._file = "ready", Path("/nowhere") / DMG
    ran: list[list[str]] = []

    def run(command, **options):
        ran.append(command)
        assert options["start_new_session"]  # it outlives the Talkies it replaces
        options["stdout"].write(b"talkies: Talkies is busy. Try again soon\n")
        return subprocess.CompletedProcess(command, 1)

    monkeypatch.setattr(update_flow.subprocess, "run", run)
    Path(os.environ["XDG_STATE_HOME"], "talkies").mkdir(parents=True)
    _do(updates, "update_install")
    assert updates.state == "ready"
    assert updates.summary()["error"] == "Talkies is busy. Try again soon"
    assert ran[0][-3:] == ["update", "--install", f"/nowhere/{DMG}"]


# --- talkies update -------------------------------------------------------------------------------


def _command(
    install: updater.Install, *, answers: tuple[bool, ...] = (), image: Path | None = None, **flags
) -> int:
    given = iter(answers)
    args = argparse.Namespace(
        **{"check": False, "yes": False, "previews": False, "install": image, **flags}
    )
    return update_flow.command(args, install=install, ask=lambda _question: next(given, False))


def test_the_command_asks_before_it_downloads(github, monkeypatch, capsys) -> None:
    monkeypatch.setenv("TALKIES_UPDATE_API", github.source.api)
    github.publish(github.release())
    assert _command(deb()) == 0
    said = capsys.readouterr().out
    assert "Talkies v0.1.1 is out" in said and "Faster notes." in said
    assert "Nothing was downloaded" in said
    assert [path for path, _ in github.requests] == ["/releases"]
    assert _command(deb(), answers=(True,)) == 0
    assert "sudo apt install" in capsys.readouterr().out
    assert _command(deb(NEW)) == 0
    assert "up to date" in capsys.readouterr().out


def test_a_source_install_is_told_the_command_and_downloads_nothing(
    github, monkeypatch, capsys
) -> None:
    monkeypatch.setenv("TALKIES_UPDATE_API", github.source.api)
    github.publish(github.release("v0.1.0"))
    install = updater.Install("uv", "0.1.0", command="uv tool upgrade talkies-local")
    assert _command(install, yes=True) == 0
    said = capsys.readouterr().out
    assert "To update this install, run:\n  uv tool upgrade talkies-local" in said
    assert len(github.requests) == 1


def test_the_command_refuses_what_it_cant_check(github, monkeypatch, capsys) -> None:
    monkeypatch.setenv("TALKIES_UPDATE_API", github.source.api)
    monkeypatch.setattr(updater, "team_of", lambda _app: None)
    github.publish(github.release())
    assert _command(mac(), yes=True) == 1
    assert "Developer ID" in capsys.readouterr().err
    assert _command(mac(), image=Path("x.dmg")) == 1
    assert "no Apple team" in capsys.readouterr().err
    assert _command(deb(), image=Path("x.dmg")) == 1


def test_release_notes_cant_drive_the_terminal() -> None:
    assert update_flow.plain("a\x1b[2J\x07b\r\nनमस्ते\u009b2J") == "a[2Jb\nनमस्ते2J"
