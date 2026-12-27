"""Answer GNOME's "Allow remote interaction?" as a person would, through AT-SPI: on, and Share.

For scripts/hears-and-types.sh, in a desktop of its own. Waits up to five minutes for the dialog.
"""

from __future__ import annotations

import sys
import time

import gi

gi.require_version("Atspi", "2.0")
from gi.repository import Atspi  # noqa: E402

WAIT_SECONDS = 300


def inside(node, depth: int = 0):
    if node is None or depth > 25:
        return
    yield node
    for index in range(min(node.get_child_count(), 60)):
        yield from inside(node.get_child_at_index(index), depth + 1)


def named(node) -> str:
    return node.get_name() or ""


def answered() -> bool:
    desktop = Atspi.get_desktop(0)
    for index in range(desktop.get_child_count()):
        app = desktop.get_child_at_index(index)
        if app is None or "portal" not in named(app):
            continue
        for node in list(inside(app)):
            on = node.get_state_set().contains(Atspi.StateType.CHECKED)
            if "Allow Remote" in named(node) and node.get_n_actions() > 0 and not on:
                node.do_action(0)
                time.sleep(1)
        for node in inside(app):
            if named(node) == "Share" and "button" in node.get_role_name():
                return node.do_action(0)
    return False


def main() -> int:
    Atspi.init()
    Atspi.set_timeout(2000, 5000)
    until = time.monotonic() + WAIT_SECONDS
    while time.monotonic() < until:
        if answered():
            print("Allowed")
            return 0
        time.sleep(0.5)
    print("GNOME never asked", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
