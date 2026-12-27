"""Throwing away: what is discarded leaves History's list, one at a time or many at once."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_web_app import NODE, run_page

from talkies.dashboard import _DashboardContext
from talkies.store import TranscriptStore


def test_the_service_counts_the_discarded_and_leaves_them_out(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    for text, status in (
        ("The lease is signed", "pasted"),
        ("A private thing about the lease", "cancelled"),
        ("Something else", "cancelled"),
        ("", "failed"),
    ):
        store.save(
            mode="dictation",
            text=text,
            audio_path=tmp_path / "a.wav",
            note_path=None,
            metadata={"error": "x"} if status == "failed" else {},
            status=status,
        )
    context = _DashboardContext(target=None, store=store)
    whole = context.history(limit=50)
    assert len(whole["items"]) == 4 and "discarded" not in whole
    listed = context.history(limit=50, discarded=False)
    assert [item["status"] for item in listed["items"]] == ["failed", "pasted"]
    assert listed["discarded"] == 2
    found = context.history(limit=50, query="lease", discarded=False)
    assert [item["text"] for item in found["items"]] == ["The lease is signed"]
    assert (found["total"], found["discarded"]) == (1, 1)
    only = context.history(limit=50, status="cancelled")
    assert {item["status"] for item in only["items"]} == {"cancelled"}


needs_node = pytest.mark.skipif(NODE is None, reason="node runs the window's script")

# A small History that answers as the service does: status, delete, and the list by its filter.
LIST = """
const today = new Date(Date.now() - 60000).toISOString();
const row = (id, text, more = {}) => (
  { id, mode: "dictation", status: "pasted", text, created_at: today, metadata: {}, ...more }
);
const rows = [
  row(5, "Fifth"),
  row(4, "Fourth"),
  row(3, "", { status: "failed", audio_path: "a.wav", metadata: { error: "x" } }),
  row(2, "Second", { created_at: "2026-01-02T10:00:00+00:00" }),
];
const isOut = (one) => one.status === "cancelled";
H.routes["/api/history"] = ({ query }) => {
  const kept = query.get("discarded") === "no" ? rows.filter((one) => !isOut(one)) : rows;
  const items = query.get("status") === "cancelled" ? rows.filter(isOut) : kept;
  const discarded = rows.filter(isOut).length;
  return { ok: true, items: items.map((one) => ({ ...one })), has_more: false, discarded };
};
for (const one of rows) {
  H.routes[`/api/transcripts/${one.id}/status`] = ({ body }) => {
    one.status = body.status;
    return { ok: true, item: { ...one } };
  };
  H.routes[`/api/transcripts/${one.id}/delete`] = () => {
    rows.splice(rows.indexOf(one), 1);
    return { ok: true, message: "Deleted", left: [] };
  };
}
S.page = "history"; S.hist.filter = "all";
await loadHistory({ reset: true });
const listed = () => S.hist.items.map((item) => item.id).join();
"""


@needs_node
def test_a_discarded_item_leaves_the_list_and_comes_back(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        LIST
        + """
S.sel = 4;
await setStatus(S.hist.items[1], "cancelled");
const out = { listed: listed(), next: S.sel };
await takeBack("undo");
await H.settle();
return { ...out, back: S.hist.items.some((one) => one.id === 4), status: rows[1].status };
""",
    )
    # The next one is chosen, where the eye is.
    assert result == {"listed": "5,3,2", "next": 3, "back": True, "status": "pasted"}


@needs_node
def test_several_are_discarded_restored_and_deleted_together(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        LIST
        + """
const state = () => rows.map((one) => one.status[0]).join("");
const seen = {};
S.multi = new Set([5, 3]);
seen.card = bulkCard();
await discardAction("bulk-discard");
seen.first = [listed(), S.multi.size, state(), discardedEnd().includes("Discarded, 2")];
await takeBack("undo");
seen.undone = state();
await takeBack("redo");
seen.redone = state();
await setHistFilter(DISCARDED);
seen.gone = listed();
S.multi = new Set([5, 3]);
seen.goneCard = bulkCard();
await discardAction("bulk-wipe");
seen.asks = bulkCard().includes("Delete both permanently?");
seen.kept = rows.length;
await discardAction("wipe-cancel");
seen.cancelled = !bulkCard().includes("alertdialog");
await discardAction("bulk-wipe");
await discardAction("wipe-confirm");
seen.left = rows.map((one) => one.id).join();
return seen;
""",
    )
    assert 'data-action="bulk-discard"' in result["card"]
    assert "bulk-restore" not in result["card"]
    assert result["first"] == ["4,2", 0, "cpcp", True]
    assert (result["undone"], result["redone"]) == ("ppfp", "cpcp")
    assert result["gone"] == "5,3"
    assert "bulk-restore" in result["goneCard"] and "bulk-discard" not in result["goneCard"]
    assert result["asks"] and result["kept"] == 4  # nothing goes before the second yes
    assert result["cancelled"] and result["left"] == "4,2"


@needs_node
def test_several_discarded_name_each_page_that_still_shows_one_of_them(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        LIST
        + """
const on = { 5: "~/a.html still shows it.", 4: "~/a.html still shows it.",
  3: "~/b.html still shows it." };
for (const id of [5, 4, 3]) {
  const answer = H.routes[`/api/transcripts/${id}/status`];
  // A private one is on it still once it is restored, which is nothing new to say then.
  H.routes[`/api/transcripts/${id}/status`] = (request) => {
    const { item } = answer(request);
    return { ok: true, item: { ...item, pages: { said: on[id] } } };
  };
}
const said = [];
const step = async (what) => {
  await what();
  await H.settle();
  said.push(nodes.toast.textContent);
};
S.multi = new Set([5, 4, 3]);
await step(() => discardAction("bulk-discard"));
await step(() => takeBack("undo"));
await step(() => takeBack("redo"));
await step(() => setStatus({ id: 3, status: "cancelled" }, "saved"));
return said;
""",
    )
    many = "Discarded 3 dictations. They are under Discarded until you delete them."
    named = f"{many} ~/a.html still shows it. ~/b.html still shows it."
    assert result == [named, "Restored 3 dictations", named, "Restored"]


@needs_node
def test_todays_dictations_are_discarded_and_older_ones_stay(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        LIST
        + """
await discardToday();
const seen = { state: rows.map((one) => one.status[0]).join("") };
await setHistFilter(DISCARDED);
await discardAction("wipe-all");
seen.asks = discardedNote().includes("Delete all 3 permanently?");
await discardAction("wipe-confirm");
return { ...seen, left: rows.map((one) => one.id).join() };
""",
    )
    assert result == {"state": "cccp", "asks": True, "left": "2"}
