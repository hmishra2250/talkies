"""Pinned recordings are exposed deliberately and copied without pasting into another app."""

import json
from pathlib import Path

import pytest
from test_web_panel import panel

PINS = """
let gets = 0;
const pins = [
  { id: 41, mode: "note", created_at: "2026-12-28T10:00:00Z", label: "Project plan" },
  { id: 42, mode: "meeting", created_at: "2026-12-28T12:00:00Z", label: "Team review" },
];
H.routes["/api/home/pins"] = () => { gets++; return { ok: true, pins }; };
H.routes["/api/panel/pins/copy"] = () => ({ ok: true, copied: true });
inWindow();
"""


def test_pin_labels_are_loaded_only_after_the_explicit_command(tmp_path: Path):
    result = panel(
        tmp_path,
        PINS
        + """
const initial = { gets, names: names() };
typed("pinned");
await H.advance(200);
const command = { gets, names: names() };
key("Enter");
await H.advance(0);
return { initial, command, gets, choices: names(), foot: foot(),
  details: PANEL.rows().map(row => row.detail),
  history: H.requests.filter(r => r.path === "/api/history"), posts: posts(), asked,
  kept: JSON.stringify([...H.kept, ...H.storage]) };
""",
    )
    assert result["initial"] == {
        "gets": 0,
        "names": ["words 1", "words 2", "Private dictation"],
    }
    assert result["command"] == {"gets": 0, "names": ["Copy a pinned item…"]}
    assert result["gets"] == 1
    assert result["choices"] == ["Project plan", "Team review"]
    assert result["details"] == ["Copies the complete current saved text"] * 2
    assert result["foot"] == "Copy full text|Back|"
    assert result["history"] == result["posts"] == result["asked"] == []
    assert "Project plan" not in result["kept"] and "Team review" not in result["kept"]


@pytest.mark.parametrize(
    "shortcut",
    [
        'key("Enter")',
        'mod("Enter")',
        'root.dataset.skin = "linux"; key("Enter", { ctrlKey: true })',
        'panelDo("copy")',
    ],
)
def test_pin_selection_copies_the_full_saved_item_without_pasting(tmp_path: Path, shortcut: str):
    result = panel(
        tmp_path,
        PINS
        + """
await panelPins();
typed("Team");
mod("1");
"""
        + shortcut
        + """;
await H.advance(0);
const confirmation = foot();
await H.advance(1300);
return { posts: posts(), asked, confirmation, busy: P.copyingPin };
""",
    )
    assert result["posts"] == [
        [
            "/api/panel/pins/copy",
            {"id": 42, "created_at": "2026-12-28T12:00:00Z", "shown": "Team review"},
        ]
    ]
    assert result["asked"] == [{"panel": "close"}]
    assert result["confirmation"] == "Copied the complete saved text. Paste with ⌘V."
    assert result["busy"] is False


def test_pin_back_and_close_clear_labels_and_keep_private_recent_items_hidden(tmp_path: Path):
    result = panel(
        tmp_path,
        PINS
        + """
await panelPins();
key("Escape");
const back = { pins: P.pins, step: P.pinStep, names: names() };
await panelPins();
panelClosed();
return { back, pins: P.pins, step: P.pinStep, names: names(), asked };
""",
    )
    expected = {"pins": [], "step": False, "names": ["words 1", "words 2", "Private dictation"]}
    assert result["back"] == expected
    assert {key: result[key] for key in expected} == expected
    assert result["asked"] == []


def test_empty_pins_cannot_copy_or_paste_a_recent_recording(tmp_path: Path):
    result = panel(
        tmp_path,
        PINS
        + """
H.routes["/api/home/pins"] = () => ({ ok: true, pins: [] });
await panelPins();
const empty = foot();
mod("1");
key("Enter");
mod("Enter");
await H.advance(1500);
return { empty, posts: posts(), asked, names: names() };
""",
    )
    assert "No pinned items" in result["empty"] and "History" in result["empty"]
    assert result["posts"] == result["asked"] == result["names"] == []


@pytest.mark.parametrize(
    "message", ["That pinned item changed. Choose it again.", "No saved text to copy."]
)
def test_copy_errors_remain_visible_and_allow_retry(tmp_path: Path, message: str):
    result = panel(
        tmp_path,
        PINS
        + "H.routes['/api/panel/pins/copy'] = () => "
        + f"({{ ok: false, error: {json.dumps(message)} }});"
        + """
await panelPins();
key("Enter");
await H.advance(1500);
return { foot: foot(), asked, step: P.pinStep, busy: P.copyingPin };
""",
    )
    assert result == {"foot": message, "asked": [], "step": True, "busy": False}


@pytest.mark.parametrize("change", ['typed("another query")', "panelClosed()", "PANEL.close()"])
def test_late_pin_list_cannot_replace_a_new_or_closed_view(tmp_path: Path, change: str):
    result = panel(
        tmp_path,
        PINS
        + """
let finish;
H.routes["/api/home/pins"] = () => new Promise(resolve => { finish = resolve; });
const loading = panelPins();
await H.advance(0);
"""
        + change
        + """;
finish({ ok: true, pins });
await loading;
return { pins: P.pins, step: P.pinStep };
""",
    )
    assert result == {"pins": [], "step": False}


def test_list_errors_preserve_the_query_and_do_not_expose_pins(tmp_path: Path):
    result = panel(
        tmp_path,
        PINS
        + """
typed("pinned");
H.routes["/api/home/pins"] = () => ({ ok: false, error: "Talkies is restarting" });
await panelPins();
return { foot: foot(), query: panelField().value, pins: P.pins, step: P.pinStep, asked };
""",
    )
    assert result == {
        "foot": "Talkies is restarting",
        "query": "pinned",
        "pins": [],
        "step": False,
        "asked": [],
    }


@pytest.mark.parametrize("change", ['typed("different")', 'key("Escape")', "panelClosed()"])
def test_late_copy_cannot_close_a_changed_view_and_duplicate_keys_copy_once(
    tmp_path: Path, change: str
):
    result = panel(
        tmp_path,
        PINS
        + """
let finish;
H.routes["/api/panel/pins/copy"] = () => new Promise(resolve => { finish = resolve; });
await panelPins();
key("Enter");
key("Enter");
await H.advance(0);
"""
        + change
        + """;
finish({ ok: true, copied: true });
await H.advance(1500);
return { posts: posts(), asked, busy: P.copyingPin, foot: foot() };
""",
    )
    assert len(result["posts"]) == 1
    assert result["posts"][0][0] == "/api/panel/pins/copy"
    assert result["asked"] == [] and result["busy"] is False
    assert "Copied" not in result["foot"]


def test_an_old_pin_row_cannot_copy_after_back_or_reloading_the_picker(tmp_path: Path):
    result = panel(
        tmp_path,
        PINS
        + """
await panelPins();
const old = PANEL.rows()[0];
key("Escape");
old.run();
H.routes["/api/home/pins"] = () => ({ ok: true, pins: pins.map(pin => ({ ...pin })) });
await panelPins();
old.run();
await H.advance(0);
return { posts: posts(), asked };
""",
    )
    assert result == {"posts": [], "asked": []}


def test_queued_close_does_not_close_a_new_query_and_pins_hide_meeting_join(tmp_path: Path):
    result = panel(
        tmp_path,
        PINS
        + """
await show({ next: { title: "Upcoming meeting", start: new Date().toISOString(), link: true } });
await panelPins();
const upcoming = strip();
mod("j");
key("Enter");
await H.advance(0);
typed("another");
await H.advance(1500);
return { upcoming, posts: posts(), asked, query: panelField().value };
""",
    )
    assert result["upcoming"] == ""
    assert len(result["posts"]) == 1 and result["posts"][0][0] == "/api/panel/pins/copy"
    assert result["asked"] == [] and result["query"] == "another"
