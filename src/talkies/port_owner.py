"""Whose program listens on a loopback port.

A local model server (Ollama, LM Studio, llama.cpp) answers anyone on the computer, and asks
nobody who they are. Loopback has no per-user boundary either: another account can start a
listener on a port that Ollama would use while Ollama isn't running, advertise a model, and
receive the meeting transcripts and dictation sent to it. So Talkies sends to a local server
only when the listening socket belongs to the user Talkies runs as.

Linux lists every socket, with its owner's uid, in /proc/net/tcp and /proc/net/tcp6. On macOS,
lsof run without root lists only this user's own sockets: a listener there is the user's, and
one it can't see is someone else's. The kernel refuses another account a port this user's
program has bound, wildcard or not, so a listener found for the address and port is the one
that answered.
"""

from __future__ import annotations

import ipaddress
import os
import subprocess
import sys
from pathlib import Path

from .platform import IS_MACOS

LISTEN = "0A"  # TCP_LISTEN in /proc/net/tcp's state column
LSOF = "/usr/sbin/lsof"
# lsof looks through every program's files: half a second on a busy Mac, over three on one that
# is overloaded.
LONGEST = 10.0


class CannotTellError(OSError):
    """The system didn't say whose program it is."""


def _proc_address(text: str) -> str:
    """An address from /proc/net/tcp{,6}: hex, each 32-bit word in the host's byte order."""

    raw = bytes.fromhex(text)
    if sys.byteorder == "little":
        raw = b"".join(raw[i : i + 4][::-1] for i in range(0, len(raw), 4))
    return str(ipaddress.ip_address(raw))


def _covers(listener: str, peer: str) -> bool:
    """Whether a socket listening on address ``listener`` takes connections to ``peer``."""

    if listener in {"*", "0.0.0.0", "::"}:
        return True
    try:
        bound = ipaddress.ip_address(listener.strip("[]"))
        wanted = ipaddress.ip_address(peer)
    except ValueError:
        return False
    if isinstance(bound, ipaddress.IPv6Address) and bound.ipv4_mapped:
        bound = bound.ipv4_mapped
    if isinstance(wanted, ipaddress.IPv6Address) and wanted.ipv4_mapped:
        wanted = wanted.ipv4_mapped
    return bound == wanted


def proc_listeners(port: int, peer: str, tables: dict[str, str]) -> list[int]:
    """The uids of the sockets listening for ``peer``:``port`` in /proc/net/tcp-style tables."""

    uids: list[int] = []
    for text in tables.values():
        for line in text.splitlines()[1:]:
            fields = line.split()
            if len(fields) < 8 or fields[3] != LISTEN:
                continue
            address, _, hex_port = fields[1].partition(":")
            try:
                if int(hex_port, 16) != port or not _covers(_proc_address(address), peer):
                    continue
                uids.append(int(fields[7]))
            except ValueError:
                continue
    return uids


def lsof_listeners(port: int, peer: str, output: str) -> list[int]:
    """The uids of the listening sockets for ``peer``:``port`` in ``lsof -Fun`` output."""

    uids: list[int] = []
    uid: int | None = None
    for line in output.splitlines():
        kind, value = line[:1], line[1:]
        if kind == "p":
            uid = None
        elif kind == "u":
            try:
                uid = int(value)
            except ValueError:
                uid = None
        elif kind == "n" and uid is not None:
            address, _, name_port = value.rpartition(":")
            if name_port == str(port) and _covers(address, peer):
                uids.append(uid)
    return uids


def listeners(port: int, peer: str, timeout: float = LONGEST) -> list[int]:
    """The uids of the sockets listening on ``port`` that take connections to ``peer``; those
    this user can see, on macOS. Raises CannotTellError when the system doesn't say."""

    if IS_MACOS:
        try:
            done = subprocess.run(
                [LSOF, "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-Fun"],
                capture_output=True,
                text=True,
                timeout=min(timeout, LONGEST),
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise CannotTellError(str(exc)) from exc
        return lsof_listeners(port, peer, done.stdout)
    tables = {}
    for name in ("tcp", "tcp6"):
        try:
            tables[name] = Path(f"/proc/net/{name}").read_text(encoding="ascii")
        except OSError:
            continue
    if not tables:
        raise CannotTellError("no list of sockets")
    return proc_listeners(port, peer, tables)


def owned_by_me(port: int, peer: str, timeout: float = LONGEST) -> bool:
    """Whether the program listening for ``peer``:``port`` runs as this user. When the system
    doesn't say, that is raised, not guessed: nothing is sent either way, but "another account's"
    would send the user looking for something that isn't there."""

    uids = listeners(port, peer, timeout)
    return bool(uids) and all(uid == os.getuid() for uid in uids)
