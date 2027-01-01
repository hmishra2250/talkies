import Foundation

public struct UIBackgroundTaskIdentifier: Equatable {
    public static let invalid = UIBackgroundTaskIdentifier(id: 0)
    let id: Int
}

@MainActor
public final class UIApplication {
    public static let shared = UIApplication()
    public func beginBackgroundTask(withName: String?, expirationHandler: (() -> Void)?) -> UIBackgroundTaskIdentifier {
        UIBackgroundTaskIdentifier(id: 1)
    }
    public func endBackgroundTask(_ identifier: UIBackgroundTaskIdentifier) {}
}
