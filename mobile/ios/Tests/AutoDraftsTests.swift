import Foundation

@MainActor
final class DraftHarness {
    let root: URL
    let defaults: UserDefaults
    let suite = "TalkiesAutoDraftTests.\(UUID().uuidString)"
    var available = true
    var callbacks: [AutoDrafts.Completion] = []
    var languages: [String] = []
    var cancellations = 0
    var lastSavedURL: URL?
    var queue: AutoDrafts!

    init(enabled: Bool = true) throws {
        root = FileManager.default.temporaryDirectory.appendingPathComponent(suite)
        defaults = UserDefaults(suiteName: suite)!
        try Library.useDirectoryForTests(root)
        if enabled { defaults.set(true, forKey: AutoDrafts.enabledKey) }
        defaults.set("en", forKey: AutoDrafts.languageKey)
        relaunch()
    }

    /// A new process starts with only what the last one saved.
    func relaunch() {
        queue = AutoDrafts(defaults: defaults, available: { [weak self] in self?.available == true },
                           recognize: { [weak self] _, language, completion in
                               self?.languages.append(language)
                               self?.callbacks.append(completion)
                           }, cancelRecognition: { [weak self] in self?.cancellations += 1 })
    }

    func clip(interrupted: Bool = false) throws -> Clip {
        let url = try Library.begin()
        var wave = Data("RIFF".utf8)
        func append(_ value: UInt32, _ width: Int) {
            wave.append(contentsOf: (0..<width).map { UInt8(truncatingIfNeeded: value >> (8 * $0)) })
        }
        append(36 + 32_000, 4)
        wave.append(Data("WAVEfmt ".utf8)); append(16, 4); append(1, 2); append(1, 2)
        append(16_000, 4); append(32_000, 4); append(2, 2); append(16, 2)
        wave.append(Data("data".utf8)); append(32_000, 4)
        wave.append(Data(repeating: 0, count: 32_000))
        try wave.write(to: url)
        let saved = try Library.finish(url, interrupted: interrupted)
        lastSavedURL = saved
        guard let result = try Library.list().first(where: { $0.url.resolvingSymlinksInPath() == saved.resolvingSymlinksInPath() }) else {
            throw NSError(domain: "AutoDraftsTests", code: 2,
                          userInfo: [NSLocalizedDescriptionKey: "Saved fixture missing \(saved.path). Actual \(try Library.list().map { $0.url.path })"])
        }
        return result
    }

    func text(_ clip: Clip) throws -> String? { try Library.list().first { $0.id == clip.id }?.transcript }
    func clean() {
        queue.cancel()
        defaults.removePersistentDomain(forName: suite)
        try? FileManager.default.removeItem(at: root)
    }
}

@main
@MainActor
struct AutoDraftsTests {
    static var checks = 0
    static func check(_ condition: @autoclosure () throws -> Bool, _ message: String) throws {
        guard try condition() else { throw NSError(domain: "AutoDraftsTests", code: 1,
                                                   userInfo: [NSLocalizedDescriptionKey: message]) }
        checks += 1
    }
    static func drain() async {
        for _ in 0..<12 { await Task.yield() }
        try? await Task.sleep(nanoseconds: 2_000_000)
    }

    static func main() async throws {
        try check(AutoDrafts.preferredLanguage(locale: Locale(identifier: "uk_UA")) == "uk", "Supported locale")
        try check(AutoDrafts.preferredLanguage(locale: Locale(identifier: "de_DE")) == "en", "Supported default")
        do { try TinyASRMemory.check(available: 200 * 1_024 * 1_024); try check(false, "Stop before iOS ends the app") }
        catch is TinyASRFailure { checks += 1 }
        try TinyASRMemory.check(available: 900 * 1_024 * 1_024)
        try TinyASRMemory.check(available: nil)
        do {
            let h = try DraftHarness(enabled: false); defer { h.clean() }
            let clip = try h.clip()
            h.queue.configure(visible: true, recording: false); h.queue.enqueue(clip.url); await drain()
            try check(h.callbacks.isEmpty, "Automatic inference defaults off")
        }
        do {
            let h = try DraftHarness(); defer { h.clean() }
            let clip = try h.clip()
            h.queue.enqueue(h.lastSavedURL!); await drain()
            try check(h.callbacks.isEmpty, "No inference before visible")
            h.queue.configure(visible: true, recording: false)
            try check(h.callbacks.isEmpty, "Recognition starts asynchronously")
            await drain()
            try check(h.callbacks.count == 1 && h.queue.workingClipID == clip.id, "One visible job")
            h.queue.enqueue(clip.url); await drain()
            try check(h.callbacks.count == 1, "Duplicate enqueue ignored")
            let original = try Data(contentsOf: clip.url)
            h.callbacks[0](.success("Backup is due Thursday."))
            try check(try h.text(clip) == "Backup is due Thursday.", "Result saved")
            try check(h.queue.revision == 1 && h.queue.workingClipID == nil, "Saved revision published")
            try check(try Data(contentsOf: clip.url) == original, "Audio unchanged")
        }
        do {
            let h = try DraftHarness(); defer { h.clean() }
            let clip = try h.clip()
            h.queue.configure(visible: true, recording: false); h.queue.enqueue(clip.url); await drain()
            h.queue.configure(visible: false, recording: false)
            h.callbacks[0](.success("Stale background result"))
            try check(try h.text(clip) == "", "Background result rejected")
            try check(h.queue.workingClipID == nil && h.cancellations > 0, "Background releases engine")
            h.queue.configure(visible: true, recording: false); await drain()
            try check(h.callbacks.count == 2, "Foreground resumes")
            h.callbacks[1](.success("Current result"))
            try check(try h.text(clip) == "Current result", "Resumed result saved")
        }
        do {
            let h = try DraftHarness(); defer { h.clean() }
            let clip = try h.clip()
            h.queue.configure(visible: true, recording: false); h.queue.enqueue(clip.url); await drain()
            h.queue.recordingWillStart(); h.callbacks[0](.success("Stale recording result"))
            try check(try h.text(clip) == "" && h.queue.workingClipID == nil, "New recording cancels inference")
            h.queue.enqueue(clip.url); await drain()
            try check(h.callbacks.count == 1, "No inference while recording")
            h.queue.configure(visible: true, recording: false); await drain()
            try check(h.callbacks.count == 2, "Stopped or failed recorder allows resume")
        }
        do {
            let h = try DraftHarness(); defer { h.clean() }
            let clip = try h.clip()
            h.queue.configure(visible: true, recording: false); h.queue.enqueue(clip.url); await drain()
            try Library.saveTranscript(clip, text: "My correction")
            h.callbacks[0](.success("Automatic candidate"))
            try check(try h.text(clip) == "My correction", "Concurrent correction kept")
            try check(h.queue.revision == 0, "Skipped save has no revision")
        }
        do {
            let h = try DraftHarness(); defer { h.clean() }
            let clip = try h.clip()
            h.queue.configure(visible: true, recording: false); h.queue.enqueue(clip.url); await drain()
            try Library.saveTranscript(clip, text: "")
            h.callbacks[0](.success("Automatic candidate"))
            try check(try h.text(clip) == "", "Deliberately cleared transcript remains empty")
            try check(h.queue.revision == 0, "Cleared transcript is considered edited")
        }
        do {
            let h = try DraftHarness(); defer { h.clean() }
            let clip = try h.clip()
            h.queue.configure(visible: true, recording: false); h.queue.enqueue(clip.url); await drain()
            h.defaults.set("uk", forKey: AutoDrafts.languageKey)
            h.queue.configure(visible: true, recording: false)
            h.callbacks[0](.success("Wrong language candidate")); await drain()
            try check(h.languages == ["en", "uk"], "Language change cancels and restarts")
            try check(try h.text(clip) == "", "Old language result rejected")
            h.callbacks[1](.success("Current language candidate"))
            try check(try h.text(clip) == "Current language candidate", "New language result accepted")
        }
        do {
            let h = try DraftHarness(); defer { h.clean() }
            let clip = try h.clip()
            h.queue.configure(visible: true, recording: false); h.queue.enqueue(clip.url); await drain()
            try Library.delete(clip); h.callbacks[0](.success("Deleted candidate"))
            try check(try h.text(clip) == nil, "Deleted clip stays deleted")
            try check(!FileManager.default.fileExists(atPath: clip.url.deletingPathExtension().appendingPathExtension("json").path), "Deleted metadata stays deleted")
        }
        do {
            let h = try DraftHarness(); defer { h.clean() }
            let clip = try h.clip()
            h.queue.configure(visible: true, recording: false); h.queue.enqueue(clip.url); await drain()
            try Library.rename(clip, title: "Edited title"); h.callbacks[0](.success("Draft"))
            try check(try Library.list().first?.title == "Edited title", "Title preserved")
        }
        do {
            let h = try DraftHarness(); defer { h.clean() }
            let clip = try h.clip()
            h.queue.enqueue(clip.url); h.queue.cancel(clipID: clip.id)
            h.queue.configure(visible: true, recording: false); await drain()
            try check(h.callbacks.isEmpty, "Opening editor cancels queued work")
            h.queue.enqueue(clip.url); await drain(); h.queue.cancel(clipID: clip.id)
            h.callbacks[0](.success("Cancelled candidate"))
            try check(try h.text(clip) == "", "Opening editor cancels active result")
        }
        do {
            let h = try DraftHarness(); defer { h.clean() }
            let clip = try h.clip()
            h.queue.configure(visible: true, recording: false); h.queue.enqueue(clip.url); await drain()
            h.defaults.set(false, forKey: AutoDrafts.enabledKey)
            h.queue.configure(visible: true, recording: false); h.callbacks[0](.success("Disabled result"))
            h.defaults.set(true, forKey: AutoDrafts.enabledKey)
            h.queue.configure(visible: true, recording: false); await drain()
            try check(try h.text(clip) == "" && h.callbacks.count == 1, "Disable clears queue and stale results")
        }
        try await pausesAndRestarts()
        try await exclusionsAndQueue()
        print("AutoDraftsTests passed \(checks) checks")
    }

    static func pausesAndRestarts() async throws {
        do {
            let h = try DraftHarness(); defer { h.clean() }
            let clip = try h.clip()
            func scene(background: Bool) async {
                h.queue.configure(visible: AutoDrafts.visible(recorder: true, inBackground: background), recording: false)
                await drain()
            }
            await scene(background: false); h.queue.enqueue(clip.url); await drain()
            await scene(background: false)
            try check(h.callbacks.count == 1, "Control Center keeps the running draft")
            await scene(background: true); await scene(background: false)
            try check(h.callbacks.count == 2, "Leaving the app restarts the draft")
            try check(!AutoDrafts.visible(recorder: false, inBackground: false), "Another screen pauses drafts")
        }
        do {
            let h = try DraftHarness(); defer { h.clean() }
            let clip = try h.clip()
            h.queue.configure(visible: true, recording: false); h.queue.enqueue(clip.url); await drain()
            h.queue.recordingWillStart(); h.queue.recordingDidNotStart(); await drain()
            try check(h.callbacks.count == 2, "Failed start resumes drafts without a screen update")
            h.queue.configure(visible: false, recording: false)
            h.queue.recordingWillStart(); h.queue.recordingDidNotStart(); await drain()
            try check(h.callbacks.count == 2, "Failed start off screen does not draft")
        }
        do {
            let h = try DraftHarness(); defer { h.clean() }
            let first = try h.clip(); let second = try h.clip()
            h.queue.configure(visible: true, recording: false)
            h.queue.enqueue(first.url); h.queue.enqueue(second.url); await drain()
            h.queue.configure(visible: false, recording: false)
            h.relaunch(); h.queue.configure(visible: true, recording: false); await drain()
            try check(h.callbacks.count == 2 && h.queue.workingClipID == first.id, "A closed app resumes its queue in order")
            h.callbacks[1](.success("First")); await drain()
            try check(h.queue.workingClipID == second.id, "Every waiting clip is kept")
            let waiting = try h.clip(); h.queue.enqueue(waiting.url)
            h.relaunch(); h.relaunch()
            h.queue.configure(visible: false, recording: false)
            h.queue.configure(visible: true, recording: false); await drain()
            try check(h.callbacks.count == 4 && h.queue.workingClipID == waiting.id,
                      "A draft that ended the app is not retried at each launch")
            try check(h.queue.notice?.isEmpty == false, "Explain a draft that ended the app while the next one runs")
            h.queue.dismissNotice()
            try check(h.queue.notice == nil && h.queue.workingClipID == waiting.id, "Dismissing it keeps the running draft")
            h.queue.cancel(clipID: waiting.id)
            h.queue.enqueue(second.url); await drain(); h.callbacks[4](.success("Second")); await drain()
            h.relaunch(); h.queue.configure(visible: true, recording: false); await drain()
            try check(h.callbacks.count == 5 && h.queue.message == nil && h.queue.notice == nil, "Finished work is not repeated")
            let third = try h.clip()
            h.queue.configure(visible: false, recording: false); h.queue.enqueue(third.url)
            h.queue.cancel(clipID: third.id)
            h.relaunch(); h.queue.configure(visible: true, recording: false); await drain()
            try check(h.callbacks.count == 5, "A cancelled clip stays cancelled after a restart")
        }
    }

    static func exclusionsAndQueue() async throws {
        do {
            let h = try DraftHarness(); defer { h.clean() }
            let old = try h.clip(); try Library.saveTranscript(old, text: "Saved")
            let interrupted = try h.clip(interrupted: true)
            h.queue.configure(visible: true, recording: false)
            h.queue.enqueue(old.url); h.queue.enqueue(interrupted.url); await drain()
            try check(h.callbacks.isEmpty, "Existing drafts and interruptions require manual review")
            let fresh = try h.clip()
            h.available = false; h.queue.enqueue(fresh.url); await drain()
            try check(h.callbacks.isEmpty, "Unavailable model skipped")
            h.available = true; h.defaults.set("fr", forKey: AutoDrafts.languageKey)
            h.queue.enqueue(fresh.url); await drain()
            try check(h.callbacks.isEmpty, "Unsupported language skipped")
            h.defaults.set("ru", forKey: AutoDrafts.languageKey)
            h.queue.enqueue(fresh.url); await drain()
            try check(h.languages == ["ru"], "Selected language used")
            h.callbacks[0](.success("  \n"))
            try check(try h.text(fresh) == "", "Empty result rejected")
        }
        do {
            let h = try DraftHarness(); defer { h.clean() }
            let first = try h.clip(); let second = try h.clip()
            h.queue.configure(visible: true, recording: false)
            h.queue.enqueue(first.url); h.queue.enqueue(second.url); await drain()
            try check(h.callbacks.count == 1, "Only one engine job")
            h.callbacks[0](.failure(NSError(domain: "Expected", code: 1))); await drain()
            try check(h.callbacks.count == 2, "Queue continues after failure")
            h.callbacks[1](.success("Second clip"))
            try check(try h.text(first) == "" && h.text(second) == "Second clip", "Failed first job preserves second")
        }
        do {
            let h = try DraftHarness(); defer { h.clean() }
            let clip = try h.clip()
            h.queue.configure(visible: true, recording: false); h.queue.enqueue(clip.url)
            h.queue.cancel(); await drain()
            try check(h.callbacks.isEmpty, "Cancellation before start")
            h.queue.enqueue(clip.url); await drain()
            h.callbacks[0](.success(String(repeating: "x", count: 1_000_001)))
            try check(try h.text(clip) == "", "Oversized result rejected")
        }
    }
}
