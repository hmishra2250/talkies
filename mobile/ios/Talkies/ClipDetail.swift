import AVFoundation
import Speech
import SwiftUI
import UIKit

@MainActor
struct ClipDetail: View {
    let clip: Clip
    @StateObject private var model: ClipDetailModel
    @ObservedObject private var capture = Capture.shared
    @Environment(\.dismiss) private var dismiss
    @State private var showingRename = false
    @State private var showingDelete = false
    @State private var showingReplace = false
    @State private var showingLeave = false
    @State private var proposedTitle = ""
    @State private var copied = false
    @State private var pendingEngine: TranscriptionEngine?

    init(clip: Clip) {
        self.clip = clip
        _model = StateObject(wrappedValue: ClipDetailModel(clip: clip))
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 24) {
                VStack(alignment: .leading, spacing: 8) {
                    Text(model.title).font(.largeTitle.bold()).textSelection(.enabled)
                    Text(clip.date, format: .dateTime.month(.abbreviated).day().year().hour().minute().timeZone())
                        .font(.subheadline).foregroundStyle(.secondary)
                    Label("Stored on this iPhone", systemImage: "lock.shield")
                        .font(.footnote).foregroundStyle(.secondary)
                }
                if clip.interrupted {
                    Label("Recording was interrupted. Listen to check where it ended.", systemImage: "exclamationmark.triangle")
                        .font(.subheadline).foregroundStyle(.orange)
                }
                if let warning = clip.metadataWarning {
                    Label(warning, systemImage: "exclamationmark.triangle")
                        .font(.subheadline)
                }
                playback
                transfer
                if clip.metadataWarning == nil { transcript }
                if let message = model.message {
                    VStack(alignment: .leading, spacing: 10) {
                        Text(message).font(.subheadline).accessibilityAddTraits(.updatesFrequently)
                        if model.needsSpeechSettings {
                            Button("Open speech access settings") {
                                if let url = URL(string: UIApplication.openSettingsURLString) {
                                    UIApplication.shared.open(url)
                                }
                            }
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding().background(.quaternary, in: RoundedRectangle(cornerRadius: 16))
                }
            }
            .padding(24)
            .frame(maxWidth: 680)
            .frame(maxWidth: .infinity)
        }
        .background(Color(uiColor: .systemGroupedBackground))
        .navigationTitle("Recording")
        .navigationBarTitleDisplayMode(.inline)
        .navigationBarBackButtonHidden(true)
        .tint(Color(red: 0.06, green: 0.48, blue: 0.50))
        .toolbar {
            ToolbarItem(placement: .topBarLeading) {
                Button("Recordings", systemImage: "chevron.left") {
                    model.cancelTranscription()
                    if model.hasUnsavedText { showingLeave = true } else { dismiss() }
                }
            }
            ToolbarItem(placement: .topBarTrailing) {
                Menu {
                    Button("Rename", systemImage: "pencil") {
                        proposedTitle = model.title
                        showingRename = true
                    }
                    .disabled(clip.metadataWarning != nil)
                    Button("Delete recording", systemImage: "trash", role: .destructive) {
                        showingDelete = true
                    }
                } label: {
                    Image(systemName: "ellipsis.circle").accessibilityLabel("Recording actions")
                }
            }
        }
        .alert("Rename recording", isPresented: $showingRename) {
            TextField("Title", text: $proposedTitle)
            Button("Cancel", role: .cancel) {}
            Button("Save") { model.rename(to: proposedTitle) }
        }
        .confirmationDialog("Delete this recording?", isPresented: $showingDelete, titleVisibility: .visible) {
            Button("Delete recording", role: .destructive) {
                if model.delete() { dismiss() }
            }
        } message: {
            Text("This removes this iPhone's audio and transcript. Copies you exported remain where you sent them.")
        }
        .confirmationDialog("Save transcript changes?", isPresented: $showingLeave, titleVisibility: .visible) {
            Button("Save and return") { if model.saveText() { dismiss() } }
            Button("Discard changes", role: .destructive) { dismiss() }
            Button("Keep editing", role: .cancel) {}
        }
        .alert("Create a replacement draft?", isPresented: $showingReplace) {
            Button("Cancel", role: .cancel) {}
            Button("Create draft") {
                let engine = pendingEngine ?? model.selectedEngine
                Task { await model.transcribe(using: engine) }
            }
        } message: {
            Text(model.hasUnsavedText
                 ? "The new result appears above your previous draft. You can restore your current edits until you save or leave this screen. Your saved transcript and audio stay unchanged until you save."
                 : "Review the new draft before saving it over your transcript. Your saved transcript and audio stay unchanged until you save the new draft.")
        }
        .onReceive(NotificationCenter.default.publisher(for: Notification.Name("TalkiesWillRecord"))) { _ in
            model.stopPlayback()
            model.cancelTranscription()
        }
        .onReceive(NotificationCenter.default.publisher(for: AVAudioSession.interruptionNotification)) { _ in
            model.stopPlayback()
        }
        .safeAreaInset(edge: .bottom) {
            if capture.recording {
                ViewThatFits(in: .horizontal) {
                    HStack(spacing: 16) {
                        recordingStatus
                        Spacer(minLength: 8)
                        stopButton
                    }
                    VStack(spacing: 10) {
                        recordingStatus
                        stopButton
                    }
                }
                .padding().background(.regularMaterial)
            }
        }
        .onAppear { AutoDrafts.shared.cancel(clipID: clip.id) }
        .onChange(of: model.text) { _, _ in copied = false }
        .onReceive(NotificationCenter.default.publisher(for: AVAudioSession.routeChangeNotification)) { notification in
            let raw = (notification.userInfo?[AVAudioSessionRouteChangeReasonKey] as? NSNumber)?.uintValue
            if raw == AVAudioSession.RouteChangeReason.oldDeviceUnavailable.rawValue {
                model.stopPlayback()
            }
        }
        .onDisappear { model.leave() }
    }

    private var recordingStatus: some View {
        Label(model.clock(capture.elapsed), systemImage: "record.circle.fill")
            .font(.subheadline.bold().monospacedDigit())
            .foregroundStyle(.red)
            .accessibilityLabel("Recording, " + model.clock(capture.elapsed))
    }

    private var stopButton: some View {
        Button("Stop and save", systemImage: "stop.fill") { capture.stop() }
            .buttonStyle(.borderedProminent)
    }

    private var playback: some View {
        VStack(spacing: 16) {
            HStack(spacing: 16) {
                Button { model.togglePlayback() } label: {
                    Image(systemName: model.playing ? "pause.fill" : "play.fill")
                        .font(.title2).frame(width: 56, height: 56)
                        .background(Color.accentColor.opacity(0.14), in: Circle())
                }
                .buttonStyle(.plain)
                .accessibilityLabel(model.playing ? "Pause recording" : "Play recording")
                .disabled(capture.recording || capture.busy)
                VStack(alignment: .leading, spacing: 5) {
                    Text(model.playing ? "Playing recording" : "Original audio").font(.headline)
                    Text(model.clock(model.duration)).font(.subheadline.monospacedDigit()).foregroundStyle(.secondary)
                }
                Spacer(minLength: 0)
            }
            Slider(value: $model.position, in: 0...max(model.duration, 0.1)) { editing in
                if editing { model.beginSeeking() } else { model.endSeeking() }
            }
            .accessibilityLabel("Playback position")
            .accessibilityValue(model.clock(model.position))
            .disabled(capture.recording || capture.busy || model.duration <= 0)
            HStack {
                Text(model.clock(model.position))
                Spacer()
                Text(model.clock(model.duration))
            }
            .font(.caption.monospacedDigit()).foregroundStyle(.secondary)
            if capture.recording || capture.busy {
                Text("Playback is paused while Talkies is recording.")
                    .font(.footnote).foregroundStyle(.secondary)
            }
        }
        .padding(20).background(Color(uiColor: .secondarySystemGroupedBackground), in: RoundedRectangle(cornerRadius: 20))
    }

    private var transfer: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Continue on your desktop").font(.headline)
            Text("Share the audio with AirDrop or save it to a folder your computer can access. In Talkies Desktop, import it from that folder to get a full transcript and meeting notes.")
                .font(.subheadline).foregroundStyle(.secondary)
            ShareLink(item: clip.url, preview: SharePreview(model.title)) {
                Label("Share audio", systemImage: "square.and.arrow.up")
                    .frame(maxWidth: .infinity).padding(.vertical, 6)
            }
            .buttonStyle(.borderedProminent)
            Text("Sharing sends a copy. Keep this recording until you can open it at the destination.")
                .font(.footnote).foregroundStyle(.secondary)
        }
        .padding(20).background(Color(uiColor: .secondarySystemGroupedBackground), in: RoundedRectangle(cornerRadius: 20))
    }

    private var transcript: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack(alignment: .firstTextBaseline) {
                Text("Transcript").font(.title2.bold())
                Spacer()
                if model.transcribing {
                    ProgressView().accessibilityLabel("Transcribing on this iPhone")
                } else if model.hasUnsavedText {
                    Text("Unsaved draft").font(.caption).foregroundStyle(.secondary)
                }
            }
            Picker("Transcription", selection: $model.selectedEngine) {
                ForEach(TranscriptionEngine.available, id: \.self) { engine in
                    Text(engine.title).tag(engine)
                }
            }
            .pickerStyle(.menu)
            .disabled(model.transcribing || capture.recording || capture.busy)
            if model.selectedEngine == .tiny {
                Picker("Recording language", selection: $model.tinyLanguage) {
                    Text("English").tag("en")
                    Text("Russian").tag("ru")
                    Text("Ukrainian").tag("uk")
                }
                .pickerStyle(.menu)
                .disabled(model.transcribing || capture.recording || capture.busy)
            }
            Text(model.selectedEngine.explanation)
                .font(.footnote).foregroundStyle(.secondary)
            if !model.text.isEmpty || model.hasSavedText {
                TextEditor(text: $model.text)
                    .frame(minHeight: 220)
                    .scrollContentBackground(.hidden)
                    .padding(12)
                    .background(Color(uiColor: .secondarySystemGroupedBackground), in: RoundedRectangle(cornerRadius: 14))
                    .accessibilityLabel("Transcript text")
                    .disabled(model.transcribing)
                ViewThatFits(in: .horizontal) {
                    HStack { transcriptActions }
                    VStack(alignment: .leading) { transcriptActions }
                }
            }
            if let previousDraft = model.previousDraft {
                DisclosureGroup("Previous draft") {
                    VStack(alignment: .leading, spacing: 12) {
                        ScrollView {
                            Text(previousDraft.isEmpty ? "This draft was empty." : previousDraft)
                                .textSelection(.enabled)
                                .frame(maxWidth: .infinity, alignment: .leading)
                        }
                        .frame(maxHeight: 220)
                        Button("Restore previous draft", systemImage: "arrow.uturn.backward") {
                            model.restorePreviousDraft()
                        }
                        .disabled(model.transcribing || previousDraft == model.text)
                        Text("Choose Restore to use this version. The other version stays here until you save or leave.")
                            .font(.footnote).foregroundStyle(.secondary)
                    }
                    .padding(.top, 12)
                }
                .font(.subheadline)
            }
            if model.transcribing {
                Button("Cancel transcription", role: .cancel) { model.cancelTranscription() }
            } else {
                Button {
                    requestDraft(using: model.selectedEngine)
                } label: {
                    Label(model.text.isEmpty ? model.selectedEngine.actionTitle : "Create another draft", systemImage: "text.bubble")
                }
                .buttonStyle(.bordered)
                .disabled(capture.recording || capture.busy)
                if model.canRefineWithNano {
                    Button("Refine with Nano", systemImage: "wand.and.stars") {
                        requestDraft(using: .nano)
                    }
                    .buttonStyle(.bordered)
                    .disabled(capture.recording || capture.busy)
                    Text("Create another English draft from the original audio, then compare it before saving.")
                        .font(.footnote).foregroundStyle(.secondary)
                }
            }
        }
    }

    private func requestDraft(using engine: TranscriptionEngine) {
        pendingEngine = engine
        if !model.text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || model.hasUnsavedText {
            showingReplace = true
        } else {
            Task { await model.transcribe(using: engine) }
        }
    }

    @ViewBuilder
    private var transcriptActions: some View {
        Button("Save changes", systemImage: "checkmark") { model.saveText() }
            .disabled((!model.hasUnsavedText && model.previousDraft == nil) || model.transcribing)
        Button(copied ? "Copied" : "Copy text", systemImage: copied ? "checkmark" : "doc.on.doc") {
            UIPasteboard.general.setItems([["public.utf8-plain-text": model.text]], options: [.localOnly: true])
            copied = true
        }
        ShareLink(item: model.text) { Label("Share text", systemImage: "square.and.arrow.up") }
    }
}

private enum TranscriptionEngine: String, CaseIterable {
    case tiny, nano, apple

    @MainActor static var available: [Self] {
        allCases.filter {
            switch $0 {
            case .tiny: return TinyASR.available
            case .nano: return Nano.available
            case .apple: return true
            }
        }
    }

    var title: String {
        switch self {
        case .tiny: return "TinyASR · Quick draft"
        case .nano: return "Cohere Nano · Higher accuracy"
        case .apple: return "Apple · Device language"
        }
    }

    var actionTitle: String {
        switch self {
        case .tiny: return "Make a quick draft"
        case .nano: return "Transcribe with Nano"
        case .apple: return "Transcribe with Apple"
        }
    }

    @MainActor var explanation: String {
        switch self {
        case .tiny:
            return "TinyASR makes a lightweight draft on this iPhone. Choose the language spoken in the recording. Check names, numbers and decisions against the audio."
        case .nano:
            return "Cohere Nano runs on this iPhone and detects 14 supported languages, including English. "
                + (TinyASR.available
                   ? "Choose TinyASR for Russian or Ukrainian. "
                   : "Russian and Ukrainian are unsupported. Use Apple where available or export to Talkies Desktop. ")
                + "Check important details against the audio."
        case .apple:
            return "Apple uses this iPhone's language setting and requires Speech Recognition access. On-device availability varies. Longer recordings can stop early. Check the ending before saving."
        }
    }
}

@MainActor
private final class ClipDetailModel: NSObject, ObservableObject, AVAudioPlayerDelegate {
    @Published var title: String
    @Published var text: String
    @Published var position: TimeInterval = 0
    @Published private(set) var duration: TimeInterval
    @Published private(set) var playing = false
    @Published private(set) var transcribing = false
    @Published private(set) var message: String?
    @Published private(set) var needsSpeechSettings = false
    @Published var selectedEngine: TranscriptionEngine
    @Published var tinyLanguage: String
    @Published private(set) var previousDraft: String?
    private let clip: Clip
    private var savedText: String
    private var player: AVAudioPlayer?
    private var ticker: Timer?
    private var resumeAfterSeek = false
    private var task: SFSpeechRecognitionTask?
    private var recognizer: SFSpeechRecognizer?
    private var operation = UUID()
    private var timeout: Task<Void, Never>?
    private var nano: Nano?
    private var tiny: TinyASR?
    private var receivedSpeech = false
    private var capturedPreviousDraft = false

    var hasUnsavedText: Bool { text != savedText }
    var hasSavedText: Bool { !savedText.isEmpty }
    var canRefineWithNano: Bool {
        selectedEngine == .tiny && tinyLanguage == "en" && Nano.available
            && !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    init(clip: Clip) {
        self.clip = clip
        title = clip.title
        text = clip.transcript
        savedText = clip.transcript
        duration = clip.duration
        let language = Locale.current.language.languageCode?.identifier ?? "en"
        tinyLanguage = ["en", "ru", "uk"].contains(language) ? language : "en"
        selectedEngine = TinyASR.available && ["en", "ru", "uk"].contains(language) ? .tiny : .apple
        super.init()
    }

    func clock(_ time: TimeInterval) -> String {
        let seconds = Int(max(0, time.isFinite ? time : 0))
        return seconds >= 3600
            ? String(format: "%d:%02d:%02d", seconds / 3600, (seconds / 60) % 60, seconds % 60)
            : String(format: "%d:%02d", seconds / 60, seconds % 60)
    }

    func togglePlayback() {
        guard !Capture.shared.recording, !Capture.shared.busy else { return }
        if playing { stopPlayback(); return }
        do {
            let session = AVAudioSession.sharedInstance()
            try session.setCategory(.playback, mode: .spokenAudio)
            try session.setActive(true)
            if player == nil {
                let audio = try AVAudioPlayer(contentsOf: clip.url)
                audio.delegate = self
                player = audio
                duration = audio.duration
            }
            guard let player else { return }
            player.currentTime = position >= duration ? 0 : position
            guard player.play() else { throw DetailError.playback }
            playing = true
            ticker?.invalidate()
            ticker = Timer.scheduledTimer(withTimeInterval: 0.2, repeats: true) { [weak self] _ in
                Task { @MainActor [weak self] in
                    guard let self, self.playing else { return }
                    self.position = self.player?.currentTime ?? 0
                }
            }
        } catch {
            stopPlayback()
            message = "Couldn't play this recording. \(error.localizedDescription) You can still try sharing the audio."
        }
    }

    func stopPlayback() {
        player?.pause()
        ticker?.invalidate()
        ticker = nil
        playing = false
        if !Capture.shared.recording && !Capture.shared.busy {
            try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
        }
    }

    func beginSeeking() {
        resumeAfterSeek = playing
        stopPlayback()
    }

    func endSeeking() {
        player?.currentTime = position
        if resumeAfterSeek { togglePlayback() }
        resumeAfterSeek = false
    }

    nonisolated func audioPlayerDidFinishPlaying(_ player: AVAudioPlayer, successfully flag: Bool) {
        Task { @MainActor [weak self] in
            guard let self else { return }
            self.stopPlayback()
            self.position = flag ? self.duration : (self.player?.currentTime ?? 0)
            if !flag { self.message = "Playback stopped before the recording ended. Your audio is still saved." }
        }
    }

    func rename(to proposed: String) {
        let title = proposed.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !title.isEmpty else { message = "Give this recording a title before saving."; return }
        do {
            try Library.rename(clip, title: title)
            self.title = title
        } catch { message = "Couldn't save the title. \(error.localizedDescription)" }
    }

    @discardableResult
    func saveText() -> Bool {
        do {
            try Library.saveTranscript(clip, text: text)
            savedText = text
            previousDraft = nil
            message = "Transcript saved on this iPhone. Check names, numbers and decisions against the audio."
            return true
        } catch {
            message = "Couldn't save the transcript. Your edits are still here. \(error.localizedDescription)"
            return false
        }
    }

    func restorePreviousDraft() {
        guard !transcribing, let previousDraft else { return }
        self.previousDraft = text
        text = previousDraft
        message = "Previous draft restored. Review the text, then choose Save changes to keep it."
    }

    func delete() -> Bool {
        stopPlayback()
        cancelTranscription()
        do { try Library.delete(clip); return true }
        catch { message = "Couldn't delete this recording. \(error.localizedDescription)"; return false }
    }

    func transcribe(using engine: TranscriptionEngine) async {
        guard !transcribing, !Capture.shared.recording, !Capture.shared.busy else { return }
        guard TranscriptionEngine.available.contains(engine) else {
            message = "This transcription option is unavailable in this build. Choose another option."
            return
        }
        selectedEngine = engine
        stopPlayback()
        message = nil
        needsSpeechSettings = false
        let token = UUID()
        operation = token
        transcribing = true
        receivedSpeech = false
        capturedPreviousDraft = false
        if engine == .tiny {
            transcribeWithTiny(token: token)
            return
        }
        if engine == .nano {
            transcribeWithNano(token: token)
            return
        }
        let authorization = await withCheckedContinuation { continuation in
            SFSpeechRecognizer.requestAuthorization { status in continuation.resume(returning: status) }
        }
        guard operation == token, transcribing else { return }
        guard authorization == .authorized else {
            transcribing = false
            needsSpeechSettings = authorization == .denied
            message = authorization == .restricted
                ? "Speech recognition is restricted on this iPhone. Share the audio with Talkies Desktop to transcribe it there."
                : "Allow Speech Recognition in Settings to make an on-device draft. You can also share the audio with Talkies Desktop."
            return
        }
        guard !Capture.shared.recording, !Capture.shared.busy else {
            transcribing = false
            message = "Finish recording before transcribing this clip."
            return
        }
        guard let speech = SFSpeechRecognizer(locale: .current), speech.supportsOnDeviceRecognition else {
            transcribing = false
            message = "On-device recognition isn't available for this iPhone's current language. Share the audio with Talkies Desktop to transcribe it there."
            return
        }
        guard speech.isAvailable else {
            transcribing = false
            message = "On-device speech recognition isn't ready. Try again later or share the recording with Talkies Desktop."
            return
        }
        recognizer = speech
        let request = SFSpeechURLRecognitionRequest(url: clip.url)
        request.requiresOnDeviceRecognition = true
        request.shouldReportPartialResults = true
        request.taskHint = .dictation
        request.addsPunctuation = true
        task = speech.recognitionTask(with: request) { [weak self] result, error in
            Task { @MainActor [weak self] in
                guard let self, self.operation == token, self.transcribing else { return }
                if let result {
                    let recognized = result.bestTranscription.formattedString
                    if !recognized.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                        self.applyDraft(recognized)
                        self.receivedSpeech = true
                    }
                    if result.isFinal {
                        self.endTranscription()
                        if self.receivedSpeech {
                            if self.clip.duration > 60 {
                                // An Apple task can finish after only the first minute of a meeting.
                                self.message = "This draft may end early. Check the ending against the audio before saving. Your saved transcript is unchanged."
                            } else {
                                self.message = "Draft ready. Review it against the audio, then choose Save changes."
                            }
                        } else {
                            self.message = "No speech was recognized. Your audio and previous transcript are still available."
                        }
                        return
                    }
                }
                if let error {
                    self.endTranscription()
                    self.message = "Transcription stopped. \(error.localizedDescription)" + (self.receivedSpeech ? " The partial draft is shown. Save it if you want to keep it." : " Your audio and previous transcript are still available.")
                }
            }
        }
        timeout = Task { @MainActor [weak self] in
            do { try await Task.sleep(for: .seconds(90)) } catch { return }
            guard let self, self.operation == token, self.transcribing else { return }
            self.cancelTranscription()
            self.message = "On-device recognition timed out. Any partial draft is shown. Your recording is safe to share with Talkies Desktop."
        }
    }

    func cancelTranscription() {
        guard transcribing else { return }
        operation = UUID()
        task?.cancel()
        nano?.cancel()
        nano = nil
        tiny?.cancel()
        tiny = nil
        endTranscription()
        message = hasUnsavedText ? "Transcription cancelled. Your edits are still here. Save changes to keep them." : "Transcription cancelled. Your recording is saved."
    }

    private func transcribeWithNano(token: UUID) {
        let engine = Nano()
        nano = engine
        engine.transcribe(clip.url) { [weak self] result in
            guard let self, self.operation == token, self.transcribing else { return }
            self.endTranscription()
            self.nano = nil
            switch result {
            case .success(let recognized):
                guard !recognized.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
                    self.message = "No speech was recognized. Your audio and previous transcript are still available."
                    return
                }
                self.applyDraft(recognized)
                self.message = "Nano draft ready. Review it against the audio, then choose Save changes."
            case .failure(let error):
                self.message = "Nano couldn't finish. \(error.localizedDescription) Your audio and previous transcript are still available."
            }
        }
    }

    private func transcribeWithTiny(token: UUID) {
        let engine = TinyASR()
        tiny = engine
        engine.transcribe(clip.url, language: tinyLanguage) { [weak self] result in
            guard let self, self.operation == token, self.transcribing else { return }
            self.endTranscription()
            self.tiny = nil
            switch result {
            case .success(let recognized):
                guard !recognized.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
                    self.message = "No speech was recognized. Your audio and previous transcript are still available."
                    return
                }
                self.applyDraft(recognized)
                self.message = "Quick draft ready. Review it against the audio, then choose Save changes."
            case .failure(let error):
                self.message = "TinyASR couldn't finish. \(error.localizedDescription) Your audio and previous transcript are still available."
            }
        }
    }

    private func applyDraft(_ recognized: String) {
        guard recognized != text else { return }
        if !capturedPreviousDraft {
            previousDraft = text
            capturedPreviousDraft = true
        }
        text = recognized
    }

    private func endTranscription() {
        transcribing = false
        task = nil
        recognizer = nil
        timeout?.cancel()
        timeout = nil
    }

    func leave() {
        stopPlayback()
        cancelTranscription()
        previousDraft = nil
    }

    private enum DetailError: LocalizedError {
        case playback
        var errorDescription: String? { "The audio player couldn't start." }
    }
}
