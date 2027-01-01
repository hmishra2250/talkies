import Foundation

/// What to say when a recording ends and nobody pressed Stop. Foundation only, for host tests.
struct RecordingStopNotice: Equatable {
    let title: String
    let body: String

    /// Nil when the user stopped it or when it never started.
    init?(wasRecording: Bool, requested: Bool, elapsed: TimeInterval, saved: Bool) {
        guard wasRecording, !requested else { return nil }
        let seconds = max(0, elapsed.isFinite ? Int(elapsed) : 0)
        let clock = seconds >= 3_600
            ? String(format: "%d:%02d:%02d", seconds / 3_600, seconds / 60 % 60, seconds % 60)
            : String(format: "%d:%02d", seconds / 60, seconds % 60)
        title = "Recording stopped at \(clock)"
        body = saved
            ? "Nothing is being recorded now. The audio so far is saved. Open Talkies to record again."
            : "Nothing is being recorded now. Open Talkies to check what was kept."
    }

    /// A microphone can change its sample rate while it settles. Only another input ends a recording.
    static func inputLost(noRoute: Bool, opened: [String], now: [String]) -> Bool {
        noRoute || opened != now
    }
}
