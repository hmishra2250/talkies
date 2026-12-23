"""History after a recording was transcribed again (web/js): the text before is put back, and a text
the user corrected is replaced only once they say so in the page."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_web_app import run_page

HISTORY = """
const at = new Date(Date.now() - 60000).toISOString();
let item = { id: 5, mode: "dictation", status: "pasted", text: "The new text",
  raw_text: "the new text", app_name: "Slack", words: 3, created_at: at, edited: false,
  audio_path: "/r/5.wav",
  metadata: { before: { newer: false, corrected: true, mode: "Exact" } } };
H.routes["/api/history"] = () => ({ ok: true, items: [item] });
H.routes["/api/transcripts/5/put-back"] = () => {
  item = { ...item, text: "The old text", edited: true,
    metadata: { before: { newer: true, corrected: false, mode: null } } };
  return { ok: true, item };
};
H.routes["/api/transcripts/5/retry"] = () => {
  item = { ...item, text: "What the other heard", edited: false };
  return { ok: true, item };
};
const click = (dataset) =>
  onClick({ target: { closest: (sel) => (sel === "[data-action]" ? { dataset } : null) } });
const page = () => region("detail").innerHTML;
const sent = (end) => H.sent(`/api/transcripts/5/${end}`).map((r) => r.body);
go("history");
await H.advance(0);
S.sel = 5;
updateHistory();
"""


def test_the_text_before_is_put_back_and_the_new_one_offered(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        HISTORY
        + """
const says = "The text before is kept, with your corrections. It was made in Exact.";
const kept = page().includes(says);
await click({ action: "put-back" });
await H.advance(0);
const after = { text: S.hist.items[0].text, offers: page().includes(">Use the new text<") };
// The old text was the user's own: asked before it is replaced again.
await click({ action: "put-back" });
const asks = page().includes("Replace the text you corrected?");
await click({ action: "replace-cancel" });
const cancelled = !page().includes("Replace the text you corrected?");
await click({ action: "put-back" });
const before = sent("put-back").length;
await click({ action: "replace-confirm" });
return { kept, after, asks, cancelled, before, sent: sent("put-back") };
""",
    )
    assert result == {
        "kept": True,
        "after": {"text": "The old text", "offers": True},
        "asks": True,
        "cancelled": True,
        "before": 1,
        "sent": [{}, {"replace_corrected": True}],
    }


@pytest.mark.parametrize(
    ("mode", "says"),
    [
        ("dictation", "Yours is kept, and you can put it back."),
        ("note", "Yours is kept, and you can put it back."),
        ("meeting", "Yours can’t be put back afterwards."),
    ],
)
def test_another_models_words_replace_a_corrected_text_only_when_agreed_to(
    tmp_path: Path, mode: str, says: str
) -> None:
    result = run_page(
        tmp_path,
        HISTORY
        + f"""
item = {{ ...item, mode: "{mode}", edited: true, metadata: {{ model: "one" }} }};
S.hist.items = [item];
S.models = {{ installed: ["one", "two"], current: "one" }};
S.compare = {{ id: 5, model: "two", text: "What the other heard", seconds: 1, loaded: false }};
updateHistory();
await click({{ action: "compare-use" }});
const asked = {{ says: page().includes("{says}"), sent: sent("retry").length }};
await click({{ action: "replace-confirm" }});
await H.advance(0);
return {{ asked, sent: sent("retry"), text: S.hist.items[0].text, open: Boolean(S.compare) }};
""",
    )
    assert result == {
        "asked": {"says": True, "sent": 0},
        "sent": [{"replace_corrected": True, "model": "two"}],
        "text": "What the other heard",
        "open": False,
    }
