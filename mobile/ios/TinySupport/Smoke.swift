import Foundation

@main
struct TinyASRSmoke {
    static func main() throws {
        guard CommandLine.arguments.count == 4 else {
            fatalError("Usage: tiny-check model.tzf silero_vad.onnx fixture.wav")
        }
        let model = URL(fileURLWithPath: CommandLine.arguments[1])
        let vad = URL(fileURLWithPath: CommandLine.arguments[2])
        let wav = URL(fileURLWithPath: CommandLine.arguments[3])
        let temporary = FileManager.default.temporaryDirectory
            .appendingPathComponent("talkies-tiny-smoke-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: temporary, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: temporary) }

        func expectFailure(_ label: String, _ body: () throws -> Void) {
            do { try body(); fatalError("Expected failure for \(label)") }
            catch { print("PASS", label) }
        }

        var events = TinyASREvents()
        try events.consume(#"[{"type":"partial","open":[{"text":"Ignore"}],"tail":[]},{"type":"commit","words":[{"text":"First"},{"text":",","join":true},{"text":"draft"}]}]"#)
        precondition(events.text == "First, draft")
        try events.consume(#"[{"type":"replace","words":[{"text":"Final"},{"text":"draft."}]}]"#)
        precondition(events.text == "Final draft.")
        try events.consume(#"[{"type":"commit","words":[{"text":"\n\n","join":true},{"text":"Next."}]}]"#)
        precondition(events.text == "Final draft.\n\nNext.")
        print("PASS final words, replacement, paragraphs and partial exclusion")
        try events.consume(#"[{"type":"partial","open":[{"text":"Still"}],"tail":[{"text":"speaking"}]}]"#)
        precondition(events.preview.hasSuffix("Next. Still speaking"))
        precondition(!events.text.contains("Still"))
        print("PASS live preview includes interim words")
        expectFailure("malformed events") { try events.consume("not JSON") }
        expectFailure("missing committed words") { try events.consume(#"[{"type":"commit"}]"#) }
        var bounded = TinyASREvents(retainTranscript: false)
        for _ in 0..<2_000 { try bounded.consume(#"[{"type":"commit","words":[{"text":"word"}]}]"#) }
        precondition(bounded.text.count <= 1_600 && bounded.preview.count <= 1_600)
        print("PASS bounded live history")

        let stopped = TinyASRCancellation()
        stopped.cancel()
        do {
            _ = try TinyASREngine.run(wav: wav, model: model, vad: vad, language: "en", cancellation: stopped)
            fatalError("Expected cancellation")
        } catch is CancellationError { print("PASS pre-cancelled request") }
        expectFailure("unsupported language") {
            _ = try TinyASREngine.run(wav: wav, model: model, vad: vad, language: "xx", cancellation: TinyASRCancellation())
        }
        let invalid = temporary.appendingPathComponent("invalid.wav")
        try Data("not a WAV".utf8).write(to: invalid)
        expectFailure("invalid WAV") {
            _ = try TinyASREngine.run(wav: invalid, model: model, vad: vad, language: "en", cancellation: TinyASRCancellation())
        }
        let original = try Data(contentsOf: wav)
        var bytes = original
        bytes.insert(contentsOf: [74, 85, 78, 75, 4, 0, 0, 0, 1, 2, 3, 4], at: 12)
        let riffLength = UInt32(bytes.count - 8)
        for index in 0..<4 { bytes[4 + index] = UInt8(truncatingIfNeeded: riffLength >> (index * 8)) }
        let withJunk = temporary.appendingPathComponent("extra-chunk.wav")
        try bytes.write(to: withJunk)
        let first = try NanoWav(url: wav)
        let second = try NanoWav(url: withJunk)
        precondition(first.samples == second.samples && first.offset + 12 == second.offset)
        try first.file.close(); try second.file.close()
        print("PASS optional WAV chunk")
        let broken = temporary.appendingPathComponent("truncated.wav")
        try Data(original.dropLast(3)).write(to: broken)
        expectFailure("truncated WAV") {
            _ = try TinyASREngine.run(wav: broken, model: model, vad: vad, language: "en", cancellation: TinyASRCancellation())
        }
        let badModel = temporary.appendingPathComponent("bad.tzf")
        try Data("bad model".utf8).write(to: badModel)
        expectFailure("bad model") {
            _ = try TinyASREngine.run(wav: wav, model: badModel, vad: vad, language: "en", cancellation: TinyASRCancellation())
        }
        let token = TinyASRCancellation()
        DispatchQueue.global().asyncAfter(deadline: .now() + 0.1) { token.cancel() }
        do {
            _ = try TinyASREngine.run(wav: wav, model: model, vad: vad, language: "en", cancellation: token)
            fatalError("Expected in-flight cancellation")
        } catch is CancellationError { print("PASS in-flight cancellation") }

        do {
            var memory: Int? = TinyASRMemory.reserve - 1
            let limited = try TinyASRSession(model: model, vad: vad, language: "en", remainingMemory: { memory })
            expectFailure("push with little memory left") { _ = try limited.push([Float](repeating: 0, count: 1_600)) }
            memory = TinyASRMemory.reserve
            _ = try limited.push([Float](repeating: 0, count: 1_600))
        }

        let session = try TinyASRSession(model: model, vad: vad, language: "en", retainTranscript: false)
        expectFailure("invalid streaming input") { _ = try session.push([Float.nan]) }
        expectFailure("oversized streaming input") { _ = try session.push([Float](repeating: 0, count: 16_001)) }
        _ = try session.push([Float](repeating: 0, count: 1_600))
        let silence = try session.finish()
        precondition(silence.isEmpty)
        expectFailure("push after finish") { _ = try session.push([0]) }
        expectFailure("second finish") { _ = try session.finish() }
        print("PASS silence produces no draft")

        let began = Date()
        let recognized = try TinyASREngine.run(wav: withJunk, model: model, vad: vad, language: "en", cancellation: TinyASRCancellation())
        precondition(!recognized.isEmpty)
        let after = try Data(contentsOf: wav)
        precondition(after == original)
        print("TRANSCRIPT", recognized)
        print("PASS complete native run", Date().timeIntervalSince(began), "seconds")
        print("PASS original recording preserved")
    }
}
