import SwiftUI

/// Recorder preferences are local and do not grant permissions or start recording.
@MainActor
struct RecordingSettings: View {
    @ObservedObject private var activity = RecordingActivity.shared
    @Environment(\.dismiss) private var dismiss
    @AppStorage("recordingHapticsEnabled") private var vibrations = true
    @AppStorage("recordingSoundsEnabled") private var sounds = false
    @AppStorage("recordingRemoteEnabled") private var remote = false
    @AppStorage("recordingRemoteShortcut") private var key = RecordingRemoteShortcut.chord.rawValue
    @AppStorage("autoDraftsEnabled") private var automatic = false
    @AppStorage("autoDraftLanguage") private var language = AutoDrafts.preferredLanguage()

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    Label("Record or stop", systemImage: "record.circle")
                        .font(.headline)
                    Text("Allow microphone access in Talkies first. In Shortcuts, choose Talkies → Record or stop. Assign it to the Action Button on a supported iPhone.")
                    if #available(iOS 18, *) {
                        Text("You can also add the Talkies control when you edit Control Center or the Lock Screen. Unlock if asked.")
                    }
                    Text("For Siri, say “Start recording in Talkies” or “Stop recording in Talkies”.")
                    if let message = activity.availabilityMessage {
                        Label(message, systemImage: "exclamationmark.circle")
                    }
                } header: {
                    Text("One press to start, another to save")
                }

                Section {
                    Toggle("Vibrate on start and stop", isOn: $vibrations)
                    Toggle("Recording sounds", isOn: $sounds)
                } header: {
                    Text("Feedback")
                } footer: {
                    Text("The first sound plays just before the microphone opens. Wait for the timer or vibration to speak. Silent mode and device settings apply.")
                }

                if TinyASR.available {
                    Section {
                        Toggle("Make a draft automatically", isOn: $automatic)
                        if automatic {
                            Picker("Spoken language", selection: $language) {
                                Text("English").tag("en")
                                Text("Russian").tag("ru")
                                Text("Ukrainian").tag("uk")
                            }
                        }
                    } header: {
                        Text("After recording")
                    } footer: {
                        Text("TinyASR drafts new recordings up to one hour on this iPhone while the recorder is open, and keeps the screen awake. Locking the phone or leaving the recorder starts the current draft again later. Turning this off cancels pending drafts. Audio and saved edits stay in your library.")
                    }
                }

                Section {
                    Toggle("Use a recording key", isOn: $remote)
                    if remote {
                        Picker("Recording key", selection: $key) {
                            ForEach(RecordingRemoteShortcut.allCases, id: \.rawValue) { option in
                                Text(option.title).tag(option.rawValue)
                            }
                        }
                    }
                } header: {
                    Text("Keyboard or Bluetooth remote")
                } footer: {
                    Text("Choose a key your remote sends. It works on the recorder screen while you’re not typing. Close these settings to try it.")
                }
            }
            .navigationTitle("Recording controls")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") { dismiss() }
                }
            }
        }
    }
}
