"""A saved meeting's sensitive words are previewed and deliberately removed once."""

from pathlib import Path

import pytest
from test_web_app import MEETING, run_page
from test_web_meeting import TALK

REDACT = (
    MEETING
    + TALK
    + """
redactSheet.showModal = () => { redactSheet.open = true; };
redactSheet.close = () => { redactSheet.open = false; };
const safe = { ...talk(), text: "The [removed] are approved.", audio_path: null,
  raw_text: "The [removed] are approved.", metadata: {} };
H.routes["/api/meeting/redact/preview"] = () => ({ ok: true, token: "saved-7",
  matches: 2, text: "The [removed] are approved.",
  effects: ["Delete the entire retained audio", "Clear generated notes and chat"],
  files: ["/home/sam/private.wav"],
  warning: "Provider copies and exports can still contain the words.",
  pages: { said: "Published page Client still shows this meeting." } });
H.routes["/api/meeting/redact"] = () => ({ ok: true, item: safe, redacted: true,
  left: [], kept: [], message: "Sensitive words removed." });
await open(talk());
const footer = () => redactSheet.querySelector('[data-part="redact-foot"]').innerHTML;
const previewHtml = () => redactSheet.querySelector('[data-part="redact-preview"]').innerHTML;
"""
)


def test_removal_requires_a_preview_and_acknowledgement(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        REDACT
        + """
await press({ action: "redact-open" });
const begun = { opened: redactSheet.open, foot: footer() };
typeRedact("screens");
await applyRedact();
await previewRedact();
const preview = previewHtml();
await applyRedact();
const unconfirmed = H.sent("/api/meeting/redact").length;
redacting.sure = true;
await applyRedact();
return { begun, preview, unconfirmed, sent: H.sent("/api/meeting/redact").map((r) => r.body),
  done: footer(), text: shownItem().text, audio: shownItem().audio_path, undo: TAKEN.why };
""",
    )
    assert result["begun"]["opened"]
    assert 'data-redact="apply" disabled' in result["begun"]["foot"]
    assert "2 matches" in result["preview"]
    for expected in (
        "[removed]",
        "entire retained audio",
        "Published page Client",
        "Provider copies",
    ):
        assert expected in result["preview"]
    assert result["unconfirmed"] == 0
    assert result["sent"] == [{"id": 7, "phrase": "screens", "token": "saved-7", "confirm": True}]
    assert "Sensitive words removed" in result["done"]
    assert "screens" not in result["text"]
    assert result["audio"] is None
    assert "cannot be undone" in result["undo"]


def test_changing_the_phrase_invalidates_a_preview_and_late_response(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        REDACT
        + """
openRedact(shownItem());
typeRedact("screens");
await previewRedact();
redacting.sure = true;
typeRedact("another phrase");
await applyRedact();
const invalidated = { preview: redacting.preview, sure: redacting.sure };
let respond;
H.routes["/api/meeting/redact/preview"] = () => new Promise((resolve) => { respond = resolve; });
const waiting = previewRedact();
await H.advance(0);
typeRedact("changed again");
respond({ ok: true, token: "old", matches: 1, text: "OLD SECRET" });
await waiting;
return { invalidated, phrase: redacting.phrase, preview: redacting.preview,
  html: previewHtml(), sent: H.sent("/api/meeting/redact").length };
""",
    )
    assert result["invalidated"] == {"preview": None, "sure": False}
    assert result["phrase"] == "changed again"
    assert result["preview"] is None
    assert "OLD SECRET" not in result["html"]
    assert result["sent"] == 0


def test_cancelled_preview_cannot_change_the_next_dialog(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        REDACT
        + """
openRedact(shownItem());
typeRedact("screens");
let respond;
H.routes["/api/meeting/redact/preview"] = () => new Promise((resolve) => { respond = resolve; });
const waiting = previewRedact();
await H.advance(0);
closeRedact();
const closed = redactSheet.innerHTML;
openRedact(shownItem());
respond({ ok: true, token: "old", matches: 1, text: "OLD SECRET" });
await waiting;
return { closed, phrase: redacting.phrase, preview: redacting.preview, html: previewHtml(),
  sent: H.sent("/api/meeting/redact").length };
""",
    )
    assert result == {"closed": "", "phrase": "", "preview": None, "html": "", "sent": 0}


@pytest.mark.parametrize("kind", ["draft", "mine", "writing", "chat"])
def test_unsaved_edits_or_running_work_stay_intact(tmp_path: Path, kind: str) -> None:
    result = run_page(
        tmp_path,
        REDACT
        + f'const kind = "{kind}";'
        + """
if (kind === "draft") S.drafts.set(7, { from: shownItem().text, text: "My correction" });
if (kind === "mine") S.mine.set(7, { text: "My new note", saved: "" });
if (kind === "writing") S.writing.push(7);
if (kind === "chat") S.chat = { ...S.chat, target: { transcript_id: 7 }, busy: true };
openRedact(shownItem());
return { opened: Boolean(redactSheet.open), error: nodes.toast.textContent,
  draft: S.drafts.get(7)?.text, mine: S.mine.get(7)?.text };
""",
    )
    assert result["opened"] is False
    assert "Save your edits" in result["error"]
    if kind == "draft":
        assert result["draft"] == "My correction"
    if kind == "mine":
        assert result["mine"] == "My new note"


def test_apply_runs_once_and_waits_before_closing(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        REDACT
        + """
openRedact(shownItem());
typeRedact("screens");
await previewRedact();
redacting.sure = true;
let respond;
H.routes["/api/meeting/redact"] = () => new Promise((resolve) => { respond = resolve; });
const first = applyRedact();
await H.advance(0);
await applyRedact();
closeRedact();
const waiting = { open: redactSheet.open, busy: redacting.busy,
  sent: H.sent("/api/meeting/redact").length };
respond({ ok: true, item: safe, redacted: true });
await first;
return { waiting, busy: redacting.busy, preview: redacting.preview };
""",
    )
    assert result == {
        "waiting": {"open": True, "busy": "apply", "sent": 1},
        "busy": "",
        "preview": None,
    }


def test_a_stale_or_refused_apply_needs_a_new_preview(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        REDACT
        + """
openRedact(shownItem());
typeRedact("screens");
await previewRedact();
redacting.sure = true;
H.routes["/api/meeting/redact"] = () => ({
  ok: false, error: "This meeting changed. Preview again." });
await applyRedact();
await applyRedact();
return { text: shownItem().text, error: redacting.error, preview: redacting.preview,
  sure: redacting.sure, sent: H.sent("/api/meeting/redact").length };
""",
    )
    assert "screens" in result["text"]
    assert "Preview again" in result["error"]
    assert result["preview"] is None
    assert result["sure"] is False
    assert result["sent"] == 1


def test_a_lost_response_refreshes_the_meeting_without_repeating_removal(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        REDACT
        + """
openRedact(shownItem());
typeRedact("screens");
await previewRedact();
redacting.sure = true;
H.routes["/api/meeting/redact"] = () => {
  H.routes["/api/transcripts/7"] = () => ({ ok: true, item: safe });
  throw new Error("lost");
};
await applyRedact();
await applyRedact();
return { text: shownItem().text, error: redacting.error, sent: H.sent("/api/meeting/redact").length,
  preview: redacting.preview };
""",
    )
    assert result["text"] == "The [removed] are approved."
    assert "uncertain" in result["error"]
    assert result["sent"] == 1
    assert result["preview"] is None


def test_success_clears_cached_sources_and_reports_remaining_copies(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        REDACT
        + """
openRedact(shownItem());
typeRedact("screens");
await previewRedact();
redacting.sure = true;
S.proofs.set(7, { secret: "screens" });
S.peaks.set(7, [1, 2]);
P.words.set(7, shownItem());
S.recall = { text: "screens" };
S.askMtg.result = { answer: "screens" };
H.routes["/api/meeting/redact"] = () => ({ ok: true, item: safe, redacted: true,
  left: ["/home/sam/<copy>.wav"], kept: ["Claude"],
  pages: { said: "Published page Client still contains a copy." } });
await applyRedact();
return { cached: [S.proofs.has(7), S.peaks.has(7), P.words.has(7)],
  recall: S.recall, answer: S.askMtg.result, html: footer() };
""",
    )
    assert result["cached"] == [False, False, False]
    assert result["recall"] is None and result["answer"] is None
    assert "&lt;copy&gt;.wav" in result["html"]
    assert "Claude" in result["html"]
    assert "Published page Client" in result["html"]


def test_no_matches_or_an_unsafe_preview_cannot_be_applied(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        REDACT
        + """
openRedact(shownItem());
typeRedact("screens");
H.routes["/api/meeting/redact/preview"] = () => ({ ok: true, token: "zero", matches: 0,
  text: "<script>private</script>", effects: ["<b>secret</b>"] });
await previewRedact();
redacting.sure = true;
await applyRedact();
return { preview: previewHtml(), foot: footer(), sent: H.sent("/api/meeting/redact").length };
""",
    )
    assert "0 matches" in result["preview"]
    assert "<script>" not in result["preview"]
    assert "&lt;script&gt;private&lt;/script&gt;" in result["preview"]
    assert "&lt;b&gt;secret&lt;/b&gt;" in result["preview"]
    assert 'data-redact="apply" disabled' in result["foot"]
    assert result["sent"] == 0


def test_reopening_a_meeting_reports_interrupted_cleanup_and_retries_only_its_old_chat(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        REDACT
        + """
const item = { ...safe, metadata: { redacted: "rev", redaction_cleanup_error: true,
  redaction_left: ["/shared/<old>.wav"], redaction_chat_pending: true } };
serve(item);
await loadMeeting();
updateMeeting();
const before = html("mt-said");
H.routes["/api/meeting/redact/retry-chat"] = () => ({ok: true, kept:["Claude"]});
await press({action:"redact-retry-chat"});
const waiting = html("mt-said");
H.routes["/api/meeting/redact/retry-chat"] = () => ({ok: true, cleared:true});
await press({action:"redact-retry-chat"});
return {before, waiting, after:html("mt-said"),
  sent:H.sent("/api/meeting/redact/retry-chat").map((r) => r.body),
  clear:H.sent("/api/meeting/chat/clear").length};
""",
    )
    assert "interrupted" in result["before"] and "shared" in result["before"]
    assert "redact-retry-chat" in result["before"] and "redact-retry-chat" in result["waiting"]
    assert "redact-retry-chat" not in result["after"]
    assert "&lt;old&gt;.wav" in result["after"] and "<old>" not in result["after"]
    assert result["sent"] == [{"transcript_id": 7}] * 2 and result["clear"] == 0


def test_cancel_preserves_work_elsewhere_and_sends_no_mutation(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        REDACT
        + """
S.drafts.set(99, { from: "Earlier", text: "Keep my other draft" });
openRedact(shownItem());
typeRedact("screens");
await previewRedact();
const foot = footer();
closeRedact();
return { foot, text: shownItem().text, other: S.drafts.get(99).text,
  sent: H.sent("/api/meeting/redact").length, open: redactSheet.open };
""",
    )
    for scope in (
        "entire retained audio",
        "title",
        "speaker labels",
        "typed notes",
        "generated notes",
    ):
        assert scope in result["foot"]
    assert "screens" in result["text"]
    assert result["other"] == "Keep my other draft"
    assert result["sent"] == 0
    assert result["open"] is False


@pytest.mark.parametrize(
    "path", ["/api/transcripts/7", "/api/history?limit=40", "/api/proofs?ids=7"]
)
def test_a_read_started_before_removal_cannot_restore_the_old_text(
    tmp_path: Path, path: str
) -> None:
    result = run_page(
        tmp_path,
        REDACT
        + f'const path = "{path}";'
        + """
let respond;
H.routes[path.split("?")[0]] = () => new Promise((resolve) => { respond = resolve; });
const waiting = getJson(path).then(() => "stale accepted", (error) => error.message);
await H.advance(0);
forgetRedactedView(safe);
respond({ ok: true, item: talk(), items: [talk()] });
const answer = await waiting;
return { answer, text: shownItem().text };
""",
    )
    assert result == {
        "answer": "The meeting changed. Try again.",
        "text": "The [removed] are approved.",
    }


def test_audio_requested_before_removal_cannot_start_afterwards(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        "const actualLoadPlayer = loadPlayer;\n"
        + REDACT
        + """
let respond;
fetchAudio = () => new Promise((resolve) => { respond = resolve; });
loadPlayer = actualLoadPlayer;
const waiting = playFrom(shownItem(), 0);
await H.advance(0);
forgetRedactedView(safe);
respond({});
await waiting;
return { playing: S.playing, loaded: S.playerFor ?? null, text: shownItem().text };
""",
    )
    assert result == {"playing": None, "loaded": None, "text": "The [removed] are approved."}


@pytest.mark.parametrize("refresh_fails", [False, True])
def test_an_error_after_the_write_does_not_leave_old_words_on_screen(
    tmp_path: Path, refresh_fails: bool
) -> None:
    result = run_page(
        tmp_path,
        REDACT
        + f"const fails = {str(refresh_fails).lower()};"
        + """
openRedact(shownItem());
typeRedact("screens");
const field = redactSheet.querySelector('[data-redact-phrase="phrase"]');
field.value = "screens";
await previewRedact();
redacting.sure = true;
H.routes["/api/meeting/redact"] = () => {
  H.routes["/api/transcripts/7"] = () => fails
    ? {ok: false, error: "Connection lost"}
    : {ok: true, item: safe};
  return {ok: false, error: "Cleanup failed"};
};
await applyRedact();
return {text: shownItem()?.text, phrase: redacting.phrase, value: field.value,
  error: redacting.error, requests: H.sent("/api/meeting/redact").length};
""",
    )
    assert result["requests"] == 1
    assert result["phrase"] == result["value"] == ""
    assert "Cleanup failed" in result["error"]
    if refresh_fails:
        assert not result["text"]
        assert "refresh" in result["error"]
    else:
        assert result["text"] == "The [removed] are approved."
