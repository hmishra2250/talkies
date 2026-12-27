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


@needs_node
def test_a_bulk_discard_stopped_part_way_refreshes_and_can_undo_what_changed(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        LIST
        + """
H.routes["/api/transcripts/4/status"] = () => ({ ok: false, error: "History is read-only" });
S.multi = new Set([5, 4, 3]);
await discardAction("bulk-discard");
const partial = {
  listed: listed(),
  statuses: rows.map((one) => one.status),
  selected: [...S.multi],
  said: nodes.toast.textContent,
  undo: TAKEN.done.at(-1)?.items || [],
};
await takeBack("undo");
return { partial, final: rows.map((one) => one.status), back: listed() };
""",
    )
    assert result["partial"]["listed"] == "4,3,2"
    assert result["partial"]["statuses"] == ["cancelled", "pasted", "failed", "pasted"]
    assert result["partial"]["undo"] == [5]
    assert result["partial"]["selected"] == [4, 3]
    assert "Discarded 1 dictation" in result["partial"]["said"]
    assert "History is read-only" in result["partial"]["said"]
    assert result["final"] == ["pasted", "pasted", "failed", "pasted"]
    assert result["back"] == "5,4,3,2"


@needs_node
def test_a_bulk_restore_stopped_part_way_keeps_undo_for_only_the_restored_items(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        LIST
        + """
rows[0].status = rows[1].status = "cancelled";
await setHistFilter(DISCARDED);
H.routes["/api/transcripts/4/status"] = () => ({ ok: false, error: "History is read-only" });
S.multi = new Set([5, 4]);
await discardAction("bulk-restore");
const restored = [listed(), nodes.toast.textContent, TAKEN.done.at(-1)?.items || []];
await takeBack("undo");
return { restored, statuses: rows.slice(0, 2).map((one) => one.status), back: listed() };
""",
    )
    assert result["restored"][0] == "4"
    assert "Restored 1 dictation" in result["restored"][1]
    assert "History is read-only" in result["restored"][1]
    assert result["restored"][2] == [5]
    assert result["statuses"] == ["cancelled", "cancelled"]
    assert result["back"] == "5,4"


@needs_node
def test_a_bulk_undo_stopped_part_way_can_be_retried_without_losing_the_step(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        LIST
        + """
S.multi = new Set([5, 4]);
await discardAction("bulk-discard");
const answer = H.routes["/api/transcripts/4/status"];
H.routes["/api/transcripts/4/status"] = () => ({ ok: false, error: "History is read-only" });
await takeBack("undo");
const refused = [TAKEN.done.length, listed(), nodes.toast.textContent];
H.routes["/api/transcripts/4/status"] = answer;
await takeBack("undo");
return { refused, final: [TAKEN.done.length, TAKEN.undone.length, listed(),
  rows.map((one) => one.status)] };
""",
    )
    assert result["refused"] == [1, "5,3,2", "History is read-only"]
    assert result["final"] == [0, 1, "5,4,3,2", ["pasted", "pasted", "failed", "pasted"]]


@needs_node
def test_a_bulk_permanent_delete_cannot_be_confirmed_twice_while_working(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        LIST
        + """
const finishes = [];
let calls = 0;
const answer = H.routes["/api/transcripts/5/delete"];
H.routes["/api/transcripts/5/delete"] = async () => {
  calls++;
  await new Promise((resolve) => { finishes.push(resolve); });
  return answer();
};
S.wiping = { ids: [5] };
const first = discardAction("wipe-confirm");
await H.settle();
const second = discardAction("wipe-confirm");
await H.settle();
await discardAction("wipe-cancel");
const waiting = [calls, S.wiping?.busy, /data-action="wipe-cancel" disabled/.test(wipeCard())];
finishes.forEach((finish) => finish());
await Promise.all([first, second]);
return { waiting, calls, left: rows.map((one) => one.id) };
""",
    )
    assert result == {"waiting": [1, True, True], "calls": 1, "left": [4, 3, 2]}


@needs_node
def test_partial_permanent_deletion_reports_what_was_removed_and_published(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        LIST
        + """
H.routes["/api/transcripts/5/delete"] = () => {
  rows.splice(rows.findIndex((one) => one.id === 5), 1);
  return { ok: true, pages: { said: "~/project.html still shows it." } };
};
H.routes["/api/transcripts/4/delete"] = () => ({ ok: false, error: "Recording is read-only" });
S.wiping = { ids: [5, 4] };
await wipe();
return { said: nodes.toast.textContent, tone: nodes.toast.dataset.tone,
  left: rows.map((one) => one.id) };
""",
    )
    assert result["left"] == [4, 3, 2]
    assert result["tone"] == "error"
    assert "Deleted 1 permanently" in result["said"]
    assert "~/project.html still shows it." in result["said"]
    assert "Recording is read-only" in result["said"]


@needs_node
def test_a_refused_permanent_deletion_preserves_the_existing_undo(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        LIST
        + """
S.multi = new Set([5, 4]);
await discardAction("bulk-discard");
H.routes["/api/transcripts/5/delete"] = () => ({ ok: false, error: "History is read-only" });
S.wiping = { ids: [5] };
await wipe();
const refused = [TAKEN.done.length, nodes.toast.textContent];
await takeBack("undo");
return { refused, final: rows.map((one) => one.status) };
""",
    )
    assert result["refused"] == [1, "History is read-only"]
    assert result["final"] == ["pasted", "pasted", "failed", "pasted"]


RECONCILE = """
for (const one of rows) H.routes[`/api/transcripts/${one.id}/state`] = () => {
  const current = rows.find((item) => item.id === one.id);
  return { ok: true, exists: Boolean(current), ...(current ? { status: current.status } : {}) };
};
"""


@needs_node
@pytest.mark.parametrize("restore", [False, True])
def test_bulk_status_recovers_a_saved_write_whose_reply_was_lost(
    tmp_path: Path, restore: bool
) -> None:
    result = run_page(
        tmp_path,
        LIST
        + RECONCILE
        + f"const restore = {str(restore).lower()};"
        + """
if (restore) {
  rows[0].status = rows[1].status = "cancelled";
  await setHistFilter(DISCARDED);
}
const before = rows.slice(0, 2).map((one) => one.status);
const save = H.routes["/api/transcripts/5/status"];
let lost = true;
H.routes["/api/transcripts/5/status"] = (request) => {
  const reply = save(request);
  if (lost) { lost = false; throw new Error("The connection closed after the write"); }
  return reply;
};
S.multi = new Set([5, 4]);
await discardAction(restore ? "bulk-restore" : "bulk-discard");
const changed = { undo: TAKEN.done.at(-1)?.items, said: nodes.toast.textContent,
  statuses: rows.slice(0, 2).map((one) => one.status),
  calls: H.sent("/api/transcripts/5/status").length };
await takeBack("undo");
return { before, changed, undone: rows.slice(0, 2).map((one) => one.status) };
""",
    )
    assert result["changed"]["undo"] == [5, 4]
    assert result["changed"]["calls"] == 1
    assert ("Restored 2" if restore else "Discarded 2") in result["changed"]["said"]
    assert result["changed"]["statuses"] == (["saved", "saved"] if restore else ["cancelled"] * 2)
    assert result["undone"] == result["before"]


@needs_node
def test_uncertain_status_keeps_remaining_selection_and_reports_unknown_outcome(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        LIST
        + RECONCILE
        + """
H.routes["/api/transcripts/4/status"] = () => { throw new Error("Disconnected"); };
H.routes["/api/transcripts/4/state"] = () => { throw new Error("Disconnected"); };
S.multi = new Set([5, 4, 3]);
await discardAction("bulk-discard");
return { selected: [...S.multi], undo: TAKEN.done.at(-1)?.items,
  said: nodes.toast.textContent, calls: H.sent("/api/transcripts/3/status").length };
""",
    )
    assert result["selected"] == [4, 3]
    assert result["undo"] == [5]
    assert result["calls"] == 0
    assert "Discarded 1" in result["said"]
    assert "couldn’t confirm" in result["said"]


@needs_node
def test_bulk_undo_recovers_a_lost_reply_without_replaying_the_write(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        LIST
        + RECONCILE
        + """
S.multi = new Set([5, 4]);
await discardAction("bulk-discard");
const save = H.routes["/api/transcripts/5/status"];
H.routes["/api/transcripts/5/status"] = (request) => {
  save(request);
  throw new Error("Disconnected after saving");
};
await takeBack("undo");
return { statuses: rows.slice(0, 2).map((one) => one.status),
  undo: TAKEN.done.length, redo: TAKEN.undone.length,
  calls: H.sent("/api/transcripts/5/status").length };
""",
    )
    assert result == {"statuses": ["pasted", "pasted"], "undo": 0, "redo": 1, "calls": 2}


@needs_node
def test_delete_lost_reply_checks_history_without_repeating_delete_or_claiming_file_cleanup(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        LIST
        + RECONCILE
        + """
H.routes["/api/transcripts/5/state"] = () => ({ ok: true,
  exists: rows.some((item) => item.id === 5),
  pages: { said: "~/project.html still shows it." } });
const remove = H.routes["/api/transcripts/5/delete"];
H.routes["/api/transcripts/5/delete"] = () => {
  remove();
  throw new Error("Disconnected after deletion");
};
S.drafts.set(5, "Private draft");
S.wiping = { ids: [5] };
await wipe();
return { calls: H.sent("/api/transcripts/5/delete").length,
  left: rows.map((one) => one.id), draft: S.drafts.has(5), said: nodes.toast.textContent,
  tone: nodes.toast.dataset.tone, undo: TAKEN.why };
""",
    )
    assert result["calls"] == 1
    assert result["left"] == [4, 3, 2] and result["draft"] is False
    assert "Removed 1 from History" in result["said"]
    assert "files" in result["said"] and "couldn’t confirm" in result["said"]
    assert "~/project.html still shows it." in result["said"]
    assert result["tone"] == "error" and result["undo"]


@needs_node
def test_delete_unknown_outcome_stops_batch_and_keeps_unresolved_items_selected(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        LIST
        + RECONCILE
        + """
rows[0].status = rows[1].status = "cancelled";
await setHistFilter(DISCARDED);
H.routes["/api/transcripts/5/delete"] = () => { throw new Error("Disconnected"); };
H.routes["/api/transcripts/5/state"] = () => { throw new Error("Disconnected"); };
S.multi = new Set([5, 4]);
S.wiping = { ids: [5, 4] };
await wipe();
return { selected: [...S.multi], calls: H.sent("/api/transcripts/4/delete").length,
  said: nodes.toast.textContent };
""",
    )
    assert result["selected"] == [5, 4]
    assert result["calls"] == 0
    assert "couldn’t confirm" in result["said"]
    assert "Deleted" not in result["said"]


@needs_node
def test_status_recovery_preserves_warning_when_server_errors_after_saving(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        LIST
        + RECONCILE
        + """
H.routes["/api/transcripts/5/status"] = ({ body }) => {
  rows[0].status = body.status;
  return { ok: false, error: "The held dictation could not be released" };
};
H.routes["/api/transcripts/5/state"] = () => ({ ok: true, exists: true,
  status: rows[0].status, pages: { said: "~/published.html still shows it." } });
S.multi = new Set([5, 4]);
await discardAction("bulk-discard");
return { changed: TAKEN.done.at(-1)?.items, said: nodes.toast.textContent,
  calls: H.sent("/api/transcripts/5/status").length };
""",
    )
    assert result["changed"] == [5] and result["calls"] == 1
    assert "~/published.html still shows it." in result["said"]
    assert "The held dictation could not be released" in result["said"]


@needs_node
def test_a_stalled_status_reply_is_checked_after_its_deadline(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        LIST
        + RECONCILE
        + """
H.routes["/api/transcripts/5/status"] = ({ body }) => {
  rows[0].status = body.status;
  return new Promise(() => {});
};
S.multi = new Set([5, 4]);
let settled = false;
const pending = discardAction("bulk-discard").then(() => { settled = true; });
await H.advance(7000);
const before = { settled, calls: H.sent("/api/transcripts/4/status").length };
await H.advance(2000);
if (!settled) return { before, settled };
await pending;
return { before, settled, changed: TAKEN.done.at(-1)?.items,
  calls: H.sent("/api/transcripts/5/status").length };
""",
    )
    assert result == {
        "before": {"settled": False, "calls": 0},
        "settled": True,
        "changed": [5, 4],
        "calls": 1,
    }


@needs_node
def test_unavailable_delete_state_never_counts_as_missing(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        LIST
        + RECONCILE
        + """
rows[0].status = rows[1].status = "cancelled";
await setHistFilter(DISCARDED);
H.routes["/api/transcripts/5/delete"] = () => { throw new Error("Disconnected"); };
H.routes["/api/transcripts/5/state"] = () => ({ ok: true });
S.wiping = { ids: [5, 4] };
await wipe();
return { said: nodes.toast.textContent, calls: H.sent("/api/transcripts/4/delete").length,
  undo: TAKEN.why };
""",
    )
    assert result["calls"] == 0 and not result["undo"]
    assert "couldn’t confirm" in result["said"]
    assert "Removed" not in result["said"] and "Deleted" not in result["said"]


@needs_node
def test_lost_discard_reply_during_delete_stops_before_any_delete_request(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        LIST
        + RECONCILE
        + """
H.routes["/api/transcripts/5/status"] = () => { throw new Error("Disconnected"); };
H.routes["/api/transcripts/5/state"] = () => ({ ok: true, exists: false });
S.wiping = { ids: [5, 4] };
await wipe();
return { said: nodes.toast.textContent, calls: H.requests.filter((one) =>
  one.path.endsWith("/delete") && one.method === "POST").length };
""",
    )
    assert result["calls"] == 0
    assert "couldn’t confirm the change" in result["said"]
    assert "Removed" not in result["said"] and "Deleted" not in result["said"]
