import Foundation

@main
struct LibraryTests {
    static var checks = 0

    static func check(_ value: @autoclosure () throws -> Bool, _ message: String) throws {
        guard try value() else { throw NSError(domain: "LibraryTests", code: 1, userInfo: [NSLocalizedDescriptionKey: message]) }
        checks += 1
    }

    static func rejects(_ operation: () throws -> Void, _ message: String) throws {
        do { try operation() } catch { checks += 1; return }
        throw NSError(domain: "LibraryTests", code: 2, userInfo: [NSLocalizedDescriptionKey: message])
    }

    static func u32(_ value: UInt32) -> Data { Data((0..<4).map { UInt8(truncatingIfNeeded: value >> ($0 * 8)) }) }
    static func u16(_ value: UInt16) -> Data { Data([UInt8(truncatingIfNeeded: value), UInt8(truncatingIfNeeded: value >> 8)]) }
    static func ascii(_ text: String) -> Data { Data(text.utf8) }

    static func wav(samples: Int = 16_000, unfinished: Bool = false, extra: Bool = false,
                    tail: Bool = false, partial: Bool = false) -> Data {
        var data = ascii("RIFF") + u32(0) + ascii("WAVE")
        if extra { data += ascii("JUNK") + u32(5) + Data(repeating: 0, count: 6) }
        data += ascii("fmt ") + u32(16) + u16(1) + u16(1) + u32(16_000) + u32(32_000) + u16(2) + u16(16)
        if extra { data += ascii("LIST") + u32(4) + ascii("INFO") }
        data += ascii("data") + u32(unfinished ? 0 : UInt32(samples * 2))
        data += Data(repeating: 1, count: samples * 2)
        if partial { data.append(9) }
        if tail { data += ascii("LIST") + u32(4) + ascii("INFO") }
        if !unfinished { data.replaceSubrange(4..<8, with: u32(UInt32(data.count - 8))) }
        return data
    }

    static func main() throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent("TalkiesLibraryTests-\(UUID().uuidString)")
        try Library.useDirectoryForTests(root)
        defer { try? FileManager.default.removeItem(at: root) }
        let pending = try Library.begin()
        try check(!FileManager.default.fileExists(atPath: pending.path), "begin must not create an empty recording")
        try check(pending.lastPathComponent.range(of: #"^Talkies_\d{8}T\d{6}Z_[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\.wav$"#, options: .regularExpression) != nil,
                  "portable UTC filename and canonical UUID")
        try wav(extra: true, tail: true).write(to: pending)
        let original = try Data(contentsOf: pending)
        let saved = try Library.finish(pending, interrupted: false)
        try check(!FileManager.default.fileExists(atPath: pending.path), "remove pending only after success")
        try check(try Data(contentsOf: saved) == original, "finalized WAV chunks and trailing LIST survive")
        var clips = try Library.list()
        try check(clips.count == 1, "one clip saved")
        let clip = clips[0]
        try check(clip.title == "Voice note" && clip.transcript.isEmpty && !clip.interrupted, "honest metadata defaults")
        try check(clip.duration == 1.0, "duration excludes metadata chunks")
        try Library.rename(clip, title: "  Café planning\n")
        try check(try !Library.saveTranscriptIfEmpty(clip, text: "  "), "ignore empty automatic results")
        try check(try Library.saveTranscriptIfEmpty(clip, text: "First draft"), "fill an empty transcript once")
        try check(try !Library.saveTranscriptIfEmpty(clip, text: "Second draft"), "refuse a second stale result")
        try check(try Library.list()[0].title == "Café planning", "an automatic transcript keeps concurrent title edits")
        try Library.saveTranscript(clip, text: "")
        try check(try !Library.saveTranscriptIfEmpty(clip, text: "Late result"), "keep a deliberately cleared transcript empty")
        try Library.saveTranscript(clip, text: "Keep the 09:00 appointment.\nNo follow-up needed.")
        clips = try Library.list()
        try check(clips[0].title == "Café planning", "trim and persist title")
        try check(clips[0].transcript == "Keep the 09:00 appointment.\nNo follow-up needed.", "persist transcript without overwriting rename")
        try rejects({ try Library.rename(clip, title: " \n") }, "reject blank title")
        try rejects({ try Library.rename(clip, title: String(repeating: "x", count: 161)) }, "bound title length")
        try check(try Library.finish(pending, interrupted: false) == saved, "finish is idempotent")

        let interrupted = root.appendingPathComponent("Pending/Talkies_20250102T030405Z_12345678-1234-1234-1234-123456789abc.wav")
        try wav(unfinished: true, extra: true, partial: true).write(to: interrupted)
        let incomplete = try Data(contentsOf: interrupted)
        try Library.recover()
        clips = try Library.list()
        try check(clips.count == 2, "recover interrupted recording")
        let recovered = clips.first(where: { $0.id == "12345678-1234-1234-1234-123456789abc" })!
        try check(recovered.interrupted && recovered.duration == 1.0, "mark recovered audio and trim incomplete sample")
        try check(try !Library.saveTranscriptIfEmpty(recovered, text: "Partial"), "never draft interrupted audio automatically")
        let repaired = try Data(contentsOf: recovered.url)
        try check(repaired.count == incomplete.count - 1, "trim only incomplete frame")
        try check(Array(repaired[4..<8]) == Array(u32(UInt32(repaired.count - 8))), "repair RIFF size")
        try check(recovered.date == ISO8601DateFormatter().date(from: "2025-01-02T03:04:05Z"), "use recording date rather than import time")
        try check(clips.first?.id == clip.id, "newest recording first")
        try Library.recover()
        try check(try Library.list().count == 2, "recovery does not duplicate recordings")

        let damaged = try Library.begin()
        try ascii("not wave data").write(to: damaged)
        let empty = try Library.begin()
        try wav(samples: 0).write(to: empty)
        let zero = try Library.begin()
        try Data().write(to: zero)
        try rejects({ try Library.recover() }, "report nonempty unrecoverable recording")
        try check(FileManager.default.fileExists(atPath: damaged.path), "preserve damaged source")
        let stuck = try Library.unreadable()
        try check(stuck.count == 1 && stuck[0].url.lastPathComponent == damaged.lastPathComponent && stuck[0].bytes == 13,
                  "a source that failed recovery can be reached")
        try check(try Data(contentsOf: stuck[0].url) == ascii("not wave data"), "listing leaves the source unchanged")
        try check(!FileManager.default.fileExists(atPath: empty.path), "remove recording with no audio")
        try check(!FileManager.default.fileExists(atPath: zero.path), "remove zero-byte recording")
        let emptyWithMetadata = try Library.begin()
        try wav(samples: 0, tail: true).write(to: emptyWithMetadata)
        try rejects({ _ = try Library.finish(emptyWithMetadata, interrupted: false) }, "metadata alone cannot masquerade as recorded speech")
        try check(!FileManager.default.fileExists(atPath: emptyWithMetadata.path), "clear metadata-only empty recording")
        try check(try Library.list().count == 2, "bad source does not prevent library access")
        try rejects({ _ = try Library.finish(damaged, interrupted: true) }, "reject malformed audio")

        let outside = root.appendingPathComponent(clip.url.lastPathComponent)
        try wav().write(to: outside)
        try rejects({ _ = try Library.finish(outside, interrupted: false) }, "reject outside source")
        let fake = Clip(id: clip.id, url: outside, title: "Outside", date: Date(), duration: 1, interrupted: false, transcript: "")
        try rejects({ try Library.delete(fake) }, "reject deletion outside saved directory")
        try check(FileManager.default.fileExists(atPath: outside.path), "outside file remains untouched")
        let link = root.appendingPathComponent("Pending/Talkies_20250103T030405Z_12345678-1234-1234-1234-123456789abd.wav")
        try FileManager.default.createSymbolicLink(at: link, withDestinationURL: outside)
        try rejects({ _ = try Library.finish(link, interrupted: true) }, "reject symbolic source")

        DispatchQueue.concurrentPerform(iterations: 20) { index in
            if index % 2 == 0 { try! Library.rename(clip, title: "Updated") }
            else { try! Library.saveTranscript(clip, text: "Durable transcript") }
        }
        let updated = try Library.list().first(where: { $0.id == clip.id })!
        try check(updated.title == "Updated" && updated.transcript == "Durable transcript", "serialize concurrent edits without lost fields")
        let sidecar = recovered.url.deletingPathExtension().appendingPathExtension("json")
        let corruptMetadata = ascii("broken metadata")
        let retainedAudio = try Data(contentsOf: recovered.url)
        try corruptMetadata.write(to: sidecar)
        let withWarning = try Library.list()
        try check(withWarning.count == 2, "damaged metadata cannot hide playable recordings")
        let damagedClip = withWarning.first(where: { $0.id == recovered.id })!
        try check(damagedClip.metadataWarning?.isEmpty == false, "surface damaged saved details on the affected clip")
        try check(withWarning.first(where: { $0.id == clip.id })?.metadataWarning == nil, "healthy clip stays warning-free")
        do {
            try Library.rename(recovered, title: "Replacement")
            throw NSError(domain: "LibraryTests", code: 3, userInfo: [NSLocalizedDescriptionKey: "stale clip cannot overwrite corrupt metadata"])
        } catch Library.Failure.damagedMetadata {
            checks += 1
        }
        do {
            try Library.saveTranscript(damagedClip, text: "Replacement transcript")
            throw NSError(domain: "LibraryTests", code: 4, userInfo: [NSLocalizedDescriptionKey: "transcript save cannot overwrite corrupt metadata"])
        } catch Library.Failure.damagedMetadata {
            checks += 1
        }
        try check(try Data(contentsOf: sidecar) == corruptMetadata, "preserve original corrupt metadata byte for byte")
        try check(try Data(contentsOf: recovered.url) == retainedAudio, "preserve playable audio during failed metadata edits")
        try FileManager.default.copyItem(at: saved, to: pending)
        try Library.delete(updated)
        try check(!FileManager.default.fileExists(atPath: updated.url.path), "delete recording")
        try check(!FileManager.default.fileExists(atPath: updated.url.deletingPathExtension().appendingPathExtension("json").path), "delete metadata and transcript")
        try check(!FileManager.default.fileExists(atPath: pending.path), "remove pending duplicate before deleting saved clip")
        try rejects({ try Library.recover() }, "still report unrelated damaged source")
        try check(try Library.list().count == 1, "deleted clip cannot resurrect")
        try Library.useDirectoryForTests(root)
        try check(try Library.list().count == 1, "library survives reopening")
        try Library.delete(damagedClip)
        try check(!FileManager.default.fileExists(atPath: sidecar.path), "explicit deletion removes corrupt metadata")
        try check(!FileManager.default.fileExists(atPath: recovered.url.path), "explicit deletion removes affected audio")
        try check(try Library.list().isEmpty, "delete damaged metadata recording normally")

        try FileManager.default.removeItem(at: link)
        let source = try Library.begin()
        try wav().write(to: source)
        let spoiled = try Library.finish(source, interrupted: false)
        try check(try Library.unreadable().count == 1, "a healthy saved clip is not reported")
        let healthy = UnreadableRecording(url: spoiled, date: try Library.list()[0].date, bytes: try Data(contentsOf: spoiled).count)
        try rejects({ try Library.discard(healthy) }, "discard refuses a playable recording")
        try wav().write(to: source)
        try check(try Library.unreadable().count == 1, "a source already saved is not reported twice")
        try ascii("damaged later").write(to: spoiled)
        try check(try Library.list().isEmpty && Library.unreadable().count == 3, "a saved clip that stops opening is reported")
        let saved2 = try Library.unreadable().first(where: { $0.url.lastPathComponent == spoiled.lastPathComponent
            && $0.url.deletingLastPathComponent().lastPathComponent == "Saved" })!
        try check(!saved2.playable && Library.unreadable().filter(\.playable).map(\.url.lastPathComponent) == [source.lastPathComponent],
                  "tell the sound source from its damaged copy")
        try Library.discard(saved2)
        try check(try Data(contentsOf: source) == wav(), "discarding a damaged copy keeps the good source")
        try rejects({ try Library.recover() }, "damaged source still reported before it is discarded")
        try check(try Library.list().count == 1, "the good source is recovered")
        for item in try Library.unreadable() { try Library.discard(item) }
        try Library.recover()
        try check(try Library.unreadable().isEmpty && Library.list().count == 1, "recovery stops failing once the source is discarded")

        let kept = try Library.list()[0]
        try Library.delete(kept)
        let origin = try Library.begin()
        try wav().write(to: origin)
        let copy = try Library.finish(origin, interrupted: false)
        try Library.rename(try Library.list()[0], title: "Planning")
        try wav().write(to: origin)
        try ascii("damaged copy").write(to: copy)
        try Library.recover()
        let restored = try Library.list()
        try check(restored.count == 1 && restored[0].title == "Planning" && !restored[0].interrupted,
                  "a sound source replaces its damaged saved copy and keeps its details")
        try check(try Data(contentsOf: copy) == wav() && !FileManager.default.fileExists(atPath: origin.path),
                  "the source is published once")
        let leftover = try Library.unreadable()
        try check(leftover.count == 1 && !leftover[0].playable, "only the damaged copy is left to delete")
        try check(try Data(contentsOf: leftover[0].url) == ascii("damaged copy"), "the damaged bytes are kept")
        try Library.discard(leftover[0])
        try check(try Library.unreadable().isEmpty && Library.list().count == 1, "deleting the damaged copy keeps the recording")
        try ascii("damaged again").write(to: copy)
        try ascii("bad source").write(to: origin)
        try rejects({ try Library.recover() }, "two damaged files are still reported")
        try check(try Library.unreadable().count == 2, "neither damaged file is removed")
        print("LibraryTests passed \(checks) checks")
    }
}
