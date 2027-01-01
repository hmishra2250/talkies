import AVFoundation
import Combine
import Foundation
import UIKit

/// Owns the microphone until the recording is stopped and its file has been handed to Library.
@MainActor
final class Capture: NSObject, ObservableObject, AVAudioRecorderDelegate {
    static let shared = Capture()

    @Published private(set) var recording = false
    @Published private(set) var busy = false
    @Published private(set) var elapsed: TimeInterval = 0
    @Published private(set) var level: Float = 0
    @Published private(set) var revision = 0
    @Published private(set) var needsSaveRetry = false
    @Published var message: String?

    /// Read-only access to the audio already being written by our single recorder.
    var currentRecordingURL: URL? { recording ? pendingURL : nil }

    var permissionDenied: Bool { AVAudioApplication.shared.recordPermission == .denied }

    var needsPermission: Bool {
        AVAudioApplication.shared.recordPermission != .granted
    }

    private let session = AVAudioSession.sharedInstance()
    private let maximumDuration: TimeInterval = 4 * 60 * 60
    private let startingSpace: Int64 = 100 * 1_024 * 1_024
    private let remainingSpace: Int64 = 32 * 1_024 * 1_024
    private var recorder: AVAudioRecorder?
    private var pendingURL: URL?
    private var pendingInterrupted = false
    private var timer: Timer?
    private var observers: [NSObjectProtocol] = []
    private var attempt = UUID()
    private var nextSpaceCheck: TimeInterval = 0
    private var silenceStarted: TimeInterval?
    private var silenceWarning = false
    private var activeSession = false
    private var openedInputs: [String] = []
    private var pendingExplanation: String?
    private var pendingManualStop = false
    private let feedback = RecordingFeedback()

    private override init() {
        super.init()
        let center = NotificationCenter.default
        observers.append(center.addObserver(
            forName: AVAudioSession.interruptionNotification, object: session, queue: .main
        ) { [weak self] notification in
            let raw = (notification.userInfo?[AVAudioSessionInterruptionTypeKey] as? NSNumber)?.uintValue
            Task { @MainActor [weak self] in
                guard raw == AVAudioSession.InterruptionType.began.rawValue else { return }
                self?.interrupt("Recording stopped because another app or a call interrupted the microphone.")
            }
        })
        observers.append(center.addObserver(
            forName: AVAudioSession.routeChangeNotification, object: session, queue: .main
        ) { [weak self] notification in
            let raw = (notification.userInfo?[AVAudioSessionRouteChangeReasonKey] as? NSNumber)?.uintValue
            Task { @MainActor [weak self] in
                guard let raw, let reason = AVAudioSession.RouteChangeReason(rawValue: raw) else { return }
                switch reason {
                case .oldDeviceUnavailable, .newDeviceAvailable, .noSuitableRouteForCategory,
                     .routeConfigurationChange:
                    self?.handleRouteChange(reason)
                default:
                    break
                }
            }
        })
        observers.append(center.addObserver(
            forName: AVAudioSession.mediaServicesWereResetNotification, object: session, queue: .main
        ) { [weak self] _ in
            Task { @MainActor [weak self] in
                self?.interrupt("Recording stopped because iOS restarted its audio service.")
            }
        })
        observers.append(center.addObserver(
            forName: AVAudioSession.mediaServicesWereLostNotification, object: session, queue: .main
        ) { [weak self] _ in
            Task { @MainActor [weak self] in
                self?.interrupt("Recording stopped because the microphone service became unavailable.")
            }
        })
    }

    func start() async {
        guard !recording, !busy else { return }
        feedback.cancel()
        // Retain a failed save for another attempt instead of replacing its only source.
        if pendingURL != nil {
            savePending()
            guard pendingURL == nil else { return }
        }
        busy = true
        message = nil
        let currentAttempt = UUID()
        attempt = currentAttempt
        let granted: Bool
        switch AVAudioApplication.shared.recordPermission {
        case .granted:
            granted = true
        case .denied:
            granted = false
        case .undetermined:
            granted = await withCheckedContinuation { continuation in
                AVAudioApplication.requestRecordPermission { allowed in
                    continuation.resume(returning: allowed)
                }
            }
        @unknown default:
            granted = false
        }
        guard attempt == currentAttempt else { return }
        guard !Task.isCancelled else {
            busy = false
            return
        }
        guard granted else {
            busy = false
            message = "Allow Microphone in iPhone Settings → Talkies to record."
            return
        }
        do {
            try checkSpace(minimum: startingSpace)
            AutoDrafts.shared.recordingWillStart()
            NotificationCenter.default.post(name: Notification.Name("TalkiesWillRecord"), object: nil)
            await feedback.play(.start)
            guard attempt == currentAttempt else { return }
            guard !Task.isCancelled else {
                busy = false
                AutoDrafts.shared.recordingDidNotStart()
                return
            }
            try session.setCategory(.playAndRecord, mode: .default, options: [.defaultToSpeaker, .allowBluetooth, .mixWithOthers])
            // A ringing call shown as a banner then interrupts only if it is answered.
            try? session.setPrefersNoInterruptionsFromSystemAlerts(true)
            try session.setActive(true)
            activeSession = true
            // Unsupported haptics must not prevent saving speech.
            try? session.setAllowHapticsAndSystemSoundsDuringRecording(true)
            guard session.isInputAvailable else { throw CaptureError.noMicrophone }
            let url = try Library.begin()
            pendingURL = url
            pendingInterrupted = false
            pendingManualStop = false
            pendingExplanation = nil
            let nextRecorder = try AVAudioRecorder(url: url, settings: [
                AVFormatIDKey: kAudioFormatLinearPCM,
                AVSampleRateKey: 16_000.0,
                AVNumberOfChannelsKey: 1,
                AVLinearPCMBitDepthKey: 16,
                AVLinearPCMIsFloatKey: false,
                AVLinearPCMIsBigEndianKey: false,
                AVLinearPCMIsNonInterleaved: false
            ])
            recorder = nextRecorder
            nextRecorder.delegate = self
            nextRecorder.isMeteringEnabled = true
            guard nextRecorder.prepareToRecord() else { throw CaptureError.couldNotStart }
            try FileManager.default.setAttributes(
                [.protectionKey: FileProtectionType.completeUntilFirstUserAuthentication],
                ofItemAtPath: url.path
            )
            guard nextRecorder.record(forDuration: maximumDuration), nextRecorder.isRecording else {
                throw CaptureError.couldNotStart
            }
            elapsed = 0
            level = 0
            nextSpaceCheck = 0
            silenceStarted = nil
            silenceWarning = false
            openedInputs = currentInputs()
            recording = true
            busy = false
            feedback.haptic(.start)
            RecordingActivity.shared.start(startedAt: Date())
            let newTimer = Timer(timeInterval: 0.15, repeats: true) { [weak self] _ in
                Task { @MainActor [weak self] in self?.update() }
            }
            timer = newTimer
            RunLoop.main.add(newTimer, forMode: .common)
        } catch {
            end(interrupted: true, explanation: "Could not start recording. \(error.localizedDescription)")
            feedback.haptic(.error)
            AutoDrafts.shared.recordingDidNotStart()
        }
    }

    /// Also cancels a pending permission request or retries saving an earlier partial recording.
    func stop() {
        attempt = UUID()
        feedback.cancel()
        guard recorder != nil || pendingURL != nil else {
            RecordingActivity.shared.stop()
            if busy { message = "Recording cancelled before it started." }
            busy = false
            AutoDrafts.shared.recordingDidNotStart()
            return
        }
        if recording && !pendingInterrupted { pendingManualStop = true }
        end(interrupted: pendingInterrupted, explanation: nil)
    }

    private func currentInputs() -> [String] { session.currentRoute.inputs.map(\.uid) }

    private func handleRouteChange(_ reason: AVAudioSession.RouteChangeReason) {
        guard recording else { return }
        // Activating our session can enqueue route notifications before the recorder starts.
        // Ignore those when the actual input is still the one we opened.
        guard RecordingStopNotice.inputLost(noRoute: reason == .noSuitableRouteForCategory,
                                            opened: openedInputs, now: currentInputs()) else { return }
        interrupt("Recording stopped because the microphone connection changed. Check your microphone before starting again.")
    }

    private func interrupt(_ explanation: String) {
        guard recording || recorder != nil else { return }
        end(interrupted: true, explanation: explanation)
    }

    private func end(interrupted: Bool, explanation: String?) {
        let wasRecording = recording
        // Releasing the microphone lets iOS suspend us before the save and its notice finish.
        let activity = RecordingActivity.shared
        if wasRecording { activity.holdBackgroundTime() }
        busy = true
        timer?.invalidate()
        timer = nil
        if let recorder {
            elapsed = max(elapsed, recorder.currentTime)
            // Clear the delegate before stop so its callback cannot finish a future recording.
            recorder.delegate = nil
            recorder.stop()
        }
        recorder = nil
        recording = false
        level = 0
        silenceStarted = nil
        pendingInterrupted = pendingInterrupted || interrupted
        if let explanation {
            pendingExplanation = explanation
            message = explanation
        }
        if activeSession {
            do {
                try session.setActive(false, options: .notifyOthersOnDeactivation)
                activeSession = false
            } catch {
                let warning = "The audio session could not be released. Close Talkies if other audio stays paused."
                pendingExplanation = [pendingExplanation, warning].compactMap { $0 }.joined(separator: " ")
                message = pendingExplanation
            }
        }
        let saved = savePending()
        busy = false
        // Only Stop ends a recording without an explanation.
        activity.stop(notice: RecordingStopNotice(wasRecording: wasRecording, requested: explanation == nil,
                                                  elapsed: elapsed, saved: saved))
        if wasRecording {
            let cue: RecordingFeedback.Cue = interrupted || !saved ? .error : .stop
            feedback.haptic(cue)
            let currentAttempt = attempt
            Task { @MainActor [weak self] in
                guard let self, !self.recording, !self.busy, self.attempt == currentAttempt else { return }
                await self.feedback.play(cue)
            }
        }
    }

    @discardableResult
    private func savePending() -> Bool {
        guard let url = pendingURL else { return false }
        do {
            let savedURL = try Library.finish(url, interrupted: pendingInterrupted)
            let shouldDraft = pendingManualStop && !pendingInterrupted
            pendingURL = nil
            pendingInterrupted = false
            pendingManualStop = false
            needsSaveRetry = false
            revision += 1
            if let explanation = pendingExplanation {
                message = explanation + " The captured audio is saved on this iPhone."
            } else if silenceWarning {
                message = "Recording saved on this iPhone. Little or no sound was detected. Play it back before relying on it."
            } else {
                message = "Recording saved on this iPhone."
            }
            pendingExplanation = nil
            if shouldDraft { AutoDrafts.shared.enqueue(savedURL) }
            return true
        } catch {
            let exists = FileManager.default.fileExists(atPath: url.path)
            let size = (try? FileManager.default.attributesOfItem(atPath: url.path)[.size] as? NSNumber)?.int64Value
            let empty: Bool
            if case Library.Failure.emptyRecording = error {
                empty = true
            } else {
                empty = !exists || size == 0
            }
            if empty {
                // Only an absent file or a verified empty WAV can be discarded automatically.
                // Nonempty incomplete sources remain available for a later recovery attempt.
                if exists { try? FileManager.default.removeItem(at: url) }
                pendingURL = nil
                pendingInterrupted = false
                pendingExplanation = nil
                pendingManualStop = false
                needsSaveRetry = false
                revision += 1
                message = "No audio was captured. Check your microphone and try again."
            } else {
                needsSaveRetry = true
                message = "The recording could not be added to your library. Its source is kept on this iPhone. Choose Retry save. \(error.localizedDescription)"
            }
            return false
        }
    }

    private func update() {
        guard recording, let recorder else { return }
        guard recorder.isRecording else {
            let reachedLimit = max(elapsed, recorder.currentTime) >= maximumDuration - 1
            end(
                interrupted: !reachedLimit,
                explanation: reachedLimit
                    ? "The four-hour limit was reached. Start another recording to continue."
                    : "Recording stopped unexpectedly. Check the saved audio before relying on it."
            )
            return
        }
        elapsed = recorder.currentTime
        RecordingActivity.shared.heartbeat()
        recorder.updateMeters()
        let decibels = recorder.averagePower(forChannel: 0)
        level = decibels.isFinite ? min(1, max(0, Float(pow(10.0, Double(decibels) / 20.0)))) : 0
        if decibels < -55 {
            if silenceStarted == nil { silenceStarted = elapsed }
            if elapsed - (silenceStarted ?? elapsed) >= 15 && !silenceWarning {
                silenceWarning = true
                message = "Very little sound is reaching the microphone. Recording continues. Check its position."
            }
        } else {
            silenceStarted = nil
            if silenceWarning {
                silenceWarning = false
                message = nil
            }
        }
        if elapsed >= maximumDuration - 0.3 {
            end(interrupted: false, explanation: "The four-hour limit was reached. Start another recording to continue.")
            return
        }
        guard elapsed >= nextSpaceCheck else { return }
        nextSpaceCheck = elapsed + 5
        do {
            try checkSpace(minimum: remainingSpace)
        } catch {
            end(interrupted: true, explanation: "Recording stopped because this iPhone is running low on storage. Free some space before recording again.")
        }
    }

    private func checkSpace(minimum: Int64) throws {
        let directory = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
        let resources = try directory.resourceValues(forKeys: [.volumeAvailableCapacityForImportantUsageKey])
        let available: Int64
        if let important = resources.volumeAvailableCapacityForImportantUsage {
            available = important
        } else {
            // Some simulator and filesystem configurations do not expose important-usage capacity.
            let attributes = try FileManager.default.attributesOfFileSystem(forPath: directory.path)
            guard let free = attributes[.systemFreeSize] as? NSNumber else {
                throw CaptureError.storageUnavailable
            }
            available = free.int64Value
        }
        guard available >= minimum else { throw CaptureError.lowStorage }
    }

    nonisolated func audioRecorderDidFinishRecording(_ recorder: AVAudioRecorder, successfully flag: Bool) {
        Task { @MainActor [weak self] in
            guard let self, self.recorder === recorder else { return }
            let reachedLimit = self.elapsed >= self.maximumDuration - 1
            self.end(
                interrupted: !flag || !reachedLimit,
                explanation: reachedLimit && flag
                    ? "The four-hour limit was reached. Start another recording to continue."
                    : "Recording stopped unexpectedly. Check the saved audio before relying on it."
            )
        }
    }

    nonisolated func audioRecorderEncodeErrorDidOccur(_ recorder: AVAudioRecorder, error: Error?) {
        let explanation = "Recording stopped because the audio could not be written. \(error?.localizedDescription ?? "Check the saved audio and your available storage.")"
        Task { @MainActor [weak self] in
            guard let self, self.recorder === recorder else { return }
            self.end(interrupted: true, explanation: explanation)
        }
    }

    private enum CaptureError: LocalizedError {
        case noMicrophone, couldNotStart, lowStorage, storageUnavailable

        var errorDescription: String? {
            switch self {
            case .noMicrophone: return "No microphone is available. Check connected audio devices."
            case .couldNotStart: return "The microphone could not start. Close other recording apps and try again."
            case .lowStorage: return "At least 100 MB of free space is needed to start."
            case .storageUnavailable: return "Available storage could not be checked. Try again after unlocking this iPhone."
            }
        }
    }
}
