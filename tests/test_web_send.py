"""Send to other tools in the window (web/js): Settings adds destinations and sets what each
gets after a write-up; a meeting's pane shows exactly what will go, sends it, and says plainly
when that failed, with Try again."""

from __future__ import annotations

from pathlib import Path

from test_web_app import run_page

PAGE = """
const SLACK = { id: "d1", kind: "slack", kind_label: "Slack", name: "Team",
  where: "hooks.slack.com", auto_send: false, auto_parts: ["notes"], has_secret: true };
let dests = [SLACK];
H.routes["/api/destinations"] = ({ method, body }) => {
  if (method === "GET") return { ok: true, destinations: dests };
  if (body.action === "save" && !body.url && !body.id)
    return { ok: false, error: "Paste the address to send to",
      fields: { url: "Paste the address to send to" } };
  if (body.action === "save") {
    const made = { ...SLACK, id: body.id || "d2", kind: body.kind, name: body.name,
      kind_label: body.kind === "notion" ? "Notion" : "Webhook", where: "hooks.example" };
    dests = [...dests.filter((d) => d.id !== made.id), made];
    return { ok: true, destinations: dests, destination: made };
  }
  if (body.action === "auto") {
    dests = dests.map((d) => (d.id === body.id ? { ...d, auto_send: body.on,
      auto_parts: body.parts || d.auto_parts } : d));
    return { ok: true, destinations: dests, destination: dests.find((d) => d.id === body.id) };
  }
  dests = dests.filter((d) => d.id !== body.id);
  return { ok: true, destinations: dests };
};
globalThis.FormData = class { constructor(form) { this.form = form; }
  get(name) { return name in this.form.values ? this.form.values[name] : null; } };
const form = (name, values) => onSubmit({ preventDefault() {},
  target: { closest: (sel) => (sel === `[data-form="${name}"]` ? { values } : null) } });
const click = (dataset) =>
  onClick({ target: { closest: (sel) => (sel === "[data-action]" ? { dataset } : null) } });
const change = (input, value, extra = {}) =>
  onChange({ target: { dataset: { input, ...extra }, value } });
"""

MEETING = """
const meeting = { id: 7, mode: "meeting", status: "saved", text: "hello", words: 1,
  created_at: new Date().toISOString(), metadata: { summary: "- ship it" } };
let sendAnswer = { ok: true, sent: true, message: "Sent to Team" };
H.routes["/api/transcripts/7/send"] = ({ body }) => body.preview
  ? { ok: true, preview: { method: "POST", address: "https://hooks.slack.com/•••••• (secret)",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: body.parts.join("+") }), more: "", fingerprint: "fp1" } }
  : sendAnswer;
H.routes["/api/transcripts/7"] = () => ({ ok: true, item: { ...meeting, metadata: {
  ...meeting.metadata, sends: { d1: { name: "Team", at: new Date().toISOString(), ok: false,
    error: "Slack answered 404 Not Found: no_service", parts: ["notes"] } } } } });
H.routes["/api/history"] = () => ({ ok: true, items: [meeting] });
go("history");
await H.advance(0);
const detail = () => nodes.page.querySelector('[data-region="detail"]').innerHTML;
"""


def test_settings_adds_a_destination_and_sets_what_it_gets_by_itself(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
go("settings");
await H.advance(0);
const page = () => nodes.page.innerHTML;
const listed = page().includes("<h2>Send to other tools</h2>")
  && page().includes("Sends to hooks.slack.com")
  && page().includes('<option value="" selected>Only when you press Send</option>');
const secretless = !page().includes("hooks.slack.com/services");
await click({ action: "dest-new" });
change("dest-kind", "notion");
const notion = page().includes('name="token"') && page().includes("notion.so/my-integrations");
change("dest-kind", "webhook");
onInput({ target: { dataset: { input: "dest-url" }, value: "https://hooks.example/abc" } });
const unsaved = hasUnsavedWork();
await form("dest", { name: "Zapier", url: "" });
const refused = page().split("Paste the address to send to").length - 1 === 1;
await form("dest", { name: "Zapier", url: "https://hooks.example/abc" });
const sent = H.sent("/api/destinations").pop().body;
change("dest-auto", "notes,transcript", { id: "d1" });
await H.advance(0);
const auto = H.sent("/api/destinations").pop().body;
return { listed, secretless, notion, unsaved, refused, sent, auto, toast: nodes.toast.textContent,
  closed: S.dest.open };
""",
    )
    assert result == {
        "listed": True,
        "secretless": True,
        "notion": True,
        "unsaved": True,
        "refused": True,
        "sent": {
            "action": "save",
            "kind": "webhook",
            "name": "Zapier",
            "url": "https://hooks.example/abc",
        },
        "auto": {"action": "auto", "id": "d1", "on": True, "parts": ["notes", "transcript"]},
        "toast": "Team gets the notes and transcript after a write-up you ask for",
        "closed": False,
    }


def test_a_meeting_shows_what_will_go_then_sends_it(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + MEETING
        + """
openSend(shownItem());
await H.advance(0);
const asked = H.sent("/api/transcripts/7/send").map((r) => r.body);
const shown = detail().includes("Exactly what will be sent") && detail().includes("notes")
  && detail().includes(">Send to Team<");
await click({ action: "send-part", part: "transcript" });
await H.advance(0);
const both = H.sent("/api/transcripts/7/send").pop().body;
await click({ action: "send-go" });
await H.advance(0);
return { asked, shown, both, sent: H.sent("/api/transcripts/7/send").pop().body,
  toast: nodes.toast.textContent, closed: S.send };
""",
    )
    assert result == {
        "asked": [{"destination": "d1", "parts": ["notes"], "preview": True}],
        "shown": True,
        "both": {"destination": "d1", "parts": ["notes", "transcript"], "preview": True},
        "sent": {"destination": "d1", "parts": ["notes", "transcript"], "fingerprint": "fp1"},
        "toast": "Sent to Team",
        "closed": None,
    }


def test_a_failed_send_is_said_plainly_with_retry(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + MEETING
        + """
sendAnswer = { ok: false, error: "Slack answered 404 Not Found: no_service", retry: true };
openSend(shownItem());
await H.advance(0);
await click({ action: "send-go" });
await H.advance(0);
const failed = {
  said: detail().includes("Couldn’t send: Slack answered 404 Not Found: no_service"),
  retry: detail().includes(">Try again<"),
  kept: detail().includes('data-action="send-retry" data-dest="d1" data-parts="notes"') };
// Retry from what the pane kept: Send opens again with what will go, and goes on Send.
S.send = null;
await click({ action: "send-retry", dest: "d1", parts: "notes" });
await H.advance(0);
const reopened = { parts: S.send.parts, previewed: H.sent("/api/transcripts/7/send").pop().body };
sendAnswer = { ok: true, sent: true, message: "Sent to Team", item: meeting };
await click({ action: "send-go" });
await H.advance(0);
const retried = H.sent("/api/transcripts/7/send").pop().body;
// Changed since it was shown: nothing goes, and what would go now is shown.
openSend(shownItem());
await H.advance(0);
sendAnswer = { ok: false, changed: true,
  error: "What would be sent has changed since it was shown. Check it again" };
const before = H.sent("/api/transcripts/7/send").length;
await click({ action: "send-go" });
await H.advance(0);
return { failed, reopened, retried, toast: nodes.toast.textContent,
  changed: { previewedAgain: H.sent("/api/transcripts/7/send").slice(before + 1)[0]?.body.preview,
    open: Boolean(S.send?.preview) } };
""",
    )
    assert result == {
        "failed": {"said": True, "retry": True, "kept": True},
        "reopened": {
            "parts": ["notes"],
            "previewed": {"destination": "d1", "parts": ["notes"], "preview": True},
        },
        "retried": {"destination": "d1", "parts": ["notes"], "fingerprint": "fp1"},
        "toast": "What would be sent has changed since it was shown. Check it again",
        "changed": {"previewedAgain": True, "open": True},
    }


def test_a_private_meeting_offers_no_send(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
H.routes["/api/history"] = () => ({ ok: true, items: [{ id: 7, mode: "meeting", status: "saved",
  text: "x", words: 1, created_at: new Date().toISOString(), metadata: { private: true } }] });
go("history");
await H.advance(0);
return nodes.page.querySelector('[data-region="detail"]').innerHTML
  .includes("Private: Talkies doesn’t send it anywhere.");
""",
    )
    assert result is True


CRM = """
const HOOK = { ...SLACK, id: "w1", kind: "webhook", kind_label: "Webhook", name: "CRM" };
let kept = { summary: "- ship it" };
H.routes["/api/transcripts/7/crm"] = ({ body }) => {
  if (Object.values(body.crm).includes("bad"))
    return { ok: false, error: "CRM IDs cannot contain control characters" };
  kept = { ...kept, crm: Object.keys(body.crm).length ? body.crm : null };
  return { ok: true, item: { ...meeting, metadata: kept } };
};
const puts = () => H.sent("/api/transcripts/7/crm").map((one) => one.body.crm);
"""


def test_a_meetings_crm_ids_are_added_changed_and_removed_where_it_is_sent(tmp_path: Path) -> None:
    """Only ``talkies crm`` could, and nothing showed which were attached."""

    result = run_page(
        tmp_path,
        PAGE
        + MEETING
        + CRM
        + """
const out = { slack: null };
openSend(shownItem());
await H.advance(0);
out.slack = detail().includes("CRM IDs"); // only a webhook takes them
dests = [HOOK];
await loadDestinations();
openSend(shownItem());
await H.advance(0);
out.offered = detail().includes('data-action="crm-open"');
await click({ action: "crm-open" });
const type = (key, value) => onInput({ target: { dataset: { input: "crm-id", key }, value } });
type("deal_id", " DEAL-42 ");
type("contact_id", "bad");
const before = H.sent("/api/transcripts/7/send").length;
await form("crm", {});
out.refused = [detail().includes("cannot contain control characters"), S.crm.ids.deal_id];
type("contact_id", "");
await form("crm", {});
out.shown = detail().includes("In your CRM: deal <b>DEAL-42</b>.");
out.previewed = H.sent("/api/transcripts/7/send").length - before; // it goes with them now
out.toast = nodes.toast.textContent;
await takeBack("undo");
out.undone = detail().includes("In your CRM");
await takeBack("redo");
await click({ action: "crm-remove" });
out.removed = detail().includes("In your CRM");
await takeBack("undo");
out.back = detail().includes("DEAL-42");
out.puts = puts();
return out;
""",
    )
    assert result == {
        "slack": False,
        "offered": True,
        "refused": [True, " DEAL-42 "],
        "shown": True,
        "previewed": 1,
        "toast": "Saved its CRM IDs",
        "undone": False,
        "removed": False,
        "back": True,
        "puts": [
            {"deal_id": "DEAL-42", "contact_id": "bad"},
            {"deal_id": "DEAL-42"},
            {},
            {"deal_id": "DEAL-42"},
            {},
            {"deal_id": "DEAL-42"},
        ],
    }


def test_a_private_meeting_shows_its_crm_ids_and_changes_none(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + MEETING
        + CRM
        + """
const shown = (metadata) => crmShown({ ...meeting, metadata });
return { with: shown({ private: true, crm: { company_id: "<ACME>" } }),
  without: shown({ private: true }),
  can: canCrm({ ...meeting, metadata: { private: true } }) };
""",
    )
    assert "company <b>&lt;ACME&gt;</b>" in result["with"]
    assert "<button" not in result["with"]  # the service would refuse both
    assert result["without"] == "" and result["can"] is False


def test_sending_by_itself_promises_only_write_ups_that_are_asked_for() -> None:
    """Notes written automatically are never forwarded (test_meeting_analysis.py)."""

    pages = Path(__file__).parents[1] / "src/talkies/web/js"
    send = (pages / "send.js").read_text(encoding="utf-8")
    assert send.count("after a write-up you ask for") == 3
    assert "Notes that are written automatically are not sent" in send
    assert "after each write-up" not in send + (pages / "events.js").read_text(encoding="utf-8")
