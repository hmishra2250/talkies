"""Style by app in the window (web/js): the kinds of app, and the apps with a style of their own."""

from __future__ import annotations

from pathlib import Path

from test_web_app import run_page

SETTINGS = """
let styles = { messages: "casual", email: "as-said", code: "as-said", other: "as-said",
  "Slack": "formal" };
const sent = [];
const settings = () => ({ replacements: [], snippets: [], background: "rich", styles,
  apps: ["slack", "Mail", "Terminal"] });
H.routes["/api/settings"] = () => ({ ok: true, settings: settings() });
H.routes["/api/styles"] = ({ body }) => {
  sent.push(body);
  const { [body.app]: _gone, ...rest } = styles;
  styles = body.style ? { ...rest, [body.app || body.category]: body.style } : rest;
  return { ok: true, settings: settings() };
};
globalThis.FormData = class { constructor(form) { this.form = form; }
  get(name) { return this.form.values[name]; } };
const submit = (values) => onSubmit({ preventDefault() {},
  target: { closest: (sel) => (sel === '[data-form="style"]' ? { values } : null) } });
const click = (dataset) =>
  onClick({ target: { closest: (sel) => (sel === "[data-action]" ? { dataset } : null) } });
const own = () => [...nodes.page.innerHTML.matchAll(
  /data-input="style" data-app="([^"]+)"[^>]*>[^]*?<option value="([^"]+)" selected/g)]
  .map((m) => [m[1], m[2]]);
const offered = () => (nodes.page.innerHTML.match(/data-input="style-app">([^]*?)<\\/select>/)?.[1]
  .match(/value="([^"]+)"/g) || []).map((o) => o.slice(7, -1));
await loadSettings();
go("settings");
await H.advance(0);
"""


def test_an_apps_own_style_is_listed_changed_and_removed(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETTINGS
        + """
const before = own();
await onChange({ target: { dataset: { input: "style", app: "Slack" }, value: "lowercase" } });
await H.advance(0);
const changed = own();
await click({ action: "style-remove", app: "Slack" });
await H.advance(0);
return { before, changed, after: own(), offered: offered(), sent };
""",
    )
    assert result["before"] == [["Slack", "formal"]]
    assert result["changed"] == [["Slack", "lowercase"]]
    assert result["after"] == []
    assert result["offered"] == ["slack", "Mail", "Terminal"]  # and can be given one again
    assert result["sent"] == [
        {"app": "Slack", "style": "lowercase"},
        {"app": "Slack", "style": None},
    ]


def test_an_app_dictated_into_can_be_given_a_style(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETTINGS
        + """
const first = offered();
// What was chosen survives the page being drawn again.
onChange({ target: { dataset: { input: "style-app" }, value: "Terminal" } });
onChange({ target: { dataset: { input: "style-new" }, value: "lowercase" } });
updatePage();
const form = nodes.page.innerHTML.match(/data-form="style">([^]*?)<\\/form>/)[1];
const kept = [...form.matchAll(/value="([^"]+)" selected/g)].map((m) => m[1]);
await submit({ app: "Terminal", style: "lowercase" });
await H.advance(0);
return { first, kept, own: own(), offered: offered(), sent };
""",
    )
    assert result["first"] == ["Mail", "Terminal"]  # Slack has one, in whatever case
    assert result["kept"] == ["Terminal", "lowercase"]
    assert result["own"] == [["Slack", "formal"], ["Terminal", "lowercase"]]
    assert result["offered"] == ["Mail"]
    assert result["sent"] == [{"app": "Terminal", "style": "lowercase"}]


def test_a_kind_of_app_is_still_changed_as_before(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETTINGS
        + """
await onChange({ target: { dataset: { input: "style", kind: "email" }, value: "formal" } });
await H.advance(0);
return { sent, own: own() };
""",
    )
    assert result["sent"] == [{"category": "email", "style": "formal"}]
    assert result["own"] == [["Slack", "formal"]]
