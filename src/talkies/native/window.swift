// Talkies window for macOS 26: native SwiftUI chrome around the shared web pages.
//
// Design system v2 (docs/design-system/v2/index.html), the Mac build: one shoreline gradient
// under the whole window, Liquid Glass only where you steer (the floating sidebar, the toolbar
// and its controls), and the pages themselves the shared web view (user agent "TalkiesMac"),
// transparent over the gradient. Built with swiftc against the macOS 26 SDK, so AppKit gives it
// Liquid Glass. The page keeps all the logic: it posts its page, title, counts, status, toolbar
// controls and background here (window.webkit.messageHandlers.talkies), and this window drives
// it with go(page) and talkiesTool(action, value).
//
// Keylines (window coordinates): sidebar 8..222; K1 = 250 (the toolbar title, then the page's
// headers and groups, 28 in from the sidebar); KR = width - 28 (the last toolbar control and the
// content's right edge); T1 = 64 (the first sidebar row and the page's first header); B1 =
// height - 28 (the sidebar's last line, and the page's list and reading pane).
//
// Type: Atkinson Hyperlegible Next, registered from the app's Resources/Fonts with CoreText at
// startup (the same files the dashboard serves to the page).
//
// Opened by the menu bar app as `open -a "Talkies Window.app" "talkies-window://open?page=..."`.

import CoreText
import CryptoKit
import Darwin
import SwiftUI
import WebKit

struct Section: Identifiable, Hashable {
    let id: String
    let title: String
    let symbol: String
}

// SF Symbols in outline, as the design system draws Talkies' own controls.
let mainSections = [
    Section(id: "home", title: "Home", symbol: "house"),
    Section(id: "history", title: "History", symbol: "clock"),
    Section(id: "notes", title: "Voice notes", symbol: "doc.text"),
    Section(id: "meetings", title: "Meetings", symbol: "person.2"),
    Section(id: "insights", title: "Insights", symbol: "chart.bar.xaxis"),
    Section(id: "dictionary", title: "Dictionary", symbol: "book"),
    Section(id: "modes", title: "Modes", symbol: "slider.horizontal.3"),
    Section(id: "shortcuts", title: "Shortcuts", symbol: "keyboard"),
]
let secondGroup = "insights"  // what shapes what you said begins here, after a space
let settingsSection = Section(id: "settings", title: "Settings", symbol: "gearshape")
let allSections = mainSections + [settingsSection]

// The design system's colours, light and dark.
func dynamic(_ light: UInt32, _ dark: UInt32, _ lightAlpha: CGFloat = 1, _ darkAlpha: CGFloat = 1) -> Color {
    func rgb(_ hex: UInt32, _ alpha: CGFloat) -> NSColor {
        NSColor(
            srgbRed: CGFloat((hex >> 16) & 0xFF) / 255, green: CGFloat((hex >> 8) & 0xFF) / 255,
            blue: CGFloat(hex & 0xFF) / 255, alpha: alpha)
    }
    return Color(nsColor: NSColor(name: nil) { appearance in
        appearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua
            ? rgb(dark, darkAlpha) : rgb(light, lightAlpha)
    })
}

enum Ink {
    static let primary = dynamic(0x182324, 0xF0EEE9)
    static let secondary = dynamic(0x46524F, 0xCDD6D4)
    static let accent = dynamic(0x0F5C61, 0x9DDDDD)  // accent-ink: links, selected icons, focus
    static let selection = dynamic(0x0F5C61, 0x85CED1, 0.11, 0.15)
    static let ready = dynamic(0x2F7A57, 0x6FCB9C)
    static let aqua = Color(nsColor: NSColor(srgbRed: 0x85 / 255, green: 0xCE / 255, blue: 0xD1 / 255, alpha: 1))
    static let warning = dynamic(0xA8392A, 0xFF9C8A)
    static let onWarning = dynamic(0xFFFFFF, 0x182324)  // text on it: 6.4:1 and 7.9:1
}
let accent = Ink.accent

// The bundled faces, registered for this process from Contents/Resources/Fonts. Without them
// (a build that couldn't copy them) the system face stands in.
enum Typeface {
    static let ui = "Atkinson Hyperlegible Next"

    static func register() {
        guard let folder = Bundle.main.resourceURL?.appendingPathComponent("Fonts") else { return }
        for name in ["AtkinsonHyperlegibleNext.ttf", "FunnelDisplay.ttf"] {
            let url = folder.appendingPathComponent(name)
            if FileManager.default.fileExists(atPath: url.path) {
                CTFontManagerRegisterFontsForURL(url as CFURL, .process, nil)
            }
        }
    }

    // A variable font at an exact weight (wght axis, 200...800), as the page sets it.
    static func font(_ size: CGFloat, weight: CGFloat = 400, family: String = ui) -> Font {
        let wght = 0x7767_6874  // 'wght'
        let attributes: [CFString: Any] = [
            kCTFontFamilyNameAttribute: family,
            kCTFontVariationAttribute: [wght: weight],
        ]
        let descriptor = CTFontDescriptorCreateWithAttributes(attributes as CFDictionary)
        let font = CTFontCreateWithFontDescriptor(descriptor, size, nil)
        guard CTFontCopyFamilyName(font) as String == family else {
            return .system(size: size, weight: weight >= 600 ? .semibold : .regular)
        }
        return Font(font as NSFont)
    }

    static let strong: CGFloat = 650
}

// View, Bigger Text: the page is zoomed as a browser would, and the sidebar and the messages
// follow. The toolbar can't grow on a Mac, so its title and search keep their size.
enum TextSize {
    static let steps: [Double] = [1, 1.1, 1.25, 1.5, 1.75, 2]
    static let key = "textSize"

    static func kept() -> Double {
        let size = UserDefaults.standard.double(forKey: key)  // 0 when never set
        return steps.contains(size) ? size : 1
    }

    static func next(after size: Double, by step: Int) -> Double {
        let at = steps.firstIndex(of: size) ?? 0
        return steps[min(max(at + step, 0), steps.count - 1)]
    }

    // The sidebar's width at a size, and how narrow a window it leaves room for the page in.
    static func sidebar(_ size: Double) -> CGFloat { size > 1 ? max(214, 214 * size * 0.8) : 214 }
    static func foldsBelow(_ size: Double) -> CGFloat { max(900, sidebar(size) + 420 * size) }
}

private struct TextSizeKey: EnvironmentKey {
    static let defaultValue: CGFloat = 1
}

extension EnvironmentValues {
    var textSize: CGFloat {
        get { self[TextSizeKey.self] }
        set { self[TextSizeKey.self] = newValue }
    }
}

struct Toast: Equatable {
    // Undo, or Redo once it is taken back: one of the page's commands, with its key.
    struct Offer: Equatable {
        var button: String
        var command: String
        var keys: String
    }
    var text: String
    var error = false
    var offer: Offer?
    var above: CGFloat = 0  // the height of the page's own row of buttons, which it stands clear of
}

struct Status: Equatable {
    var state = "offline"
    var title = "Starting"
    var detail = ""
}

// The page's own toolbar controls, as it describes them (toolSpec in web/js): a search field
// with an optional filter pull-down and a button, or a segmented range.
struct Tools: Equatable {
    var kind = ""
    var action = ""
    var placeholder = ""
    var value = ""
    var options: [[String]] = []
    var filterAction = ""
    var filterValue = ""
    var filterOptions: [[String]] = []
    var buttonCommand = ""
    var buttonLabel = ""

    init() {}

    init(_ body: [String: Any]) {
        func text(_ value: Any?) -> String {
            if let number = value as? NSNumber { return number.stringValue }
            return value as? String ?? ""
        }
        func pairs(_ value: Any?) -> [[String]] {
            (value as? [[Any]] ?? []).map { $0.map(text) }.filter { $0.count == 2 }
        }
        kind = text(body["kind"])
        action = text(body["action"])
        placeholder = text(body["placeholder"])
        value = text(body["value"])
        options = pairs(body["options"])
        if let filter = body["filter"] as? [String: Any] {
            filterAction = text(filter["action"])
            filterValue = text(filter["value"])
            filterOptions = pairs(filter["options"])
        }
        if let button = body["button"] as? [String: Any] {
            buttonCommand = text(button["command"])
            buttonLabel = text(button["label"])
        }
    }
}

// Observe the engine's kernel-held lock, not its PID or a slow dashboard request. A shared
// nonblocking probe cannot become an engine owner and several windows can probe together.
enum EngineLease {
    static func held(at path: String) -> Bool? {
        let descriptor = Darwin.open(path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
        guard descriptor >= 0 else { return nil }
        defer { Darwin.close(descriptor) }
        var info = stat()
        guard fstat(descriptor, &info) == 0, (info.st_mode & S_IFMT) == S_IFREG,
            info.st_uid == getuid() else { return nil }
        if flock(descriptor, LOCK_SH | LOCK_NB) == 0 { return false }
        return errno == EWOULDBLOCK || errno == EAGAIN ? true : nil
    }
}

// A brief supervised restart may replace the engine. Unknown observations never establish
// death. The close event is emitted once, so an unsaved draft isn't repeatedly asked to quit.
struct EngineWindowLifetime {
    enum Event: Equatable { case stopped, recovered, close }
    private var stoppedAt: TimeInterval?
    private var closeRequested = false

    mutating func observe(_ held: Bool?, now: TimeInterval) -> Event? {
        guard let held else { return nil }
        if held {
            guard stoppedAt != nil else { return nil }
            stoppedAt = nil
            closeRequested = false
            return .recovered
        }
        guard let began = stoppedAt else {
            stoppedAt = now
            return .stopped
        }
        if now - began >= 4 && !closeRequested {
            closeRequested = true
            return .close
        }
        return nil
    }
}

@MainActor
final class Bridge: NSObject, ObservableObject, WKScriptMessageHandler, WKNavigationDelegate,
    WKUIDelegate
{
    @Published var page = "home"
    @Published var counts: [String: String] = [:]
    @Published var status = Status()
    @Published var title = "Home"
    @Published var subtitle = ""
    @Published var tools = Tools()
    @Published var gradient = "rich"
    @Published var back = false
    @Published var toast: Toast?
    @Published var aside = false  // the palette or the sheet of keys is over the page
    @Published private(set) var accessSheet = false
    var chromeAside: Bool { aside || accessSheet }
    @Published private(set) var textSize = TextSize.kept()
    let web: WKWebView
    var base = URL(string: "http://127.0.0.1:8765/")!
    private var ready = false
    private var loadedToken: String?
    @Published private(set) var engineStopped = false
    @Published private(set) var engineMessage = ""
    private var lifetime = EngineWindowLifetime()
    private var lifetimeTimer: Timer?
    private var engineGeneration = 0
    private(set) var engineTerminationRequested = false

    override init() {
        let config = WKWebViewConfiguration()
        config.applicationNameForUserAgent = "TalkiesMac"
        web = WKWebView(frame: .zero, configuration: config)
        super.init()
        config.userContentController.add(self, name: "talkies")
        config.userContentController.add(self, name: "talkiesSave")
        // The page's uncaught errors reach the window's log (Console.app, "TalkiesWindow"): a
        // page that fails in WebKit alone otherwise shows nothing anywhere.
        config.userContentController.addUserScript(
            WKUserScript(
                source: """
                    window.webkit.messageHandlers.talkies.postMessage({ accessSheet: false });
                    window.addEventListener('error', (e) => window.webkit.messageHandlers.talkies
                      .postMessage({ log: `error: ${e.message} at ${e.filename}:${e.lineno}` }));
                    window.addEventListener('unhandledrejection', (e) => window.webkit.messageHandlers
                      .talkies.postMessage({ log: `rejection: ${e.reason?.stack || e.reason}` }));
                    """,
                injectionTime: .atDocumentStart, forMainFrameOnly: true))
        web.navigationDelegate = self
        web.uiDelegate = self
        web.setValue(false, forKey: "drawsBackground")  // no white flash before the page paints
        web.pageZoom = textSize
        let timer = Timer(timeInterval: 0.5, repeats: true) { [weak self] _ in
            Task { @MainActor [weak self] in self?.checkEngine() }
        }
        lifetimeTimer = timer
        RunLoop.main.add(timer, forMode: .common)
    }

    private func checkEngine() {
        let held = EngineLease.held(at: Self.statePath("service.lock"))
        let now = ProcessInfo.processInfo.systemUptime
        var event = lifetime.observe(held, now: now)
        // A fast restart can release and reacquire between two timer ticks. Its port or
        // authentication token still identifies a different dashboard and needs a fresh load.
        if event == nil, held == true, ready, !engineStopped,
            (Self.dashboardBase().map { $0 != base } == true
                || Self.token().map { $0 != loadedToken } == true) {
            event = lifetime.observe(false, now: now)
        }
        switch event {
        case .stopped:
            engineGeneration += 1
            engineStopped = true
            engineMessage = "Talkies stopped. Reconnecting… Unsaved text can still be copied."
            ready = false
            loads += 1  // invalidate a dashboard authentication already in flight
            offline()
            web.evaluateJavaScript("window.talkiesBackendStopped?.()")
        case .recovered:
            engineGeneration += 1
            let generation = engineGeneration
            engineTerminationRequested = false
            // A fresh engine has a fresh dashboard token. Never reload a page holding a draft.
            web.evaluateJavaScript("typeof hasUnsavedWork === 'function' && hasUnsavedWork()") {
                [weak self] result, error in
                guard let self, generation == self.engineGeneration,
                    EngineLease.held(at: Self.statePath("service.lock")) == true else { return }
                if error != nil || (result as? Bool) == true {
                    self.engineMessage = "Talkies restarted. Copy unsaved text, then close and reopen this window."
                    return
                }
                self.engineStopped = false
                self.web.evaluateJavaScript("window.talkiesBackendRestored?.()")
                self.load()
            }
        case .close:
            engineMessage = "Talkies is stopped. Copy unsaved text before closing this window."
            engineTerminationRequested = true
            NSApp.terminate(nil)
        case nil:
            break
        }
    }

    // Only the page comes from a caller. The address is never taken from one: any web page can
    // open a talkies-window:// link, and a listener another account left on some loopback port
    // could relay the health check and then read the key from the page's address. load() reads
    // the port the daemon wrote for its owner alone (dashboardBase).
    // ``item``: a recording to open in History, by its number.
    func open(page newPage: String?, item: Int? = nil) {
        guard !accessSheet else { return }
        if let item {
            if web.url != nil, ready, Self.dashboardBase() == base { openItem(item) } else { pendingItem = item }
        }
        let wanted = newPage.flatMap { key in allSections.contains { $0.id == key } ? key : nil }
        if web.url == nil || Self.dashboardBase() != base {
            if let wanted { page = wanted }
            load()
        } else if let wanted, wanted != page {
            // Only when another page was asked for: bringing the window forward on the page it
            // already shows must not route again, which drops a correction being typed.
            go(wanted)
        }
    }

    private var pending: String?
    private var pendingItem: Int?  // asked for before the page was there

    private func openItem(_ item: Int) {
        guard !accessSheet else { return }
        web.evaluateJavaScript("typeof openItem === 'function' && void openItem(\(item))")
    }
    private var loads = 0

    // The page is loaded only once the address answers as Talkies' dashboard: a port Talkies
    // used before can be another program's once it stops, and must not show under this window.
    func load() {
        guard !engineStopped else { return }
        ready = false
        aside = false
        accessSheet = false
        pending = nil  // this load shows `page`, the last one asked for
        loads += 1
        let attempt = loads
        guard let base = Self.dashboardBase() else {
            // The daemon hasn't started (or has stopped): no port, and no key either.
            offline()
            DispatchQueue.main.asyncAfter(deadline: .now() + 2) { [weak self] in
                if self?.ready == false && self?.loads == attempt { self?.load() }
            }
            return
        }
        self.base = base
        Task { @MainActor [weak self] in
            let key = Self.token()
            let ok = await Self.isDashboard(base, token: key)
            guard let self, attempt == self.loads else { return }  // a newer load took over
            guard ok, let token = key, Self.token() == token, Self.dashboardBase() == base else {
                NSLog("Talkies window: %@ did not answer as Talkies", base.absoluteString)
                self.offline()
                DispatchQueue.main.asyncAfter(deadline: .now() + 2) { [weak self] in
                    if self?.ready == false { self?.load() }
                }
                return
            }
            // The dashboard's key goes in the fragment, which is never sent to a server; the
            // page keeps it for its requests and takes it out of the address (web/js).
            var parts = URLComponents(url: self.base, resolvingAgainstBaseURL: false)!
            parts.queryItems = [URLQueryItem(name: "shell", value: "native")]
            self.loadedToken = token
            var fragment = URLComponents()
            fragment.queryItems = [
                URLQueryItem(name: "t", value: token), URLQueryItem(name: "page", value: self.page),
            ]
            parts.percentEncodedFragment = fragment.percentEncodedQuery
            self.web.load(URLRequest(url: parts.url!))
        }
    }

    // Talkies' state folder, which the daemon keeps for its owner alone:
    // $XDG_STATE_HOME/talkies, else ~/.local/state/talkies.
    nonisolated static func statePath(_ name: String) -> String {
        let environment = ProcessInfo.processInfo.environment
        let state = environment["XDG_STATE_HOME"].flatMap { $0.isEmpty ? nil : $0 }
            ?? (NSHomeDirectory() as NSString).appendingPathComponent(".local/state")
        return ((state as NSString).appendingPathComponent("talkies") as NSString)
            .appendingPathComponent(name)
    }

    // The menu bar app owns the service and asks before interrupting a recording. It asks
    // this window to terminate in turn, so only an explicit Quit command comes through here.
    func quitTalkies() {
        let runtime = ProcessInfo.processInfo.environment["XDG_RUNTIME_DIR"]
            .flatMap { $0.isEmpty ? nil : ($0 as NSString).appendingPathComponent("talkies") }
            ?? Self.statePath("run")
        let marker = (runtime as NSString).appendingPathComponent("window-quit")
        let request = UUID().uuidString
        let unavailable = Toast(
            text: "Couldn’t reach the menu bar app. Choose Quit Talkies from its menu, or press ⌘W to close just this window.",
            error: true)
        do {
            try request.write(toFile: marker, atomically: true, encoding: .utf8)
        } catch {
            show(unavailable)
            return
        }
        DistributedNotificationCenter.default().postNotificationName(
            Notification.Name("dev.talkies.app.requestQuit"), object: request, userInfo: nil,
            deliverImmediately: true)
        // The owner removes this request on receipt, even if the user later picks Cancel.
        DispatchQueue.main.asyncAfter(deadline: .now() + 3) { [weak self] in
            guard (try? String(contentsOfFile: marker, encoding: .utf8)) == request else { return }
            try? FileManager.default.removeItem(atPath: marker)
            self?.show(unavailable)
        }
    }

    // The dashboard of this launch of Talkies, at the port the daemon wrote next to its key
    // (config.dashboard_port_path).
    nonisolated static func dashboardBase() -> URL? {
        guard let text = try? String(contentsOfFile: statePath("dashboard-port"), encoding: .ascii),
            let port = Int(text.trimmingCharacters(in: .whitespacesAndNewlines)),
            (1...65535).contains(port)
        else { return nil }
        return URL(string: "http://127.0.0.1:\(port)/")
    }

    // The dashboard's key for this launch of Talkies (config.dashboard_token_path).
    nonisolated static func token() -> String? {
        guard let text = try? String(contentsOfFile: statePath("dashboard-token"), encoding: .ascii)
        else { return nil }
        let token = text.trimmingCharacters(in: .whitespacesAndNewlines)
        let allowed = CharacterSet(charactersIn:
            "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")
        guard (32...128).contains(token.count),
            token.unicodeScalars.allSatisfy({ allowed.contains($0) })
        else { return nil }
        return token
    }

    // Talkies' health check, straight from this Mac (no proxy, no redirect): the answer must
    // carry the HMAC of a fresh nonce and the port asked, under the dashboard key. A program
    // that took Talkies' port, another user's included, can't make it, and one on another port
    // that relays the check gets the real port's proof, so its page never shows in this window.
    nonisolated static func isDashboard(_ base: URL, token: String?) async -> Bool {
        guard let token, let port = base.port else { return false }
        let nonce = UUID().uuidString + UUID().uuidString
        var parts = URLComponents(
            url: base.appendingPathComponent("api/health"), resolvingAgainstBaseURL: false)!
        parts.queryItems = [URLQueryItem(name: "nonce", value: nonce)]
        guard let url = parts.url else { return false }
        let config = URLSessionConfiguration.ephemeral
        config.connectionProxyDictionary = [:]
        config.timeoutIntervalForRequest = 3
        let refuse = RefuseRedirects()
        let session = URLSession(configuration: config, delegate: refuse, delegateQueue: nil)
        defer { session.finishTasksAndInvalidate() }
        guard let (data, response) = try? await session.data(from: url),
            let http = response as? HTTPURLResponse, http.statusCode == 200, http.url == url,
            let body = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
            body["ok"] as? Bool == true, let proof = body["proof"] as? String
        else { return false }
        // Checked as a MAC, in constant time.
        guard let given = Data(hexString: proof) else { return false }
        return HMAC<SHA256>.isValidAuthenticationCode(
            given, authenticating: Data((nonce + ":" + String(port)).utf8),
            using: SymmetricKey(data: Data(token.utf8)))
    }

    func go(_ key: String) {
        guard !accessSheet else { return }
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
        if message.name == "talkiesSave" {
            // A picture comes as base64; anything else is text.
            let picture = (body["png"] as? String).flatMap { Data(base64Encoded: $0) }
            save(body["name"] as? String ?? "", picture ?? Data((body["text"] as? String ?? "").utf8))
            return
        }
        if let line = body["log"] as? String {
            NSLog("Talkies window page: %@", String(line.prefix(2000)))
            return
        }
        // The service refused the page's key (Talkies restarted since it loaded): load the page
        // again with the key the new daemon wrote.
        if body["reload"] as? Bool == true {
            NSLog("Talkies window: the service refused the page's key; loading it again")
            load()
            return
        }
        // Settings, Text size: a step bigger or smaller, as the View menu has it.
        if let step = body["size"] as? Int, (-1...1).contains(step) {
            resizeText(by: step)
            return
        }
        if body["connectionRestored"] as? Bool == true {
            if toast?.error == true && toast?.text == "Talkies isn’t answering" {
                dismissToast()
            }
            return
        }
        // A toast arrives on its own: the page leaves the drawing to the window.
        if let toast = body["toast"] {
            let text = (toast as? [String: Any])?["text"] as? String ?? toast as? String ?? ""
            let tone = (toast as? [String: Any])?["tone"] as? String ?? "ok"
            var offer: Toast.Offer?
            if let given = toast as? [String: Any], let button = given["button"] as? String,
                let command = given["command"] as? String, ["undo", "redo"].contains(command)
            {
                offer = Toast.Offer(
                    button: button, command: command, keys: given["keys"] as? String ?? "")
            }
            let above = CGFloat((toast as? [String: Any])?["above"] as? Double ?? 0) * textSize
            if !text.isEmpty {
                show(Toast(text: text, error: tone == "error", offer: offer, above: above))
            }
            return
        }
        // A permission checklist is modal across both the page and the native chrome.
        // Resizing the page repeats this message so the checklist tracks the real window.
        if let accessSheet = body["accessSheet"] as? Bool {
            self.accessSheet = accessSheet
            if accessSheet { tellAccessInsets() }
            return
        }
        // The palette (⌘K) opened or closed; or ⌘F, on a page whose search is in the toolbar.
        if let aside = body["aside"] as? Bool {
            self.aside = aside
            // Kept while it is open: closed without choosing anything, the cursor goes back.
            if !aside {
                if body["taken"] as? Bool != true { giveBack() }
                lent = nil
            }
            return
        }
        if body["find"] as? Bool == true {
            focusSearch()
            return
        }
        guard !engineStopped else { return }
        if !ready { tellFolded() }
        ready = true
        if let wanted = pending {
            pending = nil
            if body["page"] as? String != wanted {
                go(wanted)
                return
            }
        }
        if let item = pendingItem {
            pendingItem = nil
            openItem(item)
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
        if let title = body["title"] as? String, title != self.title { self.title = title }
        if let subtitle = body["subtitle"] as? String, subtitle != self.subtitle {
            self.subtitle = subtitle
        }
        if let tools = body["tools"] as? [String: Any] {
            let next = Tools(tools)
            if next != self.tools { self.tools = next }
        }
        if let gradient = body["gradient"] as? String, gradient != self.gradient {
            self.gradient = gradient
        }
        let back = body["back"] as? Bool ?? false
        if back != self.back { self.back = back }
    }

    // A transcript saved as a file (History, Save as): where is the user's to say, each time.
    private func save(_ name: String, _ data: Data) {
        guard !name.isEmpty, let window = web.window else { return }
        let panel = NSSavePanel()
        panel.nameFieldStringValue = name
        panel.canCreateDirectories = true
        panel.beginSheetModal(for: window) { [weak self] answer in
            guard answer == .OK, let url = panel.url else { return }
            do {
                try data.write(to: url, options: .atomic)
                self?.show(Toast(text: "Saved \(url.lastPathComponent)"))
            } catch {
                self?.show(Toast(text: error.localizedDescription, error: true))
            }
        }
    }

    // The page's file field (Transcribe a file): WebKit on the Mac leaves the dialog to the app.
    func webView(
        _ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
        initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping @MainActor ([URL]?) -> Void
    ) {
        guard let window = webView.window else {
            completionHandler(nil)
            return
        }
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.canChooseDirectories = false
        panel.beginSheetModal(for: window) { answer in
            completionHandler(answer == .OK ? panel.urls : nil)
        }
    }

    // A page from the menus. While the page is loading, it is where it will open.
    func open(_ section: Section) {
        if ready { command("page \(section.id)") } else { go(section.id) }
    }

    // A menu's command, by its name in the page's own table (web/js/commands.js), which the
    // palette and the keys go by too. The page gets the keyboard with it.
    func command(_ id: String) {
        guard ready, !accessSheet else { return }
        if let window = web.window, window.firstResponder !== web {
            if let editor = window.firstResponder as? NSTextView, editor.isFieldEditor,
                let field = editor.delegate as? NSTextField
            {
                lent = (field, editor.selectedRange())
            }
            window.makeFirstResponder(web)
        }
        web.evaluateJavaScript("typeof talkiesCommand === 'function' && talkiesCommand('\(id)')")
    }

    // The toolbar's field the palette was opened from, and where the cursor was in it.
    private var lent: (field: NSTextField, range: NSRange)?

    private func giveBack() {
        guard let lent, let window = lent.field.window else { return }
        window.makeFirstResponder(lent.field)
        lent.field.currentEditor()?.selectedRange = lent.range
    }

    private func focusSearch() {
        guard let window = web.window else { return }
        func field(in view: NSView) -> NSTextField? {
            if let field = view as? NSTextField, field.isEditable, !field.isHidden { return field }
            for child in view.subviews { if let found = field(in: child) { return found } }
            return nil
        }
        // The window's only text field of its own: every other is in the page. In full screen
        // macOS keeps the toolbar in a window beside it.
        for near in [window] + (window.childWindows ?? []) + NSApp.windows.filter({ $0 !== window && $0.isVisible }) {
            guard let top = near.contentView?.superview, let search = field(in: top) else { continue }
            if near !== window { near.makeKey() }
            near.makeFirstResponder(search)
            return
        }
    }

    // Back from an item opened as its own page in a narrow window.
    func goBack() {
        guard ready, !accessSheet else { return }
        web.evaluateJavaScript("typeof goBack === 'function' && goBack()")
    }

    private var toastTimer: Timer?

    // An error stays until it is dismissed or another message takes its place: it is often the
    // only word on a setting that went back. Either is said by VoiceOver, wherever its cursor is.
    func show(_ next: Toast) {
        toast = next
        toastTimer?.invalidate()
        let level: NSAccessibilityPriorityLevel = next.error ? .high : .medium
        NSAccessibility.post(
            element: (web.window ?? NSApp.mainWindow ?? NSApp!) as Any,
            notification: .announcementRequested,
            userInfo: [.announcement: next.text, .priority: level.rawValue])
        guard !next.error else { return }
        endToast(after: next.offer == nil ? 2.4 : 6)
    }

    private func endToast(after seconds: TimeInterval) {
        toastTimer?.invalidate()
        toastTimer = Timer.scheduledTimer(withTimeInterval: seconds, repeats: false) {
            [weak self] _ in
            Task { @MainActor in self?.toast = nil }
        }
    }

    // One with a button stays while the pointer is on it.
    func holdToast(_ held: Bool) {
        guard let toast, !toast.error else { return }
        if held { toastTimer?.invalidate() } else { endToast(after: 1) }
    }

    // The message's own button: what it names, wherever the cursor is.
    func takeOffer(_ offer: Toast.Offer) {
        dismissToast()
        command(offer.command)
    }

    // Edit, Undo and Redo. A field with the cursor takes back what was typed in it: the toolbar's
    // search, or one of the page's, which the page alone can tell. Otherwise the page takes back
    // what was done in the window (web/js/undo.js).
    func undo(redo: Bool) {
        guard !accessSheet else { return }
        let typed = { _ = NSApp.sendAction(Selector((redo ? "redo:" : "undo:")), to: nil, from: nil) }
        guard ready, web.window?.firstResponder is NSText == false else { return typed() }
        let way = redo ? "redo" : "undo"
        web.evaluateJavaScript(
            "typeof undoFromMenu === 'function' && undoFromMenu('\(way)')"
        ) { taken, _ in
            if taken as? Bool != true { typed() }
        }
    }

    func dismissToast() {
        toastTimer?.invalidate()
        toast = nil
    }

    // ⌘+ and ⌘−, a step at a time; 0 goes back to the size it came with.
    func resizeText(by step: Int) {
        let next = step == 0 ? 1 : TextSize.next(after: textSize, by: step)
        UserDefaults.standard.set(next, forKey: TextSize.key)
        textSize = next
        web.pageZoom = next
        if accessSheet { tellAccessInsets() }
        if toast?.error != true { show(Toast(text: "Text at \(Int((next * 100).rounded()))%")) }
    }

    // The sidebar folded away (a narrow window): the page takes the narrow gutters. The page
    // can't tell from its own width, which is the window's less the sidebar's when it shows.
    var folded = false {
        didSet { if folded != oldValue { tellFolded() } }
    }

    private func tellFolded() {
        web.evaluateJavaScript(
            "document.documentElement.toggleAttribute('data-folded', \(folded))")
    }

    // A SwiftUI split view can expose the entire unclipped window as visibleRect, including
    // the sidebar and toolbar. Only the WebView's bounds correspond to the page viewport.
    static func accessInsets(window: NSRect, web: NSView, zoom: CGFloat) -> (CGFloat, CGFloat) {
        let pane = web.convert(web.bounds, to: nil)
        return (max(0, pane.minX) / zoom, max(0, window.height - pane.maxY) / zoom)
    }

    private func tellAccessInsets() {
        guard let window = web.window else { return }
        let (left, top) = Self.accessInsets(window: window.frame, web: web, zoom: web.pageZoom)
        web.evaluateJavaScript(
            "typeof accessInsets === 'function' && accessInsets(\(left), \(top))")
    }

    // A toolbar control was used: the page does what its own control would have done.
    func tool(_ action: String, _ value: String) {
        guard ready, !accessSheet, !action.isEmpty else { return }
        let args = [action, value].map { item -> String in
            let data = try? JSONSerialization.data(withJSONObject: [item])
            let array = data.flatMap { String(data: $0, encoding: .utf8) } ?? "[\"\"]"
            return String(array.dropFirst().dropLast())
        }
        web.evaluateJavaScript(
            "typeof talkiesTool === 'function' && talkiesTool(\(args[0]), \(args[1]))")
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

    // Links out of the page open in their own apps, only when clicked, and only web pages, mail
    // and System Settings' panes (the page's "Open Settings" for a missing permission); nothing
    // but the dashboard itself is shown in the window.
    static let externalSchemes: Set<String> = ["http", "https", "mailto", "x-apple.systempreferences"]

    func webView(
        _ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
        decisionHandler: @escaping @MainActor (WKNavigationActionPolicy) -> Void
    ) {
        if let url = action.request.url,
            url.scheme != base.scheme || url.host != base.host || url.port != base.port
        {
            if action.navigationType == .linkActivated,
                Self.externalSchemes.contains(url.scheme?.lowercased() ?? "")
            {
                NSWorkspace.shared.open(url)
            }
            decisionHandler(.cancel)
            return
        }
        decisionHandler(.allow)
    }
}

// The health check follows no redirect: an answer from elsewhere is not Talkies'.
final class RefuseRedirects: NSObject, URLSessionTaskDelegate {
    func urlSession(
        _ session: URLSession, task: URLSessionTask,
        willPerformHTTPRedirection response: HTTPURLResponse, newRequest request: URLRequest,
        completionHandler: @escaping (URLRequest?) -> Void
    ) {
        completionHandler(nil)
    }
}

extension Data {
    init?(hexString: String) {
        guard hexString.count % 2 == 0 else { return nil }
        var bytes = [UInt8]()
        bytes.reserveCapacity(hexString.count / 2)
        var index = hexString.startIndex
        while index < hexString.endIndex {
            let next = hexString.index(index, offsetBy: 2)
            guard let byte = UInt8(hexString[index..<next], radix: 16) else { return nil }
            bytes.append(byte)
            index = next
        }
        self.init(bytes)
    }
}

struct PageView: NSViewRepresentable {
    let web: WKWebView
    func makeNSView(context: Context) -> WKWebView { web }
    func updateNSView(_ view: WKWebView, context: Context) {}
}

// The window field: the shoreline gradient under the sidebar, the toolbar and the page, lit from
// the top edge with one warm corner, grained so it doesn't band. Subtle halves its colour; Off,
// Reduce Transparency and Increase Contrast make it a flat colour.
struct Field: View {
    let mode: String
    @Environment(\.colorScheme) private var scheme
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency
    @Environment(\.colorSchemeContrast) private var contrast

    // (centre x, centre y, radius x, radius y as fractions of the window; colour; fade end)
    private typealias Glow = (CGFloat, CGFloat, CGFloat, CGFloat, UInt32, CGFloat)

    private static func color(_ hex: UInt32, _ alpha: Double = 1) -> Color {
        Color(
            .sRGB, red: Double((hex >> 16) & 0xFF) / 255, green: Double((hex >> 8) & 0xFF) / 255,
            blue: Double(hex & 0xFF) / 255, opacity: alpha)
    }

    var body: some View {
        let dark = scheme == .dark
        let flat = mode == "off" || reduceTransparency || contrast == .increased
        if flat {
            Self.color(dark ? 0x141D1F : 0xF0EEE9)
        } else {
            gradient(dark: dark)
                .saturation(mode == "subtle" ? 0.5 : 1)
                .colorMultiply(mode == "subtle" && dark ? Color(white: 0.85) : .white)
                .overlay(Grain().blendMode(.overlay).opacity(0.06))
        }
    }

    private func gradient(dark: Bool) -> some View {
        let base: [(UInt32, CGFloat)] =
            dark
            ? [(0x132226, 0), (0x0F1A1C, 0.45), (0x0F1819, 1)]
            : [(0xE6F0EE, 0), (0xF0EEE9, 0.38), (0xF1ECE6, 1)]
        let glows: [Glow] =
            dark
            ? [(0, 0, 0.55, 0.70, 0x2A6A6F, 0.70), (0.68, -0.06, 0.50, 0.36, 0x1E4C51, 0.72),
               (1, 1, 0.48, 0.50, 0x3E2C25, 0.70)]
            : [(0, 0, 0.60, 0.70, 0xBFE5E4, 0.70), (0.70, -0.08, 0.55, 0.40, 0xDDF0EE, 0.72),
               (1, 1, 0.50, 0.55, 0xEEDCCD, 0.70)]
        return Canvas { context, size in
            let rect = CGRect(origin: .zero, size: size)
            context.fill(
                Path(rect),
                with: .linearGradient(
                    Gradient(stops: base.map { .init(color: Self.color($0.0), location: $0.1) }),
                    startPoint: .zero, endPoint: CGPoint(x: 0, y: size.height)))
            // Radial glows drawn last-listed first, as CSS paints its first layer on top.
            for (cx, cy, rx, ry, hex, end) in glows.reversed() {
                var layer = context
                layer.translateBy(x: cx * size.width, y: cy * size.height)
                layer.scaleBy(x: rx * size.width, y: ry * size.height)
                layer.fill(
                    Path(CGRect(x: -2, y: -2, width: 4, height: 4)),
                    with: .radialGradient(
                        Gradient(colors: [Self.color(hex), Self.color(hex, 0)]), center: .zero,
                        startRadius: 0, endRadius: end))
            }
        }
    }
}

// Fine noise at 6%, made once.
struct Grain: View {
    static let tile: CGImage? = {
        let side = 180
        var pixels = [UInt8](repeating: 0, count: side * side)
        var seed: UInt64 = 0x9E37_79B9_7F4A_7C15
        for index in pixels.indices {
            seed = seed &* 6_364_136_223_846_793_005 &+ 1_442_695_040_888_963_407
            pixels[index] = UInt8(truncatingIfNeeded: seed >> 56)
        }
        guard let provider = CGDataProvider(data: Data(pixels) as CFData) else { return nil }
        return CGImage(
            width: side, height: side, bitsPerComponent: 8, bitsPerPixel: 8, bytesPerRow: side,
            space: CGColorSpaceCreateDeviceGray(), bitmapInfo: CGBitmapInfo(rawValue: 0),
            provider: provider, decode: nil, shouldInterpolate: false, intent: .defaultIntent)
    }()

    var body: some View {
        if let tile = Self.tile {
            Image(decorative: tile, scale: 2).resizable(resizingMode: .tile)
        }
    }
}

// The sidebar's footer: Talkies' state, and what to do. Its last line sits on B1.
struct StatusFooter: View {
    let status: Status
    @Environment(\.textSize) private var size
    var colour: Color {
        switch status.state {
        case "recording": return Ink.aqua
        case "busy": return Ink.secondary
        case "offline": return Ink.warning
        default: return Ink.ready
        }
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 8) {
                Circle().fill(colour).frame(width: 7, height: 7)
                Text(status.title).font(Typeface.font(12.5 * size, weight: Typeface.strong))
                    .foregroundStyle(Ink.primary)
            }
            .frame(minHeight: 18)
            if !status.detail.isEmpty {
                Text(status.detail).font(Typeface.font(11.5 * size)).foregroundStyle(Ink.secondary)
                    .lineLimit(size > 1 ? 4 : 2)
                    .frame(minHeight: 16, alignment: .topLeading)
                    .padding(.leading, 15)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, 10)
        .padding(.top, 8)
        .padding(.bottom, 12)
        .accessibilityElement(children: .combine)
    }
}

// A sidebar row as the spec draws it (.nb): 32 high, 16 pt outline symbol in ink-2 (accent-ink
// when selected), 13 pt label, the count on the right; the selected row on a tint, not the
// system's blue selection.
struct SidebarRow: View {
    let section: Section
    let selected: Bool
    let count: String?
    let action: () -> Void
    @Environment(\.textSize) private var size

    var body: some View {
        Button(action: action) {
            HStack(spacing: 10) {
                Image(systemName: section.symbol)
                    .font(.system(size: 13.5 * size, weight: .regular))
                    .foregroundStyle(selected ? Ink.accent : Ink.secondary)
                    .frame(width: 16 * size, height: 16 * size)
                Text(section.title)
                    .font(Typeface.font(13 * size, weight: selected ? Typeface.strong : 400))
                    .foregroundStyle(selected ? Ink.primary : Ink.secondary)
                Spacer(minLength: 4)
                if let count, !count.isEmpty {
                    Text(count)
                        .font(Typeface.font(12 * size, weight: selected ? Typeface.strong : 400).monospacedDigit())
                        .foregroundStyle(Ink.secondary)
                }
            }
            .padding(.horizontal, 10)
            .frame(minHeight: 32 * size)
            .contentShape(Rectangle())
            .background(
                selected ? Ink.selection : Color.clear,
                in: RoundedRectangle(cornerRadius: 10, style: .continuous))
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(selected ? .isSelected : [])
    }
}

// Above the pages, as in the page's own sidebar: one field for everything (⌘K, palette.js).
struct FindRow: View {
    let action: () -> Void
    @Environment(\.textSize) private var size

    var body: some View {
        Button(action: action) {
            HStack(spacing: 10) {
                Image(systemName: "magnifyingglass")
                    .font(.system(size: 12.5 * size, weight: .regular))
                    .frame(width: 16 * size, height: 16 * size)
                Text("Find or do").font(Typeface.font(13 * size))
                Spacer(minLength: 4)
                Text("⌘K").font(Typeface.font(11.5 * size))
            }
            .foregroundStyle(Ink.secondary)
            .padding(.horizontal, 10)
            .frame(minHeight: 32 * size)
            .contentShape(Rectangle())
            .overlay(
                RoundedRectangle(cornerRadius: 10, style: .continuous)
                    .strokeBorder(Ink.primary.opacity(0.16), lineWidth: 1))
        }
        .buttonStyle(.plain)
        .accessibilityLabel("Find or do")
        .accessibilityHint("Pages, settings, commands and what you said. Command K")
    }
}

struct Sidebar: View {
    @EnvironmentObject var bridge: Bridge

    func row(_ section: Section) -> some View {
        SidebarRow(
            section: section, selected: bridge.page == section.id,
            count: bridge.counts[section.id]
        ) { bridge.go(section.id) }
    }

    var groups: some View {
        VStack(alignment: .leading, spacing: 2) {
            ForEach(mainSections) { row($0).padding(.top, $0.id == secondGroup ? 16 : 0) }
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            FindRow { bridge.command("palette") }.padding(.bottom, 10)
            // Bigger rows may be more than a low window holds: then they scroll.
            ViewThatFits(in: .vertical) {
                groups
                ScrollView { groups }
            }
            Spacer(minLength: 12)
            // Said only when it isn't ready, above Settings, which so stays where it is.
            if bridge.status.state != "ready" { StatusFooter(status: bridge.status) }
            row(settingsSection)
        }
        .padding(.horizontal, 8)
        .padding(.top, SidebarMetrics.top)
        .padding(.bottom, SidebarMetrics.bottom)
        .frame(maxHeight: .infinity, alignment: .top)
    }
}

// The toolbar's title: 15 pt semibold, its subtitle 11 pt in ink-2, on K1.
struct ToolbarTitle: View {
    let title: String
    let subtitle: String
    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(title).font(Typeface.font(15, weight: Typeface.strong)).foregroundStyle(Ink.primary)
                .frame(height: 19)
            if !subtitle.isEmpty {
                Text(subtitle).font(Typeface.font(11)).foregroundStyle(Ink.secondary)
                    .frame(height: 14)
            }
        }
        .fixedSize()
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(.isHeader)
    }
}

// The page's controls in the toolbar: search what you said, with the filter pull-down as its
// own capsule beside it, or the Week and Month range. Glass, because the toolbar is; each one
// calls the page's own control (talkiesTool), so the page stays the one source of truth.
struct SearchTool: View {
    @EnvironmentObject var bridge: Bridge
    let folded: Bool
    @State private var query = ""
    @State private var page = ""
    @FocusState private var typing: Bool

    var body: some View {
        HStack(spacing: 7) {
            Image(systemName: "magnifyingglass").font(.system(size: 11.5))
                .foregroundStyle(Ink.secondary)
            TextField(
                folded ? "Search" : bridge.tools.placeholder,
                text: Binding(
                    get: { query },
                    set: { value in
                        query = value
                        bridge.tool(bridge.tools.action, value)
                    })
            )
            .textFieldStyle(.plain)
            .font(Typeface.font(12.5))
            .focused($typing)
        }
        .padding(.horizontal, 12)
        .frame(width: folded ? 150 : 220, height: 30)
        // The page filters by itself too ("Only from Tuesday"): the field says by what. Not while
        // it is typed in, as the page's answer to one letter may come after the next.
        .onChange(of: bridge.tools.value) { _, next in
            if !typing { query = next }
        }
        .onChange(of: bridge.page, initial: true) { _, next in
            if next != page {
                page = next
                query = bridge.tools.value
            }
        }
    }
}

struct FilterTool: View {
    @EnvironmentObject var bridge: Bridge

    var body: some View {
        let tools = bridge.tools
        Menu {
            Picker(
                "Show",
                selection: Binding(
                    get: { tools.filterValue }, set: { bridge.tool(tools.filterAction, $0) })
            ) {
                ForEach(tools.filterOptions, id: \.self) { Text($0[1]).tag($0[0]) }
            }
            .pickerStyle(.inline)
            .labelsHidden()
        } label: {
            HStack(spacing: 7) {
                Image(systemName: "line.3.horizontal.decrease")
                Text(tools.filterOptions.first { $0[0] == tools.filterValue }?[1] ?? "All")
                    .font(Typeface.font(12.5, weight: 500))
                Image(systemName: "chevron.down").font(.system(size: 9, weight: .semibold))
                    .foregroundStyle(Ink.secondary)
            }
            .foregroundStyle(Ink.primary)
        }
        .menuStyle(.button)
        .buttonStyle(.plain)
        .menuIndicator(.hidden)
        .fixedSize()
    }
}

// What else the page does ("Transcribe a file…"): one of the window's commands. Its symbol alone
// where the window is narrow.
struct CommandTool: View {
    @EnvironmentObject var bridge: Bridge
    let command: String
    let label: String
    let folded: Bool

    var body: some View {
        Button {
            bridge.command(command)
        } label: {
            HStack(spacing: 7) {
                Image(systemName: "waveform.badge.plus").foregroundStyle(Ink.secondary)
                if !folded { Text(label).font(Typeface.font(12.5, weight: 500)) }
            }
            .foregroundStyle(Ink.primary)
            .padding(.horizontal, 12)
            .frame(height: 30)
            .contentShape(Capsule())
        }
        .buttonStyle(.plain)
        .fixedSize()
        .help(label)
        .accessibilityLabel(label)
    }
}

struct RangeTool: View {
    @EnvironmentObject var bridge: Bridge

    var body: some View {
        let tools = bridge.tools
        Picker(
            "Range",
            selection: Binding(get: { tools.value }, set: { bridge.tool(tools.action, $0) })
        ) {
            ForEach(tools.options, id: \.self) { Text($0[1]).tag($0[0]) }
        }
        .pickerStyle(.segmented)
        .labelsHidden()
        .fixedSize()
    }
}

struct RootView: View {
    @EnvironmentObject var bridge: Bridge
    @State private var columns = NavigationSplitViewVisibility.all
    @State private var folded = false  // the sidebar folded away by a narrow window, not the user
    @State private var width: CGFloat = 0

    // At the 760 pt minimum the sidebar folds away, its button beside the window controls; with
    // bigger text sooner, as the page needs the room.
    func fit() {
        let least = TextSize.foldsBelow(bridge.textSize)
        if width < least, columns != .detailOnly {
            columns = .detailOnly
            folded = true
        } else if width >= least, folded {
            columns = .all
            folded = false
        }
    }

    var body: some View {
        let side = TextSize.sidebar(bridge.textSize)
        NavigationSplitView(columnVisibility: $columns) {
            Sidebar()
                .ignoresSafeArea(.container, edges: .vertical)
                .opacity(bridge.chromeAside ? asideOpacity : 1)
                .disabled(bridge.accessSheet || bridge.engineStopped)
                .navigationSplitViewColumnWidth(min: side, ideal: side, max: max(280, side))
        } detail: {
            PageView(web: bridge.web)
                .safeAreaInset(edge: .top) {
                    if bridge.engineStopped {
                        Label(bridge.engineMessage, systemImage: "exclamationmark.triangle")
                            .font(.callout)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .padding(12)
                            .background(.regularMaterial)
                            .textSelection(.enabled)
                    }
                }
                .overlay(alignment: .bottom) {
                    ToastView(
                        toast: bridge.toast, dismiss: bridge.dismissToast, take: bridge.takeOffer,
                        hold: bridge.holdToast)
                }
                .navigationTitle(bridge.title)
                .toolbar {
                    PageToolbar(
                        title: bridge.title, subtitle: bridge.subtitle, tools: bridge.tools,
                        folded: columns == .detailOnly, back: bridge.back,
                        aside: bridge.chromeAside, blocked: bridge.accessSheet || bridge.engineStopped,
                        goBack: bridge.goBack)
                }
        }
        .modifier(GlassWindow())
        .background(Field(mode: bridge.gradient).ignoresSafeArea())
        .tint(Ink.accent)
        .frame(minWidth: 760, minHeight: 520)
        .environment(\.textSize, bridge.textSize)
        .background {
            // ⌘+ is ⇧⌘= on many keyboards, and is pressed without the shift.
            Button("Bigger Text") { bridge.resizeText(by: 1) }
                .keyboardShortcut("=", modifiers: .command)
                .opacity(0)
                .accessibilityHidden(true)
        }
        .onGeometryChange(for: CGFloat.self) { $0.size.width } action: { next in
            width = next
            fit()
        }
        .onChange(of: bridge.textSize) { fit() }
        .onChange(of: columns, initial: true) { _, next in bridge.folded = next == .detailOnly }
    }
}

// While the palette is over the page, the window's own parts step back as the page does (app.css).
let asideOpacity = 0.32

struct PageToolbar: ToolbarContent {
    let title: String
    let subtitle: String
    let tools: Tools
    let folded: Bool
    let back: Bool
    let aside: Bool
    let blocked: Bool
    let goBack: () -> Void

    var body: some ToolbarContent {
        // An item opened as its own page (a narrow window): Back, before the title.
        if back {
            ToolbarItem(placement: .navigation) {
                Button(action: goBack) { Image(systemName: "chevron.backward") }
                    .disabled(blocked)
                    .help("Back")
                    .accessibilityLabel("Back")
            }
        }
        // The title is type on the field, not a control: no glass behind it (macOS 26). With the
        // sidebar showing it starts on K1, 28 in from the sidebar's edge.
        let heading = ToolbarTitle(title: title, subtitle: subtitle)
            .opacity(aside ? asideOpacity : 1)
            .padding(.leading, folded ? 0 : SidebarMetrics.titleInset)
        if #available(macOS 26, *) {
            ToolbarItem(placement: .navigation) { heading }.sharedBackgroundVisibility(.hidden)
            ToolbarSpacer(.flexible)
        } else {
            ToolbarItem(placement: .navigation) { heading }
        }
        if !tools.kind.isEmpty {
            if #available(macOS 26, *) {
                ToolbarItem(placement: .automatic) {
                    PageTools(tools: tools, folded: folded, aside: aside).disabled(blocked)
                }
                    .sharedBackgroundVisibility(.hidden)
            } else {
                ToolbarItem(placement: .automatic) {
                    PageTools(tools: tools, folded: folded, aside: aside).disabled(blocked)
                }
            }
        }
    }
}

// The toolbar's controls as one item, each in its own glass capsule, so the last one ends on KR
// whatever the toolbar's own item spacing is.
struct PageTools: View {
    let tools: Tools
    let folded: Bool
    let aside: Bool

    var body: some View {
        HStack(spacing: 8) {
            if tools.kind == "search" {
                SearchTool(folded: folded).modifier(Capsuled())
                if !tools.filterOptions.isEmpty {
                    FilterTool().padding(.horizontal, 12).frame(height: 30).modifier(Capsuled())
                }
                if !tools.buttonCommand.isEmpty {
                    CommandTool(
                        command: tools.buttonCommand, label: tools.buttonLabel, folded: folded
                    ).modifier(Capsuled())
                }
            } else if tools.kind == "range", !tools.options.isEmpty {
                RangeTool()
            }
        }
        .padding(.trailing, SidebarMetrics.trailingInset)
        .opacity(aside ? asideOpacity : 1)
        .fixedSize()
    }
}

// Liquid Glass on macOS 26; a thin material before it.
struct Capsuled: ViewModifier {
    func body(content: Content) -> some View {
        if #available(macOS 26, *) {
            content.glassEffect(.regular.interactive(), in: Capsule())
        } else {
            content.background(.thinMaterial, in: Capsule())
        }
    }
}

// The window draws its own title (ToolbarTitle) and lets the field show through (macOS 15).
struct GlassWindow: ViewModifier {
    func body(content: Content) -> some View {
        if #available(macOS 15, *) {
            content.toolbar(removing: .title).containerBackground(.clear, for: .window)
                .toolbarBackgroundVisibility(.hidden, for: .windowToolbar)
        } else {
            content
        }
    }
}

// A toast: what just happened ("Copied"), at the foot of the page, gone after a moment. An error
// waits to be dismissed, with its button or ⌘. (Cancel, on a Mac).
struct ToastView: View {
    let toast: Toast?
    let dismiss: () -> Void
    let take: (Toast.Offer) -> Void
    let hold: (Bool) -> Void
    @Environment(\.textSize) private var size

    var body: some View {
        ZStack {
            if let toast {
                HStack(spacing: 10) {
                    Text(toast.text)
                        .font(Typeface.font(13 * size, weight: 500))
                        .fixedSize(horizontal: false, vertical: true)
                    if toast.error {
                        Button(action: dismiss) {
                            Image(systemName: "xmark").font(.system(size: 11 * size, weight: .semibold))
                                .frame(width: 22 * size, height: 22 * size)
                                .contentShape(Rectangle())
                        }
                        .buttonStyle(.plain)
                        .keyboardShortcut(".", modifiers: .command)
                        .help("Dismiss (⌘.)")
                        .accessibilityLabel("Dismiss")
                    }
                    if let offer = toast.offer {
                        Button { take(offer) } label: {
                            HStack(spacing: 7 * size) {
                                Text(offer.button).font(Typeface.font(13 * size, weight: 600))
                                Text(offer.keys).font(Typeface.font(11.5 * size, weight: 500))
                                    .foregroundStyle(.secondary)
                            }
                            .padding(.horizontal, 11 * size)
                            .frame(height: 24 * size)
                            .background(.quaternary, in: Capsule())
                            .contentShape(Capsule())
                        }
                        .buttonStyle(.plain)
                        .accessibilityLabel(offer.button)
                    }
                }
                .onHover { if toast.offer != nil { hold($0) } }
                .foregroundStyle(toast.error ? Ink.onWarning : Ink.primary)
                .padding(.leading, 16)
                .padding(.trailing, toast.error ? 8 : toast.offer == nil ? 16 : 5)
                .padding(.vertical, 6)
                .frame(minHeight: 34)
                .background(
                    toast.error ? AnyShapeStyle(Ink.warning) : AnyShapeStyle(.regularMaterial),
                    in: RoundedRectangle(cornerRadius: 17, style: .continuous))
                .shadow(color: .black.opacity(0.18), radius: 12, y: 6)
                .transition(.opacity)
            }
        }
        .frame(maxWidth: 560 * size)
        .padding(.horizontal, 24)
        .padding(.bottom, max(28, (toast?.above ?? 0) + 12))
        .animation(.easeOut(duration: 0.2), value: toast)
        .allowsHitTesting(toast?.error == true || toast?.offer != nil)
    }
}

// Where the sidebar's rows and footer sit, measured so they land on T1 and B1.
enum SidebarMetrics {
    static let top: CGFloat = 64 - 8
    static let bottom: CGFloat = 8
    static let titleInset: CGFloat = 20
    static let trailingInset: CGFloat = 20
}

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    weak var bridge: Bridge?

    func applicationShouldTerminateAfterLastWindowClosed(_ app: NSApplication) -> Bool { true }

    // Asked to quit from outside (Quit Talkies in the menu bar; the installer, so an update's
    // window replaces this one) while the window is open: not while the page holds typing it hasn't
    // saved. In the Dock or hidden it is open too, though not visible. Once the user has closed the
    // window, it quits.
    func applicationShouldTerminate(_ app: NSApplication) -> NSApplication.TerminateReply {
        let open = app.isHidden || app.windows.contains { $0.isVisible || $0.isMiniaturized }
        guard let web = bridge?.web, open else {
            return .terminateNow
        }
        let engineQuit = bridge?.engineTerminationRequested == true
        web.evaluateJavaScript("typeof hasUnsavedWork === 'function' && hasUnsavedWork()") {
            [weak self] result, error in
            // A replacement may acquire the lease while WebKit is checking drafts. Closing an
            // old helper must never signal the replacement engine, or close its recovered page.
            let recovered = engineQuit && (self?.bridge?.engineTerminationRequested != true
                || EngineLease.held(at: Bridge.statePath("service.lock")) != false)
            app.reply(toApplicationShouldTerminate: !recovered && error == nil && (result as? Bool) != true)
        }
        return .terminateLater
    }
}

@main
struct TalkiesWindowApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) var delegate
    @StateObject private var bridge = Bridge()

    init() {
        Typeface.register()
    }

    var body: some Scene {
        Window("Talkies", id: "main") {
            RootView()
                .environmentObject(bridge)
                .onAppear {
                    delegate.bridge = bridge
                    bridge.open(page: Self.argument("--page"))
                }
                .onOpenURL { url in
                    let items = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems ?? []
                    let value = { (name: String) in items.first { $0.name == name }?.value }
                    bridge.open(page: value("page"), item: value("item").flatMap { Int($0) })
                    NSApp.activate()
                }
        }
        .defaultSize(width: 1120, height: 720)
        .windowToolbarStyle(.unified)
        .commands {
            // The page answers these keys itself while it has the keyboard; from here they work
            // with the cursor in the toolbar's search too, and can be found by reading the menus.
            CommandGroup(replacing: .newItem) {
                Button("Record a Voice Note") { bridge.command("note") }
                    .keyboardShortcut("n")
                Button("Record a Meeting") { bridge.command("meeting") }
                    .keyboardShortcut("m", modifiers: [.command, .shift])
                Button("Transcribe a File…") { bridge.command("file") }
                    .keyboardShortcut("o")
            }
            CommandGroup(replacing: .appSettings) {
                Button("Settings…") { bridge.open(settingsSection) }
                    .keyboardShortcut(",")
            }
            CommandGroup(replacing: .undoRedo) {
                Button("Undo") { bridge.undo(redo: false) }
                    .keyboardShortcut("z")
                Button("Redo") { bridge.undo(redo: true) }
                    .keyboardShortcut("z", modifiers: [.command, .shift])
            }
            CommandGroup(after: .pasteboard) {
                Divider()
                Button("Find…") { bridge.command("find") }
                    .keyboardShortcut("f")
            }
            CommandMenu("Go") {
                Button("Find a Command…") { bridge.command("palette") }
                    .keyboardShortcut("k")
                Button("Back") { bridge.command("back") }
                    .keyboardShortcut("[")
                Divider()
                ForEach(Array(mainSections.enumerated()), id: \.element.id) { index, section in
                    Button(section.title) { bridge.open(section) }
                        .keyboardShortcut(KeyEquivalent(Character(String(index + 1))))
                }
            }
            CommandGroup(replacing: .help) {
                Button("Talkies Help") { bridge.command("help") }
                Button("Keyboard Shortcuts") { bridge.command("keys") }
                    .keyboardShortcut("/")
            }
            CommandGroup(after: .toolbar) {
                Button("Bigger Text") { bridge.resizeText(by: 1) }
                    .keyboardShortcut("+", modifiers: .command)
                    .disabled(bridge.textSize == TextSize.steps.last)
                Button("Smaller Text") { bridge.resizeText(by: -1) }
                    .keyboardShortcut("-", modifiers: .command)
                    .disabled(bridge.textSize == TextSize.steps.first)
                Button("Actual Size") { bridge.resizeText(by: 0) }
                    .keyboardShortcut("0", modifiers: .command)
                Divider()
            }
            CommandGroup(replacing: .appTermination) {
                Button("Quit Talkies") { bridge.quitTalkies() }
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
