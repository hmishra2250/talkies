// talkies-systap: the speaker side of a meeting, without BlackHole (macOS 14.2+).
//
// Captures what the Mac plays through a Core Audio process tap and writes it to stdout as
// 16 kHz mono signed 16-bit PCM until it is stopped (SIGINT, SIGTERM or a closed pipe). Talkies
// feeds this to ffmpeg as the right channel of a meeting recording.
//
//   swiftc -O systap.swift -o talkies-systap
//   talkies-systap               stream PCM to stdout
//   talkies-systap --preflight   print authorized | denied | undetermined, without prompting
//   talkies-systap --test S      S seconds of samples that count up, through all but the tap
//
// "started host_ns=N" on stderr, before the first sample, is that sample's moment on the clock of
// CLOCK_UPTIME_RAW and Python's time.monotonic(); every later one is N plus its place in the
// stream, however slowly the stream is read. Writing has a queue of its own: when it shared the
// capture's, a reader that wasn't ready yet (a microphone still opening) held the capture up.
//
// The first capture asks for "System Audio Recording" permission. macOS asks the responsible
// app (Talkies, which launched us), and until the user answers no audio arrives. A keep-alive
// writes silence whenever real audio stops coming, so the microphone side of the recording
// never stalls behind the prompt, a device switch or anything else. It counts samples against
// the time since start, so the speaker side stays as long as the microphone side.
//
// A tap can also go on running and hand over nothing but zeros. Zeros are what a call app plays at
// its own volume of zero, too, so this can't be told apart from here; but a call that works is never
// exactly silent for long. After 20 s of it, with a program playing, the tap is made anew beside the
// old one and takes its place (SilenceWatchdog). "silent seconds=S playing=N" says what was seen.
//
// The tap and its aggregate device are private to this process: macOS removes them when it
// exits, so stopping is just exiting (tearing them down from an IO block can deadlock).
import AVFoundation
import CoreAudio
import Foundation

setvbuf(stderr, nil, _IONBF, 0)
func log(_ message: String) {
    // Not FileHandle, which aborts the program when nobody reads this any more: if Talkies dies,
    // the helper ends by itself, without a crash report.
    let line = Array("talkies-systap: \(message)\n".utf8)
    _ = Darwin.write(2, line, line.count)
}
func fail(_ message: String, _ status: OSStatus = 0) -> Never {
    log("error: \(message) (status \(status))")
    exit(2)
}

// CallbackWatchdog is driven on the IO queue. Audio amplitude never enters this policy.
// Three lifetime attempts prevent an unhealthy device from looping indefinitely.
struct CallbackWatchdog {
    var lastCallback: Double? = nil
    var retryAfter = 0.0
    var attempts = 0
    var recovering = false

    mutating func observed(at now: Double) { lastCallback = now }

    func needsCheck(at now: Double) -> Bool {
        guard let last = lastCallback else { return false }
        return !recovering && attempts < 3 && now - last >= 3 && now >= retryAfter
    }

    mutating func begin(at now: Double, authorized: Bool) -> Int? {
        guard needsCheck(at: now) else { return nil }
        guard authorized else {
            retryAfter = now + 10
            return nil
        }
        attempts += 1
        recovering = true
        retryAfter = now + 10 * Double(attempts)
        return attempts
    }

    mutating func finished() { recovering = false }
}

/// When to make the tap anew: it has given sound, then exact silence, while something plays. Further
/// apart each time, as the silence may well be the call's own.
struct SilenceWatchdog {
    var lastSound: Double? = nil
    var retryAfter = 0.0
    var attempts = 0

    mutating func heard(at now: Double) {
        lastSound = now
        retryAfter = 0
        attempts = 0
    }

    func silence(at now: Double) -> Double { lastSound.map { now - $0 } ?? 0 }

    mutating func begin(at now: Double, playing: () -> Int) -> Int? {
        guard silence(at: now) >= 20, now >= retryAfter else { return nil }
        let programs = playing()
        guard programs > 0 else {
            retryAfter = now + 5
            return nil
        }
        attempts += 1
        retryAfter = now + 30 * Double(1 << min(attempts, 4))
        return programs
    }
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
    // Older helpers already exit for --preflight. Negotiate without risking their
    // unknown-argument behavior, which would otherwise start a global capture.
    if CommandLine.arguments.contains("--app-scope-version") {
        print("app-scope-v1")
    } else {
        print(permission())
    }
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
let testSeconds = CommandLine.arguments.firstIndex(of: "--test").flatMap {
    Double(CommandLine.arguments.dropFirst($0 + 1).first ?? "")
}
let appArgument = CommandLine.arguments.firstIndex(of: "--app")
let checkedApp = CommandLine.arguments.firstIndex(of: "--check-app")
let appBundle = (appArgument ?? checkedApp).map { at -> String in
    guard CommandLine.arguments.indices.contains(at + 1) else { fail("app bundle ID is missing") }
    let value = CommandLine.arguments[at + 1]
    guard value.range(of: #"^[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$"#, options: .regularExpression) != nil
    else { fail("use an exact app bundle ID") }
    return value
}

// Resolve from Core Audio's process identity, never a window title or a process name.
func audioProcesses() -> [AudioObjectID] {
    var property = address(kAudioHardwarePropertyProcessObjectList)
    let system = AudioObjectID(kAudioObjectSystemObject)
    var bytes = UInt32(0)
    guard AudioObjectGetPropertyDataSize(system, &property, 0, nil, &bytes) == 0,
          bytes > 0 else { return [] }
    var objects = [AudioObjectID](repeating: 0, count: Int(bytes) / MemoryLayout<AudioObjectID>.size)
    guard AudioObjectGetPropertyData(system, &property, 0, nil, &bytes, &objects) == 0
    else { return [] }
    return objects.filter { object in
        guard object != kAudioObjectUnknown else { return false }
        guard let wanted = appBundle else { return true }
        var property = address(kAudioProcessPropertyBundleID)
        var bundle: CFString? = nil
        var size = UInt32(MemoryLayout<CFString?>.size)
        return AudioObjectGetPropertyData(object, &property, 0, nil, &size, &bundle) == 0
            && bundle.map { ($0 as String) == wanted } == true
    }
}
if checkedApp != nil {
    guard !audioProcesses().isEmpty else { fail("chosen app has no audio process; open its call first") }
    print("ready")
    exit(0)
}
let excluded: [AudioObjectID] = status == 0 && ownObject != kAudioObjectUnknown ? [ownObject] : []

// ---- 1. a private, global tap ------------------------------------------------------------------
func captureDescription() -> CATapDescription? {
    let result: CATapDescription
    if appBundle != nil {
        let processes = audioProcesses()
        guard !processes.isEmpty else { return nil }
        result = CATapDescription(stereoMixdownOfProcesses: processes)
        if #available(macOS 26.0, *) { result.isProcessRestoreEnabled = true }
    } else {
        result = CATapDescription(stereoGlobalTapButExcludeProcesses: excluded)
    }
    return result
}
guard let description = captureDescription() else {
    fail("chosen app has no audio process; system audio was not captured")
}
description.uuid = UUID()
description.isPrivate = true
description.muteBehavior = .unmuted
description.name = "Talkies meeting audio"
var tap = AudioObjectID(kAudioObjectUnknown)
status = testSeconds == nil ? AudioHardwareCreateProcessTap(description, &tap) : 0
if status != 0 { fail("could not create the process tap", status) }

var formatAddress = address(kAudioTapPropertyFormat)
var streamFormat = AudioStreamBasicDescription()
size = UInt32(MemoryLayout<AudioStreamBasicDescription>.size)
if testSeconds == nil {
    status = AudioObjectGetPropertyData(tap, &formatAddress, 0, nil, &size, &streamFormat)
} else {
    streamFormat = AudioStreamBasicDescription(
        mSampleRate: 16000, mFormatID: kAudioFormatLinearPCM,
        mFormatFlags: kAudioFormatFlagsNativeFloatPacked, mBytesPerPacket: 4, mFramesPerPacket: 1,
        mBytesPerFrame: 4, mChannelsPerFrame: 1, mBitsPerChannel: 32, mReserved: 0)
}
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
if testSeconds == nil {
    status = AudioHardwareCreateAggregateDevice(aggregateDescription as CFDictionary, &aggregate)
}
if status != 0 { AudioHardwareDestroyProcessTap(tap); fail("could not create the aggregate device", status) }

/// How many other programs play something now, silence included.
func playing() -> Int {
    return audioProcesses().filter { program in
        var running = address(kAudioProcessPropertyIsRunningOutput)
        var answer = UInt32(0)
        var length = UInt32(MemoryLayout<UInt32>.size)
        return program != ownObject && program != kAudioObjectUnknown
            && AudioObjectGetPropertyData(program, &running, 0, nil, &length, &answer) == 0
            && answer != 0
    }.count
}

func release() {
    AudioHardwareDestroyAggregateDevice(aggregate)
    AudioHardwareDestroyProcessTap(tap)
}

// ---- 3. convert to 16 kHz mono s16le and write --------------------------------------------------
guard let firstFormat = AVAudioFormat(streamDescription: &streamFormat),
      let outputFormat = AVAudioFormat(
          commonFormat: .pcmFormatInt16, sampleRate: 16000, channels: 1, interleaved: true),
      let firstConverter = AVAudioConverter(from: firstFormat, to: outputFormat)
else { release(); fail("could not set up the audio converter") }
firstConverter.downmix = true
// Both change when the output device does (AirPods at 24 kHz, a USB headset); only on `queue`.
var inputFormat = firstFormat
var converter = firstConverter

let stdout = FileHandle.standardOutput
signal(SIGPIPE, SIG_IGN)
let queue = DispatchQueue(label: "talkies.systap", qos: .userInitiated)
// AudioDeviceStop can wait on an IO callback. Never call it from that callback's queue.
let recoveryQueue = DispatchQueue(label: "talkies.systap.recovery", qos: .utility)
var watchdog = CallbackWatchdog()  // queue only
var silence = SilenceWatchdog()  // queue only
var current = 0  // which tap is written, counted from the first; queue only
var remaking = false  // queue only
let started = DispatchTime.now()
var lastWrite = started  // touched only on `queue`
var written = 0  // samples written so far; touched only on `queue`
var callbacks = 0
var convertedSamples = 0
var nonzeroSamples = 0
var lastReport = started

// Only this queue waits for the reader. What it hasn't written yet stays in memory, 32 kB for
// each second the reader is behind; past ten minutes the reader is gone for good.
let writing = DispatchQueue(label: "talkies.systap.writing", qos: .userInitiated)
let waiting = UnsafeMutablePointer<Int64>.allocate(capacity: 1)  // bytes; atomic
waiting.initialize(to: 0)

func write(_ data: Data) {
    if written == 0 { log("started host_ns=\(started.uptimeNanoseconds)") }
    written += data.count / 2
    lastWrite = DispatchTime.now()
    guard OSAtomicAdd64Barrier(Int64(data.count), waiting) < 600 * 32000 else {
        fail("nothing has read the audio for ten minutes")
    }
    writing.async {
        do {
            try stdout.write(contentsOf: data)
        } catch {
            exit(0)  // Talkies closed the pipe: the recording is over
        }
        OSAtomicAdd64Barrier(-Int64(data.count), waiting)
    }
}

/// Silence up to where sound captured at `host` (nanoseconds) belongs, before it is written.
func catchUp(to host: UInt64) {
    guard host > started.uptimeNanoseconds else { return }
    let short = Int(Double(host - started.uptimeNanoseconds) / 1e9 * 16000) - written
    if short > 1600 { write(Data(count: short * 2)) }  // 0.1 s: never for clocks drifting apart
}

/// The format a tap hands over now, and a converter from it.
func converting(_ tap: AudioObjectID) -> (AVAudioFormat, AVAudioConverter)? {
    var given = AudioStreamBasicDescription()
    var length = UInt32(MemoryLayout<AudioStreamBasicDescription>.size)
    var where_ = address(kAudioTapPropertyFormat)
    guard AudioObjectGetPropertyData(tap, &where_, 0, nil, &length, &given) == 0,
          let format = AVAudioFormat(streamDescription: &given),
          let next = AVAudioConverter(from: format, to: outputFormat) else { return nil }
    next.downmix = true
    return (format, next)
}

/// Follow a tap's format when the output device changes, on the same queue as the IO block.
func followFormat(of tap: AudioObjectID, number: Int) {
    var where_ = address(kAudioTapPropertyFormat)
    AudioObjectAddPropertyListenerBlock(tap, &where_, queue) { _, _ in
        guard number == current, let (format, next) = converting(tap) else { return }
        inputFormat = format
        converter = next
        log("output format changed: \(format)")
    }
}
followFormat(of: tap, number: 0)

var timebase = mach_timebase_info_data_t()
mach_timebase_info(&timebase)

/// One buffer from the tap, on `queue`.
func receive(_ input: UnsafePointer<AudioBufferList>, _ time: AudioTimeStamp) {
    // Even a zero-filled or unusable buffer proves the callback is still running.
    watchdog.observed(at: Double(DispatchTime.now().uptimeNanoseconds) / 1e9)
    callbacks += 1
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
        let count = Int(converted.frameLength)
        convertedSamples += count
        let sounding = UnsafeBufferPointer(start: samples[0], count: count).reduce(0) {
            $0 + ($1 == 0 ? 0 : 1)
        }
        nonzeroSamples += sounding
        if sounding > 0 {
            if silence.attempts > 0 { log("sound again") }
            silence.heard(at: Double(DispatchTime.now().uptimeNanoseconds) / 1e9)
        }
        if time.mFlags.contains(.hostTimeValid) {
            catchUp(to: time.mHostTime * UInt64(timebase.numer) / UInt64(timebase.denom))
        }
        write(Data(bytes: samples[0], count: count * 2))
    }
}
var ioProc: AudioDeviceIOProcID?
if testSeconds == nil {
    status = AudioDeviceCreateIOProcIDWithBlock(&ioProc, aggregate, queue) { _, input, time, _, _ in
        if current == 0 { receive(input, time.pointee) }
    }
}
if status != 0 { release(); fail("could not attach to the aggregate device", status) }

/// Make the tap anew beside the one that hands over only silence, and write that one from then on.
/// On `recoveryQueue`. When any step fails the old one stays, and nothing was lost by trying.
func remake(number: Int) {
    guard let again = captureDescription() else {
        log("capture chosen app unavailable; keeping scoped capture")
        queue.async { remaking = false; watchdog.finished() }
        return
    }
    again.uuid = UUID()
    again.isPrivate = true
    again.muteBehavior = .unmuted
    again.name = "Talkies meeting audio"
    var newTap = AudioObjectID(kAudioObjectUnknown)
    var newDevice = AudioObjectID(kAudioObjectUnknown)
    var newProc: AudioDeviceIOProcID?
    var status = AudioHardwareCreateProcessTap(again, &newTap)
    let ready = status == 0 ? converting(newTap) : nil
    if ready != nil {
        var device = aggregateDescription
        device[kAudioAggregateDeviceUIDKey] = UUID().uuidString
        device[kAudioAggregateDeviceTapListKey] = [
            [kAudioSubTapDriftCompensationKey: true, kAudioSubTapUIDKey: again.uuid.uuidString]
        ]
        status = AudioHardwareCreateAggregateDevice(device as CFDictionary, &newDevice)
    }
    if status == 0, ready != nil {
        status = AudioDeviceCreateIOProcIDWithBlock(&newProc, newDevice, queue) { _, input, time, _, _ in
            if current == number { receive(input, time.pointee) }
        }
    }
    if status == 0, ready != nil { status = AudioDeviceStart(newDevice, newProc) }
    guard status == 0, let (format, next) = ready else {
        if let newProc { AudioDeviceDestroyIOProcID(newDevice, newProc) }
        AudioHardwareDestroyAggregateDevice(newDevice)
        AudioHardwareDestroyProcessTap(newTap)
        log("could not make the tap anew (status \(status))")
        queue.async { remaking = false }
        return
    }
    let old = queue.sync {
        let old = (tap, aggregate, ioProc)
        (tap, aggregate, ioProc) = (newTap, newDevice, newProc)
        (inputFormat, converter, current, remaking) = (format, next, number, false)
        return old
    }
    followFormat(of: newTap, number: number)
    log("the tap was made anew")
    if let proc = old.2 {
        AudioDeviceStop(old.1, proc)
        AudioDeviceDestroyIOProcID(old.1, proc)
    }
    AudioHardwareDestroyAggregateDevice(old.1)
    AudioHardwareDestroyProcessTap(old.0)
}

// Keep-alive: if no audio has come for a while, write the missing time as silence, counted
// in samples since start so that rounding never makes the speaker side drift short.
let keepAlive = DispatchSource.makeTimerSource(queue: queue)
keepAlive.schedule(deadline: .now() + .milliseconds(100), repeating: .milliseconds(100))
keepAlive.setEventHandler {
    let now = DispatchTime.now().uptimeNanoseconds
    let seconds = Double(now) / 1e9
    if Double(now - lastReport.uptimeNanoseconds) / 1e9 >= 30 {
        // Counts only. Zero samples can be a muted call, even with a healthy callback.
        let gap = watchdog.lastCallback.map { Int((seconds - $0) * 1000) } ?? -1
        if silence.silence(at: seconds) >= 20 {
            log("silent seconds=\(Int(silence.silence(at: seconds))) playing=\(playing())")
        }
        log("health callbacks=\(callbacks) callback_gap_ms=\(gap) received_samples=\(convertedSamples) nonzero_samples=\(nonzeroSamples) padded_samples=\(written - convertedSamples) restarts=\(watchdog.attempts)")
        lastReport = DispatchTime.now()
    }
    if let callback = ioProc, !remaking, watchdog.needsCheck(at: seconds),
       let attempt = watchdog.begin(at: seconds, authorized: permission() == "authorized") {
        // Reuse the existing IOProc, tap, device and pipe. Permission prompts and a silent
        // call cannot trigger this, because a callback must have run and then stopped.
        log("capture callbacks stalled; restarting IO (attempt \(attempt)/3)")
        let device = aggregate
        recoveryQueue.async {
            let stopped = AudioDeviceStop(device, callback)
            var restarted: OSStatus? = nil
            if stopped == 0 {
                queue.sync { converter.reset() }
                restarted = AudioDeviceStart(device, callback)
            }
            queue.async {
                watchdog.finished()
                let startStatus = restarted.map { String($0) } ?? "skipped"
                log("capture IO restart complete (stop \(stopped), start \(startStatus))")
            }
        }
    }
    if testSeconds == nil, !remaking, !watchdog.recovering,
       let programs = silence.begin(at: seconds, playing: playing) {
        log("silent seconds=\(Int(silence.silence(at: seconds))) playing=\(programs); making the tap anew")
        remaking = true
        let number = current + 1
        recoveryQueue.async { remake(number: number) }
    }
    guard Double(now - lastWrite.uptimeNanoseconds) / 1e9 >= 0.25 else { return }
    let expected = Int(Double(now - started.uptimeNanoseconds) / 1e9 * 16000)
    if expected > written {
        write(Data(count: (expected - written) * 2))
    }
}
keepAlive.resume()

if let testSeconds {
    // Buffers of 10 ms at a device's pace, each sample its place in the stream (1 to 32767).
    let first = Double(DispatchTime.now().uptimeNanoseconds)
    Thread.detachNewThread {
        let data = UnsafeMutablePointer<Float>.allocate(capacity: 160)
        for block in 0..<Int(testSeconds * 100) {
            let at = first + Double(block) * 1e7
            while Double(DispatchTime.now().uptimeNanoseconds) < at + 1e7 { usleep(1000) }
            for index in 0..<160 { data[index] = Float((block * 160 + index) % 32767 + 1) / 32768 }
            var list = AudioBufferList(
                mNumberBuffers: 1,
                mBuffers: AudioBuffer(mNumberChannels: 1, mDataByteSize: 640, mData: data))
            var time = AudioTimeStamp()
            time.mFlags = .hostTimeValid
            time.mHostTime = UInt64(at) * UInt64(timebase.denom) / UInt64(timebase.numer)
            queue.sync { receive(&list, time) }
        }
        queue.sync { log("done written=\(written)") }
        writing.sync {}
        exit(0)
    }
} else {
    status = AudioDeviceStart(aggregate, ioProc)
}
if status != 0 { release(); fail("could not start capturing", status) }

// ---- 4. run until stopped ----------------------------------------------------------------------
for stopSignal in [SIGINT, SIGTERM] {
    signal(stopSignal, SIG_IGN)
    let source = DispatchSource.makeSignalSource(signal: stopSignal, queue: .main)
    source.setEventHandler {
        // The private tap and device go with the process: stopping them can block. What was
        // captured until now is written first, for as long as someone reads it.
        queue.async {
            log("done written=\(written)")
            writing.async { exit(0) }
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 1) { exit(0) }
    }
    source.resume()
    _ = Unmanaged.passRetained(source)
}
dispatchMain()
