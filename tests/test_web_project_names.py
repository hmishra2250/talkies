"""Project names in the window (web/js/dictionary.js): the question asked once about a folder,
the folders answered, and History's note on each name written, which can be refused."""

from pathlib import Path

from test_web_app import run_page

START = """
const calls = [];
let projects = { ok: true, revision: 1, offers: [{ folder: "~/Dev", project: "~/Dev/shop",
  name: "shop" }], folders: [], off: [], projects: 0 };
H.routes["/api/project-names"] = ({ method, body }) => {
  if (method === "POST") {
    calls.push(body);
    projects = { ...projects, revision: projects.revision + 1, ...(H.answer || {}) };
  }
  return projects;
};
const click = (dataset) =>
  onClick({ target: { closest: (sel) => (sel === "[data-action]" ? { dataset } : null) } });
"""


def test_the_dictionary_page_asks_about_a_folder_once(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        START
        + """
go("dictionary");
await loadProjects(1);
await H.advance(0);
const asked = region("app-learned").innerHTML;
const before = region("project-names").innerHTML;
H.answer = { offers: [], folders: [{ folder: "~/Dev", rule: "names" }], projects: 1 };
click({ action: "project-folder", folder: "~/Dev", rule: "names" });
await H.advance(0);
const after = region("project-list").innerHTML;
const kept = region("project-note").innerHTML;
onChange({ target: { dataset: { input: "project-rule", folder: "~/Dev" }, value: "code" } });
await H.advance(0);
click({ action: "project-folder", folder: "~/Dev" });
await H.advance(0);
return {
  asked: asked.includes("Use names from ~/Dev?") && asked.includes("No names have been read yet"),
  choices: ["Use them", "Only shop", "Don’t use them"].every((label) => asked.includes(label)),
  before: before.includes('data-form="project-folder"') && !before.includes("~/Dev"),
  gone: region("app-learned").innerHTML.includes("Use names from"),
  listed: after.includes("~/Dev") && after.includes('value="names" selected'),
  kept: kept.includes("Names of 1 project are kept"),
  calls,
};
""",
    )
    assert result == {
        "asked": True,
        "choices": True,
        "before": True,
        "gone": False,
        "listed": True,
        "kept": True,
        "calls": [
            {"do": "folder", "folder": "~/Dev", "rule": "names"},
            {"do": "folder", "folder": "~/Dev", "rule": "code"},
            {"do": "folder", "folder": "~/Dev", "rule": None},
        ],
    }


def test_history_shows_the_names_written_and_takes_a_refusal(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        START
        + """
const item = { id: 5, mode: "dictation", status: "pasted", app_name: "Terminal", words: 5,
  raw_text: "Open the auth provider in cube control", text: "Open the AuthProvider in kubectl",
  created_at: new Date(Date.now() - 60000).toISOString(),
  metadata: { project_words: [["auth provider", "AuthProvider"], ["old name", "oldName"]] } };
H.routes["/api/history"] = () => ({ ok: true, items: [item] });
go("history");
await H.advance(0);
S.sel = 5;
updateHistory();
const shown = region("detail").innerHTML;
H.answer = { off: [{ heard: "auth provider", written: "AuthProvider" }] };
click({ action: "project-word", heard: "auth provider", written: "AuthProvider" });
await H.advance(0);
const after = region("detail").innerHTML;
go("dictionary");
await H.advance(0);
return {
  marked: shown.includes('<mark class="fix">AuthProvider</mark>'),
  named: shown.includes("Wrote <b>AuthProvider</b> for “auth provider”"),
  dictionary: shown.includes("Talkies wrote <b>kubectl</b> where it heard “cube control”, from"),
  edited: shown.includes("oldName"),
  after: after.includes("Left as you say it from now on") && !after.includes("Don’t do this"),
  listed: region("project-list").innerHTML.includes("Left as you say it, not AuthProvider"),
  calls,
};
""",
    )
    assert result == {
        "marked": True,
        "named": True,
        "dictionary": True,
        "edited": False,
        "after": True,
        "listed": True,
        "calls": [{"do": "leave", "heard": "auth provider", "written": "AuthProvider"}],
    }


def test_a_folder_is_added_by_hand_and_the_counts_are_told(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        START
        + """
projects = { ...projects, offers: [], used: { dictations: 40, spelled: 9, names: 1 } };
go("dictionary");
await loadProjects(1);
await H.advance(0);
let cleared = 0;
const form = { reset: () => { cleared += 1; } };
globalThis.FormData = class { get() { return " ~/Documents/work "; } };
const submit = () => onSubmit({
  preventDefault() {},
  target: { closest: (sel) => (sel === '[data-form="project-folder"]' ? form : null) },
});
await submit();
H.routes["/api/project-names"] = () => ({ ok: false, error: "There is no such folder" });
await submit();
return { calls, cleared, told: region("project-note").innerHTML };
""",
    )
    assert result["calls"] == [{"do": "folder", "folder": "~/Documents/work", "rule": "names"}]
    assert result["cleared"] == 1  # what was refused stays in the field, to be corrected
    assert "They spelled 1 word in 9 of the 40 dictations made there." in result["told"]
