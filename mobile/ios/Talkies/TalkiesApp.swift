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
            Capture.shared.message = "Couldn’t recover every recording. Share or delete what is left under Unfinished recordings. \(error.localizedDescription)"
        }
        _ = RecordingActivity.shared
        WatchInbox.shared.start()
    }

    var body: some Scene {
        WindowGroup { Home() }
    }
}

struct TalkiesShortcuts: AppShortcutsProvider {
    static var appShortcuts: [AppShortcut] {
        AppShortcut(intent: ToggleTalkiesRecording(),
                    phrases: ["Toggle recording in \(.applicationName)"],
                    shortTitle: "Record or stop", systemImageName: "record.circle")
        AppShortcut(intent: RecordWithTalkies(),
                    phrases: ["Start recording in \(.applicationName)"],
                    shortTitle: "Start recording", systemImageName: "mic.fill")
        AppShortcut(intent: SaveTalkiesRecording(),
                    phrases: ["Stop recording in \(.applicationName)"],
                    shortTitle: "Stop and save", systemImageName: "stop.fill")
    }
}
