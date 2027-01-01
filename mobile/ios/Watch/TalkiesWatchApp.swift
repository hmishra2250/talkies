import SwiftUI

@main
struct TalkiesWatchApp: App {
    var body: some Scene {
        WindowGroup { WatchHome() }
    }
}

private struct WatchHome: View {
    @StateObject private var capture = WatchCapture.shared
    @StateObject private var transfer = WatchTransfer.shared
    @Environment(\.scenePhase) private var phase
    @AppStorage(WatchTransferRecord.sendKey) private var sendWhenSaved = false
    @State private var clips: [Clip] = []
    @State private var message: String?
    @State private var deleting: Clip?

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(spacing: 12) {
                    Text(capture.recording ? "Recording on watch" : "Talkies")
                        .font(.headline)
                    Text(duration(capture.elapsed))
                        .font(.system(.largeTitle, design: .rounded).monospacedDigit())
                        .accessibilityLabel("Recorded \(duration(capture.elapsed))")
                    if capture.recording {
                        ProgressView(value: capture.level).tint(.mint)
                            .accessibilityLabel("Microphone level")
                    }
                    Button {
                        Task { await capture.toggle() }
                    } label: {
                        Label(capture.recording ? "Stop and save" : capture.busy ? "Cancel" : "Record",
                              systemImage: capture.recording ? "stop.fill" : "mic.fill")
                            .frame(maxWidth: .infinity, minHeight: 42)
                    }
                    .buttonStyle(.borderedProminent)
                    .tint(capture.recording ? .red : .mint)
                    .accessibilityHint(capture.recording ? "Save this recording on your watch" : "Start recording with this watch microphone")
                    if capture.needsSaveRetry {
                        Button("Retry saving") { capture.savePending() }
                    }
                    if let text = capture.message ?? message {
                        Text(text).font(.footnote).foregroundStyle(.secondary)
                    }
                    if !capture.recording && !capture.busy {
                        Text(sendWhenSaved
                             ? "Ask before recording. New recordings go to your iPhone. The originals stay here."
                             : "Ask before recording. Audio stays on this watch until you send it.")
                            .font(.footnote).foregroundStyle(.secondary)
                        Toggle("Send to iPhone when saved", isOn: $sendWhenSaved)
                        ForEach(clips) { clip in
                            VStack(alignment: .leading, spacing: 6) {
                                Text(clip.title).font(.headline)
                                Text(clip.date, format: .dateTime.month(.abbreviated).day().hour().minute())
                                    .font(.caption).foregroundStyle(.secondary)
                                Text(duration(clip.duration)).font(.caption)
                                if clip.interrupted {
                                    Text("Interrupted recording. Check the ending on iPhone.")
                                        .font(.caption).foregroundStyle(.orange)
                                }
                                if let status = transfer.status(clip) {
                                    Text(status).font(.caption).foregroundStyle(.secondary)
                                }
                                Button(transfer.isQueued(clip) ? "Queued for iPhone" : "Send to iPhone") {
                                    transfer.send(clip)
                                }
                                .disabled(transfer.isQueued(clip))
                                Button("Delete", role: .destructive) { deleting = clip }
                                    .disabled(!transfer.canDelete(clip))
                            }
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .padding(.vertical, 8)
                            Divider()
                        }
                    }
                }
                .padding(.horizontal, 8)
            }
            .task { reload() }
            .onChange(of: capture.revision) { _, _ in reload() }
            .onChange(of: phase) { _, value in if value == .active { reload() } }
            .confirmationDialog("Delete this watch recording?", isPresented: Binding(
                get: { deleting != nil }, set: { if !$0 { deleting = nil } }
            ), titleVisibility: .visible) {
                Button("Delete recording", role: .destructive) {
                    guard let clip = deleting, transfer.canDelete(clip) else { return }
                    do { try Library.delete(clip); transfer.deleted(clip); reload() }
                    catch { message = error.localizedDescription }
                    deleting = nil
                }
            } message: { Text("This removes the watch copy. Check that you have another copy first.") }
        }
    }

    private func reload() {
        guard !capture.recording, !capture.busy, !capture.needsSaveRetry else { return }
        do { try Library.recover(); message = nil }
        catch { message = error.localizedDescription }
        do { clips = try Library.list() }
        catch { message = error.localizedDescription }
    }

    private func duration(_ value: TimeInterval) -> String {
        let seconds = max(0, Int(value))
        return seconds >= 3600
            ? String(format: "%d:%02d:%02d", seconds / 3600, seconds / 60 % 60, seconds % 60)
            : String(format: "%02d:%02d", seconds / 60, seconds % 60)
    }
}
