"""The pill's states for correcting the last dictation (second_key.py): held, what is corrected;
done, the old word struck through and the new one; two places that fit, or two dictionaries for
the word, both of them to choose from. Plain Python, as overlay.pill_content: the Mac's pill, GTK's
and Tk's all draw it."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .overlay import PillContent

FIXING, FIXED, CHOOSE = "fixing", "fixed", "choose"
KINDS = (FIXING, FIXED, CHOOSE)
STATUSES = {FIXING: "recording", FIXED: "ready", CHOOSE: "ready"}
MESSAGES = {FIXING: "Say the right word", FIXED: "Changed", CHOOSE: "Which one?"}
AUTO_HIDE_MS = {FIXED: 8_000, CHOOSE: 20_000}
ACTIONS = ("undo_fix", "remember_fix", "choose_1", "choose_2")
NAMES = {
    "undo_fix": "Undo the change",
    "remember_fix": "Remember it in the dictionary",
    "choose_1": "Change the first",
    "choose_2": "Change the second",
}
WORDS = {"undo_fix": "Undo", "remember_fix": "Remember"}
MAX_WIDTH = 460  # as a held dictation's: words, and two buttons
HELD_MAX_WIDTH = 320  # about eight words, as the words so far have
PERSONAL = "Your dictionary"  # beside a client's, for a corrected word to go to
WORD_CHARS = 24  # of what was there, and of what is there now
PLACE_CHARS = 26  # of the words around each of two places
ARROW = " → "


def short(text: str, chars: int = WORD_CHARS) -> str:
    """``text`` on one line, its last words left out when it is longer than ``chars``."""

    line = " ".join(text.split())
    if len(line) <= chars:
        return line
    cut = line[:chars]
    whole = cut.rsplit(" ", 1)[0] if " " in cut else cut[:-1]
    return f"{whole.rstrip(' ,;:.')}…"


def kept(state: dict[str, Any], kind: str) -> dict[str, Any]:
    """What these states have beside every other's (overlay._normalise_state keeps it)."""

    if kind == FIXED:
        return {"old": str(state.get("old") or "")}
    if kind == CHOOSE:
        places = [str(place) for place in state.get("places") or []][:2]
        return {"places": places, **({"adding": True} if state.get("adding") else {})}
    return {}


def content(state: dict[str, Any]) -> PillContent:
    """What the pill shows for one of these states, already normalised."""

    from .overlay import PillContent, partial_tail

    kind, message, detail = state["kind"], state["message"].strip(), state["detail"].strip()
    action, second = state["action"], state["second_action"]
    if kind == FIXING:
        return PillContent(
            shape="listening",
            text=partial_tail(message),
            detail="",
            clock=False,
            action="",
            control="",
            control_text="",
            control_name="",
            spoken="Say the right word",
            auto_hide_ms=0,
            partial=True,
            max_width=HELD_MAX_WIDTH,
            glyph="pencil",
        )
    if kind == CHOOSE:
        first, last = ([short(p, PLACE_CHARS) for p in state["places"]] + ["", ""])[:2]
        # Two places in the dictation, or two dictionaries for the word that was corrected.
        name = f"Add it to {first}" if state.get("adding") else f"{NAMES['choose_1']}: {first}"
        return PillContent(
            shape="plain",
            text=message,
            detail="",
            clock=False,
            action="choose_1",
            control="chip",
            control_text=f"1  {first}",
            control_name=name,
            spoken=f"{message} 1: {first}. 2: {last}.",
            auto_hide_ms=state["auto_hide_ms"],
            second="choose_2",
            second_text=f"2  {last}",
            max_width=MAX_WIDTH,
        )
    old, new = short(state["old"]), short(message)
    text = f"{old}{ARROW}{new}" if old else new
    spoken = f"{old} is now {new}" if old else new
    return PillContent(
        shape="copied" if state.get("detail") else "check",
        text=text,
        detail=detail,
        clock=False,
        action=action,
        control="chip" if action else "",
        control_text=WORDS.get(action, ""),
        control_name=NAMES.get(action, ""),
        spoken=f"{spoken}. {detail}" if detail else spoken,
        auto_hide_ms=state["auto_hide_ms"],
        second=second,
        second_text=WORDS.get(second, ""),
        max_width=MAX_WIDTH,
        struck=len(old),
    )
