import ActivityKit
import Foundation

/// Shared with the widget extension. Recording content never leaves the recorder here.
struct RecordingAttributes: ActivityAttributes {
    struct ContentState: Codable, Hashable {
        var recording: Bool
        /// Set only when a recording ended without Stop.
        var stoppedTitle: String?
        var stoppedBody: String?
    }

    let startedAt: Date
    let maximumEndAt: Date
}

#if !TALKIES_CONTROLS_EXTENSION
import Combine
import OSLog
import UIKit
import UserNotifications

/// ActivityKit is optional. A denied or dismissed activity never owns the microphone.
@MainActor
final class RecordingActivity: ObservableObject {
    static let shared = RecordingActivity()
    @Published private(set) var availabilityMessage: String?

    private var current: Activity<RecordingAttributes>?
    private var lastHeartbeat = Date.distantPast
    private var background = UIBackgroundTaskIdentifier.invalid

    private init() {
        // A previous process may have ended without reaching its recorder cleanup. A card that says
        // recording stopped is left for Home, because a watch transfer can also launch the app.
        let previous = Activity<RecordingAttributes>.activities.filter { $0.content.state.recording }
        Self.end(previous)
    }

    func start(startedAt: Date) {
        stop()
        availabilityMessage = nil
        guard ActivityAuthorizationInfo().areActivitiesEnabled else {
            availabilityMessage = "Live Activities are off. Open Talkies to check the timer or stop recording."
            allowStopNotification()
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
            allowStopNotification()
        }
    }

    /// Without a Live Activity, a notification is the only way to say that recording stopped.
    private func allowStopNotification() {
        UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound]) { _, _ in }
    }

    func holdBackgroundTime() {
        releaseBackgroundTime()
        background = UIApplication.shared.beginBackgroundTask(withName: "Save recording") { [weak self] in
            MainActor.assumeIsolated { self?.releaseBackgroundTime() }
        }
    }

    private func releaseBackgroundTime() {
        guard background != .invalid else { return }
        UIApplication.shared.endBackgroundTask(background)
        background = .invalid
    }

    func heartbeat() {
        guard let activity = current else { return }
        let now = Date()
        guard now.timeIntervalSince(lastHeartbeat) >= 15 else { return }
        lastHeartbeat = now
        let content = ActivityContent(state: RecordingAttributes.ContentState(recording: true), staleDate: now.addingTimeInterval(45))
        Task { await activity.update(content) }
    }

    /// With a notice, alert the user and leave the stopped card on the Lock Screen. It stays until
    /// Talkies is opened, or until iOS removes it after at most four hours.
    func stop(notice: RecordingStopNotice? = nil) {
        let shown = current.flatMap { $0.activityState == .active || $0.activityState == .stale ? $0 : nil }
        // Snapshot IDs before scheduling cleanup so a following start cannot be removed.
        let activities = Activity<RecordingAttributes>.activities
        current = nil
        lastHeartbeat = .distantPast
        guard let notice else {
            Self.end(activities)
            releaseBackgroundTime()
            return
        }
        Self.end(activities.filter { $0.id != shown?.id })
        Task {
            await Self.announce(notice, on: shown)
            releaseBackgroundTime()
        }
    }

    private static func announce(_ notice: RecordingStopNotice, on activity: Activity<RecordingAttributes>?) async {
        guard let activity else {
            let content = UNMutableNotificationContent()
            content.title = notice.title
            content.body = notice.body
            content.sound = .default
            try? await UNUserNotificationCenter.current().add(
                UNNotificationRequest(identifier: "recording-stopped", content: content, trigger: nil))
            return
        }
        let content = ActivityContent(
            state: RecordingAttributes.ContentState(recording: false, stoppedTitle: notice.title, stoppedBody: notice.body),
            staleDate: nil)
        await activity.update(content, alertConfiguration: AlertConfiguration(
            title: "\(notice.title)", body: "\(notice.body)", sound: .default))
        await activity.end(content, dismissalPolicy: .default)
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
