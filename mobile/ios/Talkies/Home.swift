import SwiftUI
import UIKit

@MainActor
struct Home: View {
    @ObservedObject private var capture = Capture.shared
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.openURL) private var openURL
    @AppStorage("hasSeenRecordingIntroduction") private var hasSeenIntroduction = false
    @State private var clips: [Clip] = []
    @State private var unreadable: [UnreadableRecording] = []
    @State private var discarding: UnreadableRecording?
    @State private var search = ""
    @State private var libraryError: String?
    @State private var showingHelp = false
    @State private var showingControls = false
    @State private var recorderVisible = false
    @ObservedObject private var drafts = AutoDrafts.shared
    @AppStorage("autoDraftsEnabled") private var automaticDrafts = false
    @AppStorage("recordingRemoteEnabled") private var remoteEnabled = false
    @AppStorage("recordingRemoteShortcut") private var remoteKey = RecordingRemoteShortcut.chord.rawValue
    @State private var meter: [Float] = Array(repeating: 0, count: 32)
    @StateObject private var captions = LiveCaptions()
    @State private var previewLanguage = "en"

    private var accent: Color {
        colorScheme == .dark
            ? Color(red: 0.52, green: 0.81, blue: 0.82)
            : Color(red: 0.06, green: 0.36, blue: 0.38)
    }

    private var matches: [Clip] {
        let query = search.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !query.isEmpty else { return clips }
        return clips.filter {
            $0.title.localizedStandardContains(query)
                || $0.transcript.localizedStandardContains(query)
        }
    }

    var body: some View {
        NavigationStack {
            ScrollViewReader { reader in
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 24) {
                        if capture.recording {
                            recordingCard.id("active-recording")
                        } else if !hasSeenIntroduction {
                            introduction
                        }
                        if capture.permissionDenied {
                            microphoneAccess
                        }
                        if let message = capture.message, !message.isEmpty {
                            messageBanner(message)
                        }
                        if let notice = drafts.notice, !capture.recording && !capture.busy {
                            HStack(spacing: 12) {
                                Text(notice).font(.subheadline).foregroundStyle(.secondary)
                                Spacer(minLength: 0)
                                Button("Dismiss") { drafts.dismissNotice() }
                                    .frame(minHeight: 44)
                            }
                        }
                        if let message = drafts.message, !capture.recording && !capture.busy {
                            HStack(spacing: 12) {
                                if drafts.workingClipID != nil { ProgressView() }
                                Text(message).font(.subheadline).foregroundStyle(.secondary)
                                Spacer(minLength: 0)
                                Button(drafts.workingClipID == nil ? "Dismiss" : "Cancel") {
                                    drafts.cancel(clipID: drafts.workingClipID)
                                }
                                .frame(minHeight: 44)
                            }
                        }
                        if !unreadable.isEmpty && !capture.recording && !capture.busy && !capture.needsSaveRetry {
                            unfinished
                        }
                        library
                    }
                    .padding(.horizontal, 20)
                    .padding(.top, 12)
                    .padding(.bottom, 20)
                    .frame(maxWidth: 680)
                    .frame(maxWidth: .infinity)
                }
                .onChange(of: capture.recording) { _, active in
                    if active { reader.scrollTo("active-recording", anchor: .top) }
                }
            }
            .background(Color(uiColor: .systemGroupedBackground))
            .navigationTitle("Talkies")
            .toolbar {
                ToolbarItem(placement: .topBarLeading) {
                    Button { showingControls = true } label: {
                        Image(systemName: "slider.horizontal.3")
                    }
                    .accessibilityLabel("Recording controls")
                    .disabled(capture.busy || capture.recording)
                }
                ToolbarItem(placement: .topBarTrailing) {
                    Button {
                        showingHelp = true
                    } label: {
                        Image(systemName: "questionmark.circle")
                    }
                    .accessibilityLabel("Recording and desktop help")
                }
            }
            .searchable(text: $search, prompt: "Search titles and transcripts")
            .safeAreaInset(edge: .bottom, spacing: 0) {
                recordingControl
            }
            .sheet(isPresented: $showingControls) { RecordingSettings() }
            .sheet(isPresented: $showingHelp) {
                help
            }
            .recordingRemote(enabled: remoteEnabled && !showingControls && !showingHelp && recorderVisible,
                             shortcut: RecordingRemoteShortcut(rawValue: remoteKey) ?? .chord) {
                Task {
                    do { try await RecordingShortcutCoordinator.perform(.toggle) }
                    catch { capture.message = error.localizedDescription }
                }
            }
            .onAppear {
                recorderVisible = true
                updateDrafts()
                // The first phase can already be active, which is not a change.
                if scenePhase == .active && !capture.recording && !capture.busy { RecordingActivity.shared.stop() }
            }
            .onChange(of: automaticDrafts) { _, _ in updateDrafts() }
            .onChange(of: capture.busy) { _, _ in updateDrafts() }
            .onChange(of: drafts.revision) { _, _ in reload() }
            .onChange(of: drafts.workingClipID) { _, clip in
                // Auto-lock would stop the draft and start it again from the beginning.
                UIApplication.shared.isIdleTimerDisabled = clip != nil
            }
            .onReceive(NotificationCenter.default.publisher(for: .talkiesWatchLibraryChanged)) { change in
                reload()
                if let saved = change.object as? URL { drafts.enqueue(saved) }
            }
            .task {
                let deviceLanguage = Locale.current.language.languageCode?.identifier ?? "en"
                if ["en", "ru", "uk"].contains(deviceLanguage) { previewLanguage = deviceLanguage }
                reload()
            }
            .onChange(of: capture.revision) { _, _ in
                reload()
            }
            .onChange(of: scenePhase) { _, phase in
                updateDrafts()
                if phase == .active {
                    reload()
                    // The banner here now explains a stopped recording.
                    if !capture.recording { RecordingActivity.shared.stop() }
                }
                else { captions.stop() }
            }
            .onChange(of: capture.level) { _, level in
                guard capture.recording else { return }
                meter.append(min(1, max(0, level)))
                if meter.count > 32 { meter.removeFirst(meter.count - 32) }
            }
            .onChange(of: capture.recording) { _, active in
                updateDrafts()
                if active {
                    showingControls = false
                    showingHelp = false
                    hasSeenIntroduction = true
                    meter = Array(repeating: 0, count: 32)
                } else {
                    captions.stop()
                    reload()
                }
            }
            .onDisappear {
                recorderVisible = false
                drafts.configure(visible: false, recording: capture.recording || capture.busy)
                UIApplication.shared.isIdleTimerDisabled = false
                captions.stop()
            }
            .tint(accent)
        }
    }

    private func updateDrafts() {
        drafts.configure(visible: AutoDrafts.visible(recorder: recorderVisible, inBackground: scenePhase == .background),
                         recording: capture.recording || capture.busy)
    }

    private var introduction: some View {
        VStack(alignment: .leading, spacing: 14) {
            Image(systemName: "waveform")
                .font(.title2)
                .foregroundStyle(accent)
                .accessibilityHidden(true)
            Text("Record on this iPhone")
                .font(.system(.title2, design: .rounded).weight(.semibold))
            Text("Record an idea or a conversation. Listen back here, or send the audio to Talkies on your computer for a transcript and meeting notes.")
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            Label("Let everyone know before recording.", systemImage: "person.2")
                .font(.subheadline)
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            Button("Got it") {
                hasSeenIntroduction = true
            }
            .font(.subheadline.weight(.semibold))
            .padding(.vertical, 6)
        }
        .padding(20)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(accent.opacity(colorScheme == .dark ? 0.12 : 0.06), in: RoundedRectangle(cornerRadius: 22))
    }

    private var microphoneAccess: some View {
        VStack(alignment: .leading, spacing: 10) {
            Label("Microphone access", systemImage: "mic.badge.xmark")
                .font(.subheadline.weight(.semibold))
            Text("Enable Microphone for Talkies in Settings, then return here to record.")
                .font(.subheadline)
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            Button("Open Settings") {
                if let url = URL(string: UIApplication.openSettingsURLString) {
                    openURL(url)
                }
            }
            .font(.subheadline.weight(.semibold))
            .padding(.vertical, 4)
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color(uiColor: .secondarySystemGroupedBackground), in: RoundedRectangle(cornerRadius: 18))
    }

    private func messageBanner(_ message: String) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Label {
                Text(message)
                    .fixedSize(horizontal: false, vertical: true)
            } icon: {
                Image(systemName: "info.circle")
            }
            .font(.subheadline)
            Button("Dismiss") {
                capture.message = nil
            }
            .font(.subheadline.weight(.semibold))
            .padding(.vertical, 4)
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color(uiColor: .secondarySystemGroupedBackground), in: RoundedRectangle(cornerRadius: 18))
        .accessibilityElement(children: .contain)
    }

    private var recordingCard: some View {
        VStack(spacing: 18) {
            Label("Recording", systemImage: "record.circle.fill")
                .font(.headline)
                .foregroundStyle(.red)
            Text(Self.clock(capture.elapsed))
                .font(.system(.largeTitle, design: .rounded).weight(.medium))
                .monospacedDigit()
                .lineLimit(1)
                .minimumScaleFactor(0.5)
                .contentTransition(.numericText())
                .accessibilityLabel("Recorded time")
                .accessibilityValue(Self.spokenDuration(capture.elapsed))
            GeometryReader { geometry in
                HStack(alignment: .center, spacing: 4) {
                    ForEach(Array(meter.enumerated()), id: \.offset) { _, value in
                        Capsule()
                            .fill(accent)
                            .frame(width: max(1, (geometry.size.width - 124) / 32), height: 3 + CGFloat(value) * 45)
                    }
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            }
            .frame(height: 48)
            .accessibilityHidden(true)
            Text("Keep this iPhone close to the people speaking.")
                .font(.footnote)
                .foregroundStyle(.secondary)
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)
            if TinyASR.available {
                livePreview
            }
        }
        .padding(24)
        .frame(maxWidth: .infinity)
        .background(Color(uiColor: .secondarySystemGroupedBackground), in: RoundedRectangle(cornerRadius: 22))
    }

    private var livePreview: some View {
        VStack(alignment: .leading, spacing: 12) {
            Divider()
            Text("Live preview").font(.subheadline.weight(.semibold))
            Button(captions.running ? "Stop preview" : "Start live preview") {
                if captions.running { captions.stop() }
                else if scenePhase == .active, let url = capture.currentRecordingURL {
                    captions.start(url, language: previewLanguage)
                }
            }
            .buttonStyle(.bordered)
            Text("Experimental · new speech only. Preview text is not saved and clears when you leave this screen or lock the phone.")
                .font(.footnote)
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            if !captions.running {
                Picker("Preview language", selection: $previewLanguage) {
                    Text("English").tag("en")
                    Text("Russian").tag("ru")
                    Text("Ukrainian").tag("uk")
                }
                .pickerStyle(.menu)
            }
            if !captions.text.isEmpty {
                Text(captions.text)
                    .font(.body)
                    .lineLimit(6)
                    .truncationMode(.head)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .accessibilityLabel("Live transcript preview")
                    .accessibilityValue(captions.text)
            }
            if let message = captions.message {
                Text(message)
                    .font(.footnote)
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private var unfinished: some View {
        VStack(alignment: .leading, spacing: 12) {
            Label("Unfinished recordings", systemImage: "exclamationmark.circle").font(.headline)
            Text("Talkies kept these files but could not add them to your recordings. It tries again each time it starts. You can share a file to try another app, or delete it.")
                .font(.subheadline)
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            ForEach(unreadable) { item in
                VStack(alignment: .leading, spacing: 4) {
                    Text(item.date, format: .dateTime.month(.abbreviated).day().hour().minute())
                    Text(Int64(item.bytes), format: .byteCount(style: .file))
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                    if item.playable {
                        Text("This file can be played. Talkies tries to add it the next time it starts.")
                            .font(.footnote)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    HStack(spacing: 20) {
                        ShareLink(item: item.url) { Text("Share file") }
                        Button("Delete", role: .destructive) { discarding = item }
                    }
                    .frame(minHeight: 44)
                }
            }
        }
        .padding(18)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color(uiColor: .secondarySystemGroupedBackground), in: RoundedRectangle(cornerRadius: 18))
        .confirmationDialog("Delete this unfinished recording?", isPresented: Binding(
            get: { discarding != nil }, set: { if !$0 { discarding = nil } }
        ), titleVisibility: .visible, presenting: discarding) { item in
            Button("Delete file", role: .destructive) {
                do { try Library.discard(item) }
                catch { capture.message = error.localizedDescription }
                reload()
            }
        } message: { item in
            Text(item.playable ? "This file can be played. If you have no other copy, its audio cannot be brought back."
                 : "If you have no other copy, its audio cannot be brought back.")
        }
    }

    private var library: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack(alignment: .firstTextBaseline) {
                Text("Your recordings")
                    .font(.title3.weight(.semibold))
                Spacer(minLength: 8)
                if !clips.isEmpty {
                    Text(matches.count, format: .number)
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                        .accessibilityLabel("\(matches.count) recordings")
                }
            }
            if let error = libraryError {
                VStack(alignment: .leading, spacing: 10) {
                    Label("Couldn’t open your recordings", systemImage: "exclamationmark.circle")
                        .font(.headline)
                    Text(error)
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                    Button("Try again", action: reload)
                        .padding(.vertical, 6)
                }
                .padding(18)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(Color(uiColor: .secondarySystemGroupedBackground), in: RoundedRectangle(cornerRadius: 18))
            } else if matches.isEmpty {
                emptyLibrary
            } else {
                VStack(spacing: 0) {
                    ForEach(Array(matches.enumerated()), id: \.element.id) { index, clip in
                        NavigationLink {
                            ClipDetail(clip: clip)
                                .onDisappear(perform: reload)
                        } label: {
                            clipRow(clip)
                        }
                        .buttonStyle(.plain)
                        .disabled(capture.recording || capture.busy)
                        .accessibilityHint(capture.recording ? "Stop recording to open this item" : "Listen, transcribe or share this recording")
                        if index < matches.count - 1 {
                            Divider().padding(.horizontal, 18)
                        }
                    }
                }
                .background(Color(uiColor: .secondarySystemGroupedBackground), in: RoundedRectangle(cornerRadius: 18))
            }
            if !clips.isEmpty {
                Label("Audio stays here until you choose to share it.", systemImage: "lock")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    private var emptyLibrary: some View {
        VStack(alignment: .leading, spacing: 12) {
            Image(systemName: search.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? "waveform" : "magnifyingglass")
                .font(.title2)
                .foregroundStyle(accent)
                .accessibilityHidden(true)
            Text(search.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? "A place for what you said." : "No matching recordings")
                .font(.headline)
            Text(search.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                 ? "Tap Record below. Your saved audio will appear here, ready to listen back or send to your computer."
                 : "Try another word from a title or a saved transcript.")
                .font(.subheadline)
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            if !search.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                Button("Clear search") { search = "" }
                    .font(.subheadline.weight(.semibold))
                    .padding(.vertical, 4)
            }
        }
        .padding(22)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color(uiColor: .secondarySystemGroupedBackground), in: RoundedRectangle(cornerRadius: 18))
    }

    private func clipRow(_ clip: Clip) -> some View {
        HStack(alignment: .center, spacing: 14) {
            VStack(alignment: .leading, spacing: 8) {
                Text(clip.title.isEmpty ? "Voice note" : clip.title)
                    .font(.headline)
                    .foregroundStyle(.primary)
                    .multilineTextAlignment(.leading)
                    .lineLimit(3)
                ViewThatFits(in: .horizontal) {
                    HStack(spacing: 8) {
                        Text(clip.date, format: .dateTime.month(.abbreviated).day().hour().minute())
                        Text("·")
                        Text(Self.clock(clip.duration))
                            .monospacedDigit()
                    }
                    VStack(alignment: .leading, spacing: 4) {
                        Text(clip.date, format: .dateTime.month(.abbreviated).day().hour().minute())
                        Text(Self.clock(clip.duration))
                            .monospacedDigit()
                    }
                }
                .font(.subheadline)
                .foregroundStyle(.secondary)
                if clip.interrupted {
                    Label("Interrupted recording", systemImage: "exclamationmark.circle")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                if !clip.transcript.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                    Text(clip.transcript)
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                        .multilineTextAlignment(.leading)
                        .lineLimit(2)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            Image(systemName: "chevron.right")
                .font(.caption.weight(.semibold))
                .foregroundStyle(.tertiary)
                .accessibilityHidden(true)
        }
        .padding(18)
        .contentShape(Rectangle())
    }

    private var actionTitle: String {
        if capture.busy { return "Preparing microphone…" }
        if capture.needsSaveRetry { return "Retry save" }
        return capture.recording ? "Stop and save" : "Record"
    }

    private var recordingControl: some View {
        VStack(spacing: 8) {
            Button {
                if capture.recording || capture.needsSaveRetry {
                    capture.stop()
                } else {
                    Task { await capture.start() }
                }
            } label: {
                HStack(spacing: 10) {
                    if capture.busy {
                        ProgressView().tint(colorScheme == .dark ? .black : .white)
                    } else {
                        Image(systemName: capture.needsSaveRetry ? "arrow.clockwise" : (capture.recording ? "stop.fill" : "mic.fill"))
                    }
                    Text(actionTitle)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .font(.headline)
                .frame(maxWidth: .infinity)
                .padding(.horizontal, 16)
                .padding(.vertical, 18)
                .foregroundStyle(capture.recording ? Color.white : (colorScheme == .dark ? Color.black : Color.white))
                .background(capture.recording ? Color.red : accent, in: RoundedRectangle(cornerRadius: 18))
            }
            .buttonStyle(.plain)
            .disabled(capture.busy)
            .accessibilityHint(capture.needsSaveRetry ? "Try saving the retained audio again" : (capture.recording ? "Finish and keep this recording on your phone" : "Start recording with your microphone"))
            if !capture.recording && !capture.busy {
                Text("Recorded audio stays on this iPhone.")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .multilineTextAlignment(.center)
            }
        }
        .padding(.horizontal, 20)
        .padding(.top, 12)
        .padding(.bottom, 8)
        .frame(maxWidth: 680)
        .frame(maxWidth: .infinity)
        .background(.bar)
    }

    private var help: some View {
        NavigationStack {
            List {
                Section("Record with confidence") {
                    Text("Tell everyone before you record. Talkies records your microphone, so use it for conversations around you and your own ideas.")
                    Text("Wait for the recording timer before speaking. Stop and save when you finish. Answering a call or changing your microphone stops the recording and saves what you have. Look for “Recording stopped” on the Lock Screen, then open Talkies to start another.")
                    Text("Talkies keeps recordings in this app. They are removed if you delete the app. Export anything you need to keep.")
                }
                Section("Start from Shortcuts") {
                    Text("Use the sliders at the top of the recorder to set up Record or stop, feedback and keyboard controls. In Shortcuts you can assign Record or stop to the Action Button on supported phones.")
                    Text("Try it with your phone unlocked first. Microphone permission must be allowed before a shortcut can record.")
                }
                if TinyASR.available {
                    Section("Live preview") {
                        Text("During recording, choose a preview language and tap Start live preview. TinyASR reads the audio already being recorded, so it does not open another microphone. Preview uses extra power and only runs while Talkies is visible.")
                        Text("Preview words may change. They are cleared when you stop, leave the screen or lock the phone. The saved audio remains available for a full transcript afterwards.")
                    }
                }
                Section("Apple Watch") {
                    Text("Record on the watch, then send the saved clip to this iPhone. Keep the original until you can open the recording here.")
                }
                Section("Pick it up on your computer") {
                    Text("Open a saved recording and choose Share audio. AirDrop it to your Mac, or save it to a folder you can access on your computer.")
                    Text("Keep the original filename and add the WAV in Talkies Desktop. For a whole folder, open Help and search for inbox. Phone recordings imported through the inbox are private meetings.")
                    Text("Sharing through a file service uses that service’s storage and privacy settings. Sharing a file doesn’t confirm that Talkies Desktop has imported it. Keep this copy until you have checked the result.")
                }
                Section("Microphone") {
                    Button("Open Talkies Settings") {
                        if let url = URL(string: UIApplication.openSettingsURLString) {
                            openURL(url)
                        }
                    }
                }
            }
            .navigationTitle("Using Talkies")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") { showingHelp = false }
                }
            }
        }
        .tint(accent)
    }

    private func reload() {
        do {
            clips = try Library.list()
            libraryError = nil
            // The live recording is also an unfinished file.
            if !capture.recording && !capture.busy && !capture.needsSaveRetry { unreadable = (try? Library.unreadable()) ?? [] }
        } catch {
            libraryError = error.localizedDescription
        }
    }

    private static func clock(_ seconds: TimeInterval) -> String {
        let total = Int(max(0, seconds.isFinite ? seconds : 0))
        if total >= 3_600 {
            return String(format: "%d:%02d:%02d", total / 3_600, (total / 60) % 60, total % 60)
        }
        return String(format: "%d:%02d", total / 60, total % 60)
    }

    private static func spokenDuration(_ seconds: TimeInterval) -> String {
        let total = Int(max(0, seconds.isFinite ? seconds : 0))
        let hours = total / 3_600
        let minutes = (total / 60) % 60
        let remainder = total % 60
        if hours > 0 { return "\(hours) hours, \(minutes) minutes, \(remainder) seconds" }
        if minutes > 0 { return "\(minutes) minutes, \(remainder) seconds" }
        return "\(remainder) seconds"
    }
}
