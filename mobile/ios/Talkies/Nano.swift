import Foundation

#if TALKIES_NANO
import CTranscribe
#endif

/// Optional bundled Cohere Nano engine. Each request releases its model after use.
@MainActor
final class Nano {
    static var available: Bool {
        #if TALKIES_NANO
        return Bundle.main.url(forResource: "nano", withExtension: "gguf") != nil
        #else
        return false
        #endif
    }

    private var token: NanoCancellation?
    private var request = UUID()
    private static let queue = DispatchQueue(label: "com.talkies.nano", qos: .userInitiated)

    func transcribe(_ wav: URL, completion: @escaping (Result<String, Error>) -> Void) {
        cancel()
        let identity = UUID()
        request = identity
        guard Self.available,
              let model = Bundle.main.url(forResource: "nano", withExtension: "gguf") else {
            completion(.failure(NanoFailure("The Nano model is unavailable in this build. Export the recording to Talkies Desktop.")))
            return
        }
        let cancellation = NanoCancellation()
        token = cancellation
        Self.queue.async { [weak self] in
            let result = Result { try NanoEngine.run(wav: wav, model: model, cancellation: cancellation) }
            DispatchQueue.main.async { [weak self] in
                guard let self, self.request == identity, !cancellation.cancelled else { return }
                self.token = nil
                completion(result)
            }
        }
    }

    func cancel() {
        request = UUID()
        token?.cancel()
        token = nil
    }
}

private struct NanoFailure: LocalizedError {
    let errorDescription: String?
    init(_ description: String) { errorDescription = description }
}

private final class NanoCancellation: @unchecked Sendable {
    private let lock = NSLock()
    private var stopped = false
    var cancelled: Bool { lock.lock(); defer { lock.unlock() }; return stopped }
    func cancel() { lock.lock(); stopped = true; lock.unlock() }
    func check() throws { if cancelled { throw CancellationError() } }
}

private enum NanoEngine {
    static func run(wav: URL, model: URL, cancellation: NanoCancellation) throws -> String {
        #if TALKIES_NANO
        try cancellation.check()
        let source = try NanoWav(url: wav)
        defer { try? source.file.close() }
        try check(transcribe_init_backends_default())
        var options = transcribe_model_load_params()
        transcribe_model_load_params_init(&options)
        // CPU remains usable if the screen locks while a requested draft completes.
        options.backend = TRANSCRIBE_BACKEND_CPU
        var loaded: OpaquePointer?
        try check(model.path.withCString { transcribe_model_load_file($0, &options, &loaded) })
        guard let loaded else { throw NanoFailure("Nano could not load the model.") }
        defer { transcribe_model_free(loaded) }
        try cancellation.check()
        var sessionOptions = transcribe_session_params()
        transcribe_session_params_init(&sessionOptions)
        sessionOptions.n_threads = Int32(min(4, max(1, ProcessInfo.processInfo.activeProcessorCount / 2)))
        var session: OpaquePointer?
        try check(transcribe_session_init(loaded, &sessionOptions, &session))
        guard let session else { throw NanoFailure("Nano could not start a transcription session.") }
        defer { transcribe_session_free(session) }
        transcribe_set_abort_callback(session, { raw in
            guard let raw else { return true }
            return Unmanaged<NanoCancellation>.fromOpaque(raw).takeUnretainedValue().cancelled
        }, Unmanaged.passUnretained(cancellation).toOpaque())
        var parameters = transcribe_run_params()
        transcribe_run_params_init(&parameters)
        var remaining = source.samples
        var position = source.offset
        var paragraphs: [String] = []
        while remaining > 0 {
            try cancellation.check()
            try source.file.seek(toOffset: position)
            let count = min(remaining, 25 * 16000)
            let bytes = try source.file.read(upToCount: count * 2) ?? Data()
            guard bytes.count == count * 2 else { throw NanoFailure("The recording changed while Nano was reading it. Try again.") }
            var pcm = [Float](repeating: 0, count: count)
            for i in 0..<count {
                let sample = UInt16(bytes[2 * i]) | UInt16(bytes[2 * i + 1]) << 8
                pcm[i] = Float(Int16(bitPattern: sample)) / 32768
            }
            // Prefer a quiet 160 ms boundary in the final four seconds of each piece.
            var end = count
            if remaining > count {
                var energy = Double.greatestFiniteMagnitude
                let window = 2560
                for start in stride(from: count - 4 * 16000, through: count - window, by: 1280) {
                    let value = pcm[start..<(start + window)].reduce(0.0) { $0 + Double($1 * $1) }
                    if value < energy { energy = value; end = start + window / 2 }
                }
            }
            let loudness = pcm[0..<end].reduce(0.0) { $0 + Double($1 * $1) } / Double(end)
            if end >= 320 && loudness > 0.000009 {
                try pcm.withUnsafeBufferPointer { buffer in
                    try check(transcribe_run(session, buffer.baseAddress, Int32(end), &parameters))
                }
                if let output = transcribe_full_text(session) {
                    let text = String(cString: output).trimmingCharacters(in: .whitespacesAndNewlines)
                    if !text.isEmpty { paragraphs.append(text) }
                }
            }
            position += UInt64(end * 2)
            remaining -= end
        }
        try cancellation.check()
        let text = paragraphs.joined(separator: "\n\n")
        guard !text.isEmpty else { throw NanoFailure("Nano found no clear speech. The recording is still saved for playback or desktop transcription.") }
        return text
        #else
        throw NanoFailure("This build does not include the optional Nano engine.")
        #endif
    }

    #if TALKIES_NANO
    private static func check(_ status: transcribe_status) throws {
        guard status == TRANSCRIBE_OK else {
            let description = String(cString: transcribe_status_string(Int32(status.rawValue)))
            throw NanoFailure("Nano could not finish the transcript (\(description)). Your recording is still saved.")
        }
    }
    #endif
}

/// Reads the recording's real data chunk, including AVAudioRecorder's optional WAV chunks.
struct NanoWav {
    let file: FileHandle
    let offset: UInt64
    let samples: Int

    init(url: URL) throws {
        let handle = try FileHandle(forReadingFrom: url)
        do {
            let size = try handle.seekToEnd()
            try handle.seek(toOffset: 0)
            let head = try handle.read(upToCount: 12) ?? Data()
            guard head.count == 12, String(data: head[0..<4], encoding: .ascii) == "RIFF",
                  String(data: head[8..<12], encoding: .ascii) == "WAVE" else {
                throw NanoFailure("Transcription needs a WAV recording made by Talkies.")
            }
            var position: UInt64 = 12
            var valid = false
            var found: (UInt64, Int)?
            while position + 8 <= size {
                try handle.seek(toOffset: position)
                let header = try handle.read(upToCount: 8) ?? Data()
                guard header.count == 8 else { break }
                let name = String(data: header[0..<4], encoding: .ascii)
                let length = UInt64(Self.number(header, 4, 4))
                let start = position + 8
                guard length <= size - start else { throw NanoFailure("The recording is incomplete. Recover it from the library before transcribing.") }
                if name == "fmt " {
                    guard length >= 16 else { throw NanoFailure("The WAV format is incomplete.") }
                    let format = try handle.read(upToCount: 16) ?? Data()
                    valid = format.count == 16 && Self.number(format, 0, 2) == 1
                        && Self.number(format, 2, 2) == 1 && Self.number(format, 4, 4) == 16000
                        && Self.number(format, 14, 2) == 16
                } else if name == "data" {
                    guard length % 2 == 0 else { throw NanoFailure("The recording has an incomplete audio sample.") }
                    found = (start, Int(length / 2))
                }
                position = start + length + (length % 2)
            }
            guard valid, let found, found.1 > 0 else {
                throw NanoFailure("Transcription needs a 16 kHz mono PCM recording. Export this file to Talkies Desktop to transcribe it.")
            }
            file = handle; offset = found.0; samples = found.1
        } catch {
            try? handle.close()
            throw error
        }
    }

    private static func number(_ data: Data, _ offset: Int, _ bytes: Int) -> UInt32 {
        (0..<bytes).reduce(UInt32(0)) { $0 | UInt32(data[offset + $1]) << (8 * $1) }
    }
}
