"""Copying text that must stay on this Mac.

`pbcopy` writes the general pasteboard, which Universal Clipboard (Handoff) offers to the
user's other Apple devices when it is turned on. A private meeting's notes or transcript must
not leave the Mac that way, so they are written with the pasteboard's ``currentHostOnly``
option, which keeps them out of Universal Clipboard. AppKit is imported only when called, so
Linux never loads it.
"""

from __future__ import annotations

import logging

LOG = logging.getLogger(__name__)


def copy_this_mac_only(text: str) -> bool:
    """Put ``text`` on the general pasteboard for this Mac alone; False if it couldn't be.

    A caller copying private text fails closed on False: it must not fall back to pbcopy.
    """

    try:
        from AppKit import (
            NSPasteboard,
            NSPasteboardContentsCurrentHostOnly,
            NSPasteboardTypeString,
        )
    except ImportError:
        LOG.warning("AppKit is unavailable: private text was not copied")
        return False
    board = NSPasteboard.generalPasteboard()
    # Clears the pasteboard and declares what follows this Mac's alone, before the text is on.
    board.prepareForNewContentsWithOptions_(NSPasteboardContentsCurrentHostOnly)
    return bool(board.setString_forType_(text, NSPasteboardTypeString))
