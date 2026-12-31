import AppIntents
import Foundation

#if !TALKIES_CONTROLS_EXTENSION && canImport(UIKit)
import UIKit
#endif

/// Shared with the Controls extension. Foreground execution belongs to the app process.
struct ToggleTalkiesRecording: AppIntent {
    static var title: LocalizedStringResource = "Record or stop"
    static var description = IntentDescription(
        "Open Talkies. Start a recording, or stop and save the current recording. Ask before recording other people."
    )
    static var openAppWhenRun: Bool = true
    static var authenticationPolicy: IntentAuthenticationPolicy = .requiresAuthentication

    @MainActor
    func perform() async throws -> some IntentResult {
        #if TALKIES_CONTROLS_EXTENSION
        try requireRecordingApp()
        #else
        try await RecordingShortcutCoordinator.perform(.toggle)
        #endif
        return .result()
    }
}

struct RecordWithTalkies: AppIntent {
    static var title: LocalizedStringResource = "Start a recording"
    static var description = IntentDescription(
        "Open Talkies and record with the microphone. Ask before recording other people.")
    static var openAppWhenRun: Bool = true
    static var authenticationPolicy: IntentAuthenticationPolicy = .requiresAuthentication

    @MainActor
    func perform() async throws -> some IntentResult {
        #if TALKIES_CONTROLS_EXTENSION
        try requireRecordingApp()
        #else
        try await RecordingShortcutCoordinator.perform(.start)
        #endif
        return .result()
    }
}

struct SaveTalkiesRecording: AppIntent {
    static var title: LocalizedStringResource = "Stop and save a recording"
    static var openAppWhenRun: Bool = true
    static var authenticationPolicy: IntentAuthenticationPolicy = .requiresAuthentication

    @MainActor
    func perform() async throws -> some IntentResult {
        #if TALKIES_CONTROLS_EXTENSION
        try requireRecordingApp()
        #else
        try await RecordingShortcutCoordinator.perform(.stop)
        #endif
        return .result()
    }
}

enum RecordingShortcutFailure: LocalizedError {
    case permission, unavailable, idle, save, openTalkies, pendingSave
    var errorDescription: String? {
        switch self {
        case .permission: return "Open Talkies and allow the microphone first."
        case .unavailable: return "Recording did not start. Check the microphone in Talkies."
        case .idle: return "Talkies isn’t recording."
        case .save:
            return
                "Open Talkies to check this recording. Its audio is kept for another save attempt."
        case .openTalkies: return "Open Talkies to use this recording control."
        case .pendingSave:
            return "Open Talkies and retry saving your previous recording before starting another."
        }
    }
}

#if TALKIES_CONTROLS_EXTENSION
private func requireRecordingApp() throws { throw RecordingShortcutFailure.openTalkies }
#else
@MainActor
enum RecordingShortcutCoordinator {
    enum Action { case start, stop, toggle }
    private static var pendingStart: UUID?
    private static var lastToggle: TimeInterval = -.infinity

    static func perform(_ action: Action) async throws {
        let capture = Capture.shared
        if action == .toggle {
            let now = ProcessInfo.processInfo.systemUptime
            // Coalesce a repeated hardware or system delivery without producing a tiny clip.
            guard now - lastToggle >= 0.4 else { return }
            lastToggle = now
        }
        let stopping =
            action == .stop
            || (action == .toggle && (capture.recording || capture.busy || pendingStart != nil))
        if stopping {
            let wasPending = pendingStart != nil
            pendingStart = nil
            guard capture.recording || capture.busy || capture.needsSaveRetry || wasPending else {
                if action == .toggle { return }
                throw RecordingShortcutFailure.idle
            }
            let wasRecording = capture.recording
            let revision = capture.revision
            capture.stop()
            if capture.needsSaveRetry || (wasRecording && capture.revision == revision) {
                throw RecordingShortcutFailure.save
            }
            return
        }
        guard !capture.recording, pendingStart == nil else { return }
        guard !capture.needsSaveRetry else { throw RecordingShortcutFailure.pendingSave }
        guard !capture.needsPermission else {
            capture.message = "Tap Record to allow microphone access before using Shortcuts."
            throw RecordingShortcutFailure.permission
        }
        let token = UUID()
        pendingStart = token
        defer { if pendingStart == token { pendingStart = nil } }
        let deadline = ProcessInfo.processInfo.systemUptime + 5
        while UIApplication.shared.applicationState != .active {
            guard pendingStart == token else { return }
            guard ProcessInfo.processInfo.systemUptime < deadline else {
                throw RecordingShortcutFailure.openTalkies
            }
            try Task.checkCancellation()
            try await Task.sleep(nanoseconds: 50_000_000)
        }
        guard pendingStart == token else { return }
        // A direct tap may have started recording while the app came forward.
        guard !capture.recording else { return }
        try Task.checkCancellation()
        await capture.start()
        guard pendingStart == token else { return }
        if Task.isCancelled {
            capture.stop()
            throw CancellationError()
        }
        guard capture.recording else { throw RecordingShortcutFailure.unavailable }
    }
}
#endif
