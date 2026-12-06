// Talkies window for macOS 26: native SwiftUI chrome around the shared web pages.
//
// The design system's Mac build: full-size content, transparent title bar, glass sidebar, the
// pages themselves the shared web view (user agent "TalkiesMac"). Built with swiftc against the
// macOS 26 SDK, so AppKit gives it Liquid Glass: the floating sidebar, the toolbar and its
// items. The page keeps all the logic: it posts its page, counts and status here
// (window.webkit.messageHandlers.talkies), and this window drives it with go(page).
//
// Opened by the menu bar app as `open -a "Talkies Window.app" "talkies-window://open?page=..."`.

import SwiftUI
import WebKit

struct Section: Identifiable, Hashable {
    let id: String
    let title: String
    let symbol: String
}

let mainSections = [
    Section(id: "home", title: "Home", symbol: "house.fill"),
    Section(id: "history", title: "History", symbol: "clock"),
    Section(id: "insights", title: "Insights", symbol: "chart.bar.fill"),
    Section(id: "dictionary", title: "Dictionary", symbol: "book"),
    Section(id: "notes", title: "Voice notes", symbol: "doc.text"),
    Section(id: "meetings", title: "Meetings", symbol: "person.2.fill"),
    Section(id: "shortcuts", title: "Shortcuts", symbol: "keyboard"),
]
let settingsSection = Section(id: "settings", title: "Settings", symbol: "sun.max")
let allSections = mainSections + [settingsSection]

// The design system's accent: deep aqua in light mode, its lighter tint in dark mode.
let accent = Color(nsColor: NSColor(name: nil) { appearance in
    appearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua
        ? NSColor(srgbRed: 0x5F / 255, green: 0xB3 / 255, blue: 0xB7 / 255, alpha: 1)
        : NSColor(srgbRed: 0x0B / 255, green: 0x64 / 255, blue: 0x68 / 255, alpha: 1)
})

struct Status: Equatable {
    var state = "offline"
    var title = "Starting"
    var detail = ""
}

@MainActor
final class Bridge: NSObject, ObservableObject, WKScriptMessageHandler, WKNavigationDelegate {
    @Published var page = "home"
    @Published var counts: [String: String] = [:]
    @Published var status = Status()
    let web: WKWebView
    var base = URL(string: "http://127.0.0.1:8765/")!
    private var ready = false

    override init() {
        let config = WKWebViewConfiguration()
        config.applicationNameForUserAgent = "TalkiesMac"
        web = WKWebView(frame: .zero, configuration: config)
        super.init()
        config.userContentController.add(self, name: "talkies")
        web.navigationDelegate = self
        web.setValue(false, forKey: "drawsBackground")  // no white flash before the page paints
    }

    // Only Talkies' own dashboard on this Mac: the window says "Nothing leaves this Mac", so a
    // talkies-window:// link naming any other address must not load a page under it.
    static func localDashboard(_ url: URL?) -> URL? {
        guard let url, url.scheme == "http", let host = url.host,
            host == "127.0.0.1" || host == "localhost", url.port != nil,
            url.user == nil, url.password == nil
        else { return nil }
        return url
    }

    func open(base newBase: URL?, page newPage: String?) {
        let wanted = newPage.flatMap { key in allSections.contains { $0.id == key } ? key : nil }
        if let newBase = Self.localDashboard(newBase), newBase != base || web.url == nil {
            base = newBase
            if let wanted { page = wanted }
            load()
        } else if web.url == nil {
            if let wanted { page = wanted }
            load()
        } else if let wanted, wanted != page {
            // Only when another page was asked for: bringing the window forward on the page it
            // already shows must not route again, which drops a correction being typed.
            go(wanted)
        }
    }

    func load() {
        var parts = URLComponents(url: base, resolvingAgainstBaseURL: false)!
        parts.queryItems = [URLQueryItem(name: "shell", value: "native")]
        parts.fragment = page
        ready = false
        web.load(URLRequest(url: parts.url!))
    }

    private var pending: String?

    func go(_ key: String) {
        page = key
        guard ready else {
            pending = key  // the page is still loading: go there once it says it's ready
            return
        }
        let quoted = "\"" + key.replacingOccurrences(of: "\"", with: "") + "\""
        web.evaluateJavaScript("typeof go === 'function' && go(\(quoted))")
    }

    func userContentController(
        _ controller: WKUserContentController, didReceive message: WKScriptMessage
    ) {
        guard let body = message.body as? [String: Any] else { return }
        ready = true
        if let wanted = pending {
            pending = nil
            if body["page"] as? String != wanted {
                go(wanted)
                return
            }
        }
        if let key = body["page"] as? String, key != page { page = key }
        if let counts = body["counts"] as? [String: String], counts != self.counts {
            self.counts = counts
        }
        if let status = body["status"] as? [String: String] {
            let next = Status(
                state: status["state"] ?? "ready", title: status["title"] ?? "",
                detail: status["detail"] ?? "")
            if next != self.status { self.status = next }
        }
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        offline()
    }

    func webView(
        _ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!,
        withError error: Error
    ) {
        offline()
        DispatchQueue.main.asyncAfter(deadline: .now() + 2) { [weak self] in self?.load() }
    }

    private func offline() {
        status = Status(state: "offline", title: "Not running", detail: "Talkies isn’t responding")
    }

    // Links out of the page (docs, System Settings) open in their own apps; nothing but the
    // dashboard itself is shown in the window.
    func webView(
        _ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
        decisionHandler: @escaping @MainActor (WKNavigationActionPolicy) -> Void
    ) {
        if let url = action.request.url,
            url.scheme != base.scheme || url.host != base.host || url.port != base.port
        {
            if action.navigationType == .linkActivated { NSWorkspace.shared.open(url) }
            decisionHandler(.cancel)
            return
        }
        decisionHandler(.allow)
    }
}

struct PageView: NSViewRepresentable {
    let web: WKWebView
    func makeNSView(context: Context) -> WKWebView { web }
    func updateNSView(_ view: WKWebView, context: Context) {}
}

struct StatusFooter: View {
    let status: Status
    var colour: Color {
        switch status.state {
        case "recording": return accent
        case "busy": return .orange
        case "offline": return .red
        default: return accent
        }
    }
    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Circle().fill(colour).frame(width: 8, height: 8)
            VStack(alignment: .leading, spacing: 2) {
                Text(status.title).font(.callout.weight(.semibold))
                if !status.detail.isEmpty {
                    Text(status.detail).font(.caption).foregroundStyle(.secondary)
                        .lineLimit(2)
                }
            }
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 10)
        .accessibilityElement(children: .combine)
    }
}

// A sidebar row as the spec draws it (.nb): aqua icon, 14 pt label, count on the right; the
// selected row on the accent's tint (--ws), not the system's blue selection.
struct SidebarRow: View {
    let section: Section
    let selected: Bool
    let count: String?
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            HStack(spacing: 10) {
                Image(systemName: section.symbol)
                    .font(.system(size: 14, weight: .medium))
                    .foregroundStyle(accent)
                    .frame(width: 20)
                Text(section.title)
                    .font(.system(size: 14, weight: selected ? .semibold : .regular))
                    .foregroundStyle(.primary)
                Spacer(minLength: 4)
                if let count, !count.isEmpty {
                    Text(count)
                        .font(.system(size: 12).monospacedDigit())
                        .foregroundStyle(.secondary)
                }
            }
            .padding(.horizontal, 10)
            .frame(height: 34)
            .contentShape(Rectangle())
            .background(
                selected ? accent.opacity(0.16) : Color.clear,
                in: RoundedRectangle(cornerRadius: 8, style: .continuous))
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(selected ? .isSelected : [])
    }
}

struct RootView: View {
    @EnvironmentObject var bridge: Bridge

    var title: String { allSections.first { $0.id == bridge.page }?.title ?? "Talkies" }

    func row(_ section: Section) -> some View {
        SidebarRow(
            section: section, selected: bridge.page == section.id,
            count: bridge.counts[section.id]
        ) { bridge.go(section.id) }
    }

    var body: some View {
        NavigationSplitView {
            VStack(alignment: .leading, spacing: 2) {
                ForEach(mainSections) { row($0) }
                Spacer(minLength: 12)
                row(settingsSection)
                StatusFooter(status: bridge.status)
            }
            .padding(.horizontal, 10)
            .padding(.top, 8)
            .padding(.bottom, 6)
            .navigationSplitViewColumnWidth(min: 190, ideal: 212, max: 280)
        } detail: {
            PageView(web: bridge.web)
                .navigationTitle(title)
                .toolbar {
                    ToolbarItem(placement: .primaryAction) {
                        HStack(spacing: 6) {
                            Circle().fill(accent).frame(width: 6, height: 6)
                            Text("Nothing leaves this Mac").font(.system(size: 12, weight: .semibold))
                        }
                        .foregroundStyle(accent)
                        .padding(.horizontal, 10)
                        .help("Talkies runs on this Mac: audio and text never leave it")
                    }
                }
        }
        .tint(accent)
        .frame(minWidth: 760, minHeight: 520)
    }
}

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    weak var bridge: Bridge?

    func applicationShouldTerminateAfterLastWindowClosed(_ app: NSApplication) -> Bool { true }

    // Asked to quit from outside (the installer, so an update's window replaces this one) while
    // the window is open: not while the page holds typing it hasn't saved. Once the user has
    // closed the window, it quits.
    func applicationShouldTerminate(_ app: NSApplication) -> NSApplication.TerminateReply {
        guard let web = bridge?.web, app.windows.contains(where: { $0.isVisible }) else {
            return .terminateNow
        }
        web.evaluateJavaScript("typeof hasUnsavedWork === 'function' && hasUnsavedWork()") {
            result, _ in
            app.reply(toApplicationShouldTerminate: (result as? Bool) != true)
        }
        return .terminateLater
    }
}

@main
struct TalkiesWindowApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) var delegate
    @StateObject private var bridge = Bridge()

    var body: some Scene {
        Window("Talkies", id: "main") {
            RootView()
                .environmentObject(bridge)
                .onAppear {
                    delegate.bridge = bridge
                    bridge.open(base: Self.argument("--base"), page: Self.argument("--page"))
                }
                .onOpenURL { url in
                    let items = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems ?? []
                    let value = { (name: String) in items.first { $0.name == name }?.value }
                    bridge.open(base: value("base").flatMap { URL(string: $0) }, page: value("page"))
                    NSApp.activate()
                }
        }
        .defaultSize(width: 960, height: 680)
        .windowToolbarStyle(.unified)
        .commands {
            CommandGroup(replacing: .newItem) {}
            // This is only Talkies' window: Talkies (and a meeting it is recording) carries on in
            // the menu bar, so ⌘Q closes the window rather than claiming to quit Talkies.
            CommandGroup(replacing: .appTermination) {
                Button("Close Window") {
                    (NSApp.keyWindow ?? NSApp.windows.first { $0.isVisible })?.performClose(nil)
                }
                    .keyboardShortcut("q")
            }
        }
    }

    static func argument(_ name: String) -> String? {
        let args = CommandLine.arguments
        guard let index = args.firstIndex(of: name), index + 1 < args.count else { return nil }
        return args[index + 1]
    }
}

extension Bridge {
    func open(base: String?, page: String?) {
        open(base: base.flatMap { URL(string: $0) }, page: page)
    }
}
