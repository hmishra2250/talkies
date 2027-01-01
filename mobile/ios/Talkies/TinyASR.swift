import Foundation

#if TALKIES_TINYASR
import CTinyASR
#endif
#if os(iOS)
import os
#endif

/// Native drafts release the bundled model after each request.
@MainActor
final class TinyASR {
    static var available: Bool {
        #if TALKIES_TINYASR
        return Bundle.main.url(forResource: "model", withExtension: "tzf") != nil
            && Bundle.main.url(forResource: "silero_vad", withExtension: "onnx") != nil
        #else
        return false
        #endif
    }

    private var cancellation: TinyASRCancellation?
    private var request = UUID()
    private static let queue = DispatchQueue(label: "com.talkies.tinyasr", qos: .userInitiated)

    func transcribe(_ wav: URL, language: String, completion: @escaping (Result<String, Error>) -> Void) {
        cancel()
        guard Self.available,
              let model = Bundle.main.url(forResource: "model", withExtension: "tzf"),
              let vad = Bundle.main.url(forResource: "silero_vad", withExtension: "onnx") else {
            completion(.failure(TinyASRFailure("TinyASR is unavailable in this build. Choose another engine or export the recording to Talkies Desktop.")))
            return
        }
        let identity = UUID()
        request = identity
        let token = TinyASRCancellation()
        cancellation = token
        Self.queue.async { [weak self] in
            let result = Result {
                try TinyASREngine.run(wav: wav, model: model, vad: vad, language: language, cancellation: token)
            }
            DispatchQueue.main.async { [weak self] in
                guard let self, self.request == identity, !token.cancelled else { return }
                self.cancellation = nil
                completion(result)
            }
        }
    }

    func cancel() {
        request = UUID()
        cancellation?.cancel()
        cancellation = nil
    }

    deinit { cancellation?.cancel() }
}

struct TinyASRFailure: LocalizedError {
    let errorDescription: String?
    init(_ description: String) { errorDescription = description }
}

final class TinyASRCancellation: @unchecked Sendable {
    private let lock = NSLock()
    private var stopped = false
    var cancelled: Bool { lock.lock(); defer { lock.unlock() }; return stopped }
    func cancel() { lock.lock(); stopped = true; lock.unlock() }
    func check() throws { if cancelled { throw CancellationError() } }
}

/// Long sound without words can make the engine keep growing until iOS ends the whole app.
enum TinyASRMemory {
    static let reserve = 300 * 1_024 * 1_024

    static func check(available: Int?) throws {
        guard let available, available < reserve else { return }
        throw TinyASRFailure("There was not enough memory to keep transcribing. Your recording is not affected.")
    }

    /// Nil where the system gives no answer, as on a Mac or a simulator.
    static func remaining() -> Int? {
        #if os(iOS)
        let bytes = os_proc_available_memory()
        return bytes > 0 ? bytes : nil
        #else
        return nil
        #endif
    }
}

/// Final words and interim words have separate lifetimes. Replace applies to all final words.
struct TinyASREvents {
    private(set) var text = ""
    private var partial = ""
    private let retainTranscript: Bool
    init(retainTranscript: Bool = true) { self.retainTranscript = retainTranscript }
    var preview: String {
        let ending = String(text.suffix(1_600))
        let separator = ending.isEmpty || partial.isEmpty || ending.hasSuffix("\n") ? "" : " "
        return String((ending + separator + partial).suffix(1_600))
    }

    private struct Word: Decodable { let text: String; let join: Bool? }
    private struct Event: Decodable {
        let type: String
        let words: [Word]?
        let open: [Word]?
        let tail: [Word]?
    }

    mutating func consume(_ json: String) throws {
        for event in try JSONDecoder().decode([Event].self, from: Data(json.utf8)) {
            switch event.type {
            case "commit", "replace":
                guard let words = event.words else {
                    throw TinyASRFailure("TinyASR returned an incomplete transcript. Your recording is still saved.")
                }
                if event.type == "replace" { text = "" }
                Self.append(words, to: &text)
                if !retainTranscript { text = String(text.suffix(1_600)) }
                partial = ""
            case "partial":
                partial = ""
                Self.append(event.open ?? [], to: &partial)
                Self.append(event.tail ?? [], to: &partial)
                partial = String(partial.suffix(1_600))
            default:
                break
            }
        }
    }

    private static func append(_ words: [Word], to text: inout String) {
        for word in words {
            if !text.isEmpty && word.join != true && !text.hasSuffix("\n") { text.append(" ") }
            text.append(word.text)
        }
    }
}

#if TALKIES_TINYASR
/// Own this object on one serial queue, including construction and destruction.
final class TinyASRSession {
    private let model: OpaquePointer
    private let session: OpaquePointer
    private var events: TinyASREvents
    private let remainingMemory: () -> Int?
    private var finished = false

    init(model: URL, vad: URL, language: String, retainTranscript: Bool = true,
         remainingMemory: @escaping () -> Int? = { TinyASRMemory.remaining() }) throws {
        guard ["en", "ru", "uk"].contains(language) else {
            throw TinyASRFailure("Choose English, Russian or Ukrainian for this TinyASR model.")
        }
        guard tinyasr_version() == 10 else { throw TinyASRFailure("The TinyASR runtime has an incompatible version.") }
        var error = [CChar](repeating: 0, count: 512)
        let loaded = model.path.withCString { modelPath in
            vad.path.withCString { vadPath in
                tinyasr_load_file(modelPath, vadPath, &error, error.count)
            }
        }
        guard let loaded else { throw Self.failure(error, fallback: "The bundled TinyASR model could not load.") }
        let created = language.withCString { lang in
            tinyasr_session_new(loaded, lang, nil, 4, 0, &error, error.count)
        }
        guard let created else {
            tinyasr_free(loaded)
            throw Self.failure(error, fallback: "TinyASR could not start a recognition session.")
        }
        self.model = loaded
        session = created
        events = TinyASREvents(retainTranscript: retainTranscript)
        self.remainingMemory = remainingMemory
    }

    func push(_ samples: [Float]) throws -> String {
        guard !finished else { throw TinyASRFailure("This TinyASR session has already finished.") }
        guard !samples.isEmpty, samples.count <= 16_000,
              samples.allSatisfy({ $0.isFinite && $0 >= -1 && $0 <= 1 }) else {
            throw TinyASRFailure("TinyASR needs up to one second of finite mono 16 kHz samples per update.")
        }
        try TinyASRMemory.check(available: remainingMemory())
        let response = samples.withUnsafeBufferPointer { tinyasr_session_push(session, $0.baseAddress, $0.count) }
        try consume(response)
        return events.preview
    }

    func finish() throws -> String {
        guard !finished else { throw TinyASRFailure("This TinyASR session has already finished.") }
        finished = true
        try consume(tinyasr_session_finish(session))
        return events.text.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    deinit {
        tinyasr_session_free(session)
        tinyasr_free(model)
    }

    private static func failure(_ buffer: [CChar], fallback: String) -> TinyASRFailure {
        let message = buffer.withUnsafeBufferPointer { String(cString: $0.baseAddress!) }
        return TinyASRFailure(message.isEmpty ? fallback : "TinyASR could not finish. \(message)")
    }

    private func consume(_ response: UnsafePointer<CChar>?) throws {
        guard let response, let json = String(validatingUTF8: response) else {
            throw TinyASRFailure("TinyASR returned no transcript events. Your recording is still saved.")
        }
        try events.consume(json)
    }
}
#endif

enum TinyASREngine {
    static func run(wav: URL, model: URL, vad: URL, language: String,
                    cancellation: TinyASRCancellation) throws -> String {
        try cancellation.check()
        guard ["en", "ru", "uk"].contains(language) else {
            throw TinyASRFailure("Choose English, Russian or Ukrainian for this TinyASR model.")
        }
        #if TALKIES_TINYASR
        let source = try NanoWav(url: wav)
        defer { try? source.file.close() }
        guard source.samples <= 60 * 60 * 16_000 else {
            throw TinyASRFailure("TinyASR drafts support recordings up to 60 minutes. Export longer recordings to Talkies Desktop.")
        }
        let original = try FileManager.default.attributesOfItem(atPath: wav.path)
        let size = original[.size] as? NSNumber
        let modified = original[.modificationDate] as? Date
        func checkSource() throws {
            let current = try FileManager.default.attributesOfItem(atPath: wav.path)
            guard current[.size] as? NSNumber == size,
                  current[.modificationDate] as? Date == modified else {
                throw TinyASRFailure("The recording changed during transcription. Try again after it finishes saving.")
            }
        }
        let session = try TinyASRSession(model: model, vad: vad, language: language)
        try cancellation.check()
        try source.file.seek(toOffset: source.offset)
        var remaining = source.samples
        var frames = 0
        while remaining > 0 {
            try cancellation.check()
            if frames % 10 == 0 { try checkSource() }
            let count = min(remaining, 1_600)
            let bytes = try source.file.read(upToCount: count * 2) ?? Data()
            guard bytes.count == count * 2 else {
                throw TinyASRFailure("The recording changed while TinyASR was reading it. Your audio is still saved.")
            }
            var pcm = [Float](repeating: 0, count: count)
            for index in 0..<count {
                let sample = UInt16(bytes[index * 2]) | UInt16(bytes[index * 2 + 1]) << 8
                pcm[index] = Float(Int16(bitPattern: sample)) / 32_768
            }
            _ = try session.push(pcm)
            remaining -= count
            frames += 1
        }
        try cancellation.check()
        try checkSource()
        let text = try session.finish()
        try cancellation.check()
        try checkSource()
        guard !text.isEmpty else {
            throw TinyASRFailure("No clear speech was recognized. Your recording and any saved transcript are still available.")
        }
        return text
        #else
        throw TinyASRFailure("This build does not include the TinyASR engine.")
        #endif
    }
}
