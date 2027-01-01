import Foundation

@main
struct RecordingStopTests {
    static var checks = 0
    static func check(_ condition: Bool, _ message: String) throws {
        guard condition else { throw NSError(domain: "RecordingStopTests", code: 1,
                                             userInfo: [NSLocalizedDescriptionKey: message]) }
        checks += 1
    }

    static func notice(wasRecording: Bool = true, requested: Bool = false,
                       elapsed: TimeInterval = 302.9, saved: Bool = true) -> RecordingStopNotice? {
        RecordingStopNotice(wasRecording: wasRecording, requested: requested,
                            elapsed: elapsed, saved: saved)
    }

    static func main() throws {
        try check(notice()?.title == "Recording stopped at 5:02", "An interruption is announced with its time")
        try check(notice(elapsed: 14_400)?.title == "Recording stopped at 4:00:00", "The time limit is announced too")
        try check(notice()?.body.contains("saved") == true, "Say that the audio is saved")
        try check(notice(saved: false)?.body.contains("saved") == false, "Never claim a failed save worked")
        try check(notice(requested: true) == nil, "Pressing Stop stays quiet")
        try check(notice(wasRecording: false) == nil, "A failed start is not a stopped recording")
        try check(notice(elapsed: .nan)?.title == "Recording stopped at 0:00", "Unknown time is safe to format")
        try check(!RecordingStopNotice.inputLost(noRoute: false, opened: ["headset"], now: ["headset"]),
                  "The same microphone keeps recording whatever its sample rate")
        try check(RecordingStopNotice.inputLost(noRoute: false, opened: ["phone"], now: ["headset"]), "Another microphone stops")
        try check(RecordingStopNotice.inputLost(noRoute: false, opened: ["headset"], now: []), "A missing microphone stops")
        try check(RecordingStopNotice.inputLost(noRoute: true, opened: ["phone"], now: ["phone"]), "No usable route stops")
        print("RecordingStopTests passed \(checks) checks")
    }
}
