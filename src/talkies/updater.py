"""Updates: is there a newer Talkies, what changed, and a download that is checked before use.

Nothing here runs by itself. A check happens when the user asks for one (``talkies update``, the
menu's Check for Updates, Settings), or once a day if they turned on behavior.check_for_updates,
which is off by default. A check is one HTTPS request for the public list of releases on GitHub,
with nothing in it about the user, this computer or the version it has: which release is newer is
worked out here. GitHub sees the network address the request comes from, as any website does.

What can be done with a newer release depends on how this Talkies was installed (``Install``):

- the Mac app from the disk image: downloaded, checked, and swapped in when the user says so;
- the Ubuntu package: downloaded, checked, and the one ``apt`` command to install it shown (it
  needs the administrator's password, which Talkies never asks for);
- ``uv tool`` and source installs: the command that updates them, and no download.

A download is used only if it can be checked, and refused with the reason otherwise:

- its SHA-256 must be the one in the release's SHA256SUMS.txt, and the one GitHub reports for the
  file where it reports one. That catches a damaged or swapped file, not a hijacked release;
- on a Mac, the app inside must also be signed with a Developer ID by the same Apple team as the
  app that is running (``team_requirement``), which a hijacked release couldn't do. An app signed
  ad hoc has no team, so nothing can be checked against it, and it doesn't update itself.

One download runs at a time on this account, whichever Talkies was asked for it: another, in the
window or a terminal, is refused while it lasts (``_only_download``).

``TALKIES_UPDATE_API`` points all this at a test server, on this computer only (``source``).
"""

from __future__ import annotations

import contextlib
import errno
import hashlib
import json
import os
import plistlib
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import tomllib
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from http.client import HTTPException
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from . import build, macos_bundle, outbound, package
from .config import locked_file, state_dir

REPOSITORY = "hmishra2250/talkies"
RELEASES_PAGE = f"https://github.com/{REPOSITORY}/releases"
CHECKSUMS = "SHA256SUMS.txt"
MAX_LIST_BYTES = 8_000_000
MAX_CHECKSUM_BYTES = 200_000
MAX_DOWNLOAD_BYTES = 2_000_000_000
MAX_NOTES = 20_000
TIMEOUT = 20.0
# What an update writes beside the app while it swaps it, besides the download itself.
SPARE_BYTES = 200_000_000


class UpdateError(RuntimeError):
    """Something went wrong, in words for the user (no network, a full disk, a busy Talkies)."""


class Refused(UpdateError):
    """The download can't be shown to be Talkies', so it isn't used."""


# --- where releases come from ---------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Source:
    """The list of releases, and the only hosts it and its files may be fetched from."""

    api: str = f"https://api.github.com/repos/{REPOSITORY}/releases?per_page=30"
    hosts: tuple[str, ...] = ("api.github.com", "github.com", ".githubusercontent.com")
    scheme: str = "https"
    name: str = "GitHub"  # in the record of what left this computer

    def allows(self, url: str) -> bool:
        try:
            parts = urlsplit(url)
            host = (parts.hostname or "").lower()
        except ValueError:
            return False
        if parts.scheme != self.scheme or parts.username or parts.password:
            return False
        return any(host.endswith(h) if h.startswith(".") else host == h for h in self.hosts)


def source(environ: dict[str, str] | None = None) -> Source:
    """GitHub; or the server TALKIES_UPDATE_API names, to try updates out, which must be on this
    computer: an environment variable is no way to choose where programs come from."""

    address = (os.environ if environ is None else environ).get("TALKIES_UPDATE_API", "").strip()
    if not address:
        return Source()
    local = Source(address, ("127.0.0.1", "localhost"), "http", "a test server")
    if not local.allows(address):
        raise UpdateError("TALKIES_UPDATE_API is for a test server at http://127.0.0.1 only")
    return local


class _Redirects(urllib.request.HTTPRedirectHandler):
    def __init__(self, where: Source) -> None:
        self.where = where

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        if not self.where.allows(newurl):
            host = urlsplit(newurl).hostname or "nowhere"
            raise Refused(f"The download was redirected to {host}, which isn’t GitHub")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


@contextlib.contextmanager
def _not_asked() -> Iterator[None]:
    """Says so when GitHub isn't asked, and why."""

    try:
        yield
    except outbound.NotRecorded as exc:
        raise UpdateError(str(exc)) from None
    except outbound.Blocked:
        raise UpdateError(f"GitHub wasn’t asked: {outbound.switch()}") from None


def _trip(where: Source, why: str) -> outbound.Trip:
    """``why``: "update" for a look (a row a day in the record of what left this computer,
    counted), "update_download" for a download."""

    return outbound.Trip(outbound.FETCHED, where.name, why, daily=why == "update")


@contextlib.contextmanager
def _asking(where: Source, why: str) -> Iterator[None]:
    """Around whatever GitHub is asked for one purpose: it is written in the record of what left
    this computer, or, with "Never send anything" on, doesn't happen (outbound.py)."""

    with _not_asked(), outbound.leave(_trip(where, why)):
        yield


def _must_allow(where: Source, url: str) -> None:
    if not where.allows(url):
        raise Refused(f"{urlsplit(url).hostname or 'That address'} isn’t where Talkies’ files are")


@contextlib.contextmanager
def _fetching(url: str, where: Source, accept: str = "application/octet-stream") -> Iterator[Any]:
    _must_allow(where, url)
    # "Talkies" and nothing else: no version, system or identifier. GitHub refuses a request
    # with no User-Agent at all.
    request = urllib.request.Request(url, headers={"User-Agent": "Talkies", "Accept": accept})
    try:
        with outbound.urlopen(request, timeout=TIMEOUT, handlers=(_Redirects(where),)) as response:
            yield response
    except urllib.error.HTTPError as exc:
        if exc.code in {403, 429}:
            raise UpdateError(
                "GitHub is limiting requests from this network. Try again in an hour"
            ) from None
        raise UpdateError(f"GitHub answered {exc.code} {exc.reason}") from None
    except (urllib.error.URLError, OSError, HTTPException) as exc:
        reason = getattr(exc, "reason", None) or exc
        raise UpdateError(f"Couldn’t reach GitHub: {reason}") from None


def _read(url: str, where: Source, limit: int, accept: str) -> bytes:
    with _fetching(url, where, accept) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise UpdateError("GitHub’s answer was larger than expected")
    return data


# --- versions -------------------------------------------------------------------------------------

_VERSION = re.compile(r"v?(\d+(?:\.\d+)*)(?:\+(\d+)(?![0-9A-Za-z]))?")


def version_key(text: str) -> tuple[tuple[int, ...], int | None] | None:
    """A build's place in order: its version, then the number of commits it was built from
    (scripts/build-id.sh: "0.1.0+412.g1a2b3c4d5" is ((0, 1), 412)). A tag or a source install has
    no count. None for text that isn't a version."""

    found = _VERSION.match(text.strip())
    if not found:
        return None
    parts = [int(part) for part in found[1].split(".")]
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()
    return tuple(parts), int(found[2]) if found[2] else None


def is_newer(candidate: str, current: str) -> bool | None:
    """Whether ``candidate`` was built after ``current``; None when they are the same version and
    one of them doesn't say which commit it is."""

    theirs, ours = version_key(candidate), version_key(current)
    if theirs is None or ours is None:
        return None
    if theirs[0] != ours[0]:
        return theirs[0] > ours[0]
    if theirs[1] is None or ours[1] is None:
        return None
    return theirs[1] > ours[1]


# --- how this Talkies was installed -------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Install:
    """``kind``: "app" (Talkies.app from the disk image), "deb", "uv", "source" or "other"."""

    kind: str
    build: str
    path: Path | None = None  # the app, or the checkout
    command: str = ""  # what updates it by hand, for the kinds Talkies doesn't download for


# The files a release has for each kind, by scripts/package-*.sh's names. An app signed ad hoc is
# labelled so, and is never downloaded here: there is nothing to check it against.
ASSETS = {
    "app": re.compile(r"Talkies-(\d[0-9A-Za-z.+]*)-arm64\.dmg"),
    "deb": re.compile(r"talkies_(\d[0-9A-Za-z.+~]*)_amd64\.deb"),
}


def this_install(prefix: str | Path | None = None, here: Path | None = None) -> Install:
    current = build()
    app = macos_bundle.running_bundle()
    if app is not None:
        return Install("app", current, app)
    if package.info():
        return Install("deb", current)
    receipt = Path(prefix or sys.prefix) / "uv-receipt.toml"
    if receipt.is_file():
        return Install("uv", current, command=_uv_command(receipt))
    checkout = (here or Path(__file__)).resolve().parents[2]
    if (checkout / "pyproject.toml").is_file() and (checkout / ".git").exists():
        return Install(
            "source", current, checkout, f"git -C {shlex.quote(str(checkout))} pull && uv sync"
        )
    return Install("other", current)


def _uv_command(receipt: Path) -> str:
    """What updates a ``uv tool`` install, from where uv says it was installed: its folder's own
    install script (which also updates the service or the app), or uv for one from a git address.
    Empty for one from a downloaded file, which has nothing to pull from."""

    try:
        wanted = tomllib.loads(receipt.read_text("utf-8"))["tool"]["requirements"]
        ours = next(item for item in wanted if item.get("name") == "talkies-local")
    except (OSError, ValueError, KeyError, TypeError, AttributeError, StopIteration):
        return ""
    folder = ours.get("directory") or ours.get("editable")
    if folder and (Path(str(folder)) / ".git").exists():
        return f"cd {shlex.quote(str(folder))} && git pull && ./install.sh"
    if ours.get("git"):
        return "uv tool upgrade talkies-local && talkies install"
    return ""


# --- releases -------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Asset:
    name: str
    url: str
    size: int
    sha256: str = ""  # as GitHub reports it; "" where it doesn't


@dataclass(frozen=True, slots=True)
class Release:
    tag: str
    name: str
    notes: str
    page: str
    preview: bool
    published: str
    assets: tuple[Asset, ...] = ()

    def asset_for(self, kind: str) -> tuple[Asset, str] | None:
        """The file for this kind of install, and the build it holds."""

        pattern = ASSETS.get(kind)
        for asset in self.assets if pattern else ():
            if found := pattern.fullmatch(asset.name):
                return asset, found[1]
        return None

    def build_for(self, kind: str) -> str:
        """The build an install of ``kind`` would get: its file's; else any file's that names
        one; else the tag, which names only a version."""

        for each in (kind, *ASSETS):
            if held := self.asset_for(each):
                return held[1]
        return self.tag


def parse_releases(data: object) -> list[Release]:
    """GitHub's list, without the drafts, the entries that aren't versions, and anything
    malformed."""

    if not isinstance(data, list):
        raise UpdateError("GitHub’s answer wasn’t a list of releases")
    releases = []
    for entry in data:
        if not isinstance(entry, dict) or entry.get("draft"):
            continue
        tag = str(entry.get("tag_name") or "")
        if version_key(tag) is None:
            continue
        assets = []
        for item in entry.get("assets") or ():
            if not isinstance(item, dict) or item.get("state", "uploaded") != "uploaded":
                continue
            digest = str(item.get("digest") or "")
            size = item.get("size")
            assets.append(
                Asset(
                    str(item.get("name") or ""),
                    str(item.get("browser_download_url") or ""),
                    size if isinstance(size, int) and size > 0 else 0,
                    digest.removeprefix("sha256:").lower() if digest.startswith("sha256:") else "",
                )
            )
        page = str(entry.get("html_url") or "")
        releases.append(
            Release(
                tag=tag,
                name=" ".join(str(entry.get("name") or tag).split())[:200],
                notes=str(entry.get("body") or "").replace("\r\n", "\n").strip()[:MAX_NOTES],
                page=page if page.startswith(RELEASES_PAGE) else RELEASES_PAGE,
                preview=bool(entry.get("prerelease")),
                published=str(entry.get("published_at") or ""),
                assets=tuple(assets),
            )
        )
    return releases


def newest(releases: Iterable[Release], kind: str, *, previews: bool = False) -> Release | None:
    """The newest release for this kind of install. Previews count when asked for, and while
    there is no full release yet."""

    listed = list(releases)
    wanted = listed if previews else [r for r in listed if not r.preview] or listed

    def order(release: Release) -> tuple[tuple[int, ...], int, str]:
        parts, number = version_key(release.build_for(kind)) or ((), None)
        return parts, number or 0, release.published

    return max(wanted, key=order, default=None)


@dataclass(frozen=True, slots=True)
class Found:
    """What a check came to. ``state``: "current"; "available"; "unknown" (the same version, but
    this install doesn't say which commit it is); or "none" (nothing released yet)."""

    state: str
    release: Release | None = None
    build: str = ""
    # Why Talkies can't fetch it itself, for an app or package install; "" when it can.
    by_hand: str = ""


def check(
    install: Install, where: Source, *, previews: bool = False, team: str | None = None
) -> Found:
    """Ask for the list of releases and compare. ``team``: the running app's Apple team."""

    with _asking(where, "update"):
        raw = _read(where.api, where, MAX_LIST_BYTES, "application/vnd.github+json")
    try:
        listed = json.loads(raw)
    except ValueError:
        raise UpdateError("GitHub’s answer couldn’t be read") from None
    release = newest(parse_releases(listed), install.kind, previews=previews)
    if release is None:
        return Found("none")
    offered = release.build_for(install.kind)
    newer = is_newer(offered, install.build)
    if not newer:
        return Found("unknown" if newer is None else "current", release, offered)
    return Found("available", release, offered, _by_hand(install, release, team))


def _by_hand(install: Install, release: Release, team: str | None) -> str:
    if install.kind not in ASSETS:
        return ""
    if install.kind == "app" and not team:
        return (
            "This copy of Talkies isn’t signed with an Apple Developer ID, so Talkies can’t check "
            "that a new one comes from the same developer. Download it from the release’s page"
        )
    if release.asset_for(install.kind) is None:
        what = "signed Mac app" if install.kind == "app" else "Ubuntu package"
        return f"This release has no {what} to download"
    return ""


# --- the download ---------------------------------------------------------------------------------


def updates_dir() -> Path:
    return state_dir() / "updates"


def parse_checksums(text: str) -> dict[str, str]:
    """``shasum -a 256``'s lines: file name to digest."""

    sums: dict[str, str] = {}
    for line in text.splitlines():
        found = re.fullmatch(r"([0-9a-fA-F]{64}) [ *](?:\./)?(.+)", line.strip())
        if found:
            sums[found[2]] = found[1].lower()
    return sums


def _checksums_of(release: Release) -> Asset:
    listed = next((item for item in release.assets if item.name == CHECKSUMS), None)
    if listed is None:
        raise Refused(f"This release has no {CHECKSUMS}, so a download couldn’t be checked")
    return listed


def expected_checksum(release: Release, asset: Asset, where: Source) -> str:
    """The SHA-256 the release gives for the file, or Refused: without one, or with GitHub and
    the release disagreeing, there is nothing to check the download against."""

    text = _read(_checksums_of(release).url, where, MAX_CHECKSUM_BYTES, "application/octet-stream")
    wanted = parse_checksums(text.decode("utf-8", errors="replace")).get(asset.name)
    if wanted is None:
        raise Refused(f"{CHECKSUMS} doesn’t list {asset.name}, so a download couldn’t be checked")
    if asset.sha256 and asset.sha256 != wanted:
        raise Refused(f"GitHub and {CHECKSUMS} give different checksums for {asset.name}")
    return wanted


def download(
    release: Release,
    install: Install,
    where: Source,
    *,
    team: str | None = None,
    folder: Path | None = None,
    progress: Callable[[int, int], None] = lambda done, total: None,
    stopped: Callable[[], bool] = lambda: False,
) -> Path:
    """The release's file for this install, fetched and checked. Nothing is left behind when it
    isn't what it should be, and a file fetched before stays until this one is in its place."""

    held = release.asset_for(install.kind)
    reason = _by_hand(install, release, team)
    if held is None or reason:
        raise Refused(reason or "This release has nothing to download for this install")
    asset, offered = held
    if not 0 < asset.size <= MAX_DOWNLOAD_BYTES:
        raise Refused(f"GitHub gives no usable size for {asset.name}")

    def verify(image: Path) -> None:
        if install.kind == "app":
            with mounted(image) as volume:
                verify_app(volume / "Talkies.app", str(team), offered)

    folder = folder or updates_dir()
    with _not_asked():  # before the lock: with "Never send anything" on, nothing is even made
        outbound.check(_trip(where, "update_download"))
    # Whatever can fail before GitHub is asked for anything does so outside the trip: the record
    # would say that something left, and then failed.
    for each in (_checksums_of(release), asset):
        _must_allow(where, each.url)
    with _only_download(folder), _asking(where, "update_download"):
        return _fetch(release, asset, where, folder, verify, progress, stopped)


@contextlib.contextmanager
def _only_download(folder: Path) -> Iterator[None]:
    """Held from before anything in ``folder`` is cleared until the new file has its name, by one
    download at a time: the window's or a terminal's. Another is refused at once and touches
    nothing. What a Talkies that was killed left there is cleared first. The lock goes with the
    process that holds it, however that ends, and its file is beside the folder, so emptying the
    folder by hand doesn't let a second one in."""

    with contextlib.ExitStack() as held:
        try:
            held.enter_context(locked_file(folder, wait=False))
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            for left in folder.glob(".*.part"):
                left.unlink(missing_ok=True)
            if not os.access(folder, os.W_OK | os.X_OK):
                raise PermissionError(errno.EACCES, os.strerror(errno.EACCES))
        except BlockingIOError:
            raise UpdateError("Talkies is already being downloaded") from None
        except OSError as exc:
            raise UpdateError(f"Talkies can’t write in {folder}: {exc.strerror or exc}") from None
        yield


def _fetch(
    release: Release,
    asset: Asset,
    where: Source,
    folder: Path,
    verify: Callable[[Path], None],
    progress: Callable[[int, int], None],
    stopped: Callable[[], bool],
) -> Path:
    wanted = expected_checksum(release, asset, where)
    final = folder / asset.name
    if final.is_file() and not final.is_symlink() and _sha256(final) == wanted:
        return final  # fetched and checked before (Talkies restarted since)
    if shutil.disk_usage(folder).free < asset.size + SPARE_BYTES:
        raise UpdateError(f"There isn’t room for the download ({size_label(asset.size)})")
    # A name nobody else has, for a file only the user can read.
    descriptor, name = tempfile.mkstemp(prefix=f".{asset.name}.", suffix=".part", dir=folder)
    part, done = Path(name), 0
    try:
        with os.fdopen(descriptor, "w+b") as handle:
            with _fetching(asset.url, where) as response:
                while chunk := response.read(1 << 18):
                    if stopped():
                        raise UpdateError("The download was stopped")
                    done += len(chunk)
                    if done > asset.size:
                        break
                    handle.write(chunk)
                    progress(done, asset.size)
                handle.flush()
            if done != asset.size:
                raise Refused(f"The download isn’t the size GitHub gives for {asset.name}")
            # What is checked is the file, read back, not what was meant to be written to it; and
            # it stays open until it has its name, so that the name goes to that very file.
            handle.seek(0)
            if hashlib.file_digest(handle, "sha256").hexdigest() != wanted:
                raise Refused(f"The download doesn’t match its checksum in {CHECKSUMS}")
            verify(part)
            if not _names(part, handle.fileno()):
                raise UpdateError("The download was moved or replaced while it was checked")
            part.replace(final)
    finally:
        part.unlink(missing_ok=True)
    clear_downloads(folder, keep=final)
    return final


def _names(path: Path, descriptor: int) -> bool:
    """Whether ``path`` is the file that is open as ``descriptor``."""

    try:
        return os.path.samestat(path.lstat(), os.fstat(descriptor))
    except FileNotFoundError:
        return False


def _sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def clear_downloads(folder: Path, keep: Path) -> None:
    """Remove the files fetched before ``keep``, which has taken their place."""

    for pattern in ("Talkies-*.dmg", "talkies_*.deb"):
        for old in folder.glob(pattern):
            if old != keep:
                with contextlib.suppress(OSError):  # the new one is there all the same
                    old.unlink()


def size_label(size: int) -> str:
    return f"{size / 1e9:.1f} GB" if size >= 1e9 else f"{max(1, round(size / 1e6))} MB"


# --- the Mac app's signature --------------------------------------------------------------------


def _run(command: list[str], timeout: float = 300) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command, capture_output=True, text=True, errors="replace", timeout=timeout, check=False
    )


def team_requirement(team: str, identifier: str = macos_bundle.BUNDLE_ID) -> str:
    """The code requirement an update must meet: Talkies' identifier, signed with the Developer ID
    Application certificate Apple issued to ``team``. The certificate chain is what is checked,
    not the TeamIdentifier a signature merely states."""

    if not re.fullmatch(r"[A-Z0-9]{10}", team):
        raise Refused("This copy of Talkies has no Apple team to check a new one against")
    return (
        f'identifier "{identifier}" and anchor apple generic'
        " and certificate 1[field.1.2.840.113635.100.6.2.6] exists"
        " and certificate leaf[field.1.2.840.113635.100.6.1.13] exists"
        f' and certificate leaf[subject.OU] = "{team}"'
    )


def _meets(app: Path, team: str, identifier: str, how: tuple[str, ...]) -> bool:
    wanted = f"-R={team_requirement(team, identifier)}"
    return _run(["/usr/bin/codesign", "--verify", *how, wanted, str(app)]).returncode == 0


def team_of(app: Path, identifier: str = macos_bundle.BUNDLE_ID) -> str | None:
    """The Apple team ``app`` is signed by, when its signature proves it; None for an app signed
    ad hoc, or not by a Developer ID. Its files aren't read through (--ignore-resources): this
    asks who signed it, and takes a moment instead of many seconds."""

    shown = _run(["/usr/bin/codesign", "--display", "--verbose=2", str(app)])
    found = re.search(r"^TeamIdentifier=([A-Z0-9]{10})$", shown.stderr, re.MULTILINE)
    if shown.returncode != 0 or not found:
        return None
    return found[1] if _meets(app, found[1], identifier, ("--ignore-resources",)) else None


def verify_app(app: Path, team: str, offered: str = "") -> str:
    """Refused unless ``app`` is Talkies, whole, and signed by ``team``; returns its build. With
    ``offered``, it must be that build: an older signed app passed off as the new one isn't."""

    if app.is_symlink() or not (app / "Contents/Info.plist").is_file():
        raise Refused("The disk image has no Talkies.app in it")
    if not _meets(app, team, macos_bundle.BUNDLE_ID, ("--deep", "--strict")):
        raise Refused(
            "The new Talkies.app isn’t signed by the developer who signed this one "
            f"(Apple team {team})"
        )
    try:
        with (app / "Contents/Info.plist").open("rb") as handle:
            held = str(plistlib.load(handle).get("TalkiesBuild") or "")
    except (OSError, ValueError, plistlib.InvalidFileException):
        held = ""
    if not held or (offered and held != offered):
        raise Refused(f"The new Talkies.app is {held or 'an unnamed build'}, not {offered}")
    return held


@contextlib.contextmanager
def mounted(image: Path) -> Iterator[Path]:
    """The disk image's volume, read-only and out of Finder's sight, for as long as it's needed."""

    point = Path(tempfile.mkdtemp(prefix="talkies-update-"))
    try:
        done = _run(
            [
                "/usr/bin/hdiutil",
                "attach",
                "-readonly",
                "-nobrowse",
                "-noautoopen",
                "-mountpoint",
                str(point),
                str(image),
            ]
        )
        if done.returncode != 0:
            raise Refused("The disk image couldn’t be opened")
        try:
            yield point
        finally:
            if _run(["/usr/bin/hdiutil", "detach", str(point)]).returncode != 0:
                _run(["/usr/bin/hdiutil", "detach", "-force", str(point)])
    finally:
        with contextlib.suppress(OSError):
            point.rmdir()


def install_app(
    image: Path,
    app: Path,
    team: str,
    *,
    current: str | None = None,
    quit_app: Callable[[], str] | None = None,
    quit_window: Callable[[], str] | None = None,
    launch: Callable[[Path], None] | None = None,
) -> str:
    """Swap the app in the disk image in for ``app`` and open it; returns its build.

    Runs in a process of its own (``talkies update --install``), as the Talkies being replaced
    quits. Everything is checked again here, on the copy that will run. The old app stays until
    the new one is in its place, and comes back if that fails.
    """

    if not os.access(app.parent, os.W_OK):
        raise UpdateError(
            f"This account can’t change {app.parent}. Open {image} and drag Talkies to "
            "Applications as an administrator"
        )
    if quit_app is None:
        # Imported now: once the app is swapped, a module not loaded yet would be the new one's.
        import AppKit  # noqa: F401

        from . import cli, macos_app  # noqa: F401
        from .install import quit_running_app as quit_app
    if quit_window is None:
        from .macos_window import quit_running as quit_window
    launch = launch or _open_app
    mark = os.getpid()
    fresh = app.with_name(f".Talkies-new-{mark}.app")
    old = app.with_name(f".Talkies-old-{mark}.app")
    try:
        with mounted(image) as volume:
            copied = _run(["/usr/bin/ditto", str(volume / "Talkies.app"), str(fresh)])
        if copied.returncode != 0:
            raise UpdateError("The new Talkies couldn’t be copied: is the disk full?")
        held = verify_app(fresh, team)
        if not is_newer(held, build() if current is None else current):
            raise Refused(f"{held} isn’t newer than the Talkies that is installed")
        outcome = quit_app()
        if outcome == "busy":
            raise UpdateError(
                "Talkies is busy recording or saving something. Try again once it’s done"
            )
        if outcome == "stuck":
            raise UpdateError("Talkies didn’t quit. Quit it from the menu bar, then try again")
        # The window is a program of its own inside the app. One that holds unsaved typing stays
        # open, and runs the new version the next time it is opened.
        quit_window()
        app.rename(old)
        try:
            fresh.rename(app)
        except OSError as exc:
            old.rename(app)
            launch(app)
            raise UpdateError(f"The new Talkies couldn’t be put in place: {exc}") from exc
    finally:
        shutil.rmtree(fresh, ignore_errors=True)
    launch(app)
    shutil.rmtree(old, ignore_errors=True)
    image.unlink(missing_ok=True)
    return held


def _open_app(app: Path) -> None:
    _run(["/usr/bin/open", "-a", str(app), "--args", "--show-window"])


def install_command(kind: str, file: Path) -> str:
    """What installs a checked download that Talkies doesn't install itself."""

    return f"sudo apt install {shlex.quote(str(file))}" if kind == "deb" else ""
