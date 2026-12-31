import Combine
import Foundation

/// Foreground, per-recording preview. It never opens a microphone or saves transcript text.
@MainActor
final class LiveCaptions: ObservableObject {
    @Published private(set) var running = false
    @Published private(set) var text = ""
    @Published private(set) var message: String?

    private static let queue = DispatchQueue(label: "com.talkies.live-preview", qos: .userInitiated)
    private var identity = UUID()
    private var cancellation: LiveCaptionCancellation?

    func start(_ recording: URL, language: String) {
        stop()
        guard TinyASR.available, ["en", "ru", "uk"].contains(language),
              let model = Bundle.main.url(forResource: "model", withExtension: "tzf"),
              let vad = Bundle.main.url(forResource: "silero_vad", withExtension: "onnx") else {
            message = "Live previews are unavailable in this build. The audio continues recording."
            return
        }
        let token = UUID()
        identity = token
        let cancellation = LiveCaptionCancellation()
        self.cancellation = cancellation
        running = true
        message = "Preparing a local preview…"
        #if TALKIES_TINYASR
        Self.queue.async { [weak self] in
            do {
                guard !cancellation.cancelled else { return }
                let reader = try GrowingRecording(url: recording, startAtEnd: true)
                let session = try TinyASRSession(model: model, vad: vad, language: language, retainTranscript: false)
                var lastAudio = Date()
                var lastPublished = Date.distantPast
                while !cancellation.cancelled {
                    let samples = try reader.read()
                    guard !cancellation.cancelled else { return }
                    if samples.isEmpty {
                        if Date().timeIntervalSince(lastAudio) > 15 {
                            throw GrowingRecording.Failure("The recorder has not made new audio available for preview. Recording continues. Transcribe the saved clip afterwards.")
                        }
                        Thread.sleep(forTimeInterval: 0.1)
                        continue
                    }
                    lastAudio = Date()
                    let preview = try session.push(samples)
                    guard Date().timeIntervalSince(lastPublished) >= 0.25 else { continue }
                    lastPublished = Date()
                    DispatchQueue.main.async { [weak self] in
                        guard let self, self.identity == token, self.running, !cancellation.cancelled else { return }
                        self.text = String(preview.suffix(450))
                        self.message = preview.isEmpty ? "Listening for speech…" : nil
                    }
                }
            } catch {
                DispatchQueue.main.async { [weak self] in
                    guard let self, self.identity == token, !cancellation.cancelled else { return }
                    self.running = false
                    self.text = ""
                    self.message = error.localizedDescription
                    self.cancellation = nil
                }
            }
        }
        #else
        running = false
        message = "Live previews are unavailable in this build. The audio continues recording."
        #endif
    }

    func stop() {
        identity = UUID()
        cancellation?.cancel()
        cancellation = nil
        running = false
        text = ""
        message = nil
    }

    deinit { cancellation?.cancel() }
}

private final class LiveCaptionCancellation: @unchecked Sendable {
    private let lock = NSLock()
    private var stopped = false
    var cancelled: Bool { lock.lock(); defer { lock.unlock() }; return stopped }
    func cancel() { lock.lock(); stopped = true; lock.unlock() }
}

/// Reads at most 100 ms of complete PCM frames from an actively growing WAV.
/// AVAudioRecorder can leave RIFF/data lengths unset until Stop rewrites the header.
final class GrowingRecording {
    struct Failure: LocalizedError {
        let errorDescription: String?
        init(_ message: String) { errorDescription = message }
    }

    private let file: FileHandle
    private let initialSize: UInt64
    private var position: UInt64?

    init(url: URL, startAtEnd: Bool = false) throws {
        let handle = try FileHandle(forReadingFrom: url)
        // Capture the boundary before loading the model, even if the header is incomplete.
        initialSize = startAtEnd ? try handle.seekToEnd() : 0
        file = handle
    }
    deinit { try? file.close() }

    func read() throws -> [Float] {
        let size = try file.seekToEnd()
        if position == nil { try findAudio(size: size) }
        guard let position else { return [] }
        guard size >= position else {
            throw Failure("The recording changed while previewing. Recording continues. Try a draft after saving.")
        }
        let end = size
        guard end > position else { return [] }
        guard end - position <= 10 * 16_000 * 2 else {
            throw Failure("Live preview fell behind the recording. Recording continues. Try a full draft after saving the audio.")
        }
        let count = min(3_200, Int(end - position)) & ~1
        guard count > 0 else { return [] }
        try file.seek(toOffset: position)
        let bytes = try file.read(upToCount: count) ?? Data()
        let complete = bytes.count & ~1
        guard complete > 0 else { return [] }
        self.position = position + UInt64(complete)
        return stride(from: 0, to: complete, by: 2).map { index in
            let bits = UInt16(bytes[index]) | UInt16(bytes[index + 1]) << 8
            return Float(Int16(bitPattern: bits)) / 32_768
        }
    }

    private func findAudio(size: UInt64) throws {
        guard size >= 12 else { return }
        try file.seek(toOffset: 0)
        let header = try file.read(upToCount: 12) ?? Data()
        guard header.count == 12, String(data: header[0..<4], encoding: .ascii) == "RIFF",
              String(data: header[8..<12], encoding: .ascii) == "WAVE" else {
            throw Failure("This recording format cannot be previewed. Recording continues. Try a draft after saving.")
        }
        var offset: UInt64 = 12
        var validFormat = false
        while offset + 8 <= size {
            guard offset <= 65_536 else { throw Failure("This recording header cannot be previewed. The audio continues recording.") }
            try file.seek(toOffset: offset)
            let chunk = try file.read(upToCount: 8) ?? Data()
            guard chunk.count == 8 else { return }
            let kind = String(data: chunk[0..<4], encoding: .ascii)
            let length = UInt64(Self.number(chunk, at: 4, count: 4))
            let start = offset + 8
            if kind == "data" {
                guard validFormat else { throw Failure("Live previews need 16 kHz mono PCM audio. Recording continues.") }
                position = initialSize > start ? start + ((initialSize - start) & ~1) : start
                // A positive provisional length can also be rewritten as the recording grows.
                // The active recorder owns this file, so available complete frames end at EOF.
                return
            }
            if length > size - start { return }
            if kind == "fmt " {
                guard length >= 16 else { throw Failure("The recording format is incomplete.") }
                let format = try file.read(upToCount: 16) ?? Data()
                validFormat = format.count == 16 && Self.number(format, at: 0, count: 2) == 1
                    && Self.number(format, at: 2, count: 2) == 1
                    && Self.number(format, at: 4, count: 4) == 16_000
                    && Self.number(format, at: 12, count: 2) == 2
                    && Self.number(format, at: 14, count: 2) == 16
            }
            offset = start + length + (length & 1)
        }
    }

    private static func number(_ data: Data, at: Int, count: Int) -> UInt32 {
        (0..<count).reduce(0) { $0 | UInt32(data[at + $1]) << (8 * $1) }
    }
}
