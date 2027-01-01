"""Spoken edits in the window (web/js): the Settings switch, the commands on the Shortcuts
page, and History's note on a dictation edited by voice, which puts back what was said."""

from __future__ import annotations

from pathlib import Path

from test_web_app import run_page


def test_settings_switch_and_the_commands_on_the_shortcuts_page(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
let on = false;
H.routes["/api/settings"] = () => ({ ok: true, settings: { replacements: [], snippets: [],
  switches: { backtrack: true, spoken_edits: on } } });
await loadSettings();
go("settings");
await H.advance(0);
const settings = nodes.page.innerHTML;
go("shortcuts");
await H.advance(0);
const off = region("spoken-edits").innerHTML;
on = true;
await loadSettings();
updatePage();
const shown = region("spoken-edits").innerHTML;
return {
  switch: settings.includes('data-key="spoken_edits"')
    && settings.includes("“Change Tuesday to Wednesday”"),
  listed: off.includes("<h2>Spoken edits</h2>") && off.includes("“Change Tuesday to Wednesday”")
    && off.includes("“Make that a list”"),
  off: off.includes("Off: turn on"),
  on: shown.includes("On. Say one on its own"),
};
""",
    )
    assert result == {"switch": True, "listed": True, "off": True, "on": True}


def test_what_wayland_apps_cant_do_yet_is_said_where_it_is_offered(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
H.routes["/api/settings"] = () => ({ ok: true, settings: { replacements: [], snippets: [],
  switches: { spoken_edits: true }, options: { correct_key: "shift" } } });
const seen = {};
for (const session of ["x11", "wayland"]) {
  H.routes["/api/hotkey"] = () => ({ ok: true, hotkey: { binding: "Control_R", session } });
  await loadHotkey();
  await loadSettings();
  go("settings");
  await H.advance(0);
  const settings = nodes.page.innerHTML;
  go("shortcuts");
  await H.advance(0);
  seen[session] = [settings, region("spoken-edits").innerHTML]
    .map((html) => html.includes("Not in Wayland apps yet"));
}
return seen;
""",
    )
    assert result == {"x11": [False, False], "wayland": [True, True]}


def test_history_says_what_was_edited_by_voice_and_puts_it_back(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
const at = new Date(Date.now() - 60000).toISOString();
const record = { original: "Meet on Tuesday.", edits: ["Change Tuesday to Wednesday"] };
let item = { id: 5, mode: "dictation", status: "pasted", text: "Meet on Wednesday.",
  raw_text: "Meet on Tuesday.", app_name: "TextEdit", words: 3, created_at: at,
  metadata: { spoken_edit: record } };
H.routes["/api/history"] = () => ({ ok: true, items: [item] });
H.routes["/api/transcripts/5/transform"] = ({ body }) => {
  item = { ...item, text: record.original, metadata: { spoken_edit: { ...record, undone: true } } };
  return { ok: true, item };
};
const click = (dataset) =>
  onClick({ target: { closest: (sel) => (sel === "[data-action]" ? { dataset } : null) } });
go("history");
await H.advance(0);
S.sel = 5;
updateHistory();
const page = () => region("detail").innerHTML;
const says = "Edited by voice: “Change Tuesday to Wednesday”. You said “Meet on Tuesday.”.";
const before = {
  says: page().includes(says),
  dictionary: page().includes("from your dictionary"),
  undo: page().includes('data-action="edit-undo"'),
};
await click({ action: "edit-undo" });
await H.advance(0);
return { before, sent: H.sent("/api/transcripts/5/transform").map((r) => r.body),
  text: S.hist.items[0].text, after: page().includes("then put back as you said it here") };
""",
    )
    assert result == {
        "before": {"says": True, "dictionary": False, "undo": True},
        "sent": [{"action": "undo_edit"}],
        "text": "Meet on Tuesday.",
        "after": True,
    }
