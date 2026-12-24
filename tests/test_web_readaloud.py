"""Read aloud, asked for from the window: what is offered, and what is sent."""

from __future__ import annotations

from pathlib import Path

from test_web_app import run_page

PAGE = """
S.settings = { options: { read_key: "ctrl+super+r" } };
H.routes["/api/read"] = () => ({ ok: true });
const said = { id: 4, mode: "dictation", status: "pasted", text: "Hello Priya", metadata: {} };
const met = { id: 5, mode: "meeting", status: "saved", text: "[You] Hello",
  metadata: { summary: "**In short:** It works." } };
"""


def test_an_item_is_read_and_a_meetings_notes_rather_than_all_of_it(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
await readOut(said);
await readOut(met);
return { sent: H.sent("/api/read").map((r) => r.body),
  menu: itemCommands(said).some((one) => one.action === "read-out"),
  meeting: moreMenu(met) };
""",
    )
    assert result["sent"] == [
        {"transcript_id": 4},
        {"transcript_id": 5, "text": "**In short:** It works."},
    ]
    assert result["menu"] and "Read the notes aloud" in result["meeting"]


def test_nothing_is_offered_for_what_has_no_words_or_an_older_service(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
const failed = canRead({ ...said, status: "failed" });
const empty = canRead({ ...said, text: "" });
S.settings = { options: {} };
return [failed, empty, canRead(said)];
""",
    )
    assert result == [False, False, False]
