"""One request to the Talkies daemon over its Unix socket, with the standard library alone.

The CLI sends every command through here (cli.send_request adds starting the daemon). The
Linux top-bar icon (linux_tray.py) does too, under the system Python: that Python has the
PyGObject the icon needs but none of Talkies' dependencies, so it can't import the CLI.
"""

from __future__ import annotations

import json
import socket
import time
from pathlib import Path
from typing import Any

from .config import runtime_dir


def socket_path() -> Path:
    """Where the daemon listens: daemon.socket_path, which this module can't import."""

    return runtime_dir() / "talkies.sock"


def request(
    message: dict[str, Any], *, timeout: float = 900, path: Path | None = None
) -> dict[str, Any]:
    """Send ``message`` and return the daemon's answer.

    Failures come back as ``{"ok": False, "error": ...}``. ``unreachable`` marks a daemon that is
    not running (nothing accepted the connection); ``timeout`` marks one that is running but did
    not answer within ``timeout`` seconds, e.g. because it is transcribing a socket request.
    """

    message = {**message, "request_time": time.monotonic()}
    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    client.settimeout(timeout)
    try:
        try:
            client.connect(str(path or socket_path()))
        except OSError as exc:
            return {
                "ok": False,
                "error": f"Could not reach Talkies daemon: {exc}",
                "unreachable": True,
                # The socket file is there and nothing listens on it: a daemon that crashed.
                **({"refused": True} if isinstance(exc, ConnectionRefusedError) else {}),
            }
        client.sendall((json.dumps(message) + "\n").encode("utf-8"))
        payload = b""
        while not payload.endswith(b"\n"):
            chunk = client.recv(65536)
            if not chunk:
                break
            payload += chunk
        return json.loads(payload.decode("utf-8"))
    except TimeoutError:
        return {
            "ok": False,
            "error": f"Talkies daemon did not answer within {timeout:g} s",
            "timeout": True,
        }
    except (OSError, json.JSONDecodeError) as exc:
        return {"ok": False, "error": f"Could not reach Talkies daemon: {exc}"}
    finally:
        client.close()
