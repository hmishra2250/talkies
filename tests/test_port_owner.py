from __future__ import annotations

import os
import socket
import subprocess
import sys

import pytest

from talkies import port_owner

# /proc/net/tcp as Linux prints it on a little-endian machine: 127.0.0.1:11434 listening as uid
# 1001, 0.0.0.0:1234 as uid 1000, and an established connection to 11434 as uid 1000.
TCP = """\
  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode
   0: 0100007F:2CAA 00000000:0000 0A 00000000:00000000 00:00000000 00000000  1001        0 1 1
   1: 00000000:04D2 00000000:0000 0A 00000000:00000000 00:00000000 00000000  1000        0 2 1
   2: 0100007F:9C40 0100007F:2CAA 01 00000000:00000000 00:00000000 00000000  1000        0 3 1
"""
# [::1]:8080 listening as uid 1000.
TCP6 = (
    "  sl  local_address                         remote_address                        st\n"
    "   0: 00000000000000000000000001000000:1F90 00000000000000000000000000000000:0000 0A "
    "00000000:00000000 00:00000000 00000000  1000        0 4 1\n"
)


@pytest.mark.skipif(sys.byteorder != "little", reason="the sample is little-endian")
def test_proc_net_tcp_gives_the_owner_of_the_listener_for_the_address() -> None:
    tables = {"tcp": TCP, "tcp6": TCP6}
    assert port_owner.proc_listeners(11434, "127.0.0.1", tables) == [1001]
    assert port_owner.proc_listeners(1234, "127.0.0.1", tables) == [1000]  # the wildcard
    assert port_owner.proc_listeners(8080, "::1", tables) == [1000]
    assert port_owner.proc_listeners(8080, "127.0.0.1", tables) == []  # ::1 only
    assert port_owner.proc_listeners(40000, "127.0.0.1", tables) == []  # not listening


def test_lsof_gives_the_owner_of_the_listener_for_the_address() -> None:
    output = "p504\nu501\nf10\nn*:11434\np874\nu501\nf10\nn127.0.0.1:1234\nf11\nn[::1]:8080\n"
    assert port_owner.lsof_listeners(11434, "127.0.0.1", output) == [501]
    assert port_owner.lsof_listeners(1234, "127.0.0.1", output) == [501]
    assert port_owner.lsof_listeners(1234, "127.0.0.2", output) == []
    assert port_owner.lsof_listeners(8080, "::1", output) == [501]
    assert port_owner.lsof_listeners(8080, "127.0.0.1", output) == []


def test_a_listener_of_another_account_or_none_seen_is_not_mine(monkeypatch) -> None:
    me = os.getuid()
    monkeypatch.setattr(port_owner, "listeners", lambda port, peer, timeout: [me])
    assert port_owner.owned_by_me(1, "127.0.0.1")
    monkeypatch.setattr(port_owner, "listeners", lambda port, peer, timeout: [me + 1])
    assert not port_owner.owned_by_me(1, "127.0.0.1")
    monkeypatch.setattr(port_owner, "listeners", lambda port, peer, timeout: [me, me + 1])
    assert not port_owner.owned_by_me(1, "127.0.0.1")
    monkeypatch.setattr(port_owner, "listeners", lambda port, peer, timeout: [])
    assert not port_owner.owned_by_me(1, "127.0.0.1")


def test_a_system_too_busy_to_say_is_not_taken_for_another_account(monkeypatch) -> None:
    def slow(command, *, timeout, **_kwargs):
        raise subprocess.TimeoutExpired(command, timeout)

    monkeypatch.setattr(port_owner, "IS_MACOS", True)
    monkeypatch.setattr(port_owner.subprocess, "run", slow)
    with pytest.raises(port_owner.CannotTellError):
        port_owner.owned_by_me(11434, "127.0.0.1")


def test_a_listener_this_process_opened_is_mine() -> None:
    server = socket.create_server(("127.0.0.1", 0))
    try:
        assert port_owner.owned_by_me(server.getsockname()[1], "127.0.0.1")
    finally:
        server.close()
