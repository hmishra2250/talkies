"""History (web/js) says when some speech of a dictation gave no words, and transcribes it again."""

from __future__ import annotations

from pathlib import Path

from test_web_app import run_page

HISTORY = """
const at = new Date(Date.now() - 60000).toISOString();
let item = { id: 5, mode: "dictation", status: "saved", text: "The build is green",
  raw_text: "The build is green", app_name: "Slack", words: 4, created_at: at,
  audio_path: "/kept/a.wav", metadata: { words_missing: 3.2 } };
H.routes["/api/history"] = () => ({ ok: true, items: [item] });
H.routes["/api/transcripts/5/again"] = () => ({ ok: true, offered: true, modes: [] });
H.routes["/api/transcripts/5/retry"] = () => {
  item = { ...item, text: "The build is green and the tests pass", words: 8,
    raw_text: "The build is green and the tests pass", metadata: { retried: true } };
  return { ok: true, item };
};
const click = (dataset) =>
  onClick({ target: { closest: (sel) => (sel === "[data-action]" ? { dataset } : null) } });
go("history");
await H.advance(0);
S.sel = 5;
updateHistory();
await H.advance(0);
const page = () => region("detail").innerHTML;
const show = (change) => { item = { ...item, ...change }; replaceItem(item); updateHistory();
  return { said: page().includes("of speech gave no words"),
    again: page().split(">Transcribe again<").length - 1,
    none: page().includes("There is no recording to transcribe again.") }; };
"""


def test_history_says_how_much_speech_gave_no_words_and_transcribes_it_again(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        HISTORY
        + """
const said = page().includes("About 3 seconds of speech gave no words, so some may be missing.");
await click({ action: "again" });
await H.advance(0);
return { said, sent: H.sent("/api/transcripts/5/retry").map((r) => r.body),
  text: page().includes("and the tests pass"), after: show({}) };
""",
    )
    assert result == {
        "said": True,
        "sent": [{}],
        "text": True,
        "after": {"said": False, "again": 1, "none": False},
    }


def test_transcribing_again_is_offered_once_and_only_where_there_is_a_recording(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        HISTORY
        + """
const hole = item.metadata;
const kept = show({});
const gone = show({ audio_path: null });
const rewrite = show({ audio_path: "/kept/a.wav",
  metadata: { ...hole, transform: { app: "Slack", instruction: "Shorter", original: "x" } } });
const edited = show({ metadata: hole, edited: true });
show({ metadata: { ...hole, send_held: true, submitted: false }, edited: false });
const held = page().includes("That is why Return was not pressed after “press enter”.");
return { kept, gone, rewrite, edited, held };
""",
    )
    assert result == {
        "kept": {"said": True, "again": 1, "none": False},
        "gone": {"said": True, "again": 0, "none": True},
        "rewrite": {"said": True, "again": 1, "none": False},  # rewritten again as well
        "edited": {"said": False, "again": 1, "none": False},  # asked about first
        "held": True,
    }
