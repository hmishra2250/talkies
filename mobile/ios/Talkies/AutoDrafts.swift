import Combine
import Foundation

/// Opt-in drafts for newly saved recordings. Waiting file names survive a restart of the app.
@MainActor
final class AutoDrafts: ObservableObject {
    static let shared = AutoDrafts()
    static let enabledKey = "autoDraftsEnabled"
    static let languageKey = "autoDraftLanguage"
    static let pendingKey = "autoDraftPending"
    static let startedKey = "autoDraftStarted"
    static let cutShortKey = "autoDraftCutShort"
    static let languages = ["en", "ru", "uk"]

    typealias Completion = (Result<String, Error>) -> Void
    typealias Recognize = (URL, String, @escaping Completion) -> Void

    @Published private(set) var workingClipID: String?
    @Published private(set) var message: String?
    @Published private(set) var revision = 0
    /// Kept apart from progress, and across launches, until the user dismisses it.
    @Published private(set) var notice: String?

    private let defaults: UserDefaults
    private let available: () -> Bool
    private let list: () throws -> [Clip]
    private let save: (Clip, String) throws -> Bool
    private let recognize: Recognize
    private let cancelRecognition: () -> Void
    /// File names, because iOS can move the app's folder between launches.
    private var pending: [String] = []
    private var active: Clip?
    private var activeLanguage: String?
    private var visible = false
    private var recording = false
    private var generation = UUID()
    private var scheduled = false

    init(defaults: UserDefaults = .standard,
         available: (() -> Bool)? = nil,
         list: @escaping () throws -> [Clip] = { try Library.list() },
         save: @escaping (Clip, String) throws -> Bool = { try Library.saveTranscriptIfEmpty($0, text: $1) },
         recognize: Recognize? = nil,
         cancelRecognition: (() -> Void)? = nil) {
        self.defaults = defaults
        self.available = available ?? { TinyASR.available }
        self.list = list
        self.save = save
        if let recognize, let cancelRecognition {
            self.recognize = recognize
            self.cancelRecognition = cancelRecognition
        } else {
            let engine = TinyASR()
            self.recognize = { url, language, completion in
                engine.transcribe(url, language: language, completion: completion)
            }
            self.cancelRecognition = { engine.cancel() }
        }
        pending = defaults.stringArray(forKey: Self.pendingKey) ?? []
        // The app ended in the middle of this draft. Retrying could end it at every launch.
        if let started = defaults.string(forKey: Self.startedKey) {
            pending.removeAll { $0 == started }
            remember()
            defaults.set(true, forKey: Self.cutShortKey)
        }
        if defaults.bool(forKey: Self.cutShortKey) {
            notice = "An automatic draft was cut short when Talkies closed. Open the recording to make a draft."
        }
    }

    static func preferredLanguage(locale: Locale = .current) -> String {
        let language = locale.language.languageCode?.identifier ?? "en"
        return languages.contains(language) ? language : "en"
    }

    /// Control Center or a notification only covers the screen. Leaving the app pauses drafts.
    static func visible(recorder: Bool, inBackground: Bool) -> Bool { recorder && !inBackground }

    /// Call on visibility, recording and setting changes. A background pause resumes on return.
    func configure(visible: Bool, recording: Bool) {
        self.visible = visible
        self.recording = recording
        guard enabled else { cancel(); return }
        guard visible, !recording else { pause(); return }
        if let activeLanguage, activeLanguage != language { pause() }
        schedule()
    }

    /// Cancel inference before the recorder opens its microphone, including shortcut starts.
    func recordingWillStart() {
        recording = true
        pause()
    }

    /// A failed or cancelled start can end before any screen update calls configure.
    func recordingDidNotStart() {
        recording = false
        schedule()
    }

    /// Called only after a manual stop has successfully published its saved WAV.
    func enqueue(_ savedURL: URL) {
        guard enabled, available(), Self.languages.contains(language), savedURL.isFileURL else { return }
        let name = savedURL.lastPathComponent
        guard active?.url.lastPathComponent != name, !pending.contains(name) else { return }
        pending.append(name)
        remember()
        schedule()
    }

    /// Opening an editor or deleting a clip cancels its pending automatic work.
    func cancel(clipID: String? = nil) {
        if let clipID {
            pending.removeAll { $0.hasSuffix("_\(clipID).wav") }
            if active?.id != clipID { remember(); return }
        } else {
            pending.removeAll()
        }
        invalidate()
        message = nil
        schedule()
    }

    /// Waiting and running drafts carry on.
    func dismissNotice() {
        defaults.removeObject(forKey: Self.cutShortKey)
        notice = nil
    }

    private var enabled: Bool { defaults.bool(forKey: Self.enabledKey) }
    private var language: String {
        defaults.string(forKey: Self.languageKey) ?? Self.preferredLanguage()
    }

    private func invalidate() {
        generation = UUID()
        scheduled = false
        cancelRecognition()
        active = nil
        activeLanguage = nil
        workingClipID = nil
        remember()
    }

    /// Keep unfinished work, and note which clip is being read in case the app is ended.
    private func remember() {
        let started = active?.url.lastPathComponent
        defaults.set([started].compactMap { $0 } + pending, forKey: Self.pendingKey)
        defaults.set(started, forKey: Self.startedKey)
    }

    private func pause() {
        if let name = active?.url.lastPathComponent, !pending.contains(name) { pending.insert(name, at: 0) }
        invalidate()
        message = nil
    }

    private func schedule() {
        guard enabled, visible, !recording, available(), active == nil, !scheduled,
              !pending.isEmpty, Self.languages.contains(language) else { return }
        scheduled = true
        let token = generation
        Task { @MainActor [weak self] in
            await Task.yield()
            guard let self, self.generation == token else { return }
            self.scheduled = false
            self.startNext()
        }
    }

    private func startNext() {
        guard enabled, visible, !recording, available(), active == nil,
              Self.languages.contains(language) else { return }
        defer { remember() }
        while !pending.isEmpty {
            let name = pending.removeFirst()
            do {
                guard let clip = try list().first(where: { $0.url.lastPathComponent == name }),
                      clip.transcript.isEmpty, clip.metadataWarning == nil,
                      !clip.interrupted, clip.duration > 0, clip.duration <= 3_600 else { continue }
                active = clip
                activeLanguage = language
                workingClipID = clip.id
                message = "Making a local draft…"
                let token = UUID()
                generation = token
                recognize(clip.url, language) { [weak self] result in
                    self?.complete(result, clip: clip, token: token)
                }
                return
            } catch {
                message = "The automatic draft could not start. Your recording is saved."
            }
        }
    }

    private func complete(_ result: Result<String, Error>, clip: Clip, token: UUID) {
        guard generation == token, active?.id == clip.id else { return }
        active = nil
        activeLanguage = nil
        workingClipID = nil
        remember()
        defer { schedule() }
        guard enabled, visible, !recording else { return }
        switch result {
        case .success(let text):
            let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !trimmed.isEmpty, text.utf8.count <= 1_000_000 else {
                message = "No usable automatic draft was returned. Your recording is saved."
                return
            }
            do {
                if try save(clip, text) {
                    revision += 1
                    message = "Draft saved. Check names and important details against the audio."
                } else {
                    message = "Your existing draft was kept."
                }
            } catch {
                message = "The automatic draft could not be saved. Your recording and existing edits are kept."
            }
        case .failure:
            message = "The automatic draft could not finish. Try a draft from the saved recording."
        }
    }
}
