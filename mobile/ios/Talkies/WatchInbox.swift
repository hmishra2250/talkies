import Foundation

#if canImport(WatchConnectivity) && os(iOS)
import WatchConnectivity
#endif

extension Notification.Name {
    static let talkiesWatchLibraryChanged = Notification.Name("com.talkies.watch-library-changed")
}

/// Retain incoming files before Watch Connectivity releases its temporary copy.
enum WatchRecordingImporter {
    struct Metadata: Codable {
        let id: UUID
        let date: Date
        let title: String
        let interrupted: Bool

        init(_ values: [String: Any], now: Date = Date()) throws {
            guard values["kind"] as? String == "talkies.recording",
                  let version = values["version"] as? NSNumber,
                  String(cString: version.objCType) != "c", version.doubleValue == 1,
                  values["format"] as? String == "wav",
                  let rawID = values["id"] as? String, let id = UUID(uuidString: rawID),
                  let rawDate = values["recordedAt"] as? String, rawDate.hasSuffix("Z"),
                  let title = values["title"] as? String else { throw Failure.metadata }
            let fractional = ISO8601DateFormatter()
            fractional.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
            guard let date = fractional.date(from: rawDate) ?? ISO8601DateFormatter().date(from: rawDate),
                  date >= Date(timeIntervalSince1970: 946_684_800), date <= now.addingTimeInterval(86_400) else {
                throw Failure.metadata
            }
            let clean = title.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !clean.isEmpty, clean.count <= 160,
                  !clean.unicodeScalars.contains(where: { CharacterSet.controlCharacters.contains($0) }) else {
                throw Failure.metadata
            }
            self.id = id
            self.date = date
            self.title = clean
            interrupted = values["interrupted"] as? Bool ?? false
        }

        var filename: String {
            let formatter = DateFormatter()
            formatter.locale = Locale(identifier: "en_US_POSIX")
            formatter.calendar = Calendar(identifier: .gregorian)
            formatter.timeZone = TimeZone(secondsFromGMT: 0)
            formatter.dateFormat = "yyyyMMdd'T'HHmmss'Z'"
            return "Talkies_\(formatter.string(from: date))_\(id.uuidString.lowercased()).wav"
        }
    }

    enum Failure: LocalizedError {
        case metadata, audio, conflict
        var errorDescription: String? {
            switch self {
            case .metadata: return "This Watch recording has invalid details. Its Watch copy is still available."
            case .audio: return "This Watch recording could not be read as a complete recording. Its Watch copy is still available."
            case .conflict: return "A different recording with this identity is already saved. The existing recording was kept."
            }
        }
    }

    private static let lock = NSLock()

    struct ImportResult {
        let metadata: Metadata
        let savedURL: URL?
    }

    /// Move synchronously. The system removes its source when the delegate returns.
    static func stage(_ source: URL, metadata: Metadata, in inbox: URL) throws -> URL {
        lock.lock()
        defer { lock.unlock() }
        let manager = FileManager.default
        let values = try source.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey, .fileSizeKey])
        guard source.isFileURL, values.isRegularFile == true, values.isSymbolicLink != true,
              let size = values.fileSize, size > 44, size <= 460_800_000 + 1_048_576 else { throw Failure.audio }
        let package = inbox.appendingPathComponent(UUID().uuidString, isDirectory: true)
        try manager.createDirectory(at: package, withIntermediateDirectories: true)
        do {
            try protect(inbox)
            try protect(package)
            try JSONEncoder().encode(metadata).write(to: package.appendingPathComponent("metadata.json"), options: .atomic)
            let destination = package.appendingPathComponent("recording.wav")
            try manager.moveItem(at: source, to: destination)
            try protect(destination)
        } catch {
            if manager.fileExists(atPath: source.path) { try? manager.removeItem(at: package) }
            throw error
        }
        removeOlder(than: package, id: metadata.id, in: inbox)
        return package
    }

    /// Sending again replaces a stuck copy. Keep a complete one when its replacement is damaged.
    private static func removeOlder(than newest: URL, id: UUID, in inbox: URL) {
        let complete = (try? audio(newest.appendingPathComponent("recording.wav"))) != nil
        for package in (try? pending(in: inbox)) ?? [] where package.lastPathComponent != newest.lastPathComponent {
            guard let data = try? Data(contentsOf: package.appendingPathComponent("metadata.json")),
                  (try? JSONDecoder().decode(Metadata.self, from: data))?.id == id,
                  complete || (try? audio(package.appendingPathComponent("recording.wav"))) == nil else { continue }
            try? FileManager.default.removeItem(at: package)
        }
    }

    /// Import only this transfer. A separate microphone recording can remain in Pending.
    @discardableResult
    static func importPackage(_ package: URL) throws -> ImportResult {
        lock.lock()
        defer { lock.unlock() }
        let manager = FileManager.default
        let metadata = try JSONDecoder().decode(Metadata.self, from: Data(contentsOf: package.appendingPathComponent("metadata.json")))
        let source = package.appendingPathComponent("recording.wav")
        let sourceAudio = try audio(source)
        let clips = try Library.list()
        if let existing = clips.first(where: { $0.id == metadata.id.uuidString.lowercased() }) {
            guard existing.url.lastPathComponent == metadata.filename,
                  try matches(sourceAudio, audio(existing.url)) else { throw Failure.conflict }
            try manager.removeItem(at: package)
            return ImportResult(metadata: metadata, savedURL: nil)
        }
        let pending = try Library.begin().deletingLastPathComponent().appendingPathComponent(metadata.filename)
        if manager.fileExists(atPath: pending.path) {
            guard try matches(sourceAudio, audio(pending)) else { throw Failure.conflict }
        } else {
            try manager.copyItem(at: source, to: pending)
        }
        let saved = try Library.finish(pending, interrupted: metadata.interrupted)
        guard let clip = try Library.list().first(where: { $0.url.resolvingSymlinksInPath() == saved.resolvingSymlinksInPath() }) else { throw Failure.audio }
        try Library.rename(clip, title: metadata.title)
        try manager.removeItem(at: package)
        return ImportResult(metadata: metadata, savedURL: saved)
    }

    static func pending(in inbox: URL) throws -> [URL] {
        let manager = FileManager.default
        guard manager.fileExists(atPath: inbox.path) else { return [] }
        return try manager.contentsOfDirectory(at: inbox, includingPropertiesForKeys: [.isDirectoryKey, .isSymbolicLinkKey])
            .filter { url in
                guard UUID(uuidString: url.lastPathComponent) != nil,
                      let values = try? url.resourceValues(forKeys: [.isDirectoryKey, .isSymbolicLinkKey]) else { return false }
                return values.isDirectory == true && values.isSymbolicLink != true
            }
    }

    private struct Audio {
        let url: URL
        let start: UInt64
        let bytes: UInt64
    }

    /// Require a finalized 16 kHz mono PCM16 WAV, at most four hours of audio.
    private static func audio(_ url: URL) throws -> Audio {
        let values = try url.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey])
        guard values.isRegularFile == true, values.isSymbolicLink != true else { throw Failure.audio }
        let file = try FileHandle(forReadingFrom: url)
        defer { try? file.close() }
        let size = try file.seekToEnd()
        guard size > 44, size <= 460_800_000 + 1_048_576 else { throw Failure.audio }
        func read(_ offset: UInt64, _ count: Int) throws -> Data {
            try file.seek(toOffset: offset)
            let data = try file.read(upToCount: count) ?? Data()
            guard data.count == count else { throw Failure.audio }
            return data
        }
        func uint(_ data: Data, _ at: Int, _ count: Int) -> UInt64 {
            (0..<count).reduce(0) { $0 | UInt64(data[at + $1]) << ($1 * 8) }
        }
        let header = try read(0, 12)
        guard String(data: header[0..<4], encoding: .ascii) == "RIFF",
              String(data: header[8..<12], encoding: .ascii) == "WAVE",
              uint(header, 4, 4) == size - 8 else { throw Failure.audio }
        var offset: UInt64 = 12
        var format = false
        var result: Audio?
        while offset + 8 <= size {
            let chunk = try read(offset, 8)
            let label = String(data: chunk[0..<4], encoding: .ascii)
            let count = uint(chunk, 4, 4)
            let start = offset + 8
            guard count <= size - start, start + count + (count & 1) <= size else { throw Failure.audio }
            if label == "fmt " {
                guard !format, count >= 16 else { throw Failure.audio }
                let raw = try read(start, 16)
                guard uint(raw, 0, 2) == 1, uint(raw, 2, 2) == 1,
                      uint(raw, 4, 4) == 16_000, uint(raw, 8, 4) == 32_000,
                      uint(raw, 12, 2) == 2, uint(raw, 14, 2) == 16 else { throw Failure.audio }
                format = true
            } else if label == "data" {
                guard format, result == nil, count > 0, count <= 460_800_000, count % 2 == 0 else { throw Failure.audio }
                result = Audio(url: url, start: start, bytes: count)
            }
            offset = start + count + (count & 1)
        }
        guard offset == size, let result else { throw Failure.audio }
        return result
    }

    private static func matches(_ lhs: Audio, _ rhs: Audio) throws -> Bool {
        guard lhs.bytes == rhs.bytes else { return false }
        let left = try FileHandle(forReadingFrom: lhs.url)
        defer { try? left.close() }
        let right = try FileHandle(forReadingFrom: rhs.url)
        defer { try? right.close() }
        try left.seek(toOffset: lhs.start)
        try right.seek(toOffset: rhs.start)
        var remaining = lhs.bytes
        while remaining > 0 {
            let count = Int(min(65_536, remaining))
            let a = try left.read(upToCount: count) ?? Data()
            let b = try right.read(upToCount: count) ?? Data()
            guard a.count == count, b.count == count, a == b else { return false }
            remaining -= UInt64(count)
        }
        return true
    }

    private static func protect(_ url: URL) throws {
        var mutable = url
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        try mutable.setResourceValues(values)
        #if os(iOS)
        try FileManager.default.setAttributes([.protectionKey: FileProtectionType.completeUntilFirstUserAuthentication], ofItemAtPath: url.path)
        #endif
    }
}

#if canImport(WatchConnectivity) && os(iOS)
final class WatchInbox: NSObject, WCSessionDelegate {
    static let shared = WatchInbox()
    private let queue = DispatchQueue(label: "com.talkies.watch-inbox", qos: .utility)
    private var session: WCSession?

    private var directory: URL {
        FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("Talkies/WatchInbox", isDirectory: true)
    }

    @MainActor
    func start() {
        guard WCSession.isSupported(), session == nil else { return }
        let active = WCSession.default
        session = active
        active.delegate = self
        active.activate()
    }

    func session(_ session: WCSession, activationDidCompleteWith activationState: WCSessionActivationState, error: Error?) {
        guard activationState == .activated else { return }
        queue.async { [self] in
            for package in (try? WatchRecordingImporter.pending(in: directory)) ?? [] { process(package, using: session) }
        }
    }

    func sessionDidBecomeInactive(_ session: WCSession) {}
    func sessionDidDeactivate(_ session: WCSession) { session.activate() }

    func session(_ session: WCSession, didReceive file: WCSessionFile) {
        do {
            let metadata = try WatchRecordingImporter.Metadata(file.metadata ?? [:])
            let package = try WatchRecordingImporter.stage(file.fileURL, metadata: metadata, in: directory)
            queue.async { [self] in process(package, using: session) }
        } catch {
            if let id = file.metadata?["id"] as? String, UUID(uuidString: id) != nil {
                receipt(id, accepted: false, message: error.localizedDescription, using: session)
            }
        }
    }

    private func process(_ package: URL, using session: WCSession) {
        do {
            let result = try WatchRecordingImporter.importPackage(package)
            receipt(result.metadata.id.uuidString.lowercased(), accepted: true, message: "Saved on iPhone", using: session)
            if let saved = result.savedURL {
                DispatchQueue.main.async { NotificationCenter.default.post(name: .talkiesWatchLibraryChanged, object: saved) }
            }
        } catch {
            let data = try? Data(contentsOf: package.appendingPathComponent("metadata.json"))
            if let data, let metadata = try? JSONDecoder().decode(WatchRecordingImporter.Metadata.self, from: data) {
                receipt(metadata.id.uuidString.lowercased(), accepted: false, message: error.localizedDescription, using: session)
            }
            // Keep staged originals for recovery after an unsuccessful import.
        }
    }

    private func receipt(_ id: String, accepted: Bool, message: String, using session: WCSession) {
        guard session.activationState == .activated, session.isPaired, session.isWatchAppInstalled else { return }
        _ = session.transferUserInfo(["kind": "talkies.receipt", "id": id, "accepted": accepted, "message": message])
    }
}
#endif
