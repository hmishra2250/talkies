"""Moving to Talkies from another dictation app: what it has that Talkies can keep, shown first,
brought over when the user says so, and taken out again whole.

One module reads each app (superwhisper, voiceink, macwhisper, handy, aqua, wispr), and one a
dictionary in a file. ``base`` is what they share, and holds the rules they all keep: look for
folders only until the user picks an app, never write to it, and treat all of its content as
text from a stranger. ``move`` shows, imports and undoes.
"""

from __future__ import annotations

from .base import App, ImportProblem
from .move import APPS, KINDS, carry, found, handle, preview, remove_files, undo

__all__ = [
    "APPS",
    "KINDS",
    "App",
    "ImportProblem",
    "carry",
    "found",
    "handle",
    "preview",
    "remove_files",
    "undo",
]
