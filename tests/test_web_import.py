"""Settings, Move from another app (web/js/import.js): nothing is looked for until asked, what
an app has is shown with a switch for each kind, and what was imported can be removed."""

from __future__ import annotations

from pathlib import Path

from test_web_app import run_page

MOVE = """
const app = (key, name, found, imported = null) => ({ key, name, found, imported });
let imported = null;
const asked = [];
H.routes["/api/import"] = ({ method, body }) => {
  asked.push(method === "GET" ? "look" : body);
  if (method === "GET") return { ok: true, apps: [
    app("superwhisper", "Superwhisper", true, imported), app("handy", "Handy", false)] };
  if (body.action === "preview") return { ok: true, app: "superwhisper", name: "Superwhisper",
    imported, left: ["Mode “<b>Haiku</b>”: its script"], kinds: [
      { key: "words", name: "Words", on: true, new: 412, already: 3, samples: ["<i>x</i>"] },
      { key: "modes", name: "Modes", on: false, new: 1, already: 0, samples: [],
        note: "Nothing is sent until you use one" },
      { key: "apps", name: "Apps", on: false, new: 2, already: 0, samples: [] },
      { key: "dictations", name: "Dictations", on: true, new: 6204, already: 0, samples: [] },
      { key: "meetings", name: "Meetings", on: true, new: 0, already: 31, samples: [] },
      { key: "audio", name: "Recordings", on: false, new: 40, already: 0, bytes: 2500000000,
        samples: [] }] };
  if (body.action === "apply") {
    imported = { at: "2026-05-01T10:00:00+00:00", counts: {} };
    return { ok: true, app: body.app, name: "Superwhisper", settings: { replacements: [] },
      added: { dictations: 6204, words: 412, audio: 0 } };
  }
  if (body.action === "worked_on") return { ok: true, app: body.app, name: "Superwhisper",
    worked_on: {} };
  imported = null;
  return { ok: true, app: body.app, name: "Superwhisper", settings: { replacements: [] },
    removed: { settings: 410, history: 6204 }, kept: 2 };
};
const click = (dataset) => onClick({
  target: { closest: (sel) => (sel === "[data-action]" ? { dataset } : null) } });
const page = () => nodes.page.innerHTML;
const row = (key) => page().split('data-key="' + key + '"')[1]?.split(">")[0] || "";
const checked = (key) => {
  const before = page().split('data-key="' + key + '"')[0];
  return before.lastIndexOf('aria-checked="true"') > before.lastIndexOf('aria-checked="false"');
};
go("settings");
await H.advance(0);
"""


def test_no_app_is_looked_for_until_the_button_is_pressed(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MOVE
        + """
const before = [...asked];
const offered = page().includes("Move from another app") && page().includes("Look for apps");
await click({ action: "move-look" });
return { before, offered, asked, found: page().includes("See what it has"),
  absent: page().includes(">Handy<") };
""",
    )
    assert result == {
        "before": [],
        "offered": True,
        "asked": ["look"],
        "found": True,
        "absent": False,
    }


def test_the_chosen_kinds_are_imported_and_can_be_removed(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MOVE
        + """
await click({ action: "move-look" });
await click({ action: "move-preview", app: "superwhisper" });
const shown = page();
const first = { words: checked("words"), modes: checked("modes"), audio: checked("audio") };
// A mode's apps have nothing to go with until modes come over.
const before = row("apps").includes("disabled");
await click({ action: "move-kind", key: "modes" });
await click({ action: "move-kind", key: "apps" });
const apps = { before, after: checked("apps") };
await click({ action: "move-kind", key: "modes" });
apps.without = checked("apps") || !row("apps").includes("disabled");
await click({ action: "move-kind", key: "audio" });
const withAudio = checked("audio");
await click({ action: "move-kind", key: "dictations" });
// No transcripts coming over: their audio has nothing to go with.
const alone = { on: checked("audio"), disabled: row("audio").includes("disabled") };
await click({ action: "move-kind", key: "dictations" });
await click({ action: "move-apply" });
await H.advance(0);
const applied = asked.find((one) => one.action === "apply");
const done = page();
await click({ action: "move-undo", app: "superwhisper" });
const sure = page().includes("Remove what came from Superwhisper?");
const undone = asked.some((one) => one.action === "undo");
await click({ action: "move-undo-yes", app: "superwhisper" });
await H.advance(0);
return { first, apps, withAudio, alone, applied, sure, undone,
  counts: ["412 words", "6,204 dictations", "3 more already here", "2.5 GB",
    "Nothing is sent until you use one"]
    .every((text) => shown.includes(text)),
  nothingNew: shown.includes("0 meetings"),
  escaped: !shown.includes("<i>x</i>") && !shown.includes("<b>Haiku</b>"),
  said: done.includes("Imported from Superwhisper: 412 words, 6,204 dictations."),
  dated: done.includes("Imported 1 May 2026") || done.includes("Imported May 1, 2026"),
  removed: page().includes("410 from the dictionary and settings, 6,204 from History")
    && page().includes("Kept 2"),
  stale: S.hist.stale, looked: asked.filter((one) => one === "look").length };
""",
    )
    assert result == {
        "first": {"words": True, "modes": False, "audio": False},
        "apps": {"before": True, "after": True, "without": False},
        "withAudio": True,
        "alone": {"on": False, "disabled": True},
        "applied": {
            "action": "apply",
            "app": "superwhisper",
            "kinds": ["words", "dictations", "audio"],
        },
        "sure": True,
        "undone": False,
        "counts": True,
        "nothingNew": False,
        "escaped": True,
        "said": True,
        "dated": True,
        "removed": True,
        "stale": True,
        "looked": 3,
    }


def test_what_the_user_has_worked_on_is_deleted_only_as_a_choice_of_its_own(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MOVE
        + """
imported = { at: "2026-05-01T10:00:00+00:00", counts: {} };
let worked = { dictations: 1, meetings: 3 };
let kept = {};
const first = H.routes["/api/import"];
H.routes["/api/import"] = (request) => {
  const response = first(request);
  if (request.method === "GET") response.apps[0].worked_on = kept;
  if (request.body?.worked_on) worked = {};
  if (response.removed) kept = worked;
  if (request.body?.action !== "preview") response.worked_on = worked;
  return response;
};
await click({ action: "move-look" });
await click({ action: "move-undo", app: "superwhisper" });
const warned = page().includes("stays in History: 1 dictation and 3 meetings.");
const plain = !page().includes('data-worked="1"');
await click({ action: "move-undo-yes", app: "superwhisper" });
await H.advance(0);
const said = page().includes("Still in History: 1 dictation and 3 meetings you’ve worked on.");
const offered = page().includes("Delete those…") && !page().includes("Remove…");
await click({ action: "move-undo", app: "superwhisper" });
const asks = page().includes("Delete 1 dictation and 3 meetings you’ve worked on?")
  && page().includes("can’t be undone") && page().includes('data-worked="1"');
const before = asked.filter((one) => one.action === "undo");
await click({ action: "move-undo-yes", app: "superwhisper", worked: "1" });
await H.advance(0);
return { warned, plain, said, offered, asks, before,
  after: asked.filter((one) => one.action === "undo").slice(1),
  gone: !page().includes("Delete those…") && page().includes("Deleted what you’d worked on") };
""",
    )
    assert result == {
        "warned": True,
        "plain": True,
        "said": True,
        "offered": True,
        "asks": True,
        "before": [{"action": "undo", "app": "superwhisper"}],
        "after": [{"action": "undo", "app": "superwhisper", "worked_on": True}],
        "gone": True,
    }


def test_a_transcript_already_deleted_is_not_asked_about(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MOVE
        + """
const first = H.routes["/api/import"];
H.routes["/api/import"] = (request) => {
  const response = first(request);
  if (request.method === "GET") response.apps[0].worked_on = { meetings: 1 };
  return response;
};
await click({ action: "move-look" });
const offered = page().includes("Delete those…");
await click({ action: "move-undo", app: "superwhisper" });
return { offered, asks: page().includes("alertdialog"), still: page().includes("Delete those…"),
  said: page().includes("Nothing from Superwhisper that you’ve worked on is left.") };
""",
    )
    assert result == {"offered": True, "asks": False, "still": False, "said": True}


def test_an_app_that_cannot_be_read_says_why(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MOVE
        + """
await click({ action: "move-look" });
const look = H.routes["/api/import"];
H.routes["/api/import"] = (request) => (request.method === "GET" ? look(request)
  : { ok: false, error: "Superwhisper’s database couldn’t be read" });
await click({ action: "move-preview", app: "superwhisper" });
const said = page().includes("couldn’t be read");
const again = !page().includes("Reading…");
H.routes["/api/import"] = () => ({ ok: true, apps: [app("handy", "Handy", false)] });
await click({ action: "move-look" });
return { said, again, none: page().includes("None of them is on this computer"),
  cleared: !page().includes("couldn’t be read") };
""",
    )
    assert result == {"said": True, "again": True, "none": True, "cleared": True}


def test_a_selected_dictionary_is_previewed_and_applied_only_when_confirmed(tmp_path: Path):
    result = run_page(
        tmp_path,
        MOVE
        + """
globalThis.btoa = value => value === 'A,B' ? 'QSxC' : '';
const before = page().includes('Choose file…') && page().includes('Dictionary file');
const fallback = H.routes['/api/import'];
H.routes['/api/import'] = request => {
  const answer = fallback(request);
  if (request.body?.app === 'file') {
    answer.app = 'file'; answer.name = 'Dictionary file';
    if (request.body.action === 'preview') {
      answer.kinds = [{ key: 'replacements', new: 1, already: 1, on: true,
        samples: ['<i>A</i> → B'] }];
      answer.left = ['1 dictionary entry conflicts with an existing entry; your entry is kept'];
    }
  }
  return answer;
};
await moveFile({ value: '', files: [{ name: '<img>.csv', size: 3,
  arrayBuffer: async () => new Uint8Array([65,44,66]).buffer }] });
const preview = page();
const appliedBefore = asked.some(r => r.action === 'apply');
await click({ action: 'move-apply' });
const applied = asked.find(r => r.action === 'apply');
return { before, appliedBefore,
  escaped: preview.includes('&lt;img&gt;.csv') && !preview.includes('<img>.csv'),
  notice: preview.includes('Remove later covers all dictionary file imports')
    && preview.includes('your entry is kept'),
  applied, cleared: S.move.upload === null };
""",
    )
    assert result == {
        "before": True,
        "appliedBefore": False,
        "escaped": True,
        "notice": True,
        "applied": {
            "action": "apply",
            "app": "file",
            "kinds": ["replacements"],
            "upload": {"name": "<img>.csv", "data": "QSxC"},
        },
        "cleared": True,
    }


def test_oversized_file_is_refused_before_reading_and_cancel_clears_bytes(tmp_path: Path):
    result = run_page(
        tmp_path,
        MOVE
        + """
let read = false;
await moveFile({ value: '', files: [{ name: 'Names.csv', size: 5000001,
  arrayBuffer: async () => { read = true; return new ArrayBuffer(0); } }] });
const refused = !read && asked.length === 0 && page().includes('up to 5 MB');
S.move.upload = { name: 'Names.csv', data: 'private' };
S.move.found = { app: 'file' };
await click({ action: 'move-cancel' });
const cancelled = S.move.upload === null && S.move.found === null;
S.move.upload = { name: 'Names.csv', data: 'private' };
go('history'); await H.advance(0);
return { refused, cancelled, left: S.move.upload === null };
""",
    )
    assert result == {"refused": True, "cancelled": True, "left": True}
