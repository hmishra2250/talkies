import Foundation

/// Shared transfer contract with the iPhone inbox. No phone data leaves automatically.
enum WatchTransferPayload {
    static func metadata(for clip: Clip) -> [String: Any] {
        ["kind": "talkies.recording", "version": 1, "id": clip.id,
         "recordedAt": ISO8601DateFormatter().string(from: clip.date),
         "title": clip.title, "format": "wav", "interrupted": clip.interrupted]
    }

    static func receipt(_ info: [String: Any]) -> (id: String, accepted: Bool, message: String?)? {
        guard info["kind"] as? String == "talkies.receipt",
              let id = info["id"] as? String, UUID(uuidString: id) != nil,
              let accepted = info["accepted"] as? Bool else { return nil }
        let message = (info["message"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines).prefix(300)
        return (id.lowercased(), accepted, message.flatMap { $0.isEmpty ? nil : String($0) })
    }
}
