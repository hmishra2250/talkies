// talkies-systap: the speaker side of a meeting, without BlackHole (macOS 14.2+).
//
// Captures what the Mac plays through a Core Audio process tap and writes it to stdout as
// 16 kHz mono signed 16-bit PCM until it is stopped (SIGINT, SIGTERM or a closed pipe). Talkies
// feeds this to ffmpeg as the right channel of a meeting recording.
//
//   swiftc -O systap.swift -o talkies-systap
//   talkies-systap               stream PCM to stdout
//   talkies-systap --preflight   print authorized | denied | undetermined, without prompting
//
// The first capture asks for "System Audio Recording" permission. macOS asks the responsible
// app (Talkies, which launched us), and until the user answers no audio arrives. A keep-alive
// writes silence whenever real audio stops coming, so the microphone side of the recording
// never stalls behind the prompt, a device switch or anything else.
import AVFoundation
import CoreAudio
import Foundation

setvbuf(stderr, nil, _IONBF, 0)
func log(_ message: String) {
    FileHandle.standardError.write(("talkies-systap: " + message + "\n").data(using: .utf8)!)
}
func fail(_ message: String, _ status: OSStatus = 0) -> Never {
    log("error: \(message) (status \(status))")
    exit(2)
}

// ---- permission, without prompting (private but stable TCC call, as AudioCap uses) ----------
func permission() -> String {
    guard let tcc = dlopen("/System/Library/PrivateFrameworks/TCC.framework/Versions/A/TCC", RTLD_NOW),
          let symbol = dlsym(tcc, "TCCAccessPreflight") else { return "unknown" }
    typealias Preflight = @convention(c) (CFString, CFDictionary?) -> Int32
    switch unsafeBitCast(symbol, to: Preflight.self)("kTCCServiceAudioCapture" as CFString, nil) {
    case 0: return "authorized"
    case 1: return "denied"
    default: return "undetermined"
    }
}
if CommandLine.arguments.contains("--preflight") {
    print(permission())
    exit(0)
}

func address(_ selector: AudioObjectPropertySelector) -> AudioObjectPropertyAddress {
    AudioObjectPropertyAddress(
        mSelector: selector, mScope: kAudioObjectPropertyScopeGlobal,
        mElement: kAudioObjectPropertyElementMain)
}

// Leave our own process out of the tap.
var translate = address(kAudioHardwarePropertyTranslatePIDToProcessObject)
var ownPid = getpid()
var ownObject = AudioObjectID(kAudioObjectUnknown)
var size = UInt32(MemoryLayout<AudioObjectID>.size)
var status = AudioObjectGetPropertyData(
    AudioObjectID(kAudioObjectSystemObject), &translate, UInt32(MemoryLayout<pid_t>.size),
    &ownPid, &size, &ownObject)
let excluded: [AudioObjectID] = status == 0 && ownObject != kAudioObjectUnknown ? [ownObject] : []

// ---- 1. a private, global tap ------------------------------------------------------------------
let description = CATapDescription(stereoGlobalTapButExcludeProcesses: excluded)
description.uuid = UUID()
description.isPrivate = true
description.muteBehavior = .unmuted
description.name = "Talkies meeting audio"
var tap = AudioObjectID(kAudioObjectUnknown)
status = AudioHardwareCreateProcessTap(description, &tap)
if status != 0 { fail("could not create the process tap", status) }

var formatAddress = address(kAudioTapPropertyFormat)
var streamFormat = AudioStreamBasicDescription()
size = UInt32(MemoryLayout<AudioStreamBasicDescription>.size)
status = AudioObjectGetPropertyData(tap, &formatAddress, 0, nil, &size, &streamFormat)
if status != 0 { AudioHardwareDestroyProcessTap(tap); fail("could not read the tap format", status) }

// ---- 2. a private aggregate device holding the tap ---------------------------------------------
// TapAutoStart false keeps the device running (silence-filled) even while nothing plays.
let aggregateDescription: [String: Any] = [
    kAudioAggregateDeviceNameKey: "Talkies meeting audio",
    kAudioAggregateDeviceUIDKey: UUID().uuidString,
    kAudioAggregateDeviceIsPrivateKey: true,
    kAudioAggregateDeviceIsStackedKey: false,
    kAudioAggregateDeviceTapAutoStartKey: false,
    kAudioAggregateDeviceTapListKey: [
        [kAudioSubTapDriftCompensationKey: true, kAudioSubTapUIDKey: description.uuid.uuidString]
    ],
]
var aggregate = AudioObjectID(kAudioObjectUnknown)
status = AudioHardwareCreateAggregateDevice(aggregateDescription as CFDictionary, &aggregate)
if status != 0 { AudioHardwareDestroyProcessTap(tap); fail("could not create the aggregate device", status) }

func release() {
    AudioHardwareDestroyAggregateDevice(aggregate)
    AudioHardwareDestroyProcessTap(tap)
}

// ---- 3. convert to 16 kHz mono s16le and write --------------------------------------------------
guard let inputFormat = AVAudioFormat(streamDescription: &streamFormat),
      let outputFormat = AVAudioFormat(
          commonFormat: .pcmFormatInt16, sampleRate: 16000, channels: 1, interleaved: true),
      let converter = AVAudioConverter(from: inputFormat, to: outputFormat)
else { release(); fail("could not set up the audio converter") }
converter.downmix = true

let stdout = FileHandle.standardOutput
signal(SIGPIPE, SIG_IGN)
let queue = DispatchQueue(label: "talkies.systap", qos: .userInitiated)
var lastWrite = DispatchTime.now()  // touched only on `queue`

func write(_ data: Data) {
    do {
        try stdout.write(contentsOf: data)
    } catch {
        release()  // Talkies closed the pipe: the recording is over
        exit(0)
    }
    lastWrite = DispatchTime.now()
}

var ioProc: AudioDeviceIOProcID?
status = AudioDeviceCreateIOProcIDWithBlock(&ioProc, aggregate, queue) { _, input, _, _, _ in
    guard let buffer = AVAudioPCMBuffer(
        pcmFormat: inputFormat, bufferListNoCopy: input, deallocator: nil) else { return }
    let capacity = AVAudioFrameCount(Double(buffer.frameLength) * 16000 / inputFormat.sampleRate) + 32
    guard let converted = AVAudioPCMBuffer(pcmFormat: outputFormat, frameCapacity: capacity) else { return }
    var fed = false
    var error: NSError?
    converter.convert(to: converted, error: &error) { _, inputStatus in
        if fed {
            inputStatus.pointee = .noDataNow
            return nil
        }
        fed = true
        inputStatus.pointee = .haveData
        return buffer
    }
    if converted.frameLength > 0, let samples = converted.int16ChannelData {
        write(Data(bytes: samples[0], count: Int(converted.frameLength) * 2))
    }
}
if status != 0 { release(); fail("could not attach to the aggregate device", status) }

// Keep-alive: if no audio has been written for a while, write the missing time as silence.
let keepAlive = DispatchSource.makeTimerSource(queue: queue)
keepAlive.schedule(deadline: .now() + .milliseconds(100), repeating: .milliseconds(100))
keepAlive.setEventHandler {
    let gap = Double(DispatchTime.now().uptimeNanoseconds - lastWrite.uptimeNanoseconds) / 1e9
    if gap >= 0.25 {
        write(Data(count: Int(gap * 16000) * 2))
    }
}
keepAlive.resume()

status = AudioDeviceStart(aggregate, ioProc)
if status != 0 { release(); fail("could not start capturing", status) }

// ---- 4. run until stopped ----------------------------------------------------------------------
for stopSignal in [SIGINT, SIGTERM] {
    signal(stopSignal, SIG_IGN)
    let source = DispatchSource.makeSignalSource(signal: stopSignal, queue: .main)
    source.setEventHandler {
        // Stopping can block while a permission prompt is open; Talkies kills us if so.
        AudioDeviceStop(aggregate, ioProc)
        if let ioProc { AudioDeviceDestroyIOProcID(aggregate, ioProc) }
        release()
        exit(0)
    }
    source.resume()
    _ = Unmanaged.passRetained(source)
}
dispatchMain()
