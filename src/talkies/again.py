"""Transcribe again, in History: a dictation's recording heard anew, in the mode it was made in or
in another the user picks beside the button.

What it does is what dictating it now would do, with these differences. Nothing is pasted and no
key pressed: only History changes. The words the user wrote themselves are replaced only when they
say so, and the text before can be put back (earlier_text.py). A mode's rewrite, the app's or the
transform held then runs as when dictating, under the same checks; who would get the words is
settled here, for the page to say before the button is pressed. An answer to a coding agent has no
mode to pick and is never rewritten, as when it was given.

A text that a model wrote is not exchanged for one that none did because the model isn't running or
its answer was held back: then nothing changes, and the words as spoken are offered.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from . import earlier_text, modes, outbound
from .cleanup import CleanupProfile
from .store import has_recording, is_private
from .transforms import NO_CLI, SENDING_OFF, find_transform

AGAIN = "again"  # why a dictation has the mode it has (modes.Chosen.why): picked beside the button
SAME_WORDS = "The same words again, so nothing changed"
NO_MORE_WORDS = "No more words were found. The text is unchanged"
CANCELLED = "Cancelled. The text is unchanged"
PRIVATE = "It is private: turn Private off to transcribe it again"
NO_CHOICE = "Only a dictation can be transcribed again in a mode of your choice"
# What of an item's metadata says how its text was made, not what was heard.
_NOT_HEARD = {"transform", "spoken_edit", "spoken_edit_refused", "shadow", "before", "retried"}


def answers(metadata: Mapping[str, Any]) -> bool:
    """Whether the dictation was the answer to a coding agent's question."""

    return bool(metadata.get("answered_question"))


def offered(row: Mapping[str, Any]) -> bool:
    """Whether History offers it: a dictation or voice note with its recording. Not one that
    failed, which has a button of its own, nor a private or discarded one."""

    return bool(
        row["mode"] in ("dictation", "note")
        and row["status"] not in ("failed", "cancelled")
        and not is_private(dict(row))
        and has_recording(row.get("audio_path"))
    )


def mode_of(metadata: Mapping[str, Any]) -> str:
    """The name of the mode a dictation in History was made in."""

    record = metadata.get("dictation_mode")
    return str(record.get("name") or "") if isinstance(record, dict) else modes.EVERYDAY


def in_mode(row: Mapping[str, Any], name: str, config: Any) -> dict[str, Any]:
    """``row`` as it would be had it been dictated in the mode ``name``; as it is when it was.

    The names of the project it was dictated into aren't looked up again: they are in its metadata,
    in every mode, and are written as its text has them. The text here, made in a mode that leaves
    names alone, doesn't say how: the earlier one may."""

    metadata = earlier_text.metadata_of(row)
    if row["mode"] != "dictation" or answers(metadata):
        raise ValueError(NO_CHOICE)
    if name.casefold() == mode_of(metadata).casefold():
        return dict(row)
    mode = modes.find(name, modes.of(config))
    if mode is None:
        raise ValueError(f"There is no mode called {name} any more")
    text, before = row["text"], metadata.get("before") or {}
    if not _writes_names(metadata, config) and _writes_names(before.get("metadata") or {}, config):
        text = before.get("text") or text
    metadata.pop("dictation_mode", None)
    metadata.update(modes.kept(modes.Chosen(mode, AGAIN)))
    return {**row, "text": text, "metadata_json": json.dumps(metadata)}


def _writes_names(metadata: Mapping[str, Any], config: Any) -> bool:
    """Whether the mode a dictation was made in writes the names of a project."""

    return modes.of_recording(modes.of_row(metadata, config), config, "dictation").project_names


def transform_held(metadata: Mapping[str, Any], config: Any) -> tuple[str, str] | None:
    """The transform whose shortcut was held while it was said, as it is now or, if it has been
    removed, as it was. None once the user has put its result back as spoken."""

    record = metadata.get("transform")
    if not isinstance(record, dict) or record.get("kind") != "transform" or record.get("undone"):
        return None
    name, was = str(record.get("name") or ""), str(record.get("instruction") or "")
    return find_transform(name, config.named_transforms) or ((name, was) if was else None)


def rewritten(metadata: Mapping[str, Any]) -> bool:
    """Whether the text an item has now is a model's."""

    record = metadata.get("transform")
    return isinstance(record, dict) and not record.get("fallback") and not record.get("undone")


def heard_before(metadata: Mapping[str, Any], kept: tuple[str, ...]) -> dict[str, Any]:
    """What the last transcription said of the recording, for when its words are used again."""

    left_out = {*kept, *_NOT_HEARD}
    return {key: value for key, value in metadata.items() if key not in left_out}


def not_rewritten(record: Mapping[str, Any]) -> str:
    """What the window says when a rewrite didn't happen or its answer was held back."""

    reason = str(record.get("fallback") or "the model gave no text")
    return f"Not rewritten: {reason[:1].lower()}{reason[1:]}. The text is unchanged"


def who(choice: tuple[bool, Any], command: str) -> dict[str, str]:
    """Who rewrites text (``choice``: daemon._cloud_choice; ``command`` is that CLI's): the program
    ("" for a model on this computer), the company the words go to ("" for none), and why it can't
    be done now, where that is known."""

    chosen, cloud = choice
    if not chosen:
        return {"by": "", "to": "", "cant": ""}
    program = str(cloud.program) if cloud else "Claude Code" if command == "claude" else "Codex"
    if cloud is None:
        return {"by": program, "to": "", "cant": NO_CLI.format(program=program)}
    if outbound.never():
        return {"by": program, "to": "", "cant": SENDING_OFF}
    return {"by": program, "to": str(cloud.company), "cant": ""}


def check_told(rewriter: Mapping[str, str], sends_to: str) -> None:
    """The words go only to whom the page named before the button was pressed."""

    if rewriter["to"] and rewriter["to"] != sends_to:
        raise ValueError(
            f"{rewriter['by']} would rewrite it, so your words would go to {rewriter['to']}. "
            "Nothing was sent: look at the choice again, then press the button"
        )


def choices(row: Mapping[str, Any], config: Any, asked: Any, rewriter: dict[str, str]) -> Any:
    """The modes a dictation can be transcribed again in, the one it was made in among them even
    if it has been removed since; each with the rewrite it would get, if any, and who does it.
    ``asked(profile, transform)`` is what the rewrite of a dictation is (daemon._rewrite_asked)."""

    metadata = earlier_text.metadata_of(row)
    if row["mode"] != "dictation" or answers(metadata):
        return []
    known = dict(modes.of(config))
    made_in = modes.of_row(metadata, config) or modes.Chosen(modes.BUILT_IN[modes.EVERYDAY])
    known.setdefault(made_in.mode.name, made_in.mode)
    transform = transform_held(metadata, config)
    found = []
    for name, mode in known.items():
        rewrite = asked(mode.profile(config), transform)
        found.append(
            {
                "name": name,
                "made_in": name == made_in.mode.name,
                "rewrite": {**rewrite, **rewriter} if rewrite else None,
            }
        )
    return found


def profile_of(row: Mapping[str, Any], config: Any) -> CleanupProfile:
    """How an item in History is cleaned: in its mode, with the settings of now."""

    from .questions import answer_profile

    metadata = earlier_text.metadata_of(row)
    profile = modes.of_recording(modes.of_row(metadata, config), config, str(row["mode"]))
    return answer_profile(profile) if answers(metadata) else profile
