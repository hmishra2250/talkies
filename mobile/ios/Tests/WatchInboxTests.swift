import Foundation

@main
enum WatchInboxTests {
    static var checks = 0

    static func check(_ value: @autoclosure () throws -> Bool, _ message: String) throws {
        guard try value() else { throw NSError(domain: "WatchInboxTests", code: 1, userInfo: [NSLocalizedDescriptionKey: message]) }
        checks += 1
    }

    static func rejects(_ operation: () throws -> Void, _ message: String) throws {
        do { try operation() } catch { checks += 1; return }
        throw NSError(domain: "WatchInboxTests", code: 2, userInfo: [NSLocalizedDescriptionKey: message])
    }

    static func number(_ value: UInt32, bytes: Int = 4) -> Data {
        Data((0..<bytes).map { UInt8(truncatingIfNeeded: value >> ($0 * 8)) })
    }

    static func wav(value: UInt8 = 3, extra: Bool = false) -> Data {
        var result = Data("RIFF".utf8) + number(0) + Data("WAVE".utf8)
        if extra { result += Data("JUNK".utf8) + number(3) + Data([1, 2, 3, 0]) }
        result += Data("fmt ".utf8) + number(16) + number(1, bytes: 2) + number(1, bytes: 2)
        result += number(16_000) + number(32_000) + number(2, bytes: 2) + number(16, bytes: 2)
        result += Data("data".utf8) + number(32_000) + Data(repeating: value, count: 32_000)
        result.replaceSubrange(4..<8, with: number(UInt32(result.count - 8)))
        return result
    }

    static func main() throws {
        let manager = FileManager.default
        let root = manager.temporaryDirectory.appendingPathComponent("WatchInboxTests-\(UUID())")
        try manager.createDirectory(at: root, withIntermediateDirectories: true)
        defer { try? manager.removeItem(at: root) }
        let inbox = root.appendingPathComponent("WatchInbox")
        try Library.useDirectoryForTests(root.appendingPathComponent("Library"))
        let id = UUID().uuidString.lowercased()
        let values: [String: Any] = ["kind": "talkies.recording", "version": 1,
            "id": id, "recordedAt": "2026-12-31T03:04:05Z", "title": "  Watch meeting  ",
            "format": "wav", "interrupted": true]
        let details = try WatchRecordingImporter.Metadata(values)
        try check(details.title == "Watch meeting" && details.id.uuidString.lowercased() == id, "validate and trim metadata")
        try check(details.filename == "Talkies_20261231T030405Z_\(id).wav", "canonical identity and recording date")
        for (key, bad) in [("version", true as Any), ("version", 1.5), ("version", "1"),
                           ("kind", "another.app"), ("format", "mp3"), ("id", "../../escape"),
                           ("recordedAt", "2026-12-31T03:04:05"), ("recordedAt", "1999-12-31T03:04:05Z"),
                           ("recordedAt", "2099-12-31T03:04:05Z"), ("title", "  "),
                           ("title", String(repeating: "a", count: 161)), ("title", "bad\ntitle")] {
            var altered = values
            altered[key] = bad
            try rejects({ _ = try WatchRecordingImporter.Metadata(altered) }, "reject invalid \(key)")
        }
        var fractional = values
        fractional["recordedAt"] = "2026-12-31T03:04:05.125Z"
        try check(try WatchRecordingImporter.Metadata(fractional).date.timeIntervalSince1970.truncatingRemainder(dividingBy: 1) == 0.125,
                  "parse fractional Watch timestamp")

        func stage(_ audio: Data, _ metadata: WatchRecordingImporter.Metadata = details) throws -> URL {
            let source = root.appendingPathComponent("transfer-\(UUID()).wav")
            try audio.write(to: source)
            let package = try WatchRecordingImporter.stage(source, metadata: metadata, in: inbox)
            try check(!manager.fileExists(atPath: source.path), "retain temporary file before delegate returns")
            try check(try Data(contentsOf: package.appendingPathComponent("recording.wav")) == audio, "staging preserves all source bytes")
            return package
        }

        let pending = try Library.begin()
        let active = wav(value: 9)
        try active.write(to: pending)
        let package = try stage(wav())
        try check(try WatchRecordingImporter.pending(in: inbox).contains(where: { $0.resolvingSymlinksInPath() == package.resolvingSymlinksInPath() }), "discover staged transfer after restart")
        let imported = try WatchRecordingImporter.importPackage(package)
        try check(imported.savedURL != nil, "new import identifies its saved recording for optional drafting")
        try check(!manager.fileExists(atPath: package.path), "remove staging only after save")
        let clips = try Library.list()
        try check(clips.count == 1, "one Watch recording imported")
        let clip = clips[0]
        try check(clip.id == id && clip.date == ISO8601DateFormatter().date(from: "2026-12-31T03:04:05Z"), "preserve Watch identity and recorded time")
        try check(clip.title == "Watch meeting" && clip.interrupted && clip.duration == 1, "save Watch title and interruption flag")
        try check(try Data(contentsOf: pending) == active, "receiving a file leaves the live microphone recording untouched")
        try Library.rename(clip, title: "User corrected title")
        try Library.saveTranscript(clip, text: "User corrected draft")
        let duplicate = try stage(wav(extra: true))
        let repeated = try WatchRecordingImporter.importPackage(duplicate)
        try check(repeated.savedURL == nil, "duplicate import cannot trigger another automatic draft")
        let afterDuplicate = try Library.list()
        try check(afterDuplicate.count == 1, "audio-identical retransmission deduplicates despite extra WAV chunks")
        try check(afterDuplicate[0].title == "User corrected title" && afterDuplicate[0].transcript == "User corrected draft",
                  "retransmission preserves the user's saved edits")

        let conflict = try stage(wav(value: 7))
        try rejects({ try WatchRecordingImporter.importPackage(conflict) }, "reject different audio with same identity")
        try check(manager.fileExists(atPath: conflict.appendingPathComponent("recording.wav").path), "retain failed staged original")
        try check(try Data(contentsOf: clip.url) == wav(), "identity conflict cannot overwrite existing recording")
        let resent = try stage(wav(value: 7))
        func waiting() throws -> [String] { try WatchRecordingImporter.pending(in: inbox).map(\.lastPathComponent) }
        try check(try waiting() == [resent.lastPathComponent], "sending a stuck recording again keeps one copy")
        var cut = wav(value: 7)
        cut.removeLast(10)
        let damagedResend = try stage(cut)
        try check(try Set(waiting()) == [resent.lastPathComponent, damagedResend.lastPathComponent],
                  "a damaged resend cannot replace a complete copy")
        var otherValues = values
        otherValues["id"] = UUID().uuidString
        let other = try stage(cut, WatchRecordingImporter.Metadata(otherValues))
        try check(try waiting().count == 3, "another recording keeps its own staged copy")
        try manager.removeItem(at: other)
        var changedDate = values
        changedDate["recordedAt"] = "2026-12-31T03:05:05Z"
        let wrongDate = try stage(wav(), WatchRecordingImporter.Metadata(changedDate))
        try rejects({ try WatchRecordingImporter.importPackage(wrongDate) }, "reject changed timestamp for same identity")

        var broken = wav()
        broken.replaceSubrange(4..<8, with: number(0))
        let incomplete = try stage(broken)
        try rejects({ try WatchRecordingImporter.importPackage(incomplete) }, "reject unfinished transferred audio")
        try check(manager.fileExists(atPath: incomplete.path), "preserve incomplete transfer for recovery")
        var wrongFormat = wav()
        wrongFormat.replaceSubrange(22..<24, with: number(2, bytes: 2))
        let stereo = try stage(wrongFormat)
        try rejects({ try WatchRecordingImporter.importPackage(stereo) }, "require expected mono recording format")
        let link = root.appendingPathComponent("link.wav")
        try manager.createSymbolicLink(at: link, withDestinationURL: clip.url)
        try rejects({ _ = try WatchRecordingImporter.stage(link, metadata: details, in: inbox) }, "reject symbolic audio source")
        let empty = root.appendingPathComponent("empty.wav")
        try Data().write(to: empty)
        try rejects({ _ = try WatchRecordingImporter.stage(empty, metadata: details, in: inbox) }, "reject empty transfer")
        try check(try Data(contentsOf: pending) == active, "all error paths leave active capture unchanged")
        print("WatchInboxTests passed \(checks) checks")
    }
}
