from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest
from test_web_app import NODE, run_page

from talkies import modes, sites
from talkies.config import Config, load_config, save_modes


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("GITHUB.COM", "github.com"),
        ("bücher.de", "xn--bcher-kva.de"),
        ("example.com.", "example.com"),
        ("localhost", "localhost"),
        ("https://evil.com", ""),
        ("*.example.com", ""),
        ("example.com/path", ""),
        ("example.com:80", ""),
        ("me@example.com", ""),
        ("bad..com", ""),
        ("a" * 64 + ".com", ""),
    ],
)
def test_exact_hostnames(raw, expected):
    assert sites.hostname(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "https://trusted.com@evil.com/path",
        "file:///foo",
        "data:text/html,example.com",
        "https://[broken",
        "javascript:example.com",
    ],
)
def test_unusable_locations_never_match(raw):
    assert sites.from_url(raw) == ""


def test_sites_beat_app_but_explicit_choices_win():
    config = Config(modes={"Browser": {"apps": ["Safari"]}, "Work": {"sites": ["github.com"]}})
    choices = modes.of(config)
    assert modes.choose(choices, app="Safari", host="github.com").mode.name == "Work"
    assert modes.choose(choices, app="Safari", host="github.com").why == "site"
    assert modes.choose(choices, app="Safari", host="gist.github.com").mode.name == "Browser"
    assert modes.choose(choices, app="Safari", host="github.com.evil.com").mode.name == "Browser"
    assert modes.choose(choices, app="Safari", host="github.com", held="Exact").mode.name == "Exact"
    assert (
        modes.choose(choices, app="Safari", host="github.com", picked="Polished").mode.name
        == "Polished"
    )
    assert modes.choose(choices, app="Safari", host="").mode.name == "Browser"


def test_sites_save_move_and_stay_out_of_history(tmp_path):
    tables, mode = modes.changed({}, "One", {"sites": ["GITHUB.COM"]}, adding=True)
    tables, _ = modes.changed(tables, "Two", {"sites": ["github.com"]}, adding=True)
    assert tables["One"].get("sites", []) == []
    path = tmp_path / "config.toml"
    save_modes(tables, path)
    config = load_config(path)
    chosen = modes.choose(modes.of(config), host="github.com")
    assert chosen.mode.name == "Two"
    assert "github.com" not in str(modes.kept(chosen))
    assert chosen.mode.sites == ("github.com",)
    from talkies.bring import _mode_line

    preview = _mode_line(chosen.mode)
    assert "github.com" in preview and "allows reading the browser address" in preview
    with pytest.raises(ValueError, match="hostname"):
        modes.changed(tables, "Two", {"sites": ["https://example.com/private"]})


def _in_front(monkeypatch, pid, bundle):
    """The browser ``pid`` in front, as the window server has it. The workspace still names the
    app that was in front first, as it does in the service, which has no main run loop."""

    running = SimpleNamespace(
        processIdentifier=lambda: int(pid), bundleIdentifier=lambda: bundle, isTerminated=bool
    )
    first = SimpleNamespace(
        processIdentifier=lambda: 1, bundleIdentifier=lambda: "com.apple.finder"
    )
    workspace = SimpleNamespace(frontmostApplication=lambda: first)
    kinds = SimpleNamespace(
        runningApplicationWithProcessIdentifier_=lambda n: running if n == int(pid) else None
    )
    appkit = SimpleNamespace(
        NSWorkspace=SimpleNamespace(sharedWorkspace=lambda: workspace), NSRunningApplication=kinds
    )
    monkeypatch.setitem(sys.modules, "AppKit", appkit)
    monkeypatch.setattr("talkies.macos.frontmost_app", lambda: (pid, "Browser"))
    return running


def test_reads_only_focused_browser_document(monkeypatch):
    calls = []
    running = _in_front(monkeypatch, "123", "com.apple.Safari")
    values = {
        ("app", "focused"): "window",
        ("window", "role"): "AXWindow",
        ("window", "document"): "https://github.com/private?q=secret#token",
    }

    def get(element, attr, _):
        calls.append((element, attr))
        return 0, values.get((element, attr))

    ax = SimpleNamespace(
        AXIsProcessTrusted=lambda: True,
        AXUIElementCreateApplication=lambda _: "app",
        AXUIElementSetMessagingTimeout=lambda *_: None,
        AXUIElementCopyAttributeValue=get,
        kAXFocusedWindowAttribute="focused",
        kAXRoleAttribute="role",
        kAXDocumentAttribute="document",
    )
    monkeypatch.setitem(sys.modules, "ApplicationServices", ax)
    monkeypatch.setattr(sites, "IS_MACOS", True)
    assert sites.front_host("123") == "github.com"
    assert all(attr in {"focused", "role", "document"} for _, attr in calls)
    running.bundleIdentifier = lambda: "com.evil.Safari"
    calls.clear()
    assert sites.front_host("123") == "" and not calls
    running.bundleIdentifier = lambda: "com.apple.Safari"
    monkeypatch.setattr("talkies.macos.frontmost_app", lambda: ("999", "Notes"))
    assert sites.front_host("123") == ""


def test_service_only_reads_sites_after_consent_and_without_explicit_pick(tmp_path, monkeypatch):
    from test_service import service

    t = service(tmp_path, monkeypatch)
    reads = []
    monkeypatch.setattr(sites, "front_host", lambda target: reads.append(target) or "github.com")
    t.modes.choose("Safari", None, target="123")
    assert reads == []
    t.config.modes = {"Work": {"sites": ["github.com"]}}
    assert t.modes.choose("Safari", None, target="123").mode.name == "Work"
    assert reads == ["123"]
    reads.clear()
    t.modes.choose("Safari", "Exact", target="123")
    t.modes.picked = "Polished"
    t.modes.choose("Safari", None, target="123")
    t.modes.choose("Safari", None, target="123", answering=True)
    assert reads == []


def test_changed_window_and_inaccessible_documents_fall_back(monkeypatch):
    _in_front(monkeypatch, "123", "com.google.Chrome")
    calls = []

    def get(element, attribute, _):
        calls.append((element, attribute))
        if attribute == "focused":
            return 0, "first" if calls.count(("app", "focused")) == 1 else "second"
        return 0, {"role": "AXWindow", "document": "https://example.com"}.get(attribute)

    ax = SimpleNamespace(
        AXIsProcessTrusted=lambda: True,
        AXUIElementCreateApplication=lambda _: "app",
        AXUIElementSetMessagingTimeout=lambda *_: None,
        AXUIElementCopyAttributeValue=get,
        kAXFocusedWindowAttribute="focused",
        kAXRoleAttribute="role",
        kAXDocumentAttribute="document",
    )
    monkeypatch.setitem(sys.modules, "ApplicationServices", ax)
    monkeypatch.setattr(sites, "IS_MACOS", True)
    assert sites.front_host("123") == ""
    ax.AXIsProcessTrusted = lambda: False
    calls.clear()
    assert sites.front_host("123") == "" and calls == []
    ax.AXIsProcessTrusted = lambda: True
    ax.AXUIElementCopyAttributeValue = lambda *_: (1, None)
    assert sites.front_host("123") == ""


def test_unknown_browser_error_is_never_logged(monkeypatch, caplog):
    monkeypatch.setattr(sites, "IS_MACOS", True)

    def broken(_):
        raise ValueError("https://private.invalid/secret-token")

    monkeypatch.setattr(sites, "_mac_host", broken)
    assert sites.front_host("123") == ""
    assert "secret-token" not in caplog.text


@pytest.mark.skipif(NODE is None, reason="node runs the page")
def test_a_pasted_address_is_its_website_and_a_refusal_is_said_under_its_field(tmp_path):
    result = run_page(
        tmp_path,
        """
const work = { name: "Work", built_in: false, level: "settings", switches: {}, base: {}, own: {},
  kinds: [], apps: [], sites: [], cues: [], dictionaries: [], personal_dictionary: true };
let modes = [work];
const view = () => JSON.parse(JSON.stringify({ ok: true, default: "Work", next: "", kinds: [],
  languages: [], cue_lists: [], limits: { name: 40 }, dictionaries: {}, modes }));
const sent = [];
H.routes["/api/modes"] = ({ method, body }) => {
  if (method === "GET") return view();
  sent.push(...body.fields.sites);
  if (body.fields.sites.some((site) => !/^[a-z.-]+$/.test(site)))
    return { ok: false, error: "Use a hostname such as mail.google.com" };
  modes = [{ ...work, ...body.fields }];
  return view();
};
go("modes");
await H.advance(0);
openMode("Work");
const field = () => nodes.page.querySelector('[data-key="sites"]');
const said = () => [region("mode-said-sites").textContent, region("mode-state").textContent];
const toast = () => nodes.toast.textContent;
// As a person leaves it: the cursor still in the field, so the page isn't drawn again under it.
const enter = async (value) => {
  field().focus();
  field().value = value;
  onInput({ target: field() });
  await onChange({ target: field() });
  await H.advance(0);
};
await enter("*.github.com");
const refused = { said: said(), kept: field().value };
await enter("https://github.com/acme?tab=1, gitlab.com/acme");
const taken = { said: said(), field: field().value, sites: modes[0].sites, toast: toast() };
await enter("https://me:secret@evil.example/x");
const secret = said();
await enter("github.com, gitlab.com"); // as it is saved: nothing to say any more
return { refused, taken, secret, back: said(), sent };
""",
    )
    wrong = ["Use a hostname such as mail.google.com", ""]
    assert result["refused"] == {"said": wrong, "kept": "*.github.com"}
    assert result["taken"]["said"] == ["", ""]
    assert result["taken"]["sites"] == ["github.com", "gitlab.com"]
    assert result["taken"]["field"] == "github.com, gitlab.com"
    assert "whole website" in result["taken"]["toast"]
    assert result["secret"] == wrong and result["back"] == ["", ""]
    assert result["sent"][-1] == "https://me:secret@evil.example/x"


@pytest.mark.skipif(NODE is None, reason="node runs the page")
def test_a_name_emptied_or_taken_is_refused_under_its_field_and_a_good_one_is_kept(tmp_path):
    result = run_page(
        tmp_path,
        """
const work = { name: "Work", built_in: false, level: "settings", switches: {}, base: {}, own: {},
  kinds: [], apps: [], sites: [], cues: [], dictionaries: [], personal_dictionary: true };
let modes = [work, { ...work, name: "Mail" }];
const view = () => JSON.parse(JSON.stringify({ ok: true, default: "Work", next: "", kinds: [],
  languages: [], cue_lists: [], limits: { name: 40 }, dictionaries: {}, modes }));
H.routes["/api/modes"] = ({ method, body }) => {
  if (method === "GET") return view();
  if (!body.name) return { ok: false, error: "The name must be 1–40 characters" };
  if (body.name === "Mail") return { ok: false, error: "There is already a mode called Mail" };
  modes = [{ ...work, name: body.name }, modes[1]];
  return view();
};
go("modes");
await H.advance(0);
openMode("Work");
const name = async (value) => {
  await setModeText("name", value);
  await H.advance(0);
  return [region("mode-said-name").textContent || region("mode-said-name").innerHTML,
    S.modeState, S.modeOpen, nodes.toast.textContent];
};
return [await name(""), await name("Mail"), await name("Client work")];
""",
    )
    empty, taken, kept = result
    assert empty[1:] == ["The name must be 1–40 characters", "Work", ""]
    assert taken[1:3] == ["There is already a mode called Mail", "Work"]
    assert kept[1:3] == ["", "Client work"]
