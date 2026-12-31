import AppIntents
import SwiftUI

@main
@MainActor
struct TalkiesApp: App {
    init() {
        // Recovery belongs to the process, not a scene that can be recreated mid-recording.
        do {
            try Library.recover()
        } catch {
            Capture.shared.message = "Couldn’t recover every recording. Originals are kept on this phone. \(error.localizedDescription)"
        }
    }

    var body: some Scene {
        WindowGroup { Home() }
    }
}

// A shortcut opens the recorder in the foreground. Starting silently from an
// automation or an unauthenticated lock screen isn't part of this action.
struct RecordWithTalkies: AppIntent {
    static var title: LocalizedStringResource = "Start a recording"
    static var description = IntentDescription("Open Talkies and record with the microphone. Ask before recording other people.")
    static var openAppWhenRun: Bool = true
    static var authenticationPolicy: IntentAuthenticationPolicy = .requiresAuthentication

    @MainActor
    func perform() async throws -> some IntentResult {
        let capture = Capture.shared
        guard !capture.needsPermission else {
            capture.message = "Tap Record to allow microphone access before using Shortcuts."
            throw ShortcutError.permission
        }
        if !capture.recording {
            await capture.start()
            guard capture.recording else { throw ShortcutError.unavailable }
        }
        return .result()
    }
}

struct SaveTalkiesRecording: AppIntent {
    static var title: LocalizedStringResource = "Stop and save a recording"
    static var openAppWhenRun: Bool = true
    static var authenticationPolicy: IntentAuthenticationPolicy = .requiresAuthentication

    @MainActor
    func perform() async throws -> some IntentResult {
        let capture = Capture.shared
        guard capture.recording else { throw ShortcutError.idle }
        let revision = capture.revision
        capture.stop()
        guard capture.revision != revision else { throw ShortcutError.save }
        return .result()
    }
}

private enum ShortcutError: LocalizedError {
    case permission, unavailable, idle, save
    var errorDescription: String? {
        switch self {
        case .permission: return "Open Talkies and allow the microphone first."
        case .unavailable: return "Recording did not start. Check the microphone in Talkies."
        case .idle: return "Talkies isn’t recording."
        case .save: return "Open Talkies to check this recording."
        }
    }
}

struct TalkiesShortcuts: AppShortcutsProvider {
    static var appShortcuts: [AppShortcut] {
        AppShortcut(intent: RecordWithTalkies(),
                    phrases: ["Start recording in \(.applicationName)"],
                    shortTitle: "Start recording", systemImageName: "mic.fill")
        AppShortcut(intent: SaveTalkiesRecording(),
                    phrases: ["Stop recording in \(.applicationName)"],
                    shortTitle: "Stop and save", systemImageName: "stop.fill")
    }
}
