import Foundation

enum RecordingRemoteShortcut: String, CaseIterable {
    case chord
    case f8

    var title: String { self == .chord ? "Control + Shift + R" : "F8" }
}

/// A held key can toggle once. The debounce survives temporary focus loss.
struct RecordingRemoteGate {
    enum Decision { case pass, consume, toggle }
    static let control = 1
    static let shift = 2
    static let otherModifier = 4
    private var held: Int?
    private var awaitingRelease: Int?
    private var lastToggle: TimeInterval?
    private var selection: RecordingRemoteShortcut?

    mutating func begin(code: Int, modifiers: Int, shortcut: RecordingRemoteShortcut,
                        time: TimeInterval, eligible: Bool) -> Decision {
        guard eligible else { reset(); return .pass }
        if selection != shortcut { reset(); selection = shortcut }
        if awaitingRelease == code { return .consume }
        if held == code { return .consume }
        let matches = shortcut == .chord
            ? code == 0x15 && modifiers == (Self.control | Self.shift)
            : code == 0x41 && modifiers == 0
        guard matches else { return .pass }
        held = code
        if let lastToggle, time < lastToggle || time - lastToggle < 0.7 { return .consume }
        lastToggle = time
        return .toggle
    }

    mutating func end(code: Int) -> Bool {
        if awaitingRelease == code { awaitingRelease = nil; return true }
        guard held == code else { return false }
        held = nil
        return true
    }

    mutating func reset() {
        if let held { awaitingRelease = held }
        held = nil
    }
}

#if canImport(UIKit)
import SwiftUI
import UIKit

extension View {
    /// Opt-in physical keyboard control while this view is visible and no editor is focused.
    func recordingRemote(enabled: Bool, shortcut: RecordingRemoteShortcut = .chord,
                         toggle: @escaping () -> Void) -> some View {
        modifier(RecordingRemoteModifier(enabled: enabled, shortcut: shortcut, toggle: toggle))
    }
}

private struct RecordingRemoteModifier: ViewModifier {
    let enabled: Bool
    let shortcut: RecordingRemoteShortcut
    let toggle: () -> Void
    @Environment(\.scenePhase) private var scenePhase
    @State private var visible = false

    func body(content: Content) -> some View {
        content.background {
            RecordingRemoteBridge(enabled: enabled && visible && scenePhase == .active,
                                  shortcut: shortcut, toggle: toggle)
                .frame(width: 0, height: 0)
                .accessibilityHidden(true)
        }
        .onAppear { visible = true }
        .onDisappear { visible = false }
    }
}

private struct RecordingRemoteBridge: UIViewRepresentable {
    let enabled: Bool
    let shortcut: RecordingRemoteShortcut
    let toggle: () -> Void

    func makeUIView(context: Context) -> RecordingRemoteView { RecordingRemoteView() }

    func updateUIView(_ view: RecordingRemoteView, context: Context) {
        view.enabled = enabled
        view.shortcut = shortcut
        view.toggle = toggle
        view.refreshFocus()
    }

    static func dismantleUIView(_ view: RecordingRemoteView, coordinator: ()) {
        view.enabled = false
        view.refreshFocus()
    }
}

@MainActor
private final class RecordingRemoteView: UIView {
    var enabled = false
    var shortcut = RecordingRemoteShortcut.chord
    var toggle: (() -> Void)?
    private var gate = RecordingRemoteGate()
    private var observers: [NSObjectProtocol] = []

    init() {
        super.init(frame: .zero)
        isAccessibilityElement = false
        let center = NotificationCenter.default
        for name in [UITextField.textDidBeginEditingNotification, UITextField.textDidEndEditingNotification,
                     UITextView.textDidBeginEditingNotification, UITextView.textDidEndEditingNotification,
                     UIApplication.didBecomeActiveNotification, UIApplication.willResignActiveNotification] {
            observers.append(center.addObserver(forName: name, object: nil, queue: .main) { [weak self] _ in
                Task { @MainActor [weak self] in self?.refreshFocus() }
            })
        }
    }

    required init?(coder: NSCoder) { fatalError("Use init()") }
    deinit { observers.forEach { NotificationCenter.default.removeObserver($0) } }

    private var eligible: Bool {
        enabled && window?.windowScene?.activationState == .foregroundActive
            && window?.isKeyWindow == true && !editing
    }

    private var editing: Bool {
        guard let responder = window?.firstResponder else { return false }
        return responder is UITextInput
    }

    override var canBecomeFirstResponder: Bool { eligible }
    override var canResignFirstResponder: Bool { true }

    override func didMoveToWindow() {
        super.didMoveToWindow()
        refreshFocus()
    }

    func refreshFocus() {
        if !eligible {
            gate.reset()
            if isFirstResponder { resignFirstResponder() }
            return
        }
        guard !isFirstResponder else { return }
        DispatchQueue.main.async { [weak self] in
            guard let self, self.eligible else { return }
            if let responder = self.window?.firstResponder, responder !== self { return }
            self.becomeFirstResponder()
        }
    }

    override func pressesBegan(_ presses: Set<UIPress>, with event: UIPressesEvent?) {
        let remaining = Set(presses.filter { press in
            guard let key = press.key else { return true }
            var modifiers = 0
            if key.modifierFlags.contains(.control) { modifiers |= RecordingRemoteGate.control }
            if key.modifierFlags.contains(.shift) { modifiers |= RecordingRemoteGate.shift }
            if !key.modifierFlags.intersection([.alternate, .command]).isEmpty {
                modifiers |= RecordingRemoteGate.otherModifier
            }
            switch gate.begin(code: key.keyCode.rawValue, modifiers: modifiers, shortcut: shortcut,
                              time: ProcessInfo.processInfo.systemUptime, eligible: eligible) {
            case .pass: return true
            case .consume: return false
            case .toggle: toggle?(); return false
            }
        })
        if !remaining.isEmpty { super.pressesBegan(remaining, with: event) }
    }

    override func pressesEnded(_ presses: Set<UIPress>, with event: UIPressesEvent?) {
        let remaining = Set(presses.filter { press in
            guard let key = press.key else { return true }
            return !gate.end(code: key.keyCode.rawValue)
        })
        if !remaining.isEmpty { super.pressesEnded(remaining, with: event) }
    }

    override func pressesCancelled(_ presses: Set<UIPress>, with event: UIPressesEvent?) {
        gate.reset()
        super.pressesCancelled(presses, with: event)
    }
}

private extension UIView {
    var firstResponder: UIResponder? {
        if isFirstResponder { return self }
        for child in subviews {
            if let responder = child.firstResponder { return responder }
        }
        return nil
    }
}
#endif
