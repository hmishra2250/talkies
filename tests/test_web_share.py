"""The sheet that shows notes as somebody else will read them, then gives them (js/share.js)."""

from __future__ import annotations

from pathlib import Path

from test_web_app import run_page

SHEET = """
const meeting = { id: 7, mode: "meeting", status: "saved", text: "hello", words: 1,
  created_at: new Date().toISOString(), metadata: { summary: "- ship it", notes: "hm" } };
const part = (id, html, marks = [], out = false) => ({ id, html, marks, out });
let view = {};
H.routes["/api/share"] = ({ body }) => ({ ok: true, basis: "b1", title: "Weekly", facts: "Monday",
  blocks: body.parts.includes("notes") ? [
    { kind: "head", depth: 7, who: "", parts: [part("w0", "Action items")] },
    { kind: "item", depth: 0, who: "", parts: [
      part("w1", `${body.name ?? "Sam"}: ship it`, [], body.out.includes("w1"))] },
    { kind: "item", depth: 0, who: "", parts: [
      part("w2", "Leo: test it", ["No source found"], body.out.includes("w2"))] }] : [],
  has: { notes: true, mine: true, transcript: true },
  name: { value: body.name ?? "Sam", kept: false, matters: true }, private: false,
  mail: { no: "", to: [{ name: "Priya", email: "p@example.com" }], fits: true }, pdf: true,
  ...view });
H.routes["/api/share/copy"] = () => ({ ok: true });
H.routes["/api/share/mail"] = () => ({ ok: true, fits: true });
H.routes["/api/destinations"] = () => ({ ok: true, destinations: [] });
H.routes["/api/history"] = () => ({ ok: true, items: [meeting] });
shareSheet.showModal = () => { shareSheet.open = true; };
shareSheet.close = () => { shareSheet.open = false; };
go("history");
await H.advance(0);
const html = () => shareSheet.innerHTML;
"""


def test_the_write_up_alone_is_shown_with_what_is_known_beside_it(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SHEET
        + """
const pane = nodes.page.querySelector('[data-region="detail"]').innerHTML;
await openShare(shownItem());
return { offered: pane.includes('data-action="share-open"'), html: html(),
  asked: { ...H.sent("/api/share")[0].body, half_days: undefined } };
""",
    )
    assert result["offered"]
    assert result["asked"] == {"id": 7, "parts": ["notes"], "out": []}
    html = result["html"]
    assert "Sam: ship it" in html and "“You” reads as" in html
    assert html.count("No source found") == 1 and html.count(">Leave out<") == 1
    assert "Address the email to Priya, from your calendar" in html
    assert "Set up Slack, Notion or a webhook" in html


def test_a_line_left_out_stays_out_of_what_is_copied(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SHEET
        + """
await openShare(shownItem());
await SHARE_DOES.line("w2");
const left = html().includes("Put back");
await SHARE_DOES.copy();
return { left, body: { ...H.sent("/api/share/copy")[0].body, half_days: undefined },
  open: shareSheet.open, toast: nodes.toast.textContent };
""",
    )
    assert result["left"] and not result["open"]
    assert result["body"] == {
        "id": 7, "parts": ["notes"], "out": ["w2"], "name": "Sam", "basis": "b1",
    }  # fmt: skip
    assert result["toast"].startswith("Copied.")


def test_without_a_name_nothing_can_be_given(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SHEET
        + """
view = { name: { value: "", kept: false, matters: true } };
await openShare(shownItem());
return html();
""",
    )
    assert "Say what others call you" in result
    assert 'data-share="copy" disabled' in result


def test_what_failed_is_said_in_the_sheet_which_stays(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SHEET
        + """
H.routes["/api/share/mail"] = () => ({ ok: false, error: "No email today" });
await openShare(shownItem());
await SHARE_DOES.mail();
return { open: shareSheet.open, said: html().includes("No email today"),
  to: H.sent("/api/share/mail")[0].body.to };
""",
    )
    assert result == {"open": True, "said": True, "to": True}


def test_with_nothing_set_up_the_sheet_leads_to_the_right_row_of_settings(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SHEET
        + """
await openShare(shownItem());
SHARE_DOES["set-up"]();
const land = S.set.land;
await H.advance(0);
return { page: S.page, open: shareSheet.open, land };
""",
    )
    assert result == {"page": "settings", "open": False, "land": "destination-new"}


def test_the_keys_are_never_left_on_close(tmp_path: Path) -> None:
    """Return would shut the sheet: while the notes load, and after a click in the Mac's window,
    which doesn't focus a button by itself."""
    result = run_page(
        tmp_path,
        SHEET
        + """
const opening = openShare(shownItem());
const loading = document.activeElement === shareSheet;
await opening;
const chip = shareSheet.querySelector('[data-focus="share-mine"]');
chip.closest = () => chip;
for (const heard of [shareSheet.listeners.click].flat()) heard({ target: chip });
await H.advance(0);
return { loading, clicked: document.activeElement?.dataset?.focus };
""",
    )
    assert result == {"loading": True, "clicked": "share-mine"}


OWN = (
    SHEET.replace(
        "({ id, html, marks, out })", "({ id, html, marks, out, words: html, own: false })"
    )
    + """
const box = (name) => {
  const field = shareSheet.querySelector(`[data-focus="share-${name}"]`);
  if (field) field.matches = (asked) => /textarea/.test(asked) || asked.includes(`share-${name}]`);
  return field;
};
const key = (target, name) => shareSheet.listeners.keydown.forEach((one) => one({
  key: name, target, preventDefault() {}, stopPropagation() {} }));
const type = (field, value) => { field.value = value;
  shareSheet.listeners.input.forEach((one) => one({ target: field })); };
await openShare(shownItem());
"""
)


def test_a_line_on_top_and_a_reworded_one_go_with_it_and_are_then_forgotten(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        OWN
        + """
type(box("top"), "Hi Priya");
await H.advance(1000);
SHARE_DOES.say("w2");
const field = box("words").value;
type(box("words"), "Leo tests it");
key(box("words"), "Enter");
await H.advance(0);
await SHARE_DOES.copy();
const sent = H.sent("/api/share/copy")[0].body;
await openShare(shownItem());
const again = H.sent("/api/share").at(-1).body;
const kept = [again.top, again.words, box("top").value];
return { field, top: sent.top, words: sent.words, again: kept };
""",
    )
    assert result["field"] == "Leo: test it"
    assert result["top"] == "Hi Priya" and result["words"] == {"w2": "Leo tests it"}
    assert not any(result["again"])


def test_escape_leaves_the_line_and_not_the_sheet_and_an_emptied_one_is_left_out(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        OWN
        + """
SHARE_DOES.say("w1");
type(box("words"), "Something else");
key(box("words"), "Escape");
await H.advance(0);
const left = { open: shareSheet.open, field: Boolean(box("words")), words: { ...sharing.words } };
SHARE_DOES.say("w1");
type(box("words"), " ");
key(box("words"), "Enter");
await H.advance(0);
SHARE_DOES.say("w1"); // left out: nothing to reword
return { left, out: H.sent("/api/share").at(-1).body.out, field: Boolean(box("words")) };
""",
    )
    assert result["left"] == {"open": True, "field": False, "words": {}}
    assert result["out"] == ["w1"] and not result["field"]


def test_notes_changed_meanwhile_drop_the_rewording_and_keep_the_line_on_top(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        OWN
        + """
type(box("top"), "Hi Priya");
sharing.words = { w2: "Leo tests it" };
view = { basis: "b2" };
await loadShare();
await H.advance(1000);
return { words: { ...sharing.words }, top: sharing.top, sent: H.sent("/api/share").at(-1).body };
""",
    )
    assert result["words"] == {} and result["top"] == "Hi Priya"
    assert "words" not in result["sent"] and result["sent"]["top"] == "Hi Priya"


def test_a_letter_that_is_no_key_of_the_sheet_begins_the_line_on_top(tmp_path: Path) -> None:
    """ "Hi Priya" typed at once: its P saves no PDF."""

    result = run_page(
        tmp_path,
        OWN
        + """
key(shareSheet, "H");
const at = document.activeElement === box("top");
key(document.activeElement, "p");
return { at, open: shareSheet.open, pdf: H.sent("/api/share").filter((one) => one.body.to).length };
""",
    )
    assert result == {"at": True, "open": True, "pdf": 0}


def test_the_sheet_keeps_the_keys_while_it_works_and_after_a_refusal(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SHEET
        + """
let answer;
H.routes["/api/share/copy"] = () => new Promise((done) => (answer = done));
await openShare(shownItem());
const copying = SHARE_DOES.copy();
await H.settle();
const at = [document.activeElement === shareSheet];
answer({ ok: false, error: "The clipboard is busy" });
await copying;
at.push(document.activeElement.dataset.share, html().includes("The clipboard is busy"));
// Whatever has the focus, a key is never the page's while a sheet lies over it.
const key = (target) => {
  const event = { key: "Backspace", target, stopPropagation() { this.stopped = true; } };
  keyForSheet(event);
  return Boolean(event.stopped);
};
const keys = [key(document.body), key(document.activeElement)];
closeShare();
return { at, keys, closed: key(document.body) };
""",
    )
    assert result == {"at": [True, "copy", True], "keys": [True, False], "closed": False}


def test_without_an_email_it_says_how_to_send_it_all_the_same(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SHEET
        + """
view = { mail: { no: "No email: “Never send anything” is on", to: [], fits: true } };
await openShare(shownItem());
const off = html();
await shareSheet.close();
view = { private: true, mail: { no: "It is private", to: [], fits: true } };
await openShare(shownItem());
return { off, secret: html() };
""",
    )
    assert "You can still copy it and paste it into a message yourself." in result["off"]
    # A private one is not for sending at all.
    assert "paste it into a message" not in result["secret"]
    assert "Copy stays on" in result["secret"]
