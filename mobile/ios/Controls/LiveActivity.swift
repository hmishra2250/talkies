import ActivityKit
import AppIntents
import SwiftUI
import WidgetKit

/// A public recording indicator. Meeting names and transcript text stay inside Talkies.
struct TalkiesLiveActivity: Widget {
    var body: some WidgetConfiguration {
        ActivityConfiguration(for: RecordingAttributes.self) { context in
            VStack(alignment: .leading, spacing: 12) {
                HStack(spacing: 12) {
                    Image(systemName: needsCheck(context) ? "exclamationmark.circle" : "waveform")
                        .font(.title2)
                    VStack(alignment: .leading, spacing: 3) {
                        Text("Talkies").font(.headline)
                        Text(status(context)).font(.subheadline)
                    }
                    Spacer(minLength: 8)
                    if context.state.recording && !context.isStale {
                        timer(context)
                            .font(.title3)
                            .frame(maxWidth: 100, alignment: .trailing)
                    }
                }
                if context.state.recording && !context.isStale {
                    stopButton
                } else if context.isStale {
                    Text("Open Talkies to check whether audio is still recording.")
                        .font(.caption)
                } else if let body = context.state.stoppedBody {
                    Text(body).font(.caption)
                }
            }
            .padding(16)
            .activityBackgroundTint(Color(red: 0.06, green: 0.16, blue: 0.16))
            .activitySystemActionForegroundColor(.white)
            .foregroundStyle(.white)
        } dynamicIsland: { context in
            DynamicIsland {
                DynamicIslandExpandedRegion(.leading) {
                    Label("Talkies", systemImage: needsCheck(context) ? "exclamationmark.circle" : "waveform")
                        .font(.headline)
                }
                DynamicIslandExpandedRegion(.trailing) {
                    if context.state.recording && !context.isStale {
                        timer(context).frame(maxWidth: 100, alignment: .trailing)
                    }
                }
                DynamicIslandExpandedRegion(.bottom) {
                    if context.state.recording && !context.isStale {
                        stopButton
                    } else {
                        Text(status(context)).font(.caption)
                    }
                }
            } compactLeading: {
                Image(systemName: needsCheck(context) ? "exclamationmark.circle" : "mic.fill")
                    .foregroundStyle(needsCheck(context) ? .yellow : .red)
                    .accessibilityLabel(needsCheck(context) ? status(context) : "Talkies is recording")
            } compactTrailing: {
                if context.state.recording && !context.isStale {
                    timer(context).font(.caption2).frame(width: 58)
                } else {
                    Text("Check").font(.caption2)
                }
            } minimal: {
                Image(systemName: needsCheck(context) ? "exclamationmark.circle" : "mic.fill")
                    .foregroundStyle(needsCheck(context) ? .yellow : .red)
                    .accessibilityLabel(needsCheck(context) ? status(context) : "Talkies is recording")
            }
        }
    }

    private func status(_ context: ActivityViewContext<RecordingAttributes>) -> String {
        if context.isStale { return "Check recording" }
        return context.state.recording ? "Recording on this iPhone" : context.state.stoppedTitle ?? "Recording stopped"
    }

    private func needsCheck(_ context: ActivityViewContext<RecordingAttributes>) -> Bool {
        context.isStale || !context.state.recording
    }

    private func timer(_ context: ActivityViewContext<RecordingAttributes>) -> some View {
        Text(timerInterval: context.attributes.startedAt...context.attributes.maximumEndAt, countsDown: false)
            .monospacedDigit()
            .accessibilityLabel("Recording duration")
    }

    private var stopButton: some View {
        Button(intent: SaveTalkiesRecording()) {
            Label("Stop and save", systemImage: "stop.fill")
                .frame(maxWidth: .infinity)
                .padding(.vertical, 4)
        }
        .buttonStyle(.borderedProminent)
        .tint(Color(red: 0.52, green: 0.82, blue: 0.82))
        .foregroundStyle(.black)
    }
}
