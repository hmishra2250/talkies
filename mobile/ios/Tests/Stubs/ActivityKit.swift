import Foundation

// Just enough of ActivityKit to run RecordingActivity on a Mac, where it has no Live Activities.
public protocol ActivityAttributes: Codable {
    associatedtype ContentState: Codable, Hashable
}

public enum ActivityState { case active, stale, ended, dismissed }
public enum ActivityUIDismissalPolicy { case `default`, immediate }

public struct ActivityContent<State: Codable & Hashable> {
    public let state: State
    public init(state: State, staleDate: Date?) { self.state = state }
}

public struct AlertConfiguration {
    public enum Sound { case `default` }
    public init(title: LocalizedStringResource, body: LocalizedStringResource, sound: Sound) {}
}

public struct ActivityAuthorizationInfo {
    public init() {}
    public var areActivitiesEnabled: Bool { true }
}

public final class Activity<Attributes: ActivityAttributes>: Identifiable {
    public let id = UUID().uuidString
    public private(set) var content: ActivityContent<Attributes.ContentState>
    public private(set) var activityState = ActivityState.active

    init(_ content: ActivityContent<Attributes.ContentState>) { self.content = content }

    /// Cards on the Lock Screen, which outlive the process that made them.
    public static var activities: [Activity] { Cards.shown.compactMap { $0 as? Activity } }

    public static func request(attributes: Attributes, content: ActivityContent<Attributes.ContentState>,
                               pushType: Never?) throws -> Activity {
        let activity = Activity(content)
        Cards.shown.append(activity)
        return activity
    }

    public func update(_ content: ActivityContent<Attributes.ContentState>,
                       alertConfiguration: AlertConfiguration? = nil) async { self.content = content }

    public func end(_ content: ActivityContent<Attributes.ContentState>?,
                    dismissalPolicy: ActivityUIDismissalPolicy) async {
        if let content { self.content = content }
        activityState = .ended
        if dismissalPolicy == .immediate { Cards.shown.removeAll { $0 === self } }
    }
}

private enum Cards { nonisolated(unsafe) static var shown: [AnyObject] = [] }
