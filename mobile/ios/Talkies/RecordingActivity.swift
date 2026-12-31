import ActivityKit
import Foundation

/// Shared with the widget extension. Recording content never leaves the recorder here.
struct RecordingAttributes: ActivityAttributes {
    struct ContentState: Codable, Hashable {
        var recording: Bool
    }

    let startedAt: Date
    let maximumEndAt: Date
}

#if !TALKIES_CONTROLS_EXTENSION
import Combine
import OSLog

/// ActivityKit is optional. A denied or dismissed activity never owns the microphone.
@MainActor
final class RecordingActivity: ObservableObject {
    static let shared = RecordingActivity()
    @Published private(set) var availabilityMessage: String?

    private var current: Activity<RecordingAttributes>?
    private var lastHeartbeat = Date.distantPast

    private init() {
        // A previous process may have ended without reaching its recorder cleanup.
        let previous = Activity<RecordingAttributes>.activities
        Self.end(previous)
    }

    func start(startedAt: Date) {
        stop()
        availabilityMessage = nil
        guard ActivityAuthorizationInfo().areActivitiesEnabled else {
            availabilityMessage = "Live Activities are off. Open Talkies to check the timer or stop recording."
            return
        }
        let now = Date()
        let began = min(startedAt, now)
        let attributes = RecordingAttributes(startedAt: began, maximumEndAt: began.addingTimeInterval(4 * 60 * 60))
        do {
            current = try Activity.request(
                attributes: attributes,
                content: ActivityContent(state: .init(recording: true), staleDate: now.addingTimeInterval(45)),
                pushType: nil
            )
            lastHeartbeat = now
        } catch {
            let code = (error as NSError).code
            Logger(subsystem: "com.talkies.mobile", category: "RecordingActivity")
                .error("Could not display the recording activity (code \(code, privacy: .public))")
            availabilityMessage = "The Lock Screen timer was unavailable for the last recording. Use the timer and Stop button in Talkies."
            current = nil
        }
    }

    func heartbeat() {
        guard let activity = current else { return }
        let now = Date()
        guard now.timeIntervalSince(lastHeartbeat) >= 15 else { return }
        lastHeartbeat = now
        let content = ActivityContent(state: RecordingAttributes.ContentState(recording: true), staleDate: now.addingTimeInterval(45))
        Task { await activity.update(content) }
    }

    func stop() {
        // Snapshot IDs before scheduling cleanup so a following start cannot be removed.
        let activities = Activity<RecordingAttributes>.activities
        current = nil
        lastHeartbeat = .distantPast
        Self.end(activities)
    }

    private static func end(_ activities: [Activity<RecordingAttributes>]) {
        guard !activities.isEmpty else { return }
        Task {
            for activity in activities {
                await activity.end(ActivityContent(state: .init(recording: false), staleDate: nil), dismissalPolicy: .immediate)
            }
        }
    }
}
#endif
