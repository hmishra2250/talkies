"""One voice note, several shapes: tidied, as a list, as a message, as a prompt for a coding agent.

What was said is the note, and stays as it is. A shape is written when it is first asked for and
kept beside the note (``shapes`` in its metadata), so that the next time it is there at once, and
goes when the note goes. Each remembers the text it was made from: once the note is changed, the
shape is shown as one from before.

A shape is a rewrite like any other (daemon._rewrite_for_app): by the model on this computer or the
assistant chosen in Settings, under the same checks for what was dropped or made up, and in the
same record of what left. Nothing goes to an assistant that the page didn't name first, nor a
private note at all. An answer the checks hold back is kept apart, as held back: the window says why
and never shows it as the shape, unless the user looks at it and takes it.

Without a model, Tidy and List are made by rules (``by_rules``), from the speaker's own words and
nothing else. A message or a prompt needs somebody to write it.
"""

from __future__ import annotations

import json
import re
import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any

from . import earlier_text, outbound
from .edit_contract import CORRECT, Contract
from .notefile import fingerprint
from .readback import sentences
from .store import is_private
from .text import remove_fillers, remove_verbal_tics
from .transforms import CANCELLED, NO_MODEL, SENDING_OFF, TOO_LONG, Rewrite

if TYPE_CHECKING:
    from .daemon import TalkiesService

KEPT = "shapes"  # in a note's metadata: shape -> what was written
COMMANDS = frozenset(
    {
        "note_shapes",  # who would write one now
        "shape_note",  # write one ({"shape"}), or give the one that is kept
        "shape_use",  # take the one that was held back
        "shape_stop",
    }
)
PRIVATE = "It is private, so only a model on this computer may write it"
ONLY_NOTES = "Only a voice note has shapes"
NOT_NOW = "Only a saved voice note can be written another way"
GONE = "The note was deleted meanwhile"
BUSY = "It is being written already"
NONE_HELD = "Nothing was held back"
STOPPED = "Stopped. Nothing was written"


@dataclass(frozen=True, slots=True)
class Shape:
    name: str
    instruction: str
    contract: Contract  # what the model may change (edit_guard)


SHAPES: dict[str, Shape] = {
    "tidy": Shape(
        "Tidy",
        "Tidy this voice note. Take out false starts, fillers and repeats, fix the punctuation, "
        "and start a new paragraph where the subject changes. Keep the speaker's own words and "
        "their order: no heading, no list, nothing summed up.",
        CORRECT,
    ),
    "list": Shape(
        "List",
        'Write this voice note as a list: one short point a line, each starting with "- ". Keep '
        "every point, name, number and date, in the order they were said. No heading, and nothing "
        "that was not said.",
        Contract("list", layout=True, shortest=0.3, longest=1.6),
    ),
    "message": Shape(
        "Message",
        "Write this voice note as a message the speaker can send as it is: plain and friendly, in "
        "the first person, in short paragraphs. Keep every fact, name, number and date. No subject "
        "line, no placeholders, and nothing that was not said.",
        Contract("message", shortest=0.3, longest=1.6),
    ),
    "prompt": Shape(
        "Prompt for an agent",
        "Write this voice note as a prompt for a coding agent: first what is wanted, in a sentence "
        'or two, then what it has to keep to, one point a line starting with "- ". Keep every '
        "fact, name and number, and what is uncertain uncertain. Add no requirement that was not "
        "said.",
        # What the speaker wondered about may become something to do.
        Contract("prompt", layout=True, ask=False, shortest=0.3, longest=1.8),
    ),
}
RULES = ("tidy", "list")
# Nobody could be asked: the rules do what they can. After any other failure one tries again.
_NOBODY = (NO_MODEL, SENDING_OFF, TOO_LONG)


# ---- without a model -----------------------------------------------------------------------------

# How somebody says that the next thing begins.
_TURNS = re.compile(
    r"(?:and |so |okay,? |then )?(?:first(?:ly)?|second(?:ly)?|third(?:ly)?|next|then|finally"
    r"|lastly|also|another thing|one more thing|the other thing|on the other hand|anyway|now"
    r"|by the way|as for|in the end|maybe)\b",
    re.IGNORECASE,
)
# Said to begin with, and no part of the point.
_LEAD = re.compile(r"(?:(?:so|and|okay|ok|well|right|anyway|also|now),?\s+)+", re.IGNORECASE)
LONG_PAUSE = 1.2  # seconds of silence after which somebody has gone on to something else
FEWEST, MOST = 2, 5  # sentences in a paragraph


def by_rules(which: str, text: str, segments: Sequence[Any] = ()) -> str:
    """``text`` tidied or as a list, with none but its own words. ``segments``: its timed lines,
    whose pauses say where a paragraph ends."""

    clean = remove_verbal_tics(remove_fillers(text))
    lines = [line for part in re.split(r"\n+", clean) for line in _whole_sentences(part)]
    if which == "list":
        return "\n".join(f"- {_point(one)}" for line in lines for one in _things(line))
    after_pause = _after_pauses(segments)
    paragraphs: list[list[str]] = []
    for line in lines:
        now = paragraphs[-1] if paragraphs else None
        begins = _key(line) in after_pause or _TURNS.match(line)
        if now is None or len(now) >= MOST or (len(now) >= FEWEST and begins):
            paragraphs.append([line])
        else:
            now.append(line)
    if len(paragraphs) > 1 and len(paragraphs[-1]) == 1 and len(paragraphs[-2]) < MOST:
        (left,) = paragraphs.pop()  # not one sentence left over by itself
        paragraphs[-1].append(left)
    return "\n\n".join(" ".join(lines) for lines in paragraphs)


def _whole_sentences(text: str) -> list[str]:
    """As they were said: the reader's (readback.py) breaks a long one, to take a breath."""

    found: list[str] = []
    for part in sentences(text):
        if found and not re.search(r"[.!?…।][\"'”’)\]]*$", found[-1]):
            found[-1] += f" {part}"
        else:
            found.append(part)
    return found


def _things(sentence: str) -> list[str]:
    """ "Lemons, rice, the good coffee, batteries": four things, a point each."""

    parts = [re.sub(r"^and ", "", part.strip()) for part in sentence.rstrip(".").split(",")]
    several = len(parts) >= 4 and all(1 <= len(part.split()) <= 5 for part in parts)
    return parts if several else [sentence]


def _point(sentence: str) -> str:
    rest = _LEAD.sub("", sentence, count=1) if _LEAD.match(sentence) else sentence
    rest = rest if len(rest.split()) > 1 else sentence
    return rest[:1].upper() + re.sub(r"(?<![.\s])\.$", "", rest[1:])


def _key(text: object) -> str:
    return " ".join(re.findall(r"\w+", str(text or "").casefold())[:4])


def _after_pauses(segments: Sequence[Any]) -> set[str]:
    lines = [one for one in segments if isinstance(one, Mapping) and "start" in one]
    return {
        _key(after.get("text"))
        for before, after in zip(lines, lines[1:], strict=False)
        if float(after["start"]) - float(before.get("end") or after["start"]) >= LONG_PAUSE
    } - {""}


# ---- what is kept -------------------------------------------------------------------------------


def kept(
    row: Mapping[str, Any], metadata: Mapping[str, Any] | None = None
) -> dict[str, dict[str, Any]]:
    """A note's shapes, each with whether the note has changed since (``stale``). ``metadata``: the
    row's, where it has been read already."""

    found = (metadata if metadata is not None else earlier_text.metadata_of(row)).get(KEPT)
    if row["mode"] != "note" or not isinstance(found, dict):
        return {}
    now = fingerprint(row.get("text"))
    return {
        which: {**one, "stale": one.get("basis") != now}
        for which, one in found.items()
        if which in SHAPES and isinstance(one, dict) and isinstance(one.get("text"), str)
    }


def text_of(row: Mapping[str, Any] | None, which: str) -> str:
    """The words of a shape, to copy, save or read out: never of one that was held back."""

    one = kept(row).get(which) if row else None
    if one is None or one.get("held"):
        raise ValueError(f"This note has no {SHAPES[which].name if which in SHAPES else which} yet")
    return str(one["text"])


def as_row(row: Mapping[str, Any], which: str) -> dict[str, Any]:
    """The note as if the shape were what was said, to be saved as a file (exports.py)."""

    metadata = earlier_text.metadata_of(row)
    for key in (KEPT, "segments", "summary", "notes"):
        metadata.pop(key, None)
    return {**row, "text": text_of(row, which), "metadata_json": json.dumps(metadata)}


def _not_written(why: str) -> str:
    return f"Not written: {why[:1].lower()}{why[1:]}"


# ---- writing one ---------------------------------------------------------------------------------


class Shapes:
    def __init__(self, service: TalkiesService) -> None:
        self._service = service
        self._lock = threading.Lock()
        self._writing: dict[tuple[int, str], Any] = {}  # the edit under way, for Stop

    def handle(self, request: dict[str, Any]) -> dict[str, Any]:
        command = request["command"]
        if command == "note_shapes":
            return self.who()
        key, which = int(request["transcript_id"]), str(request.get("shape") or "")
        if which not in SHAPES:
            raise ValueError(f"Talkies has no shape called {which}")
        if command == "shape_stop":
            return self.stop(key, which)
        if command == "shape_use":
            return self.use(key, which)
        return self.write(
            key,
            which,
            sends_to=str(request.get("sends_to") or ""),
            shown=str(request.get("shown") or ""),
            afresh=request.get("again") is True,
        )

    def who(self) -> dict[str, Any]:
        """Who would write a shape now (again.who), and the model on this computer, "" for none."""

        rewriter = self._service._rewriter()
        model = "" if rewriter["by"] else self._service.local_editor()
        return {"ok": True, **rewriter, "model": model, "rules": list(RULES)}

    def stop(self, key: int, which: str) -> dict[str, Any]:
        with self._lock:
            edit = self._writing.get((key, which))
        if edit is not None:
            edit.stop()
        return {"ok": True}

    def use(self, key: int, which: str) -> dict[str, Any]:
        """What the checks held back, taken by the user, who has read why."""

        one = kept(self._note(key)).get(which)
        if one is None or not one.get("held"):
            raise ValueError(NONE_HELD)
        taken = {k: v for k, v in one.items() if k not in ("held", "code", "stale")}
        return self._keep(key, which, {**taken, "despite": one["held"]})

    def write(
        self, key: int, which: str, *, sends_to: str = "", shown: str = "", afresh: bool = False
    ) -> dict[str, Any]:
        """The note in the shape ``which``: the one kept, or a new one (always with ``afresh``).
        ``sends_to``: the company the page said the words would go to, "" for none."""

        row = self._note(key)
        if not afresh and which in kept(row):
            return {"ok": True}
        earlier_text.check_shown(row, shown)
        edit = self._service.new_edit()
        with self._lock:
            if (key, which) in self._writing:
                raise ValueError(BUSY)
            self._writing[(key, which)] = edit
        try:
            return self._keep(key, which, self._written(row, which, sends_to, edit))
        finally:
            with self._lock:
                del self._writing[(key, which)]

    def _written(self, row: dict[str, Any], which: str, sends_to: str, edit: Any) -> dict[str, Any]:
        shape, text = SHAPES[which], str(row["text"])
        rewriter = self._service._rewriter()
        if rewriter["to"] and is_private(row):
            raise ValueError(PRIVATE)
        if rewriter["cant"]:  # known without asking
            return self._by_rules(row, which, rewriter["cant"])
        rewrite: Rewrite | None = self._service._rewrite_for_app(
            None,
            text,
            transform=(shape.name, shape.instruction),
            contract=shape.contract,
            announce=False,  # the window that asked says how it goes
            item=outbound.item(row),
            told=sends_to,
            edit=edit,
        )
        assert rewrite is not None
        record = rewrite.metadata
        made = {"basis": fingerprint(text), "at": datetime.now().astimezone().isoformat()}
        by = {"model": str(record.get("model") or ""), "to": str(record.get("destination") or "")}
        if rewrite.held:
            guard = record["guard"]
            held = {"held": str(guard.get("reason") or ""), "code": str(guard.get("code") or "")}
            return {"text": str(record["proposed"]), **by, **held, **made}
        if rewrite.fallback is None:
            unchecked = {} if self._service.config.behavior.check_edits else {"unchecked": True}
            return {"text": rewrite.text.strip(), **by, **unchecked, **made}
        if rewrite.fallback == CANCELLED:
            raise ValueError(STOPPED)
        if rewrite.fallback in _NOBODY or not by["model"]:
            return self._by_rules(row, which, rewrite.fallback)
        raise ValueError(_not_written(rewrite.fallback))

    @staticmethod
    def _by_rules(row: dict[str, Any], which: str, why: str) -> dict[str, Any]:
        """The shape made without a model, as ``why`` says none could be asked."""

        if which not in RULES:
            raise ValueError(_not_written(why))
        segments = [] if row.get("edited_at") else earlier_text.metadata_of(row).get("segments")
        text = str(row["text"])
        return {
            "text": by_rules(which, text, segments or []),
            "rules": True,
            "basis": fingerprint(text),
            "at": datetime.now().astimezone().isoformat(),
        }

    def _note(self, key: int) -> dict[str, Any]:
        row = self._service.store.get(key)
        if row is None:
            raise ValueError("That note is not in History")
        if row["mode"] != "note":
            raise ValueError(ONLY_NOTES)
        if row["status"] != "saved" or not str(row["text"] or "").strip():
            raise ValueError(NOT_NOW)
        return row

    def _keep(self, key: int, which: str, one: dict[str, Any]) -> dict[str, Any]:
        if self._service.store.update_metadata_entry(key, KEPT, which, one) is None:
            raise ValueError(GONE)
        return {"ok": True, "held": bool(one.get("held"))}
