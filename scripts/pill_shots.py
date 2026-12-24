"""Pictures of the Mac pill in its states, drawn into a bitmap: no window is shown, and nothing is
recorded, typed or copied.

    PYTHONPATH=src python scripts/pill_shots.py <out.png> [state ...]

Light on the left and dark on the right, at twice the size, each state under its name. Liquid Glass
is only drawn on a screen, so the pill is the opaque one of Reduce Transparency.
"""

from __future__ import annotations

import queue
import sys
import time
from typing import Any

import Quartz
from Foundation import NSURL

from talkies import app_icons
from talkies import macos_overlay as mo
from talkies.macos_copies import GAP, CopyChips
from talkies.macos_question import QuestionCard
from talkies.macos_recall import RecallCard
from talkies.overlay import _normalise_state, pill_content
from talkies.question_card import card_content
from talkies.stepback import card as recall_content

PAUSED = {"kind": "paused", "message": "Paused", "detail": "0:42"}
GO_ON = {"action": "resume", "second_action": "stop", "key": "⌃⌘P"}
HANDS_FREE = {
    **{"kind": "handsfree", "message": "Hands-free", "started_at": time.time() - 42},
    "side": "pause",
}


def _app(name: str) -> dict[str, str]:
    """An app every Mac has, with its icon as the service finds it."""

    return {"name": name, "icon": str(app_icons.icon(name) or "")}


TARGET, FINDER = _app("Notes"), _app("Finder")
STATES: dict[str, dict[str, Any]] = {
    "listening": {"kind": "live", "message": "Listening"},
    "hands-free": {
        **{"kind": "handsfree", "message": "Hands-free", "started_at": time.time() - 42},
        "side": "pause",
    },
    "ends-by-itself": {**HANDS_FREE, "ring": True},
    "ends-half": {**HANDS_FREE, "ring": True, "left": 0.55},
    "ends-nearly": {**HANDS_FREE, "ring": True, "left": 0.12},
    "listening-to-app": {"kind": "live", "message": "Listening", "target": TARGET},
    "hands-free-to-app": {**HANDS_FREE, "ring": True, "left": 0.7, "target": TARGET},
    "to-app-no-field": {
        **{"kind": "live", "message": "Listening"},
        "target": {**FINDER, "note": "No text field"},
    },
    "hands-free-no-field": {**HANDS_FREE, "target": {**FINDER, "note": "No text field"}},
    "to-app-will-ask": {**HANDS_FREE, "target": {**TARGET, "note": "Will ask"}},
    "to-app-in-a-mode": {
        **{"kind": "live", "message": "Exact", "started_at": time.time() - 5},
        "target": TARGET,
    },
    "cue-first": {**HANDS_FREE, "message": "Goal", "next": "⇥ What I see", "target": TARGET},
    "cue-second": {**HANDS_FREE, "message": "What I see", "next": "⇥ Leave alone"},
    "cue-last": {**HANDS_FREE, "message": "Done when", "next": ""},
    "cue-long": {
        **{**HANDS_FREE, "ring": True, "left": 0.7, "target": TARGET},
        **{"message": "What the customer said", "next": "⇥ What we promised them"},
    },
    "return-offer": {
        **{"kind": "info", "message": "Return can finish and send"},
        **{"action": "use_return", "auto_hide_ms": 9000},
    },
    "return-on": {"kind": "info", "message": "↩ sends, ⇧↩ only pastes"},
    "paused": {**PAUSED, **GO_ON},
    "look-over": {
        **{"kind": "done", "message": "250 words", "detail": "→ Ghostty"},
        **{"action": "undo_paste", "second_action": "look_over"},
    },
    "look-over-first": {
        **{"kind": "held", "message": "“Okay, so the sync tool. It watches…”"},
        **{"detail": "Not pasted yet", "action": "look_over", "second_action": "paste_back"},
    },
    "paused-five-minutes": {
        **{**PAUSED, "message": "Still paused. Your words are safe."},
        **GO_ON,
    },
    "paused-meeting": {**PAUSED, "detail": "24:10", "side": "resume"},
    "opening": {"kind": "work", "message": "Opening the microphone"},
    "stepped-back": {
        "kind": "recall",
        "message": "The review moves to Thursday at two, because Sam is away until then. Can you "
        "send the numbers to Priya before Wednesday evening, so that she has a day with them?",
        "detail": "Slack, 18:46 · 2 of 9",
    },
    "stepped-back-short": {
        **{"kind": "recall", "message": "Yes, let’s do that."},
        "detail": "Visual Studio Code, yesterday 22:50 · 7 of 9",
    },
    "stepped-back-private": {
        **{"kind": "recall", "message": "Private dictation"},
        "detail": "Mail, 17:02 · 4 of 9",
    },
    "copied-one": {
        **{"kind": "live", "message": "Listening"},
        "chips": [{"key": 0, "number": 1, "text": "client.py", "detail": ""}],
    },
    "copied-more": {
        **{"kind": "handsfree", "message": "Hands-free", "started_at": time.time() - 42},
        "side": "pause",
        "chips": [
            {"key": 0, "number": 1, "text": "client.py", "detail": ""},
            {"key": 1, "number": 2, "text": "Safari", "detail": "first 40 lines"},
            {"key": 2, "number": 3, "text": "a_rather_long_module_name_for_tests.py"},
            {"key": 3, "number": 4, "text": "Terminal"},
        ],
    },
    "question": {
        **{"kind": "question", "message": "Rename the column, or keep both?"},
        **{"detail": "Claude Code asks (webshop)", "hint": "Hold fn to answer, Esc to decline"},
    },
    "question-options": {
        "kind": "question",
        "message": "The old price column is still read by two reports. What should I do with it?",
        "detail": "Claude Code asks (webshop)",
        "hint": "1 to 3, or hold fn to say it, Esc to decline",
        "options": ["Rename it", "Keep both columns", "Keep both, and mark the old one"],
    },
    "question-four": {
        "kind": "question",
        "message": "Which database?",
        "detail": "Codex asks (api)",
        "hint": "1 to 4, or hold right ⌥ to say it, Esc to decline",
        "options": ["Postgres", "SQLite", "MySQL", "The one the tests already use, whatever"],
    },
    "agent": {
        **{"kind": "agent", "message": "webshop"},
        "detail": "Claude Code has a question · 4 min",
    },
    "agent-long": {
        **{"kind": "agent", "message": "invoice-importer-experiments"},
        "detail": "Claude Code needs your permission · 1 h 12 min",
    },
    "agent-no-tabs": {
        **{"kind": "agent", "message": "webshop is in Ghostty"},
        "detail": "Talkies can’t pick its tab there",
    },
    "agent-asks-macos": {
        **{"kind": "agent", "message": "macOS may ask about Terminal"},
        "detail": "That lets Talkies pick the agent’s tab",
    },
    "agent-back": {"kind": "done", "message": "Back in Visual Studio Code"},
    "pasted": {"kind": "done", "message": "42 words", "detail": "→ Slack", "pasted": True},
}
GROUND = {"light": "#E4E7E8", "dark": "#0E1516"}
SCALE = 2.0


def draw(state: dict[str, Any], look: str) -> tuple[Any, float, float]:
    """One state's picture and its size, in points."""

    chips, left = state.get("chips"), state.get("left")
    state = _normalise_state(state)
    if (question := card_content(state)) is not None:
        card = QuestionCard(queue.Queue(), appearance=look, reduce_transparency=True)
        card.render(question)
        root = card.root
    elif (said := recall_content(state)) is not None:
        card = RecallCard(queue.Queue(), appearance=look, reduce_transparency=True)
        card.render(said)
        root = card.root
    else:
        controller = mo.OverlayController(
            queue.Queue(), appearance=look, reduce_transparency=True, reduce_motion=True
        )
        content = pill_content(state)
        assert content is not None
        controller.render(content, state)
        if left is not None:  # the ring, on its way
            controller.ring.draw(left)
        root = controller.root
        if chips:
            return _with_chips(root, chips, look)
    bitmap = root.bitmapImageRepForCachingDisplayInRect_(root.bounds())
    root.cacheDisplayInRect_toBitmapImageRep_(root.bounds(), bitmap)
    size = root.frame().size
    return bitmap.CGImage(), float(size.width), float(size.height)


def _with_chips(root: Any, items: list[dict[str, Any]], look: str) -> tuple[Any, float, float]:
    """The pill with the chips of what was copied while talking above it, as on a screen."""

    chips = CopyChips(queue.Queue(), appearance=look, reduce_transparency=True)
    wide, tall = chips.render(items)
    size = root.frame().size
    width = max(wide, float(size.width))
    height = float(size.height) - mo.MARGIN + GAP + tall
    space = Quartz.CGColorSpaceCreateWithName(Quartz.kCGColorSpaceSRGB)
    context = Quartz.CGBitmapContextCreate(
        None,
        int(width * SCALE),
        int(height * SCALE),
        8,
        0,
        space,
        Quartz.kCGImageAlphaPremultipliedLast,
    )
    Quartz.CGContextScaleCTM(context, SCALE, SCALE)
    for view, (x, y), (w, h) in (
        (root, ((width - size.width) / 2, 0), size),
        (chips.root, ((width - wide) / 2, mo.MARGIN + mo.HEIGHT + GAP), (wide, tall)),
    ):
        bitmap = view.bitmapImageRepForCachingDisplayInRect_(view.bounds())
        view.cacheDisplayInRect_toBitmapImageRep_(view.bounds(), bitmap)
        Quartz.CGContextDrawImage(context, ((x, y), (w, h)), bitmap.CGImage())
    return Quartz.CGBitmapContextCreateImage(context), width, height


def picture(names: list[str], path: str) -> None:
    drawn = [(name, [draw(STATES[name], look) for look in ("light", "dark")]) for name in names]
    column = max(width for _name, both in drawn for _c, width, _h in both) + 24
    heights = [max(height for _c, _w, height in both) + 20 for _name, both in drawn]
    size = (int(2 * column * SCALE), int(sum(heights) * SCALE))
    space = Quartz.CGColorSpaceCreateWithName(Quartz.kCGColorSpaceSRGB)
    context = Quartz.CGBitmapContextCreate(
        None, *size, 8, 0, space, Quartz.kCGImageAlphaPremultipliedLast
    )
    Quartz.CGContextScaleCTM(context, SCALE, SCALE)
    for index, look in enumerate(("light", "dark")):
        Quartz.CGContextSetFillColorWithColor(context, mo._cg(GROUND[look]))
        Quartz.CGContextFillRect(context, ((index * column, 0), (column, sum(heights))))
    y = float(sum(heights))
    for (_name, both), height in zip(drawn, heights, strict=True):
        y -= height
        for index, (image, width, tall) in enumerate(both):
            left = index * column + (column - width) / 2
            Quartz.CGContextDrawImage(context, ((left, y + 10), (width, tall)), image)
    whole = Quartz.CGBitmapContextCreateImage(context)
    target = Quartz.CGImageDestinationCreateWithURL(
        NSURL.fileURLWithPath_(path), "public.png", 1, None
    )
    Quartz.CGImageDestinationAddImage(target, whole, None)
    Quartz.CGImageDestinationFinalize(target)


if __name__ == "__main__":
    picture(sys.argv[2:] or list(STATES), sys.argv[1])
