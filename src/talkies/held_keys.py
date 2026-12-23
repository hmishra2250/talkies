"""Notices a held key let go without its listener being told.

A key listener hears keys as they move, and can miss one: macOS switches a slow event tap off, an
X11 app grabs the keyboard while it shows a menu. A missed release would leave a recording running
with nobody holding anything.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable


class HoldWatch:
    """Compares the keys a listener believes held with the system's own account of them, which
    ``down`` asks for: True, False, or None when it can't say.

    The account is believed about a key only once it has shown that key down during this press.
    The Mac's event tap hides fn from the system, and nothing documents whether the account
    still shows a hidden key; a wrong "up" would cut a recording the user is still speaking into.
    """

    LOOKS = 2  # looks in a row that say "up" before a key counts as let go

    def __init__(self, down: Callable[[int], bool | None]) -> None:
        self._down = down
        self._shown: set[int] = set()  # shown down since it was pressed
        self._ups: dict[int, int] = {}

    def look(self, held: Iterable[int]) -> set[int]:
        """The keys in ``held`` that have been let go."""

        held = set(held)
        self._forget(held)
        gone = set()
        for keycode in held:
            state = self._down(keycode)
            if state:
                self._shown.add(keycode)
                self._ups.pop(keycode, None)
            elif state is False and keycode in self._shown:
                self._ups[keycode] = self._ups.get(keycode, 0) + 1
                if self._ups[keycode] >= self.LOOKS:
                    gone.add(keycode)
        return gone

    def after_gap(self, held: Iterable[int]) -> tuple[set[int], set[int]]:
        """(keys let go, keys nobody can say of) once the listener was cut off: a release may
        be among what it missed, so one look is enough, and what can't be told is said to be."""

        held = set(held)
        self._forget(held)
        gone, unsure = set(), set()
        for keycode in held:
            state = self._down(keycode)
            if state:
                self._shown.add(keycode)
            elif state is False and keycode in self._shown:
                gone.add(keycode)
            else:
                unsure.add(keycode)
        return gone, unsure

    def _forget(self, held: set[int]) -> None:
        self._shown &= held
        self._ups = {keycode: ups for keycode, ups in self._ups.items() if keycode in held}
