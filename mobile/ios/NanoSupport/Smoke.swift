// Appended to Nano.swift by test.sh so its private WAV reader can be exercised.
let modelURL = URL(fileURLWithPath: CommandLine.arguments[1])
let inputURL = URL(fileURLWithPath: CommandLine.arguments[2])
let temporary = URL(fileURLWithPath: CommandLine.arguments[3], isDirectory: true)

func expectFailure(_ name: String, _ body: () throws -> Void) {
    do { try body(); fatalError("Expected failure for \(name)") }
    catch { print("PASS", name) }
}

let invalid = temporary.appendingPathComponent("invalid.wav")
try Data("not a WAV".utf8).write(to: invalid)
expectFailure("invalid WAV rejection") {
    _ = try NanoWav(url: invalid)
}

// Verify an optional unknown RIFF chunk does not shift the real audio boundary.
let original = try Data(contentsOf: inputURL)
var withJunk = original
let junk = Data([74, 85, 78, 75, 4, 0, 0, 0, 1, 2, 3, 4])
withJunk.insert(contentsOf: junk, at: 12)
let riffLength = UInt32(withJunk.count - 8)
for index in 0..<4 { withJunk[4 + index] = UInt8(truncatingIfNeeded: riffLength >> (index * 8)) }
let extraChunk = temporary.appendingPathComponent("extra-chunk.wav")
try withJunk.write(to: extraChunk)
private let first = try NanoWav(url: inputURL)
private let second = try NanoWav(url: extraChunk)
precondition(first.samples == second.samples)
precondition(first.offset + 12 == second.offset)
try first.file.close()
try second.file.close()
print("PASS WAV unknown chunk")

let truncated = temporary.appendingPathComponent("truncated.wav")
try Data(original.dropLast(3)).write(to: truncated)
expectFailure("truncated WAV rejection") {
    _ = try NanoWav(url: truncated)
}

var wrongRate = original
var cursor = 12
while cursor + 8 <= wrongRate.count {
    let size = (0..<4).reduce(0) { $0 | Int(wrongRate[cursor + 4 + $1]) << (8 * $1) }
    if String(data: wrongRate[cursor..<(cursor + 4)], encoding: .ascii) == "fmt " {
        precondition(size >= 16)
        wrongRate[cursor + 12] = 0x80
        wrongRate[cursor + 13] = 0xbb // 48,000 Hz, still little-endian PCM16.
        wrongRate[cursor + 14] = 0
        wrongRate[cursor + 15] = 0
        break
    }
    cursor += 8 + size + size % 2
}
let incompatible = temporary.appendingPathComponent("48k.wav")
try wrongRate.write(to: incompatible)
expectFailure("unsupported sample rate rejection") {
    _ = try NanoWav(url: incompatible)
}

private let cancelled = NanoCancellation()
cancelled.cancel()
expectFailure("pre-cancelled request") {
    _ = try NanoEngine.run(wav: inputURL, model: modelURL, cancellation: cancelled)
}
private let midRun = NanoCancellation()
DispatchQueue.global().asyncAfter(deadline: .now() + 0.4) { midRun.cancel() }
expectFailure("in-flight cancellation") {
    _ = try NanoEngine.run(wav: inputURL, model: modelURL, cancellation: midRun)
}
precondition(midRun.cancelled)

let began = Date()
let transcript = try NanoEngine.run(wav: extraChunk, model: modelURL, cancellation: NanoCancellation())
precondition(!transcript.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
print("TRANSCRIPT", transcript)
print("PASS full native run", Date().timeIntervalSince(began), "seconds")
