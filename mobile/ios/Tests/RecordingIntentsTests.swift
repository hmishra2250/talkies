// Host regression tests. Compile with RecordingIntents.swift on macOS.
#if os(macOS)
import Foundation
@MainActor final class UIApplication {
    enum State { case active, inactive }
    static let shared = UIApplication()
    var applicationState: State = .active
}
@MainActor final class Capture {
    static let shared = Capture()
    var recording = false, busy = false, needsSaveRetry = false, needsPermission = false
    var revision = 0, starts = 0, stops = 0, failStart = false, failSave = false, delayStart = false
    var message: String?
    private var generation = 0
    func start() async {
        guard !recording, !busy else { return }
        busy = true
        generation += 1
        let g = generation
        starts += 1
        if delayStart { try? await Task.sleep(nanoseconds: 120_000_000) }
        guard generation == g else { return }
        recording = !failStart
        busy = false
    }
    func stop() {
        generation += 1
        stops += 1
        if recording { if failSave { needsSaveRetry = true } else { revision += 1 } }
        recording = false
        busy = false
    }
}

@main enum Tests {
    static var checks = 0
    @MainActor static func check(_ b: Bool, _ s: String) {
        precondition(b, s)
        checks += 1
        print("PASS \(s)")
    }
    @MainActor static func main() async throws {
        let c = Capture.shared
        _ = try await RecordWithTalkies().perform()
        check(c.recording && c.starts == 1, "Start records")
        try await RecordingShortcutCoordinator.perform(.start)
        check(c.recording && c.starts == 1, "Repeated start is idempotent")
        _ = try await SaveTalkiesRecording().perform()
        check(!c.recording && c.revision == 1, "Stop saves")
        do {
            try await RecordingShortcutCoordinator.perform(.stop)
            preconditionFailure()
        } catch RecordingShortcutFailure.idle { checks += 1 }
        c.needsPermission = true
        do {
            try await RecordingShortcutCoordinator.perform(.start)
            preconditionFailure()
        } catch RecordingShortcutFailure.permission { checks += 1 }
        check(!c.recording && c.starts == 1, "No capture without microphone setup")
        c.needsPermission = false
        c.failStart = true
        do {
            try await RecordingShortcutCoordinator.perform(.start)
            preconditionFailure()
        } catch RecordingShortcutFailure.unavailable { checks += 1 }
        c.failStart = false
        _ = try await ToggleTalkiesRecording().perform()
        check(c.recording, "First toggle starts")
        _ = try await ToggleTalkiesRecording().perform()
        check(c.recording, "Duplicate delivery coalesced")
        try await Task.sleep(nanoseconds: 430_000_000)
        _ = try await ToggleTalkiesRecording().perform()
        check(!c.recording && c.revision == 2, "Second deliberate toggle saves")
        c.failSave = true
        try await RecordingShortcutCoordinator.perform(.start)
        do {
            try await RecordingShortcutCoordinator.perform(.stop)
            preconditionFailure()
        } catch RecordingShortcutFailure.save { checks += 1 }
        let attempts = c.starts
        do {
            try await RecordingShortcutCoordinator.perform(.start)
            preconditionFailure()
        } catch RecordingShortcutFailure.pendingSave { checks += 1 }
        check(c.starts == attempts && c.needsSaveRetry, "Saved audio protected before retry")
        c.needsSaveRetry = false
        c.failSave = false
        UIApplication.shared.applicationState = .inactive
        let cold = Task { @MainActor in try await RecordingShortcutCoordinator.perform(.start) }
        try await Task.sleep(nanoseconds: 100_000_000)
        check(!c.recording && c.starts == attempts, "Cold launch waits for foreground")
        UIApplication.shared.applicationState = .active
        try await cold.value
        check(c.recording && c.starts == attempts + 1, "Foreground transition starts once")
        try await RecordingShortcutCoordinator.perform(.stop)
        UIApplication.shared.applicationState = .inactive
        let pending = Task { @MainActor in try await RecordingShortcutCoordinator.perform(.start) }
        try await Task.sleep(nanoseconds: 100_000_000)
        try await RecordingShortcutCoordinator.perform(.stop)
        UIApplication.shared.applicationState = .active
        try await pending.value
        check(!c.recording && c.starts == attempts + 1, "Stop cancels pending foreground")
        c.delayStart = true
        let preparing = Task { @MainActor in try await RecordingShortcutCoordinator.perform(.start)
        }
        try await Task.sleep(nanoseconds: 30_000_000)
        check(c.busy, "Microphone start in progress")
        try await RecordingShortcutCoordinator.perform(.stop)
        try await preparing.value
        check(!c.recording && !c.busy, "Stop cancels preparing microphone")
        c.delayStart = false
        UIApplication.shared.applicationState = .inactive
        let abandoned = Task { @MainActor in try await RecordingShortcutCoordinator.perform(.start)
        }
        try await Task.sleep(nanoseconds: 60_000_000)
        abandoned.cancel()
        do {
            try await abandoned.value
            preconditionFailure()
        } catch is CancellationError { checks += 1 }
        UIApplication.shared.applicationState = .active
        try await RecordingShortcutCoordinator.perform(.start)
        check(c.recording, "Cancellation releases pending request")
        try await RecordingShortcutCoordinator.perform(.stop)
        c.delayStart = true
        let interrupted = Task { @MainActor in
            try await RecordingShortcutCoordinator.perform(.start)
        }
        try await Task.sleep(nanoseconds: 30_000_000)
        interrupted.cancel()
        do {
            try await interrupted.value
            preconditionFailure()
        } catch is CancellationError { checks += 1 }
        check(
            !c.recording && !c.busy, "Cancelling a microphone start stops and saves partial audio")
        print("RecordingShortcutTests passed \(checks) checks")
    }
}

#endif
