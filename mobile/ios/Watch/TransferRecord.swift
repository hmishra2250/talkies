import Foundation

/// What the watch remembers about transfers after its app closes. Foundation only, for host tests.
struct WatchTransferRecord {
    static let sendKey = "sendToPhoneWhenSaved"
    private static let importedKey = "importedOnPhone"
    private let defaults: UserDefaults

    init(_ defaults: UserDefaults = .standard) { self.defaults = defaults }

    /// Off until the user turns it on. Audio otherwise leaves the watch only from its Send button.
    var sendsWhenSaved: Bool { defaults.bool(forKey: Self.sendKey) }

    private var ids: [String] { defaults.stringArray(forKey: Self.importedKey) ?? [] }

    func imported(_ id: String) -> Bool { ids.contains(id) }

    func accept(_ id: String) {
        if !imported(id) { defaults.set(ids + [id], forKey: Self.importedKey) }
    }

    /// Call when a clip is sent again or deleted.
    func forget(_ id: String) { defaults.set(ids.filter { $0 != id }, forKey: Self.importedKey) }
}
