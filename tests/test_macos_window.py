from __future__ import annotations

from urllib.parse import parse_qs, urlparse

import pytest

from talkies import macos_window


def test_open_url_carries_the_page_alone() -> None:
    # The window takes the dashboard's address from the daemon's owner-only file, not the link.
    url = macos_window.open_url("http://127.0.0.1:8765/", "history")
    parsed = urlparse(url)
    assert parsed.scheme == "talkies-window"
    assert parse_qs(parsed.query) == {"page": ["history"]}


def test_the_window_app_claims_its_url_scheme() -> None:
    plist = macos_window.info_plist("1.2.3")
    assert plist["CFBundleIdentifier"] == "dev.talkies.window"
    assert plist["CFBundleURLTypes"][0]["CFBundleURLSchemes"] == ["talkies-window"]
    assert plist["CFBundleName"] == "Talkies"


def test_show_falls_back_when_the_window_is_not_built(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(macos_window, "IS_MACOS", True)
    monkeypatch.setattr(macos_window, "app_path", lambda: tmp_path / "Talkies Window.app")
    assert macos_window.show("http://127.0.0.1:8765/", "home") is False
    monkeypatch.setenv("TALKIES_WEB_WINDOW", "1")
    assert not macos_window.wanted() and macos_window.build() is None


def test_the_window_source_ships_with_the_package() -> None:
    source = macos_window._source().decode()
    assert "NavigationSplitView" in source and "messageHandlers.talkies" in source


def test_concurrent_builds_leave_one_whole_app(tmp_path) -> None:
    # The installer and the daemon it starts can both finish a build: neither deletes the other's.
    app = tmp_path / macos_window.APP_NAME
    for name in ("first", "second"):
        staging = tmp_path / f"{name}.building"
        (staging / "Contents" / "MacOS").mkdir(parents=True)
        (staging / "Contents" / "MacOS" / macos_window.EXECUTABLE).write_text(name)
        macos_window._publish(staging, app)
        assert (app / "Contents" / "MacOS" / macos_window.EXECUTABLE).read_text() == name
        assert not staging.exists()
    # A build whose last rename fails (another got there first) leaves a whole app in place.
    late = tmp_path / "late.building"
    (late / "Contents").mkdir(parents=True)
    real_rename = type(late).rename

    def racing_rename(self, target):
        if self == late:
            raise OSError(66, "Directory not empty")
        return real_rename(self, target)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(type(late), "rename", racing_rename)
        macos_window._publish(late, app)
    assert not late.exists()
    assert (app / "Contents" / "MacOS" / macos_window.EXECUTABLE).read_text() == "second"
    assert sorted(path.name for path in tmp_path.iterdir()) == [macos_window.APP_NAME]


def test_build_stages_per_process(monkeypatch, tmp_path) -> None:
    import os

    calls: list[list[str]] = []

    def fake_run(command, **_kwargs):
        calls.append(command)
        if "-o" in command:
            out = command[command.index("-o") + 1]
            assert f".building-{os.getpid()}" in out
            assert command[-3].endswith(f"window-{os.getpid()}.swift")
            open(out, "w").write("binary")  # noqa: PTH123, SIM115 - a stand-in for swiftc

        class Done:
            returncode = 0
            stderr = ""

        return Done()

    monkeypatch.setattr(macos_window, "IS_MACOS", True)
    monkeypatch.delenv("TALKIES_WEB_WINDOW", raising=False)
    monkeypatch.setattr(macos_window, "app_path", lambda: tmp_path / macos_window.APP_NAME)
    monkeypatch.setattr(macos_window.shutil, "which", lambda _name: "/usr/bin/swiftc")
    monkeypatch.setattr(macos_window, "_developer_tools", lambda: True)
    monkeypatch.setattr(macos_window.subprocess, "run", fake_run)
    monkeypatch.setattr(macos_window, "LSREGISTER", str(tmp_path / "no-lsregister"))
    monkeypatch.setattr("talkies.macos_bundle.write_icns", lambda *_args: None)
    monkeypatch.setattr("talkies.macos_bundle.icon_source", lambda: None)
    app = macos_window.build(force=True)
    assert app is not None and (app / "Contents" / "MacOS" / macos_window.EXECUTABLE).exists()
    assert not list(tmp_path.glob("*.building*")) and not list(tmp_path.glob("*.swift"))


def test_the_window_loads_only_the_local_dashboard() -> None:
    source = macos_window._source().decode()
    # A talkies-window:// link (any web page can open one) or `open --args --base` names no
    # address: the window reads the port the daemon wrote for its owner alone.
    assert 'statePath("dashboard-port")' in source
    assert 'URL(string: "http://127.0.0.1:\\(port)/")' in source
    assert 'value("base")' not in source and '"--base"' not in source
    assert "localDashboard" not in source
    # Nor can any navigation away from it, clicked or not.
    assert "decisionHandler(.cancel)" in source
    # Only a click opens a link outside, and only a web page, mail or System Settings.
    assert "if action.navigationType == .linkActivated,\n" in source
    schemes = '["http", "https", "mailto", "x-apple.systempreferences"]'
    assert f"externalSchemes: Set<String> = {schemes}" in source


def test_the_window_loads_an_address_only_once_it_answers_as_talkies() -> None:
    # A port Talkies used before may be another program's now: the window asks the address's
    # health check first, and shows Talkies as not responding when the answer isn't Talkies'.
    source = macos_window._source().decode()
    assert "let ok = await Self.isDashboard(base, token: key)" in source
    assert 'base.appendingPathComponent("api/health")' in source
    # It must prove it holds this launch's key: the HMAC of a fresh nonce, no redirects.
    assert "HMAC<SHA256>.isValidAuthenticationCode(" in source
    # ...for the port it asked: a relay on another port gets the real port's proof.
    assert 'Data((nonce + ":" + String(port)).utf8)' in source
    assert "completionHandler(nil)" in source and "delegate: refuse" in source
    assert 'statePath("dashboard-token")' in source
    assert "guard ok, let token = key, Self.token() == token" in source
    assert "Self.dashboardBase() == base else {" in source and "self.offline()" in source
    # A page queued for an earlier load isn't replayed over this one.
    assert "pending = nil  // this load shows `page`" in source


def test_bringing_the_window_forward_does_not_route_the_page_again() -> None:
    source = macos_window._source().decode()
    assert "} else if let wanted, wanted != page {" in source
    assert "        } else {\n            go(page)" not in source


def test_quit_asks_the_menu_bar_app_but_window_termination_never_quits_it() -> None:
    from talkies import macos_app

    source = macos_window._source().decode()
    group = source.split("CommandGroup(replacing: .appTermination)")[1]
    command = group.split("\n            }")[0]
    assert 'Button("Quit Talkies") { bridge.quitTalkies() }' in command
    assert '.keyboardShortcut("q")' in command
    assert "performClose" not in command and "terminate(" not in command
    assert f'"{macos_app.QUIT_NOTIFICATION}"' in source
    assert 'statePath("run")' in source and '"XDG_RUNTIME_DIR"' in source
    assert '"window-quit"' in source
    # Only the explicit menu command asks the owner. Closing the last window (⌘W or
    # the red button), an installer and the owner's own request must never loop back.
    assert source.count("bridge.quitTalkies()") == 1
    delegate = source.split("final class AppDelegate:")[1].split("@main")[0]
    assert "applicationShouldTerminateAfterLastWindowClosed" in delegate
    assert "quitTalkies" not in delegate
    # A quit request is declined while the page has typing it hasn't saved, also in the Dock.
    assert "hasUnsavedWork()" in source and ".terminateLater" in source
    assert "app.isHidden || app.windows.contains { $0.isVisible || $0.isMiniaturized }" in source


def test_window_uses_the_same_runtime_directory_as_the_menu_bar(tmp_path, monkeypatch) -> None:
    app = tmp_path / macos_window.APP_NAME
    binary = app / "Contents" / "MacOS" / macos_window.EXECUTABLE
    binary.parent.mkdir(parents=True)
    binary.touch()
    monkeypatch.setattr(macos_window, "app_path", lambda: app)
    monkeypatch.setattr(macos_window, "wanted", lambda: True)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "private runtime"))
    calls = []

    def run(args, **_kwargs):
        calls.append(args)
        return macos_window.subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(macos_window.subprocess, "run", run)
    assert macos_window.show("http://127.0.0.1:8765/", "home")
    assert f"XDG_RUNTIME_DIR={tmp_path / 'private runtime'}" in calls[0]
    assert "XDG_RUNTIME_DIR" not in calls[0][-1]


def test_quit_running_reports_a_window_that_declines(monkeypatch) -> None:
    import sys
    import types

    class Running:
        def __init__(self, pid):
            self.pid = pid
            self.asked = False

        def processIdentifier(self):  # noqa: N802 - AppKit's name
            return self.pid

        def terminate(self):
            self.asked = True

        def forceTerminate(self):  # noqa: N802
            self.pid = None

    window = Running(424242)
    appkit = types.SimpleNamespace(
        NSRunningApplication=types.SimpleNamespace(
            runningApplicationsWithBundleIdentifier_=lambda bundle: (
                [window] if bundle == macos_window.BUNDLE_ID else []
            )
        )
    )
    monkeypatch.setitem(sys.modules, "AppKit", appkit)
    monkeypatch.setattr(macos_window, "IS_MACOS", True)
    monkeypatch.setattr(macos_window, "_alive", lambda pid: True)
    assert macos_window.quit_running(timeout=0) == "busy" and window.asked
    monkeypatch.setattr(macos_window, "_alive", lambda pid: False)
    assert macos_window.quit_running(timeout=0) == "quit"
    macos_window.end_running()
    assert window.pid is None
    appkit.NSRunningApplication.runningApplicationsWithBundleIdentifier_ = lambda bundle: []
    assert macos_window.quit_running() == "none"


def test_the_build_bundles_the_window_fonts(monkeypatch, tmp_path) -> None:
    def fake_run(command, **_kwargs):
        if "-o" in command:
            out = command[command.index("-o") + 1]
            open(out, "w").write("binary")  # noqa: PTH123, SIM115 - a stand-in for swiftc

        class Done:
            returncode = 0
            stderr = ""

        return Done()

    monkeypatch.setattr(macos_window, "IS_MACOS", True)
    monkeypatch.delenv("TALKIES_WEB_WINDOW", raising=False)
    monkeypatch.setattr(macos_window, "app_path", lambda: tmp_path / macos_window.APP_NAME)
    monkeypatch.setattr(macos_window.shutil, "which", lambda _name: "/usr/bin/swiftc")
    monkeypatch.setattr(macos_window, "_developer_tools", lambda: True)
    monkeypatch.setattr(macos_window.subprocess, "run", fake_run)
    monkeypatch.setattr(macos_window, "LSREGISTER", str(tmp_path / "no-lsregister"))
    monkeypatch.setattr("talkies.macos_bundle.write_icns", lambda *_args: None)
    monkeypatch.setattr("talkies.macos_bundle.icon_source", lambda: None)
    app = macos_window.build(force=True)
    assert app is not None
    fonts = app / "Contents" / "Resources" / "Fonts"
    names = sorted(path.name for path in fonts.iterdir())
    assert "AtkinsonHyperlegibleNext.ttf" in names and "FunnelDisplay.ttf" in names
    assert "AtkinsonHyperlegibleNext-OFL.txt" in names  # the licence travels with the font
    assert (fonts / "AtkinsonHyperlegibleNext.ttf").read_bytes() == macos_window._fonts()[
        "AtkinsonHyperlegibleNext.ttf"
    ]


def test_the_window_registers_the_bundled_fonts_and_draws_the_field() -> None:
    source = macos_window._source().decode()
    assert "CTFontManagerRegisterFontsForURL" in source and '"Fonts"' in source
    assert "Typeface.register()" in source
    # One gradient under the whole window, which Reduce Transparency and Off make flat.
    assert "struct Field: View" in source and "accessibilityReduceTransparency" in source
    assert 'mode == "off"' in source
    # The page names its background, title and toolbar controls; the window drives them back.
    for key in ('body["gradient"]', 'body["title"]', 'body["subtitle"]', 'body["tools"]'):
        assert key in source
    assert "talkiesTool(" in source
    # The same contract as gnome_window.py: Back calls goBack(), and toasts are the window's.
    assert 'body["back"]' in source and "goBack()" in source
    assert 'body["toast"]' in source
    # The static "Nothing leaves this Mac" badge is gone from the toolbar (design system v2).
    assert 'Nothing leaves this Mac")' not in source


def test_the_windows_text_can_be_bigger() -> None:
    source = macos_window._source().decode()
    assert "web.pageZoom = next" in source and "UserDefaults.standard.set(next" in source
    for key in ('"+"', '"="', '"-"', '"0"'):
        assert f".keyboardShortcut({key}, modifiers: .command)" in source


def test_errors_are_read_out_and_stay() -> None:
    source = macos_window._source().decode()
    assert ".announcementRequested" in source and "guard !next.error else { return }" in source
    assert "toast.error ? Color.white" not in source  # 2.0:1 on the dark theme's coral


def test_the_pages_errors_reach_the_windows_log() -> None:
    # A page that fails in WebKit alone showed nothing anywhere; its errors now reach the log.
    source = macos_window._source().decode()
    assert "unhandledrejection" in source and "postMessage({ log:" in source
    assert 'NSLog("Talkies window page: %@"' in source


def test_the_menus_ask_for_the_page_s_own_commands_on_the_keys_it_shows(tmp_path) -> None:
    import re

    from test_web_app import run_page

    source = macos_window._source().decode()
    known = run_page(
        tmp_path,
        "return Object.fromEntries(allCommands().map((one) => [one.id, one.keys || []]));",
        search="?shell=native",
    )
    buttons = re.findall(
        r'bridge\.command\("([^"]+)"\) \}\s*\.keyboardShortcut\("(.)"(, modifiers: [^)]*)?\)',
        source,
    )
    assert len(buttons) == 7
    for command, key, modifiers in buttons:
        assert f"mod+{'shift+' if 'shift' in modifiers else ''}{key}" in known[command]
    # The pages in the sidebar's order, and one key each in the whole window.
    pages = re.findall(r'Section\(id: "(\w+)", title: "([^"]+)"', source)
    for number, (page, _title) in enumerate(pages[:-1], start=1):
        assert known[f"page {page}"] == [f"mod+{number}"]
    assert known["page settings"] == ["mod+,"]
    every = re.findall(r'keyboardShortcut\("(.)"(?:, modifiers: ([^)]*))?\)', source)
    held = [(key, "shift" in modifiers) for key, modifiers in every]
    assert len(held) == len(set(held))
    # Undo and Redo ask the page, which leaves them to a field that has the cursor.
    for name, redo, key in (
        ("undo", "false", 'z"'),
        ("redo", "true", 'z", modifiers: [.command, .s'),
    ):
        item = rf'bridge\.undo\(redo: {redo}\) \}}\s*\.keyboardShortcut\("{re.escape(key)}'
        assert re.search(item, source) and known[name] == [f"mod+{'shift+' * (name == 'redo')}z"]
    assert "undoFromMenu('\\(way)')" in source


def test_connection_recovery_dismisses_only_the_connection_error() -> None:
    source = macos_window._source().decode()
    recovery = source.split('if body["connectionRestored"] as? Bool == true {', 1)[1].split(
        "// A toast arrives", 1
    )[0]
    assert "toast?.error == true" in recovery
    assert 'toast?.text == "Talkies isn’t answering"' in recovery
    assert "dismissToast()" in recovery


def test_access_sheet_blocks_native_navigation_and_resets_for_a_new_page() -> None:
    source = macos_window._source().decode()
    for entry in (
        "func open(page newPage:",
        "private func openItem(",
        "func go(_ key:",
        "func command(_ id:",
        "func goBack()",
        "func undo(redo:",
        "func tool(_ action:",
    ):
        body = source.split(entry, 1)[1].split("\n    }", 1)[0]
        assert "!accessSheet" in body
    # Closing the checklist restores the same controls; a new page cannot inherit a lock.
    assert "self.accessSheet = accessSheet" in source
    assert "var chromeAside: Bool { aside || accessSheet }" in source
    assert ".disabled(bridge.accessSheet || bridge.engineStopped)" in source
    assert ".disabled(blocked)" in source
    assert "postMessage({ accessSheet: false })" in source
    assert "        aside = false\n        accessSheet = false" in source


def test_access_sheet_insets_follow_webview_bounds_and_page_zoom(tmp_path) -> None:
    import shutil
    import subprocess
    import sys

    compiler = shutil.which("swift")
    if sys.platform != "darwin" or compiler is None:
        pytest.skip("Runs the native geometry calculation with macOS Swift")
    source = macos_window._source().decode()
    function = (
        "static func accessInsets("
        + source.split("    static func accessInsets(", 1)[1].split(
            "    private func tellAccessInsets()", 1
        )[0]
    )
    script = tmp_path / "insets.swift"
    script.write_text(
        "import AppKit\nenum Layout {\n"
        + function
        + "}\n"
        + """
// SwiftUI may expose the entire unclipped window as the view's visibleRect.
final class DetailPane: NSView {
    override var visibleRect: NSRect {
        guard let root = superview else { return bounds }
        return convert(root.bounds, from: root)
    }
}
let cases: [(CGFloat, CGFloat, CGFloat, CGFloat, CGFloat, CGFloat, CGFloat)] = [
    // Window width/height, leading chrome, top chrome, zoom, expected left/top in CSS.
    (1470, 923, 222, 52, 1, 222, 52),
    (1120, 720, 280, 52, 1.25, 224, 41.6),
    (760, 520, 0, 52, 1, 0, 52),
    (760, 520, 0, 52, 2, 0, 26),
    (3840, 2160, 320, 60, 1.5, 320 / 1.5, 40),
    (1920, 1080, 222, 0, 1, 222, 0),
]
for (width, height, leading, top, zoom, expectedLeft, expectedTop) in cases {
    let window = NSRect(x: 91, y: 307, width: width, height: height)
    let root = NSView(frame: NSRect(origin: .zero, size: window.size))
    let pane = DetailPane(frame: NSRect(x: leading, y: 0, width: width - leading,
                                         height: height - top))
    root.addSubview(pane)
    let (left, insetTop) = Layout.accessInsets(window: window, web: pane, zoom: zoom)
    precondition(abs(left - expectedLeft) < 0.01)
    precondition(abs(insetTop - expectedTop) < 0.01)
}
print("6 native window and zoom geometries passed")
"""
    )
    result = subprocess.run([compiler, str(script)], capture_output=True, text=True, timeout=45)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "6 native window and zoom geometries passed"
    assert "web: web, zoom: web.pageZoom" in source
