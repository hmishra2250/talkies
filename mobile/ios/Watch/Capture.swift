import AVFoundation
import Combine
import Foundation
import WatchKit

/// The watch owns this recorder independently of the paired iPhone.
@MainActor
final class WatchCapture: NSObject, ObservableObject, AVAudioRecorderDelegate {
    static let shared = WatchCapture()
    @Published private(set) var recording = false
    @Published private(set) var busy = false
    @Published private(set) var elapsed: TimeInterval = 0
    @Published private(set) var level: Float = 0
    @Published private(set) var revision = 0
    @Published private(set) var needsSaveRetry = false
    @Published var message: String?
    private let session = AVAudioSession.sharedInstance()
    private var recorder: AVAudioRecorder?
    private var pending: URL?
    private var timer: Timer?
    private var attempt = UUID()
    private var observers: [NSObjectProtocol] = []
    private var nextSpaceCheck: TimeInterval = 0
    private var pendingInterrupted = false

    private override init() {
        super.init()
        for name in [AVAudioSession.interruptionNotification, AVAudioSession.mediaServicesWereLostNotification,
                     AVAudioSession.mediaServicesWereResetNotification] {
            observers.append(NotificationCenter.default.addObserver(forName: name, object: session, queue: .main) { [weak self] notification in
                let raw = (notification.userInfo?[AVAudioSessionInterruptionTypeKey] as? NSNumber)?.uintValue
                if notification.name == AVAudioSession.interruptionNotification,
                   raw != AVAudioSession.InterruptionType.began.rawValue { return }
                Task { @MainActor [weak self] in self?.stop(interrupted: true) }
            })
        }
        observers.append(NotificationCenter.default.addObserver(forName: AVAudioSession.routeChangeNotification,
                                                              object: session, queue: .main) { [weak self] notification in
            let raw = (notification.userInfo?[AVAudioSessionRouteChangeReasonKey] as? NSNumber)?.uintValue
            guard raw == AVAudioSession.RouteChangeReason.oldDeviceUnavailable.rawValue else { return }
            Task { @MainActor [weak self] in self?.stop(interrupted: true) }
        })
    }

    func toggle() async {
        if recording || busy { stop() }
        else { await start() }
    }

    func start() async {
        guard !recording, !busy, !Task.isCancelled else { return }
        if pending != nil {
            savePending()
            guard pending == nil else { return }
        }
        busy = true
        message = nil
        let token = UUID()
        attempt = token
        let granted = await AVAudioApplication.requestRecordPermission()
        guard token == attempt else { return }
        guard !Task.isCancelled else {
            busy = false
            message = "Recording cancelled."
            return
        }
        guard granted else {
            busy = false
            message = "Allow Microphone for Talkies in the watch Settings app."
            WKInterfaceDevice.current().play(.failure)
            return
        }
        do {
            try checkSpace(minimum: 64 * 1_024 * 1_024)
            try session.setCategory(.record, mode: .default)
            // Where the watch allows it, ringing alone does not interrupt the microphone.
            try? session.setPrefersNoInterruptionsFromSystemAlerts(true)
            try session.setActive(true)
            guard session.isInputAvailable else { throw Failure("No microphone is available.") }
            let url = try Library.begin()
            pending = url
            let next = try AVAudioRecorder(url: url, settings: [
                AVFormatIDKey: kAudioFormatLinearPCM, AVSampleRateKey: 16_000.0,
                AVNumberOfChannelsKey: 1, AVLinearPCMBitDepthKey: 16,
                AVLinearPCMIsFloatKey: false, AVLinearPCMIsBigEndianKey: false
            ])
            recorder = next
            next.delegate = self
            next.isMeteringEnabled = true
            guard next.prepareToRecord() else { throw Failure("The watch could not prepare the microphone.") }
            try Task.checkCancellation()
            guard next.record(forDuration: 2 * 60 * 60), next.isRecording else {
                throw Failure("The watch could not start recording.")
            }
            try Task.checkCancellation()
            elapsed = 0
            level = 0
            nextSpaceCheck = 0
            pendingInterrupted = false
            recording = true
            busy = false
            WKInterfaceDevice.current().play(.start)
            let pulse = Timer(timeInterval: 0.2, repeats: true) { [weak self] _ in
                Task { @MainActor [weak self] in self?.update() }
            }
            timer = pulse
            RunLoop.main.add(pulse, forMode: .common)
        } catch {
            if let pending, !FileManager.default.fileExists(atPath: pending.path) { self.pending = nil }
            stop(interrupted: true)
            if !needsSaveRetry {
                message = error is CancellationError ? "Recording cancelled. Any captured audio was saved." : error.localizedDescription
            }
        }
    }

    func stop(interrupted: Bool = false) {
        attempt = UUID()
        let hadRecording = recording
        recording = false
        busy = false
        timer?.invalidate()
        timer = nil
        if let recorder {
            elapsed = max(elapsed, recorder.currentTime)
            recorder.delegate = nil
            recorder.stop()
        }
        recorder = nil
        level = 0
        pendingInterrupted = pendingInterrupted || interrupted
        try? session.setActive(false, options: .notifyOthersOnDeactivation)
        if pending != nil { savePending() }
        if hadRecording { WKInterfaceDevice.current().play(interrupted ? .failure : .stop) }
    }

    func savePending() {
        guard !recording, let pending else { return }
        busy = true
        do {
            let saved = try Library.finish(pending, interrupted: pendingInterrupted)
            self.pending = nil
            needsSaveRetry = false
            revision += 1
            message = pendingInterrupted ? "Recording was interrupted. Review the saved ending." : "Saved on this watch."
            WatchTransfer.shared.saved(saved)
        } catch Library.Failure.emptyRecording {
            self.pending = nil
            needsSaveRetry = false
            message = "No audio was captured. Try another recording."
        } catch {
            needsSaveRetry = true
            message = "Audio is kept on the watch. Tap Retry saving. \(error.localizedDescription)"
        }
        busy = false
    }

    private func update() {
        guard recording, let recorder else { return }
        guard recorder.isRecording else { stop(interrupted: true); return }
        elapsed = recorder.currentTime
        recorder.updateMeters()
        level = min(1, max(0, (recorder.averagePower(forChannel: 0) + 50) / 50))
        if elapsed >= nextSpaceCheck {
            nextSpaceCheck = elapsed + 5
            do { try checkSpace(minimum: 16 * 1_024 * 1_024) }
            catch {
                stop(interrupted: true)
                if !needsSaveRetry { message = "Recording saved because watch storage is low." }
            }
        }
    }

    private func checkSpace(minimum: Int64) throws {
        let attributes = try FileManager.default.attributesOfFileSystem(forPath: NSHomeDirectory())
        guard let free = attributes[.systemFreeSize] as? NSNumber, free.int64Value >= minimum else {
            throw Failure("Free some watch storage before recording.")
        }
    }

    nonisolated func audioRecorderDidFinishRecording(_ recorder: AVAudioRecorder, successfully flag: Bool) {
        Task { @MainActor [weak self] in
            guard let self, self.recorder === recorder else { return }
            self.stop(interrupted: !flag)
        }
    }

    nonisolated func audioRecorderEncodeErrorDidOccur(_ recorder: AVAudioRecorder, error: Error?) {
        Task { @MainActor [weak self] in
            guard let self, self.recorder === recorder else { return }
            self.stop(interrupted: true)
        }
    }

    struct Failure: LocalizedError {
        let errorDescription: String?
        init(_ text: String) { errorDescription = text }
    }
}
