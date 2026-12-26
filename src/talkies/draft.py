"""Explicit local snapshots of one voice note, without editing another application's text."""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Callable
from typing import Any


def run(
    args: argparse.Namespace,
    request: Callable[[dict[str, Any]], dict[str, Any]],
    *,
    wait: Callable[[float], None] = time.sleep,
) -> int:
    identity = None
    previous = None
    try:
        while True:
            message = {"command": "draft_snapshot"}
            if identity is not None:
                message["started_at"] = identity
            result = request(message)
            if not result.get("ok"):
                prefix = "" if result.get("not_running") else "talkies: "
                print(prefix + str(result.get("error") or "Draft is unavailable"), file=sys.stderr)
                return 1
            if not result.get("active"):
                if identity is None:
                    print(
                        "Start a voice note with `talkies note`, then run `talkies draft`.",
                        file=sys.stderr,
                    )
                    return 1
                print(json.dumps({"event": "ended", "started_at": identity}), flush=True)
                return 0
            started = result.get("started_at")
            if not started or (identity is not None and started != identity):
                print(json.dumps({"event": "ended", "started_at": identity}), flush=True)
                return 0
            identity = started
            # JSON escaping keeps recorded control characters from reaching a terminal.
            snapshot = {
                "event": "snapshot",
                "started_at": identity,
                "committed": str(result.get("committed") or ""),
                "provisional": str(result.get("provisional") or ""),
                "paused": result.get("paused") is True,
            }
            if snapshot != previous:
                print(json.dumps(snapshot, ensure_ascii=True), flush=True)
                previous = snapshot
            if args.once:
                return 0
            wait(0.5)
    except KeyboardInterrupt:
        print(
            "Draft view closed. The voice note keeps recording until you stop it.", file=sys.stderr
        )
        return 130
    except BrokenPipeError:
        return 0
