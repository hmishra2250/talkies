import Foundation

@main
struct WatchTransferTests {
    static var checks = 0
    static func check(_ condition: Bool, _ message: String) throws {
        guard condition else { throw NSError(domain: "WatchTransferTests", code: 1,
                                             userInfo: [NSLocalizedDescriptionKey: message]) }
        checks += 1
    }

    static func main() throws {
        let suite = "TalkiesWatchTransferTests.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }
        let first = UUID().uuidString.lowercased(), second = UUID().uuidString.lowercased()
        let record = WatchTransferRecord(defaults)
        try check(!record.sendsWhenSaved, "Sending by itself starts off")
        defaults.set(true, forKey: WatchTransferRecord.sendKey)
        record.accept(first); record.accept(first); record.accept(second)
        // A new value reads only what was stored, like a relaunched app.
        let reopened = WatchTransferRecord(UserDefaults(suiteName: suite)!)
        try check(reopened.sendsWhenSaved, "The sending choice survives a restart")
        try check(reopened.imported(first) && reopened.imported(second), "Imported clips survive a restart")
        try check(!reopened.imported(UUID().uuidString.lowercased()), "An unsent clip is not called imported")
        reopened.forget(first)
        try check(!record.imported(first) && record.imported(second), "Sending again or deleting forgets one clip")

        func receipt(_ accepted: Bool, _ message: Any?) -> (id: String, accepted: Bool, message: String?)? {
            var info: [String: Any] = ["kind": "talkies.receipt", "id": first.uppercased(), "accepted": accepted]
            info["message"] = message
            return WatchTransferPayload.receipt(info)
        }
        try check(receipt(true, "Saved on iPhone")?.id == first, "Receipts use the clip's identity")
        try check(receipt(false, " Free some space. \n")?.message == "Free some space.", "Keep the iPhone's reason")
        try check(receipt(false, nil)?.message == nil && receipt(false, "  ")?.message == nil
                    && receipt(false, 3)?.message == nil, "A missing reason is allowed")
        try check(receipt(false, String(repeating: "a", count: 900))?.message?.count == 300, "Bound the reason")
        try check(WatchTransferPayload.receipt(["kind": "talkies.receipt", "id": "x", "accepted": true]) == nil,
                  "Reject an unknown identity")
        print("WatchTransferTests passed \(checks) checks")
    }
}
