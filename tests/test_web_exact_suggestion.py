"""Exact is offered explicitly, without replacing an existing coding preference."""

from pathlib import Path

import pytest
from test_web_app import run_page

MODES = """
const clone = (value) => JSON.parse(JSON.stringify(value));
const mode = (name, extra = {}) => ({
  name, built_in: true, level: "settings", key: "", apps: [], kinds: [], sites: [],
  switches: {}, base: {}, own: {}, after: "test", rewrites: [], ...extra,
});
let view = {
  ok: true, kind_changes: true, default: "Everyday", next: "", order: "", with_a_transform: "",
  kinds: ["code", "email", "messages"], dictionaries: {}, languages: [],
  cue_lists: [], limits: { name: 40 }, example: "test",
  modes: [mode("Everyday"), mode("Exact", { level: "exact" }), mode("Polished")],
};
S.modes = clone(view);
H.routes["/api/modes"] = ({ method, body }) => {
  if (method === "POST") {
    if (body.add_kind && view.modes.some((m) => m.kinds.includes(body.add_kind)))
      return { ok: false, error: "This app rule has changed" };
    if (body.remove_kind
      && !view.modes.find((m) => m.name === body.name)?.kinds.includes(body.remove_kind))
      return { ok: false, error: "This app rule has changed" };
    view.modes = view.modes.map((m) => m.name === body.name ? {
      ...m, ...body.fields,
      ...(body.add_kind ? { kinds: [...m.kinds, body.add_kind] } : {}),
      ...(body.remove_kind ? { kinds: m.kinds.filter((kind) => kind !== body.remove_kind) } : {}),
    } : m);
  }
  return clone(view);
};
const writes = () => H.sent("/api/modes").filter((r) => r.method === "POST").map((r) => r.body);
const action = (name) => onClick({ target: {
  closest: (sel) => sel === "[data-action]" ? { dataset: { action: name } } : null,
} });
"""


def test_offer_is_explicit_and_only_uses_local_settings(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MODES
        + """
const before = H.requests.length;
const page = modesPage();
return { page, writes: writes(), requests: H.requests.slice(before).map((r) => r.path) };
""",
    )
    assert "Writing code or commands?" in result["page"]
    assert "Use Exact for code" in result["page"]
    assert "Your app-specific modes keep priority" in result["page"]
    assert "undo this choice" in result["page"]
    assert 'aria-labelledby="exact-code-title"' in result["page"]
    assert result["writes"] == []
    assert result["requests"] == []


@pytest.mark.parametrize(
    "change",
    [
        'S.modes.default = "Exact"',
        'S.modes.default = "Polished"',
        'S.modes.modes[0].kinds = ["code"]',
        'S.modes.modes[1].kinds = ["code"]',
        'S.modes.modes = [mode("Everyday")]',
    ],
)
def test_existing_choices_do_not_receive_the_suggestion(tmp_path: Path, change: str) -> None:
    result = run_page(tmp_path, MODES + change + "; return modeExactSuggestion(S.modes);")
    assert result == ""


def test_dismissal_survives_reloading_and_retains_manual_choice(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MODES
        + """
await action("mode-exact-dismiss");
exactCodeDismissed = undefined; // Re-read persisted preference, as a new window would.
return { suggestion: modeExactSuggestion(S.modes), manual: modeWhere(S.modes.modes[1]),
  kept: keptChoice("exact-code-dismissed", false), writes: writes() };
""",
    )
    assert result["suggestion"] == ""
    assert result["kept"] is True
    assert "Use in terminals and code editors" in result["manual"]
    assert result["writes"] == []


def test_dismissal_works_when_browser_storage_is_unavailable(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MODES
        + """
window.localStorage.setItem = () => { throw new Error("Unavailable"); };
await action("mode-exact-dismiss");
return modeExactSuggestion(S.modes);
""",
    )
    assert result == ""


def test_apply_and_undo_keep_default_and_explicit_app_rules(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MODES
        + """
view.modes[0].apps = ["Terminal", "Code"];
view.modes[1].kinds = ["messages"];
S.modes = clone(view);
await action("mode-terminals");
const applied = clone(S.modes);
const message = nodes.toast.textContent;
await takeBack("undo");
return { applied, restored: S.modes, writes: writes(), message };
""",
    )
    assert result["applied"]["default"] == "Everyday"
    assert result["applied"]["modes"][0]["apps"] == ["Terminal", "Code"]
    assert result["applied"]["modes"][1]["kinds"] == ["messages", "code"]
    assert result["restored"]["modes"][1]["kinds"] == ["messages"]
    assert result["restored"]["modes"][0]["apps"] == ["Terminal", "Code"]
    assert result["writes"] == [
        {"name": "Exact", "add_kind": "code"},
        {"name": "Exact", "remove_kind": "code"},
    ]
    assert "use Exact" in result["message"]


def test_stale_offer_does_not_replace_new_coding_rule(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MODES
        + """
view.modes[2].kinds = ["code"]; // Another window changed this after the offer appeared.
await action("mode-terminals");
return { writes: writes(), current: S.modes, message: nodes.toast.textContent,
  suggestion: modeExactSuggestion(S.modes), manual: modeWhere(S.modes.modes[1]) };
""",
    )
    assert result["writes"] == []
    assert result["current"]["modes"][2]["kinds"] == ["code"]
    assert "Polished is already used for code" in result["message"]
    assert result["suggestion"] == ""
    assert "mode-terminals" not in result["manual"]


def test_repeated_click_waits_and_does_not_duplicate_write(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MODES
        + """
const save = H.routes["/api/modes"];
let release;
H.routes["/api/modes"] = (request) => request.method === "GET"
  ? new Promise((resolve) => { release = () => resolve(save(request)); }) : save(request);
const first = action("mode-terminals");
await H.advance(0);
const pending = modeExactSuggestion(S.modes);
await action("mode-terminals");
release();
await first;
return { writes: writes(), pending, busy: exactCodeSaving };
""",
    )
    assert result["writes"] == [{"name": "Exact", "add_kind": "code"}]
    assert "Saving…" in result["pending"] and " disabled" in result["pending"]
    assert result["busy"] is False


def test_failed_save_remains_available_for_retry(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MODES
        + """
const save = H.routes["/api/modes"];
H.routes["/api/modes"] = (request) => request.method === "POST"
  ? { ok: false, error: "Disk is full" } : save(request);
await action("mode-terminals");
const failed = { message: nodes.toast.textContent, offer: modeExactSuggestion(S.modes),
  busy: exactCodeSaving, kinds: findMode("Exact").kinds };
H.routes["/api/modes"] = save;
await action("mode-terminals");
return { failed, kinds: findMode("Exact").kinds };
""",
    )
    assert "Disk is full" in result["failed"]["message"]
    assert "Use Exact for code" in result["failed"]["offer"]
    assert " disabled" not in result["failed"]["offer"]
    assert result["failed"]["busy"] is False
    assert result["failed"]["kinds"] == []
    assert result["kinds"] == ["code"]


def test_undo_preserves_other_mode_and_app_edits(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MODES
        + """
await action("mode-terminals");
view.modes[1].apps = ["Code"];
view.modes[1].kinds.push("email");
view.modes[2].apps = ["Slack"];
await takeBack("undo");
const undone = clone(S.modes);
await takeBack("redo");
return { undone, redone: S.modes };
""",
    )
    for state in (result["undone"], result["redone"]):
        assert state["modes"][1]["apps"] == ["Code"]
        assert state["modes"][2]["apps"] == ["Slack"]
    assert result["undone"]["modes"][1]["kinds"] == ["email"]
    assert result["redone"]["modes"][1]["kinds"] == ["email", "code"]


def test_redo_does_not_take_the_rule_from_another_mode(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MODES
        + """
await action("mode-terminals");
await takeBack("undo");
view.modes[2].kinds.push("code");
await takeBack("redo");
return { current: view, message: nodes.toast.textContent };
""",
    )
    assert result["current"]["modes"][1]["kinds"] == []
    assert result["current"]["modes"][2]["kinds"] == ["code"]
    assert "changed" in result["message"]


def test_old_service_needs_restart_before_the_new_guarded_action(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MODES
        + """
delete view.kind_changes;
await action("mode-terminals");
return { writes: writes(), message: nodes.toast.textContent };
""",
    )
    assert result["writes"] == []
    assert "Restart Talkies" in result["message"]
