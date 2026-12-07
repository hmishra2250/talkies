from __future__ import annotations

import sys
import types

from talkies import macos_pasteboard


class FakePasteboard:
    def __init__(self) -> None:
        self.calls: list[tuple[str, object]] = []

    def prepareForNewContentsWithOptions_(self, options):  # noqa: N802 - AppKit's name
        self.calls.append(("prepare", options))
        return 1

    def setString_forType_(self, text, kind):  # noqa: N802 - AppKit's name
        self.calls.append(("set", (text, kind)))
        return True


def _appkit(monkeypatch, board: FakePasteboard) -> None:
    appkit = types.SimpleNamespace(
        NSPasteboard=types.SimpleNamespace(generalPasteboard=lambda: board),
        NSPasteboardContentsCurrentHostOnly=1,
        NSPasteboardTypeString="public.utf8-plain-text",
    )
    monkeypatch.setitem(sys.modules, "AppKit", appkit)


def test_this_mac_only_keeps_the_text_off_universal_clipboard(monkeypatch) -> None:
    board = FakePasteboard()
    _appkit(monkeypatch, board)
    assert macos_pasteboard.copy_this_mac_only("the private notes")
    # The contents are declared this Mac's alone before the text goes on, never after.
    assert board.calls == [
        ("prepare", 1),
        ("set", ("the private notes", "public.utf8-plain-text")),
    ]


def test_without_appkit_it_says_so_rather_than_using_the_shared_pasteboard(monkeypatch) -> None:
    monkeypatch.setitem(sys.modules, "AppKit", None)  # import fails
    assert not macos_pasteboard.copy_this_mac_only("the private notes")
