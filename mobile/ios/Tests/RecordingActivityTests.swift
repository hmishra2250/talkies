import ActivityKit
import Foundation

@main
@MainActor
struct RecordingActivityTests {
    static var checks = 0
    static func check(_ condition: Bool, _ message: String) throws {
        guard condition else { throw NSError(domain: "RecordingActivityTests", code: 1,
                                             userInfo: [NSLocalizedDescriptionKey: message]) }
        checks += 1
    }
    static func drain() async { try? await Task.sleep(nanoseconds: 20_000_000) }
    static var cards: [Activity<RecordingAttributes>] { Activity<RecordingAttributes>.activities }

    static func card(_ state: RecordingAttributes.ContentState) throws -> Activity<RecordingAttributes> {
        try Activity.request(attributes: RecordingAttributes(startedAt: Date(), maximumEndAt: Date()),
                             content: ActivityContent(state: state, staleDate: nil), pushType: nil)
    }

    static func main() async throws {
        // Cards left by a process that iOS closed.
        _ = try card(.init(recording: true))
        let stopped = try card(.init(recording: false, stoppedTitle: "Recording stopped at 5:02", stoppedBody: "Saved"))
        let activity = RecordingActivity.shared
        await drain()
        try check(cards.map(\.id) == [stopped.id], "A launch clears a dead timer and keeps the card that says recording stopped")
        try check(cards[0].content.state.stoppedTitle == "Recording stopped at 5:02", "The kept card is unchanged")
        activity.stop(); await drain()
        try check(cards.isEmpty, "Opening Talkies clears the stopped card")

        activity.start(startedAt: Date()); await drain()
        try check(cards.count == 1 && cards[0].content.state.recording, "A recording shows its timer")
        activity.stop(notice: RecordingStopNotice(wasRecording: true, requested: false, elapsed: 60, saved: true))
        await drain()
        try check(cards.count == 1 && cards[0].content.state.stoppedTitle == "Recording stopped at 1:00",
                  "A recording that ends by itself leaves its card")
        activity.start(startedAt: Date()); await drain()
        try check(cards.count == 1 && cards[0].content.state.recording, "A new recording replaces the stopped card")
        activity.stop(); await drain()
        try check(cards.isEmpty, "Stop removes the timer")
        print("RecordingActivityTests passed \(checks) checks")
    }
}
