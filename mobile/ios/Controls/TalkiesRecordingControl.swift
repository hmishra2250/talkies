import AppIntents
import SwiftUI
import WidgetKit

@main
struct TalkiesControls: WidgetBundle {
    var body: some Widget {
        TalkiesLiveActivity()
        if #available(iOS 18.0, *) {
            TalkiesRecordingControl()
            TalkiesStartControl()
            TalkiesStopControl()
        }
    }
}

@available(iOS 18.0, *)
struct TalkiesRecordingControl: ControlWidget {
    var body: some ControlWidgetConfiguration {
        StaticControlConfiguration(kind: "com.talkies.mobile.record-or-stop") {
            ControlWidgetButton(action: ToggleTalkiesRecording()) {
                Label("Record or stop", systemImage: "record.circle")
            }
        }
        .displayName("Record or stop")
        .description(
            "Open Talkies to record, or stop and save the current recording. Requires unlocking.")
    }
}

@available(iOS 18.0, *)
struct TalkiesStartControl: ControlWidget {
    var body: some ControlWidgetConfiguration {
        StaticControlConfiguration(kind: "com.talkies.mobile.start-recording") {
            ControlWidgetButton(action: RecordWithTalkies()) {
                Label("Start recording", systemImage: "mic.fill")
            }
        }
        .displayName("Start recording")
        .description("Open Talkies and start recording. Requires unlocking and microphone setup.")
    }
}

@available(iOS 18.0, *)
struct TalkiesStopControl: ControlWidget {
    var body: some ControlWidgetConfiguration {
        StaticControlConfiguration(kind: "com.talkies.mobile.stop-recording") {
            ControlWidgetButton(action: SaveTalkiesRecording()) {
                Label("Stop and save", systemImage: "stop.fill")
            }
        }
        .displayName("Stop and save")
        .description("Stop the current Talkies recording and save its audio. Requires unlocking.")
    }
}
