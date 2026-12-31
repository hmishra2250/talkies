import AVFoundation
import Foundation
import UIKit

/// Optional short cues play before or after the recorder owns its microphone.
@MainActor
final class RecordingFeedback {
    enum Cue { case start, stop, error }

    private var player: AVAudioPlayer?
    private var ownsSession = false
    private var identity = UUID()

    func haptic(_ cue: Cue) {
        let preferences = UserDefaults.standard
        guard preferences.object(forKey: "recordingHapticsEnabled") == nil
                || preferences.bool(forKey: "recordingHapticsEnabled") else { return }
        switch cue {
        case .start: UIImpactFeedbackGenerator(style: .medium).impactOccurred()
        case .stop: UINotificationFeedbackGenerator().notificationOccurred(.success)
        case .error: UINotificationFeedbackGenerator().notificationOccurred(.warning)
        }
    }

    func play(_ cue: Cue) async {
        cancel()
        guard UserDefaults.standard.bool(forKey: "recordingSoundsEnabled"), !Task.isCancelled else { return }
        let token = UUID()
        identity = token
        let session = AVAudioSession.sharedInstance()
        do {
            // Ambient mixes with other media and obeys the Ring/Silent switch.
            try session.setCategory(.ambient, mode: .default)
            try session.setActive(true)
            ownsSession = true
            let next = try AVAudioPlayer(data: Self.wave(cue))
            next.volume = 0.45
            player = next
            guard next.play() else { cancel(); return }
            let deadline = Date().addingTimeInterval(0.35)
            repeat {
                try await Task.sleep(nanoseconds: 10_000_000)
                guard identity == token else { return }
            } while next.isPlaying && Date() < deadline
            // Let the short cue decay before the caller opens the microphone.
            if cue == .start { try await Task.sleep(nanoseconds: 60_000_000) }
        } catch {
            // Cue or output failures never prevent recording.
        }
        guard identity == token else { return }
        cancel()
    }

    func cancel() {
        identity = UUID()
        player?.stop()
        player = nil
        if ownsSession {
            try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
            ownsSession = false
        }
    }

    /// A brief original rising, falling or low pulse. PCM stays in memory.
    static func wave(_ cue: Cue) -> Data {
        let rate = 16_000
        let samples = 1_920
        var audio = Data()
        func little(_ value: UInt32, bytes: Int) {
            for index in 0..<bytes { audio.append(UInt8(truncatingIfNeeded: value >> (index * 8))) }
        }
        audio.append(Data("RIFF".utf8)); little(UInt32(36 + samples * 2), bytes: 4)
        audio.append(Data("WAVEfmt ".utf8)); little(16, bytes: 4)
        little(1, bytes: 2); little(1, bytes: 2)
        little(UInt32(rate), bytes: 4); little(UInt32(rate * 2), bytes: 4)
        little(2, bytes: 2); little(16, bytes: 2)
        audio.append(Data("data".utf8)); little(UInt32(samples * 2), bytes: 4)
        var phase = 0.0
        for index in 0..<samples {
            let fraction = Double(index) / Double(samples - 1)
            let frequency: Double
            switch cue {
            case .start: frequency = 620 + 260 * fraction
            case .stop: frequency = 880 - 260 * fraction
            case .error: frequency = 340
            }
            phase += 2 * .pi * frequency / Double(rate)
            let envelope = min(1, min(Double(index) / 160, Double(samples - index - 1) / 320))
            let sample = Int16(sin(phase) * envelope * 9_000)
            little(UInt32(UInt16(bitPattern: sample)), bytes: 2)
        }
        return audio
    }
}
