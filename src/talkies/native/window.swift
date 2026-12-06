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
    Section(id: "home", title: "Home", symbol: "house"),
    Section(id: "history", title: "History", symbol: "clock"),
    Section(id: "insights", title: "Insights", symbol: "chart.bar"),
    Section(id: "dictionary", title: "Dictionary", symbol: "book"),
    Section(id: "notes", title: "Voice notes", symbol: "waveform"),
    Section(id: "meetings", title: "Meetings", symbol: "person.2"),
    Section(id: "shortcuts", title: "Shortcuts", symbol: "keyboard"),
]
let settingsSection = Section(id: "settings", title: "Settings", symbol: "gearshape")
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

    func open(base newBase: URL?, page newPage: String?) {
        if let newPage, allSections.contains(where: { $0.id == newPage }) { page = newPage }
        if let newBase, newBase != base || web.url == nil {
            base = newBase
            load()
        } else if web.url == nil {
            load()
        } else {
            go(page)
        }
    }

    func load() {
        var parts = URLComponents(url: base, resolvingAgainstBaseURL: false)!
        parts.queryItems = [URLQueryItem(name: "shell", value: "native")]
        parts.fragment = page
        ready = false
        web.load(URLRequest(url: parts.url!))
    }

    func go(_ key: String) {
        page = key
        guard ready else { return }
        let quoted = "\"" + key.replacingOccurrences(of: "\"", with: "") + "\""
        web.evaluateJavaScript("typeof go === 'function' && go(\(quoted))")
    }

    func userContentController(
        _ controller: WKUserContentController, didReceive message: WKScriptMessage
    ) {
        guard let body = message.body as? [String: Any] else { return }
        ready = true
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

    // Links out of the page (docs, System Settings) open in their own apps.
    func webView(
        _ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
        decisionHandler: @escaping @MainActor (WKNavigationActionPolicy) -> Void
    ) {
        if let url = action.request.url, action.navigationType == .linkActivated,
            url.host != base.host || url.port != base.port
        {
            NSWorkspace.shared.open(url)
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

struct RootView: View {
    @EnvironmentObject var bridge: Bridge

    var selection: Binding<String?> {
        Binding(get: { bridge.page }, set: { if let key = $0 { bridge.go(key) } })
    }

    var title: String { allSections.first { $0.id == bridge.page }?.title ?? "Talkies" }

    var body: some View {
        NavigationSplitView {
            List(selection: selection) {
                ForEach(mainSections) { section in
                    Label(section.title, systemImage: section.symbol)
                        .badge(bridge.counts[section.id].flatMap { Int($0) } ?? 0)
                        .tag(Optional(section.id))
                }
            }
            .safeAreaInset(edge: .bottom, spacing: 0) {
                VStack(alignment: .leading, spacing: 4) {
                    // Kept to the bottom like the spec's sidebar; highlighted like a list row.
                    Button { bridge.go(settingsSection.id) } label: {
                        Label(settingsSection.title, systemImage: settingsSection.symbol)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .padding(.horizontal, 8)
                            .padding(.vertical, 6)
                            .contentShape(Rectangle())
                            .background(
                                bridge.page == settingsSection.id
                                    ? Color.primary.opacity(0.1) : Color.clear,
                                in: RoundedRectangle(cornerRadius: 8, style: .continuous))
                    }
                    .buttonStyle(.plain)
                    .padding(.horizontal, 10)
                    StatusFooter(status: bridge.status)
                }
            }
            .navigationSplitViewColumnWidth(min: 190, ideal: 212, max: 280)
        } detail: {
            PageView(web: bridge.web)
                .navigationTitle(title)
                .toolbar {
                    ToolbarItem(placement: .primaryAction) {
                        HStack(spacing: 6) {
                            Circle().fill(accent).frame(width: 6, height: 6)
                            Text("Nothing leaves this Mac").font(.callout.weight(.medium))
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

final class AppDelegate: NSObject, NSApplicationDelegate {
    func applicationShouldTerminateAfterLastWindowClosed(_ app: NSApplication) -> Bool { true }
}

@main
struct TalkiesWindowApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) var delegate
    @StateObject private var bridge = Bridge()

    var body: some Scene {
        Window("Talkies", id: "main") {
            RootView()
                .environmentObject(bridge)
                .onAppear { bridge.open(base: Self.argument("--base"), page: Self.argument("--page")) }
                .onOpenURL { url in
                    let items = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems ?? []
                    let value = { (name: String) in items.first { $0.name == name }?.value }
                    bridge.open(base: value("base").flatMap { URL(string: $0) }, page: value("page"))
                    NSApp.activate()
                }
        }
        .defaultSize(width: 960, height: 680)
        .windowToolbarStyle(.unified)
        .commands { CommandGroup(replacing: .newItem) {} }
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
