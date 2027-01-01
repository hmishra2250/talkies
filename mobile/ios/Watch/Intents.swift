import AppIntents

struct ToggleWatchRecording: AppIntent {
    static var title: LocalizedStringResource = "Record or stop on watch"
    static var description = IntentDescription("Open Talkies on this watch and start recording, or stop and save the current recording.")
    static var openAppWhenRun: Bool = true
    static var authenticationPolicy: IntentAuthenticationPolicy = .requiresAuthentication

    @MainActor
    func perform() async throws -> some IntentResult {
        try Task.checkCancellation()
        let capture = WatchCapture.shared
        guard !capture.busy else {
            throw WatchCapture.Failure("Talkies is preparing the microphone or saving. Open the watch app to check.")
        }
        let wasRecording = capture.recording
        await capture.toggle()
        if Task.isCancelled {
            if !wasRecording && capture.recording { capture.stop(interrupted: true) }
            throw CancellationError()
        }
        if wasRecording && capture.needsSaveRetry {
            throw WatchCapture.Failure("Open Talkies on your watch and retry saving the recording.")
        }
        if !wasRecording && !capture.recording {
            throw WatchCapture.Failure(capture.message ?? "Recording did not start. Open Talkies on your watch.")
        }
        return .result()
    }
}

struct WatchShortcuts: AppShortcutsProvider {
    static var appShortcuts: [AppShortcut] {
        AppShortcut(intent: ToggleWatchRecording(),
                    phrases: ["Record or stop in \(.applicationName)"],
                    shortTitle: "Record or stop", systemImageName: "mic.fill")
    }
}
