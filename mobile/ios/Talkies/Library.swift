import Foundation

struct Clip: Identifiable, Equatable {
    let id: String
    let url: URL
    let title: String
    let date: Date
    let duration: TimeInterval
    let interrupted: Bool
    let transcript: String
    let metadataWarning: String?

    init(id: String, url: URL, title: String, date: Date, duration: TimeInterval,
         interrupted: Bool, transcript: String, metadataWarning: String? = nil) {
        self.id = id
        self.url = url
        self.title = title
        self.date = date
        self.duration = duration
        self.interrupted = interrupted
        self.transcript = transcript
        self.metadataWarning = metadataWarning
    }
}

/// Kept audio that cannot be listed as a clip, so the user can still copy or remove it.
struct UnreadableRecording: Identifiable, Equatable {
    var id: String { url.path }
    let url: URL
    let date: Date
    let bytes: Int
    /// Its audio is sound. Only adding it to the library failed.
    var playable = false
}

/// The recording remains in Pending until both its playable copy and metadata are saved.
/// All operations are serialized, including reads, so a screen refresh cannot observe a half save.
enum Library {
    private static let lock = NSRecursiveLock()
    private static var testDirectory: URL?
    private static let manager = FileManager.default

    private struct Metadata: Codable {
        var title: String
        var date: Date
        var interrupted: Bool
        var transcript: String
        // An intentionally cleared transcript must stay empty after a delayed draft.
        var transcriptEdited: Bool?
    }

    enum Failure: LocalizedError {
        case invalidRecording, emptyRecording, outsideLibrary, invalidTitle, damagedMetadata
        case recoveryIncomplete(Int)

        var errorDescription: String? {
            switch self {
            case .invalidRecording: return "This recording is incomplete. Its original file has been kept."
            case .emptyRecording: return "No audio was saved. Try another recording."
            case .outsideLibrary: return "This file is outside the Talkies recording library."
            case .invalidTitle: return "Enter a title with 1 to 160 characters."
            case .damagedMetadata:
                return "Saved details could not be read. The original data has been kept. You can still play, export or delete this recording."
            case .recoveryIncomplete(let count):
                return "\(count) interrupted recording(s) could not be recovered. Their original files have been kept."
            }
        }
    }

    /// Only test executables should override the production Application Support location.
    static func useDirectoryForTests(_ directory: URL?) throws {
        lock.lock()
        defer { lock.unlock() }
        testDirectory = directory
        _ = try directories()
    }

    static func begin() throws -> URL {
        try locked {
            let folders = try directories()
            let name = "Talkies_\(stamp(Date()))_\(UUID().uuidString.lowercased()).wav"
            return folders.pending.appendingPathComponent(name)
        }
    }

    @discardableResult
    static func finish(_ url: URL, interrupted: Bool) throws -> URL {
        try locked {
            let folders = try directories()
            try require(url, in: folders.pending)
            guard let identity = identity(url) else { throw Failure.invalidRecording }
            let destination = folders.saved.appendingPathComponent(url.lastPathComponent)
            var damaged = false
            if manager.fileExists(atPath: destination.path) {
                // A previous save can have completed before a process died removing Pending.
                // Keep the remaining source rather than risk discarding different bytes.
                do {
                    _ = try waveInfo(destination)
                    return destination
                } catch is Failure {
                    // The saved copy went bad later. A sound source can still replace it.
                    guard (try? waveInfo(url)) != nil else { throw Failure.invalidRecording }
                    damaged = true
                }
            }
            let info: Wave
            do { info = try waveInfo(url) }
            catch Failure.emptyRecording {
                try manager.removeItem(at: url)
                throw Failure.emptyRecording
            }
            let temporary = folders.saved.appendingPathComponent(".\(UUID().uuidString).wav.part")
            defer { try? manager.removeItem(at: temporary) }
            try manager.copyItem(at: url, to: temporary)
            try repair(temporary, info: info)
            try protect(temporary)
            var metadata = try readMetadata(destination) ?? Metadata(
                title: "Voice note", date: identity.date, interrupted: interrupted, transcript: ""
            )
            // Replacing a damaged copy restores an earlier save, which already knew how it ended.
            if !damaged { metadata.interrupted = metadata.interrupted || interrupted }
            try writeMetadata(metadata, for: destination)
            if damaged {
                // Keep the damaged bytes under their own name, where unreadable() lists them.
                let aside = "Talkies_\(stamp(identity.date))_\(UUID().uuidString.lowercased()).wav"
                try manager.moveItem(at: destination, to: folders.saved.appendingPathComponent(aside))
            }
            try manager.moveItem(at: temporary, to: destination)
            // A failed removal leaves a recoverable original, not a failed recording.
            try? manager.removeItem(at: url)
            return destination
        }
    }

    /// Recover individually so one unreadable or zero-length recording cannot hide the others.
    static func recover() throws {
        try locked {
            let folders = try directories()
            let files = try manager.contentsOfDirectory(at: folders.pending, includingPropertiesForKeys: nil)
            var unrecovered = 0
            for file in files.sorted(by: { $0.lastPathComponent < $1.lastPathComponent }) {
                guard identity(file) != nil else { continue }
                do { _ = try finish(file, interrupted: true) }
                catch Failure.emptyRecording { continue }
                catch { unrecovered += 1 }
            }
            if unrecovered > 0 { throw Failure.recoveryIncomplete(unrecovered) }
        }
    }

    static func list() throws -> [Clip] {
        try locked {
            let folders = try directories()
            return try manager.contentsOfDirectory(at: folders.saved, includingPropertiesForKeys: nil)
                .compactMap { file -> Clip? in
                    guard let identity = identity(file), let info = try? waveInfo(file) else { return nil }
                    let metadata: Metadata?
                    let metadataWarning: String?
                    do {
                        metadata = try readMetadata(file)
                        metadataWarning = nil
                    } catch {
                        metadata = nil
                        metadataWarning = error.localizedDescription
                    }
                    return Clip(
                        id: identity.id, url: file, title: metadata?.title ?? "Voice note",
                        date: metadata?.date ?? identity.date, duration: info.duration,
                        interrupted: metadata?.interrupted ?? true, transcript: metadata?.transcript ?? "",
                        metadataWarning: metadataWarning
                    )
                }
                .sorted { $0.date == $1.date ? $0.id < $1.id : $0.date > $1.date }
        }
    }

    /// Files that failed recovery or whose saved audio is damaged. Call only while not recording.
    static func unreadable() throws -> [UnreadableRecording] {
        try locked {
            let folders = try directories()
            func files(_ folder: URL, _ stuck: (URL) -> Bool) throws -> [UnreadableRecording] {
                try manager.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil).compactMap { file in
                    guard let identity = identity(file), stuck(file) else { return nil }
                    let values = try? file.resourceValues(forKeys: [.fileSizeKey, .isRegularFileKey, .isSymbolicLinkKey])
                    guard values?.isRegularFile == true, values?.isSymbolicLink != true,
                          let bytes = values?.fileSize, bytes > 0 else { return nil }
                    return UnreadableRecording(url: file, date: identity.date, bytes: bytes,
                                               playable: (try? waveInfo(file)) != nil)
                }
            }
            // A pending file can outlive its own successful save. That one is already in the list.
            let pending = try files(folders.pending) {
                (try? waveInfo(folders.saved.appendingPathComponent($0.lastPathComponent))) == nil
            }
            let saved = try files(folders.saved) { (try? waveInfo($0)) == nil }
            return (pending + saved).sorted { $0.date == $1.date ? $0.id < $1.id : $0.date > $1.date }
        }
    }

    /// Remove one file the user chose. Another copy with the same identity is left alone.
    static func discard(_ recording: UnreadableRecording) throws {
        try locked {
            guard try unreadable().contains(recording) else { throw Failure.outsideLibrary }
            try manager.removeItem(at: recording.url)
            let sidecar = metadataURL(recording.url)
            if manager.fileExists(atPath: sidecar.path) { try manager.removeItem(at: sidecar) }
        }
    }

    static func rename(_ clip: Clip, title: String) throws {
        try locked {
            let clean = title.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !clean.isEmpty, clean.count <= 160 else { throw Failure.invalidTitle }
            var metadata = try metadataForExisting(clip)
            metadata.title = clean
            try writeMetadata(metadata, for: clip.url)
        }
    }

    static func saveTranscript(_ clip: Clip, text: String) throws {
        try locked {
            var metadata = try metadataForExisting(clip)
            metadata.transcript = text
            metadata.transcriptEdited = true
            try writeMetadata(metadata, for: clip.url)
        }
    }

    static func saveTranscriptIfEmpty(_ clip: Clip, text: String) throws -> Bool {
        try locked {
            guard clip.metadataWarning == nil, !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return false }
            var metadata = try metadataForExisting(clip)
            guard !metadata.interrupted, metadata.transcriptEdited != true, metadata.transcript.isEmpty else { return false }
            metadata.transcript = text
            try writeMetadata(metadata, for: clip.url)
            return true
        }
    }

    static func delete(_ clip: Clip) throws {
        try locked {
            let folders = try directories()
            try require(clip.url, in: folders.saved)
            // Remove a duplicate Pending source first so recovery cannot resurrect a deleted clip.
            let pending = folders.pending.appendingPathComponent(clip.url.lastPathComponent)
            if manager.fileExists(atPath: pending.path) { try manager.removeItem(at: pending) }
            try manager.removeItem(at: clip.url)
            let sidecar = metadataURL(clip.url)
            if manager.fileExists(atPath: sidecar.path) { try manager.removeItem(at: sidecar) }
        }
    }

    private static func locked<T>(_ operation: () throws -> T) rethrows -> T {
        lock.lock()
        defer { lock.unlock() }
        return try operation()
    }

    private static func directories() throws -> (pending: URL, saved: URL) {
        let root: URL
        if let testDirectory {
            root = testDirectory
        } else {
            root = try manager.url(for: .applicationSupportDirectory, in: .userDomainMask,
                                   appropriateFor: nil, create: true)
                .appendingPathComponent("Talkies", isDirectory: true)
                .appendingPathComponent("Recordings", isDirectory: true)
        }
        let pending = root.appendingPathComponent("Pending", isDirectory: true)
        let saved = root.appendingPathComponent("Saved", isDirectory: true)
        for folder in [root, pending, saved] {
            try manager.createDirectory(at: folder, withIntermediateDirectories: true)
            var mutable = folder
            var values = URLResourceValues()
            values.isExcludedFromBackup = true
            try mutable.setResourceValues(values)
            try protect(folder)
        }
        return (pending, saved)
    }

    private static func protect(_ file: URL) throws {
        #if os(iOS)
        try manager.setAttributes([.protectionKey: FileProtectionType.completeUntilFirstUserAuthentication],
                                  ofItemAtPath: file.path)
        #endif
    }

    private static func require(_ file: URL, in folder: URL) throws {
        guard file.isFileURL,
              file.deletingLastPathComponent().standardizedFileURL == folder.standardizedFileURL,
              file.resolvingSymlinksInPath().deletingLastPathComponent() == folder.resolvingSymlinksInPath(),
              identity(file) != nil else { throw Failure.outsideLibrary }
        let values = try? file.resourceValues(forKeys: [.isSymbolicLinkKey])
        guard values?.isSymbolicLink != true else { throw Failure.outsideLibrary }
    }

    private static func stamp(_ date: Date) -> String {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.calendar = Calendar(identifier: .gregorian)
        formatter.timeZone = TimeZone(secondsFromGMT: 0)
        formatter.dateFormat = "yyyyMMdd'T'HHmmss'Z'"
        return formatter.string(from: date)
    }

    private static func identity(_ file: URL) -> (id: String, date: Date)? {
        guard file.pathExtension == "wav" else { return nil }
        let fields = file.deletingPathExtension().lastPathComponent.split(separator: "_", omittingEmptySubsequences: false)
        guard fields.count == 3, fields[0] == "Talkies", fields[1].count == 16,
              let uuid = UUID(uuidString: String(fields[2])),
              uuid.uuidString.lowercased() == fields[2].lowercased() else { return nil }
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.calendar = Calendar(identifier: .gregorian)
        formatter.timeZone = TimeZone(secondsFromGMT: 0)
        formatter.dateFormat = "yyyyMMdd'T'HHmmss'Z'"
        formatter.isLenient = false
        guard let date = formatter.date(from: String(fields[1])), stamp(date) == fields[1] else { return nil }
        return (uuid.uuidString.lowercased(), date)
    }

    private static func metadataURL(_ audio: URL) -> URL { audio.deletingPathExtension().appendingPathExtension("json") }

    private static func readMetadata(_ audio: URL) throws -> Metadata? {
        let url = metadataURL(audio)
        guard manager.fileExists(atPath: url.path) else { return nil }
        do {
            return try JSONDecoder().decode(Metadata.self, from: Data(contentsOf: url))
        } catch {
            throw Failure.damagedMetadata
        }
    }

    private static func writeMetadata(_ metadata: Metadata, for audio: URL) throws {
        // Never replace an existing sidecar that failed to decode, even after a stale UI read.
        _ = try readMetadata(audio)
        let data = try JSONEncoder().encode(metadata)
        let url = metadataURL(audio)
        try data.write(to: url, options: .atomic)
        try protect(url)
    }

    private static func metadataForExisting(_ clip: Clip) throws -> Metadata {
        let folders = try directories()
        try require(clip.url, in: folders.saved)
        _ = try waveInfo(clip.url)
        return try readMetadata(clip.url) ?? Metadata(title: clip.title, date: clip.date,
                                                    interrupted: clip.interrupted, transcript: clip.transcript)
    }

    private struct Wave {
        let size: UInt64
        let dataOffset: UInt64
        let dataBytes: UInt64
        let duration: TimeInterval
    }

    /// Read chunk headers without loading a meeting's audio into memory.
    private static func waveInfo(_ url: URL) throws -> Wave {
        let values = try url.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey])
        guard values.isRegularFile == true, values.isSymbolicLink != true else { throw Failure.invalidRecording }
        let handle = try FileHandle(forReadingFrom: url)
        defer { try? handle.close() }
        let size = try handle.seekToEnd()
        guard size > 0 else { throw Failure.emptyRecording }
        guard size >= 44, size <= UInt64(UInt32.max) else { throw Failure.invalidRecording }
        func bytes(_ offset: UInt64, _ count: Int) throws -> Data {
            try handle.seek(toOffset: offset)
            let data = try handle.read(upToCount: count) ?? Data()
            guard data.count == count else { throw Failure.invalidRecording }
            return data
        }
        let head = try bytes(0, 12)
        guard String(data: head[0..<4], encoding: .ascii) == "RIFF",
              String(data: head[8..<12], encoding: .ascii) == "WAVE" else { throw Failure.invalidRecording }
        var cursor: UInt64 = 12
        var alignment: UInt64?
        var rate: UInt64?
        while cursor + 8 <= size {
            let header = try bytes(cursor, 8)
            let kind = String(data: header[0..<4], encoding: .ascii)
            let count = UInt64(read32(header, 4))
            let start = cursor + 8
            if kind == "fmt " {
                guard count >= 16, count <= size - start else { throw Failure.invalidRecording }
                let format = try bytes(start, 16)
                let channels = UInt64(read16(format, 2))
                let sampleRate = UInt64(read32(format, 4))
                let byteRate = UInt64(read32(format, 8))
                let block = UInt64(read16(format, 12))
                let bits = UInt64(read16(format, 14))
                guard read16(format, 0) == 1, (1...2).contains(channels),
                      (8_000...192_000).contains(sampleRate), [8, 16, 24, 32].contains(bits),
                      block == channels * bits / 8, byteRate == sampleRate * block else {
                    throw Failure.invalidRecording
                }
                alignment = block
                rate = byteRate
            } else if kind == "data" {
                guard let alignment, let rate else { throw Failure.invalidRecording }
                let available = size - start
                var dataBytes = available
                var finalSize = size
                // A finalized WAV may have LIST or other metadata after its audio.
                if count <= available {
                    let paddedEnd = start + count + (count & 1)
                    var tail = paddedEnd
                    var validTail = tail <= size
                    while validTail && tail < size {
                        guard tail + 8 <= size else { validTail = false; break }
                        let chunk = try bytes(tail, 8)
                        let tailSize = UInt64(read32(chunk, 4))
                        guard let label = String(data: chunk[0..<4], encoding: .ascii),
                              label.utf8.allSatisfy({ $0 >= 32 && $0 <= 126 }),
                              tailSize <= size - tail - 8 else { validTail = false; break }
                        tail += 8 + tailSize + (tailSize & 1)
                    }
                    if validTail, tail == size {
                        dataBytes = count
                    }
                }
                let aligned = dataBytes - dataBytes % alignment
                guard aligned > 0 else { throw Failure.emptyRecording }
                if aligned != dataBytes || dataBytes == available { finalSize = start + aligned }
                return Wave(size: finalSize, dataOffset: start, dataBytes: aligned,
                            duration: Double(aligned) / Double(rate))
            }
            guard count <= size - start else { throw Failure.invalidRecording }
            cursor = start + count + (count & 1)
        }
        throw Failure.invalidRecording
    }

    private static func repair(_ url: URL, info: Wave) throws {
        let handle = try FileHandle(forUpdating: url)
        defer { try? handle.close() }
        try handle.truncate(atOffset: info.size)
        try handle.seek(toOffset: 4)
        try handle.write(contentsOf: little32(UInt32(info.size - 8)))
        try handle.seek(toOffset: info.dataOffset - 4)
        try handle.write(contentsOf: little32(UInt32(info.dataBytes)))
        try handle.synchronize()
    }

    private static func read16(_ data: Data, _ offset: Int) -> UInt16 {
        UInt16(data[offset]) | UInt16(data[offset + 1]) << 8
    }

    private static func read32(_ data: Data, _ offset: Int) -> UInt32 {
        UInt32(data[offset]) | UInt32(data[offset + 1]) << 8 |
            UInt32(data[offset + 2]) << 16 | UInt32(data[offset + 3]) << 24
    }

    private static func little32(_ value: UInt32) -> Data {
        Data((0..<4).map { UInt8(truncatingIfNeeded: value >> ($0 * 8)) })
    }
}
