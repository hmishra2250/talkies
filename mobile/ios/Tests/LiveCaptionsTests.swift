import Foundation

@main
enum LiveCaptionsTests {
    static var checks = 0

    static func require(_ condition: Bool, _ message: String) {
        precondition(condition, message)
        checks += 1
    }

    static func little(_ value: UInt32, _ count: Int) -> Data {
        Data((0..<count).map { UInt8(truncatingIfNeeded: value >> ($0 * 8)) })
    }

    static func header(rate: UInt32 = 16_000, dataLength: UInt32 = 0, junk: Bool = false) -> Data {
        var bytes = Data("RIFF".utf8) + little(0, 4) + Data("WAVE".utf8)
        if junk { bytes += Data("JUNK".utf8) + little(3, 4) + Data([3, 2, 1, 0]) }
        bytes += Data("fmt ".utf8) + little(16, 4) + little(1, 2) + little(1, 2)
            + little(rate, 4) + little(rate * 2, 4) + little(2, 2) + little(16, 2)
        bytes += Data("data".utf8) + little(dataLength, 4)
        return bytes
    }

    static func main() throws {
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent("talkies-live-\(UUID())")
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: directory) }
        let growing = directory.appendingPathComponent("growing.wav")
        try Data().write(to: growing)
        let reader = try GrowingRecording(url: growing)
        require(try reader.read().isEmpty, "A partial header waits for more bytes")
        let writer = try FileHandle(forWritingTo: growing)
        defer { try? writer.close() }
        let fullHeader = header(junk: true)
        try writer.write(contentsOf: fullHeader.prefix(19))
        require(try reader.read().isEmpty, "An incomplete optional chunk waits")
        try writer.write(contentsOf: fullHeader.dropFirst(19))
        require(try reader.read().isEmpty, "An unset data length with no samples waits")
        try writer.write(contentsOf: Data([0]))
        require(try reader.read().isEmpty, "One byte does not become a partial sample")
        try writer.write(contentsOf: Data([128, 255, 127, 0, 0]))
        let samples = try reader.read()
        require(samples == [-1, Float(32_767) / 32_768, 0], "Signed little-endian samples stay complete and ordered")
        require(try reader.read().isEmpty, "Reading again never repeats audio")
        try writer.write(contentsOf: Data(repeating: 0, count: 9_600))
        require(try reader.read().count == 1_600, "Each update is bounded to 100 ms")
        require(try reader.read().count == 1_600, "A second update advances")
        require(try reader.read().count == 1_600, "A third update reaches the end")
        require(try reader.read().isEmpty, "A buffered batch ends without duplication")
        try writer.truncate(atOffset: 12)
        do { _ = try reader.read(); preconditionFailure("Shrinking audio must fail") }
        catch { checks += 1 }

        let unsupported = directory.appendingPathComponent("unsupported.wav")
        try (header(rate: 8_000) + Data([0, 0])).write(to: unsupported)
        do { _ = try GrowingRecording(url: unsupported).read(); preconditionFailure("Wrong sample rate must fail") }
        catch { checks += 1 }
        let malformed = directory.appendingPathComponent("malformed.wav")
        try Data(repeating: 1, count: 44).write(to: malformed)
        do { _ = try GrowingRecording(url: malformed).read(); preconditionFailure("Unknown format must fail") }
        catch { checks += 1 }

        let unknownLength = directory.appendingPathComponent("placeholder.wav")
        try (header(dataLength: .max) + Data([0, 0])).write(to: unknownLength)
        require(try GrowingRecording(url: unknownLength).read() == [0], "A placeholder data length uses complete available samples")

        let late = directory.appendingPathComponent("late-preview.wav")
        try (header() + Data([255, 127, 255, 127])).write(to: late)
        let lateReader = try GrowingRecording(url: late, startAtEnd: true)
        let loadingReader = try GrowingRecording(url: late, startAtEnd: true)
        require(try lateReader.read().isEmpty, "A late opt-in excludes earlier recording audio")
        let lateWriter = try FileHandle(forWritingTo: late)
        defer { try? lateWriter.close() }
        try lateWriter.seekToEnd()
        try lateWriter.write(contentsOf: Data([0, 128, 0, 0]))
        require(try loadingReader.read() == [-1, 0], "Preserve speech recorded while the model loads")
        require(try lateReader.read() == [-1, 0], "A late preview begins with new speech only")
        require(try lateReader.read().isEmpty, "A late preview does not replay prior frames")
        try lateWriter.write(contentsOf: Data(repeating: 0, count: 10 * 16_000 * 2 + 2))
        let lagSize = try lateWriter.seekToEnd()
        do { _ = try lateReader.read(); preconditionFailure("A preview more than ten seconds behind must stop") }
        catch { checks += 1 }
        require(try lateWriter.seekToEnd() == lagSize, "Stopping a lagged preview leaves the source audio untouched")

        #if TALKIES_TINYASR
        if CommandLine.arguments.count == 4 {
            let model = URL(fileURLWithPath: CommandLine.arguments[1])
            let vad = URL(fileURLWithPath: CommandLine.arguments[2])
            let source = try NanoWav(url: URL(fileURLWithPath: CommandLine.arguments[3]))
            defer { try? source.file.close() }
            try source.file.seek(toOffset: source.offset)
            let pcm = try source.file.readToEnd() ?? Data()
            let file = directory.appendingPathComponent("live-native.wav")
            try header(junk: true).write(to: file)
            let output = try FileHandle(forWritingTo: file)
            defer { try? output.close() }
            try output.seekToEnd()
            let live = try GrowingRecording(url: file)
            let session = try TinyASRSession(model: model, vad: vad, language: "en", retainTranscript: false)
            var total = 0
            var partials = 0
            let start = Date()
            for at in stride(from: 0, to: pcm.count, by: 32_000) {
                try output.write(contentsOf: pcm[at..<min(pcm.count, at + 32_000)])
                while true {
                    let frame = try live.read()
                    if frame.isEmpty { break }
                    total += frame.count
                    if !(try session.push(frame)).isEmpty { partials += 1 }
                }
            }
            let final = try session.finish()
            require(total == source.samples, "All growing audio reaches native recognition exactly once")
            require(partials > 0, "Real native streaming produces previews before finalization")
            require(final.lowercased().contains("atlas"), "The known synthetic topic is recognized")
            require(final.lowercased().contains("thursday"), "The recording ending reaches native recognition")
            require(final.count <= 1_600, "Live recognition retains only a bounded transcript suffix")
            print("Native growing WAV preview passed \(total) samples, \(partials) partial updates, \(Date().timeIntervalSince(start)) seconds")
        }
        #endif
        print("LiveCaptionsTests passed \(checks) checks")
    }
}
