"""Exact: the cleanup for technical dictation. What you said, less nothing you meant.

Every other cleanup level trades a little risk for smoother prose, and in an instruction to a
coding agent that is the wrong trade: "like" may be the operator, "no" the answer, "delete that"
the task, and "first ... second ..." an order of work that must not be rewritten as a list. Exact
makes only the changes that cannot lose a word of the sentence:

=====================  =====  ======================================================
Switch                 Exact  Why
=====================  =====  ======================================================
spoken_commands        on     "comma" and "new line" are commands; talked about, they
                              stay words, and "literal comma" insists (spoken_marks.py)
spoken_code            on     "dash dash dry run", "snake case user id" (spoken_code.py)
project_terms          on     names as the project in front spells them (project_terms.py)
hesitations            on     "um" and "uh" alone, and only where they can be no word
spell_vocabulary       on     the user's own dictionary, with its guards
remove_fillers         off    also drops "er" and "hmm", which can be words
remove_verbal_tics     off    "like", "you know", "I mean" and doubled words are guesses
backtrack              off    "delete that" and "at 2, actually 3" can be the instruction
spoken_lists           off    no list formatting
context_awareness      off    names nobody chose, from whatever the window shows
spoken_edits           off    a whole dictation of "undo that" is typed, not obeyed
polish                 off    no model touches the words, nor any app's rewrite
                              instruction (``transforms``)
styles                 none   no tone, no capital added, no closing full stop taken off
=====================  =====  ======================================================

The user's replacements and snippets stay (they chose those words), and so does "press enter" at
the end of a dictation, as Settings has it: it is a key press, not cleanup.
"""

from __future__ import annotations

from typing import Any

from .text import APP_CATEGORIES

# Named as in config.toml and cleanup.CleanupProfile, so that a profile is made exact with
# ``dataclasses.replace(profile, **EXACT)``. The dictionaries are emptied, not switched off.
EXACT: dict[str, Any] = {
    "spoken_commands": True,
    "spoken_code": True,
    "project_terms": True,
    "hesitations": True,
    "spell_vocabulary": True,
    "remove_fillers": False,
    "remove_verbal_tics": False,
    "backtrack": False,
    "spoken_lists": False,
    "context_awareness": False,
    "spoken_edits": False,
    "polish": False,
    "styles": None,
    "transforms": {},
}

# The switches that text.normalize_text takes, by its own names for them.
_ARGUMENTS = {
    "spoken_commands": "spoken_commands",
    "spoken_code": "code",
    "hesitations": "hesitations",
    "remove_fillers": "fillers",
    "remove_verbal_tics": "tics",
    "backtrack": "backtrack",
    "spoken_lists": "lists",
}


def exact_arguments() -> dict[str, bool]:
    """Exact, as keyword arguments of text.normalize_text."""

    return {argument: bool(EXACT[switch]) for switch, argument in _ARGUMENTS.items()}


def takes_code(app_name: str | None) -> bool:
    """Whether the app is a terminal or an editor, where code said aloud is written as code and
    names are spelled as the project spells them, whatever the cleanup level."""

    return (app_name or "").strip().casefold() in APP_CATEGORIES["code"]
