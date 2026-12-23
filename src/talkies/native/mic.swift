// talkies-mic: the microphone, with nothing lost.
//
// Writes one microphone to stdout as 16 kHz mono signed 16-bit PCM until it is stopped (SIGINT,
// SIGTERM or a closed pipe). Everything captured before the stop is written before it exits.
//
//   swiftc -O mic.swift -o talkies-mic
//   talkies-mic                      the system's default input
//   talkies-mic --device NAME        an input by the name Settings lists (or its index there)
//   talkies-mic --list               the inputs, one JSON object a line; opens nothing
//   talkies-mic --test KIND ...      a generated input instead of a device (see TestInput)
//
// Why it exists: FFmpeg's avfoundation input keeps one waiting buffer and replaces it every 10.7
// ms, read or not, so a reader that sleeps 10 ms between looks lost 11 to 13% of every recording.
// Here each buffer is copied, inside Core Audio's own callback, into a ring that holds over 20
// seconds, and another thread converts and writes it. A reader has to stall for longer than that
// before a sample is lost, and then the loss is counted, said on stderr and written as silence,
// so what follows keeps its place in time.
//
// The device is read with a HAL IOProc, the layer under both the HAL output unit and
// AVAudioEngine. An engine's tap hands over 100 ms buffers it allocates, and the engine stops
// itself when a device changes; the output unit adds a render call per buffer and nothing this
// needs. The callback allocates nothing, takes no lock and calls nothing that might.
//
// What it says on stderr, one line each, all starting "talkies-mic: ":
//   asking                           the device was found; macOS asks the user whether Talkies
//                                    may use the microphone, and nothing is opened until then
//   refused reason=R                 it may not: denied | restricted (exit status 3)
//   opening                          the device was found and is being started
//   started host_ns=N rate=R channels=C
//                                    N is the moment of the first sample written, on the clock
//                                    of CLOCK_UPTIME_RAW and Python's time.monotonic()
//   sound host_ns=N                  the first sample that isn't zero (a headset's microphone
//                                    being switched on delivers zeros)
//   lost frames=N seconds=S          the ring overflowed, or the device skipped, since last said
//   device changed reason=R          format: it has another sample rate; stalled: it was opened
//                                    again; default: the system chose another. What is missing
//                                    meanwhile is written as silence once sound is back
//   health ...                       every 30 s, counts only
//   ended reason=R                   it stops by itself: unplugged | stalled | closed
//   done written=N silence=N lost=N seconds_lost=S gaps=S
//   error: ...                       it could not start (exit status 2)
import AVFoundation
import CoreAudio
import Foundation

setvbuf(stderr, nil, _IONBF, 0)
func log(_ message: String) {
    // Not FileHandle, which aborts the program when nobody reads this any more: if Talkies dies,
    // the helper ends by itself, without a crash report.
    let line = Array("talkies-mic: \(message)\n".utf8)
    _ = Darwin.write(2, line, line.count)
}
func fail(_ message: String) -> Never {
    log("error: \(message)")
    exit(2)
}

let outputRate = 16000.0

// ---- time ---------------------------------------------------------------------------------------
// Host time in seconds. A test can run faster than real time: its clock then does too.
var timebase = mach_timebase_info_data_t()
mach_timebase_info(&timebase)
let secondsPerTick = Double(timebase.numer) / Double(timebase.denom) / 1e9
let launched = Double(mach_absolute_time()) * secondsPerTick
var pace = 1.0
func seconds(_ hostTime: UInt64) -> Double { Double(hostTime) * secondsPerTick }
func now() -> Double { launched + (seconds(mach_absolute_time()) - launched) * pace }

// ---- the ring -----------------------------------------------------------------------------------
// One producer (Core Audio's thread), one consumer (the writer). Samples are mono floats at the
// device's rate; a block says where a callback's samples lie and when they were captured. The
// producer fills both, then publishes the block by raising `head`; only then may the consumer
// look. Plain memory, touched and wired before the device starts, so the callback never faults.
struct Block {
    var start: Int64  // index of the first sample, counted since the start
    var frames: Int32
    var run: Int32  // which opening of the device it came from
    var rate: Double
    var sampleTime: Double  // the device's own count of samples: a jump is a loss
    var host: UInt64
    var lost: Int64  // frames the ring had had no room for, by then
}
let ringSamples: Int64 = 1 << 20  // 21.8 s at 48 kHz
let ringBlocks: Int64 = 1 << 14  // as long, even with buffers of 64 frames

let samples = UnsafeMutablePointer<Float>.allocate(capacity: Int(ringSamples))
samples.initialize(repeating: 0, count: Int(ringSamples))
let blocks = UnsafeMutablePointer<Block>.allocate(capacity: Int(ringBlocks))
blocks.initialize(
    repeating: Block(start: 0, frames: 0, run: 0, rate: 0, sampleTime: 0, host: 0, lost: 0),
    count: Int(ringBlocks))
mlock(samples, Int(ringSamples) * MemoryLayout<Float>.stride)
mlock(blocks, Int(ringBlocks) * MemoryLayout<Block>.stride)

// Counters shared between threads, each on a cache line of its own.
enum Counter: Int {
    case head  // blocks published (producer)
    case tail  // blocks consumed (writer)
    case freed  // samples consumed (writer)
    case lost  // frames the ring had no room for (producer)
    case callbacks  // (producer)
    case sound  // host time of the first sample that isn't zero (producer)
    case finished  // 1: nothing more is coming (control)
}
let counters = UnsafeMutablePointer<Int64>.allocate(capacity: 16 * 8)
counters.initialize(repeating: 0, count: 16 * 8)

// OSAtomic rather than the Synchronization module, which needs macOS 15. Lock-free, full barrier.
@inline(__always)
func add(_ value: Int64, _ base: UnsafeMutablePointer<Int64>, _ counter: Counter) -> Int64 {
    OSAtomicAdd64Barrier(value, base + counter.rawValue * 16)
}
@inline(__always)
func load(_ base: UnsafeMutablePointer<Int64>, _ counter: Counter) -> Int64 { add(0, base, counter) }

// What the callback is given: raw pointers and numbers only, so it retains and releases nothing.
struct Run {
    let samples: UnsafeMutablePointer<Float>
    let blocks: UnsafeMutablePointer<Block>
    let counters: UnsafeMutablePointer<Int64>
    let number: Int32
    var rate: Double  // changed under the callback when the device's is: one aligned store
}
// Samples stored so far. Only the producer reads or writes it, but it outlives each run.
let stored = UnsafeMutablePointer<Int64>.allocate(capacity: 1)
stored.initialize(to: 0)

struct Client {
    var run: Run
    let stored: UnsafeMutablePointer<Int64>
}

// Core Audio's callback, on its real-time thread. The mean of all channels, as before.
let capture: AudioDeviceIOProc = { _, _, input, inputTime, _, _, client in
    guard let client else { return 0 }
    let context = client.assumingMemoryBound(to: Client.self)
    let run = context.pointee.run
    let counters = run.counters
    _ = add(1, counters, .callbacks)
    let buffers = UnsafeMutableAudioBufferListPointer(UnsafeMutablePointer(mutating: input))
    var channels = 0
    var frames = 0
    for index in 0..<buffers.count {
        let buffer = buffers[index]
        guard buffer.mData != nil, buffer.mNumberChannels > 0 else { continue }
        let count = Int(buffer.mDataByteSize) / (4 * Int(buffer.mNumberChannels))
        frames = channels == 0 ? count : min(frames, count)
        channels += Int(buffer.mNumberChannels)
    }
    guard frames > 0, channels > 0 else { return 0 }
    let head = load(counters, .head)
    let start = context.pointee.stored.pointee
    guard start + Int64(frames) - load(counters, .freed) <= ringSamples,
        head - load(counters, .tail) < ringBlocks
    else {
        _ = add(Int64(frames), counters, .lost)
        return 0
    }
    let scale = 1 / Float(channels)
    let mask = Int(ringSamples - 1)
    let base = Int(start)
    var first = true
    for index in 0..<buffers.count {
        let buffer = buffers[index]
        guard let data = buffer.mData, buffer.mNumberChannels > 0 else { continue }
        let stride = Int(buffer.mNumberChannels)
        let source = data.assumingMemoryBound(to: Float.self)
        for channel in 0..<stride {
            if first {
                for frame in 0..<frames {
                    run.samples[(base + frame) & mask] = source[frame * stride + channel] * scale
                }
                first = false
            } else {
                for frame in 0..<frames {
                    run.samples[(base + frame) & mask] += source[frame * stride + channel] * scale
                }
            }
        }
    }
    let time = inputTime.pointee
    if load(counters, .sound) == 0 {
        for frame in 0..<frames where run.samples[(base + frame) & mask] != 0 {
            _ = add(Int64(bitPattern: time.mHostTime), counters, .sound)
            break
        }
    }
    run.blocks[Int(head & (ringBlocks - 1))] = Block(
        start: start, frames: Int32(frames), run: run.number, rate: run.rate,
        sampleTime: time.mSampleTime, host: time.mHostTime, lost: load(counters, .lost))
    context.pointee.stored.pointee = start + Int64(frames)
    _ = add(1, counters, .head)  // published
    return 0
}

// ---- the writer ---------------------------------------------------------------------------------
// Its own thread. It alone may block, in write(2), for as long as the reader likes.
final class Writer {
    private var origin: Double?  // host seconds of the first sample written
    private var run: Int32 = -1
    private var rate = 0.0
    private var nextSample = 0.0  // the device's count, for the block that should come next
    private var nextHost = 0.0  // and when, in host seconds
    private var converter: AVAudioConverter?
    private var inputFormat: AVAudioFormat!
    private let outputFormat = AVAudioFormat(
        commonFormat: .pcmFormatFloat32, sampleRate: outputRate, channels: 1, interleaved: false)!
    private var pcm = [Int16]()

    private(set) var written: Int64 = 0  // samples at 16 kHz, silence included
    private(set) var silence: Int64 = 0  // of those, silence in place of missing sound
    private var lostSeconds = 0.0  // the ring overflowed or the device skipped
    private var lostFrames: Int64 = 0
    private var overflowed: Int64 = 0  // Block.lost of the last block taken
    private var toldLost: Int64 = 0
    private var toldAt = 0.0
    private var gapSeconds = 0.0  // the device was being restarted
    private var toldSound = false
    private var reported = now()

    func loop() {
        while true {
            let tail = load(counters, .tail)
            if tail < load(counters, .head) {
                let block = blocks[Int(tail & (ringBlocks - 1))]
                take(block)
                _ = add(Int64(block.frames), counters, .freed)
                _ = add(1, counters, .tail)
                continue
            }
            if load(counters, .finished) == 1 && load(counters, .tail) == load(counters, .head) {
                finish()
            }
            report()
            usleep(10_000)
        }
    }

    private func take(_ block: Block) {
        let host = seconds(block.host)
        let frames = Int(block.frames)
        if origin == nil {
            origin = host
            log("started host_ns=\(Int64(host * 1e9)) rate=\(Int(block.rate))")
        }
        if !toldSound, load(counters, .sound) != 0 {
            toldSound = true
            let at = seconds(UInt64(bitPattern: load(counters, .sound)))
            log("sound host_ns=\(Int64(at * 1e9))")
        }
        let missing = block.sampleTime - nextSample
        let overflow = block.lost - overflowed
        overflowed = block.lost
        if block.run != run || block.rate != rate {
            count(lost: overflow)
            flush()
            run = block.run
            open(rate: block.rate)
            catchUp(to: host, lost: overflow)
        } else if missing < -0.5 || missing > rate * 60 {
            // The device began its count again: the block's own time says where it belongs.
            count(lost: overflow)
            catchUp(to: host, lost: overflow)
        } else if missing > 0.5 {
            // The very samples that are missing, in the device's own count: the ring had no room
            // for them, or the device never handed them over.
            let frames = Int64(missing.rounded())
            count(lost: frames)
            silence += Int64((Double(frames) * outputRate / rate).rounded())
            convertSilence(Int(frames))
        } else if host - nextHost > 0.1 {
            // The device stood still, its count too. From one block to the next, so the slight
            // difference between its clock and the computer's never adds up to a gap.
            gapSeconds += host - nextHost
            quiet(Int64(((host - nextHost) * outputRate).rounded()))
        }
        nextHost = host + Double(frames) / block.rate
        nextSample = block.sampleTime + Double(frames)
        // In two pieces where the ring wraps.
        let from = Int(block.start & (ringSamples - 1))
        let first = min(frames, Int(ringSamples) - from)
        convert(samples + from, first)
        if first < frames { convert(samples, frames - first) }
        tellLost()
    }

    private func count(lost frames: Int64) {
        guard frames > 0, rate > 0 else { return }
        lostFrames += frames
        lostSeconds += Double(frames) / rate
    }

    /// Silence up to where a block captured at `host` belongs. Written once the block is here,
    /// never ahead of it: silence written for sound that is only late would push all that
    /// follows out of place. A block that seems a little early follows on at once.
    private func catchUp(to host: Double, lost: Int64) {
        guard let origin else { return }
        let short = Int64(((host - origin) * outputRate).rounded()) - written
        guard short > Int64(outputRate / 100), rate > 0 else { return }
        gapSeconds += max(0, Double(short) / outputRate - Double(lost) / rate)
        quiet(short)
    }

    private func quiet(_ count: Int64) {
        silence += count
        var left = Int(count)
        let zeros = [Int16](repeating: 0, count: 4096)
        while left > 0 {
            let size = min(left, zeros.count)
            zeros.withUnsafeBufferPointer { send($0.baseAddress!, size) }
            left -= size
        }
    }

    private func open(rate: Double) {
        self.rate = rate
        converter = nil
        guard rate != outputRate else { return }
        inputFormat = AVAudioFormat(
            commonFormat: .pcmFormatFloat32, sampleRate: rate, channels: 1, interleaved: false)
        converter = AVAudioConverter(from: inputFormat, to: outputFormat)
        guard converter != nil else { fail("could not convert from \(Int(rate)) Hz") }
        converter!.sampleRateConverterQuality = AVAudioQuality.high.rawValue
    }

    private func convertSilence(_ count: Int) {
        let zeros = [Float](repeating: 0, count: 4096)
        var left = count
        while left > 0 {
            let size = min(left, zeros.count)
            zeros.withUnsafeBufferPointer { convert($0.baseAddress!, size) }
            left -= size
        }
    }

    private func convert(_ source: UnsafePointer<Float>, _ count: Int) {
        guard count > 0 else { return }
        guard converter != nil else { return quantise(source, count) }
        let input = AVAudioPCMBuffer(pcmFormat: inputFormat, frameCapacity: AVAudioFrameCount(count))!
        input.frameLength = AVAudioFrameCount(count)
        input.floatChannelData![0].update(from: source, count: count)
        pull(input, end: false)
    }

    /// What the converter still holds; it is not used again after this.
    private func flush() {
        if converter != nil { pull(nil, end: true) }
        converter = nil
    }

    private func pull(_ input: AVAudioPCMBuffer?, end: Bool) {
        var input = input
        let capacity = AVAudioFrameCount(Double(input?.frameLength ?? 0) * outputRate / rate) + 1024
        let output = AVAudioPCMBuffer(pcmFormat: outputFormat, frameCapacity: capacity)!
        while true {
            output.frameLength = 0
            var error: NSError?
            let status = converter!.convert(to: output, error: &error) { _, answer in
                if let buffer = input {
                    input = nil
                    answer.pointee = .haveData
                    return buffer
                }
                answer.pointee = end ? .endOfStream : .noDataNow
                return nil
            }
            if let error { fail("conversion failed: \(error.code)") }
            if output.frameLength > 0 {
                quantise(output.floatChannelData![0], Int(output.frameLength))
            }
            if status != .haveData || output.frameLength == 0 { return }
        }
    }

    private func quantise(_ source: UnsafePointer<Float>, _ count: Int) {
        if pcm.count < count { pcm = [Int16](repeating: 0, count: count) }
        for index in 0..<count {
            pcm[index] = Int16(max(-32768, min(32767, (source[index] * 32768).rounded(.toNearestOrEven))))
        }
        pcm.withUnsafeBufferPointer { send($0.baseAddress!, count) }
    }

    private func send(_ source: UnsafePointer<Int16>, _ count: Int) {
        var bytes = UnsafeRawPointer(source)
        var left = count * 2
        while left > 0 {
            let done = write(STDOUT_FILENO, bytes, left)
            if done < 0 {
                if errno == EINTR { continue }
                log("ended reason=closed")
                exit(0)  // Talkies closed the pipe: the recording is over
            }
            bytes += done
            left -= done
        }
        written += Int64(count)
    }

    private func tellLost() {
        guard lostFrames > toldLost, now() - toldAt >= 1 else { return }
        log("lost frames=\(lostFrames - toldLost) seconds=\(String(format: "%.3f", lostSeconds))")
        toldLost = lostFrames
        toldAt = now()
    }

    private func report() {
        guard now() - reported >= 30 else { return }
        reported = now()
        log("health callbacks=\(load(counters, .callbacks)) written=\(written) silence=\(silence) lost=\(lostFrames)")
    }

    private func finish() -> Never {
        // Lost with nothing after it to show the jump.
        count(lost: load(counters, .lost) - overflowed)
        flush()
        toldAt = 0
        tellLost()
        log(
            "done written=\(written) silence=\(silence) lost=\(lostFrames) "
                + "seconds_lost=\(String(format: "%.3f", lostSeconds)) "
                + "gaps=\(String(format: "%.3f", gapSeconds)) "
                + "callbacks=\(load(counters, .callbacks))")
        exit(0)
    }
}

// ---- where the sound comes from -----------------------------------------------------------------
protocol Input: AnyObject {
    /// Begin delivering to `capture`. Exits with an error when there is nothing to open.
    func start()
    /// Nothing more reaches `capture` once this returns.
    func stop()
}

let control = DispatchQueue(label: "talkies.mic.control", qos: .userInitiated)

/// Go on once the user lets Talkies use the microphone, asking if they never have been. Without
/// this macOS hands a device over all the same, and it delivers nothing but zeros. Whom macOS
/// asks about is the app that launched this: Talkies.
func ifAllowed(_ go: @escaping () -> Void) {
    func refused(_ reason: String) -> Never {
        log("refused reason=\(reason)")
        exit(3)
    }
    func answered(_ yes: Bool) { control.async { if yes { go() } else { refused("denied") } } }
    if options["test"] != nil {  // no question is put: --permission says what the answer is
        switch options["permission"] ?? "granted" {
        case "granted": return go()
        case "asked", "asked-denied":
            log("asking")
            let yes = options["permission"] == "asked"
            control.asyncAfter(deadline: .now() + 0.5) { answered(yes) }
        case let reason: refused(reason)
        }
        return
    }
    switch AVCaptureDevice.authorizationStatus(for: .audio) {
    case .authorized: go()
    case .denied: refused("denied")
    case .restricted: refused("restricted")
    default:
        log("asking")
        AVCaptureDevice.requestAccess(for: .audio, completionHandler: answered)
    }
}

/// It stops by itself: what was captured is still written, then the process exits.
func end(_ reason: String) {
    log("ended reason=\(reason)")
    _ = add(1, counters, .finished)
}

func address(
    _ selector: AudioObjectPropertySelector,
    _ scope: AudioObjectPropertyScope = kAudioObjectPropertyScopeGlobal
) -> AudioObjectPropertyAddress {
    AudioObjectPropertyAddress(
        mSelector: selector, mScope: scope, mElement: kAudioObjectPropertyElementMain)
}

func read<T>(_ object: AudioObjectID, _ where_: AudioObjectPropertyAddress, _ initial: T) -> T? {
    var where_ = where_
    var value = initial
    var size = UInt32(MemoryLayout<T>.size)
    let status = withUnsafeMutablePointer(to: &value) {
        AudioObjectGetPropertyData(object, &where_, 0, nil, &size, $0)
    }
    return status == 0 ? value : nil
}

func readString(_ object: AudioObjectID, _ selector: AudioObjectPropertySelector) -> String? {
    var where_ = address(selector)
    var value: Unmanaged<CFString>?
    var size = UInt32(MemoryLayout<Unmanaged<CFString>?>.size)
    guard AudioObjectGetPropertyData(object, &where_, 0, nil, &size, &value) == 0 else { return nil }
    return value?.takeRetainedValue() as String?
}

func readList(_ object: AudioObjectID, _ where_: AudioObjectPropertyAddress) -> [AudioObjectID] {
    var where_ = where_
    var size: UInt32 = 0
    guard AudioObjectGetPropertyDataSize(object, &where_, 0, nil, &size) == 0, size > 0 else { return [] }
    var list = [AudioObjectID](repeating: 0, count: Int(size) / MemoryLayout<AudioObjectID>.size)
    guard AudioObjectGetPropertyData(object, &where_, 0, nil, &size, &list) == 0 else { return [] }
    return Array(list.prefix(Int(size) / MemoryLayout<AudioObjectID>.size))
}

let system = AudioObjectID(kAudioObjectSystemObject)
let inputScope = kAudioObjectPropertyScopeInput

struct Device {
    let id: AudioObjectID
    let uid: String
    let name: String
}

func device(_ id: AudioObjectID) -> Device? {
    guard id != kAudioObjectUnknown, let uid = readString(id, kAudioDevicePropertyDeviceUID),
        !readList(id, address(kAudioDevicePropertyStreams, inputScope)).isEmpty
    else { return nil }
    return Device(id: id, uid: uid, name: readString(id, kAudioObjectPropertyName) ?? uid)
}

func inputs() -> [Device] {
    readList(system, address(kAudioHardwarePropertyDevices)).compactMap(device)
}

func defaultInput() -> Device? {
    read(system, address(kAudioHardwarePropertyDefaultInputDevice), AudioObjectID(0)).flatMap(device)
}

/// The input called `wanted`: Settings' names are avfoundation's (audio.py), which are Core
/// Audio's own for every device seen so far; where they differ, avfoundation says whose it is.
/// Its index in that list works too, and a name's beginning, as they do for ffmpeg.
func find(_ wanted: String) -> Device? {
    let name = wanted.hasPrefix(":") ? String(wanted.dropFirst()) : wanted
    if name.isEmpty || name == "default" || name == "auto" { return defaultInput() }
    let known = inputs()
    if let exact = known.first(where: { $0.name == name }) { return exact }
    let listed = AVCaptureDevice.devices(for: .audio)
    let match =
        Int(name).flatMap { listed.indices.contains($0) ? listed[$0] : nil }
        ?? listed.first { $0.localizedName == name }
        ?? listed.first { $0.localizedName.hasPrefix(name) }
    return match.flatMap { chosen in known.first { $0.uid == chosen.uniqueID } }
}

/// A real microphone. Everything here runs on `control`.
final class Microphone: Input {
    private let wanted: String
    private let followsDefault: Bool
    private var device: Device?
    private var proc: AudioDeviceIOProcID?
    private var client: UnsafeMutablePointer<Client>?
    private var listeners: [(AudioObjectPropertyAddress, AudioObjectPropertyListenerBlock)] = []
    private var runs: Int32 = 0
    private var stopped = false
    private var restarting = false
    private var watchdog: DispatchSourceTimer?
    private var seen: Int64 = 0  // callbacks at the last look
    private var seenAt = 0.0
    private var fruitless = 0  // restarts since the last callback

    init(_ wanted: String) {
        self.wanted = wanted
        let name = wanted.hasPrefix(":") ? String(wanted.dropFirst()) : wanted
        followsDefault = name.isEmpty || name == "default" || name == "auto"
    }

    func start() {
        guard let found = find(wanted) else {
            fail(followsDefault ? "there is no microphone" : "the microphone isn't connected")
        }
        ifAllowed { [self] in begin(found) }
    }

    private func begin(_ found: Device) {
        guard !stopped else { return }
        log("opening")
        if let problem = open(found) { fail(problem) }
        let timer = DispatchSource.makeTimerSource(queue: control)
        timer.schedule(deadline: .now() + 0.5, repeating: 0.5)
        timer.setEventHandler { [weak self] in self?.watch() }
        timer.resume()
        watchdog = timer
    }

    func stop() {
        stopped = true
        watchdog?.cancel()
        close()
    }

    /// Start `found`; what went wrong, or nil.
    private func open(_ found: Device) -> String? {
        for stream in readList(found.id, address(kAudioDevicePropertyStreams, inputScope)) {
            guard let format = read(
                stream, address(kAudioStreamPropertyVirtualFormat), AudioStreamBasicDescription())
            else { continue }
            guard format.mFormatID == kAudioFormatLinearPCM, format.mBitsPerChannel == 32,
                format.mFormatFlags & kAudioFormatFlagIsFloat != 0
            else { return "the microphone's format is not one Talkies reads" }
        }
        guard let rate = read(found.id, address(kAudioDevicePropertyNominalSampleRate), 0.0), rate > 0
        else { return "the microphone doesn't say its sample rate" }
        runs += 1
        let next = UnsafeMutablePointer<Client>.allocate(capacity: 1)
        next.initialize(
            to: Client(
                run: Run(samples: samples, blocks: blocks, counters: counters, number: runs, rate: rate),
                stored: stored))
        var id: AudioDeviceIOProcID?
        var status = AudioDeviceCreateIOProcID(found.id, capture, next, &id)
        guard status == 0, let id else {
            next.deallocate()
            return "could not attach to the microphone (status \(status))"
        }
        device = found
        proc = id
        client = next
        listen(found.id)
        seen = load(counters, .callbacks)
        status = AudioDeviceStart(found.id, id)  // a Bluetooth headset can take seconds
        guard status == 0 else {
            close()
            return "could not start the microphone (status \(status))"
        }
        seenAt = now()
        return nil
    }

    private func close() {
        guard let device else { return }
        for (where_, block) in listeners {
            var where_ = where_
            AudioObjectRemovePropertyListenerBlock(device.id, &where_, control, block)
        }
        listeners = []
        if let proc {
            AudioDeviceStop(device.id, proc)
            AudioDeviceDestroyIOProcID(device.id, proc)
        }
        proc = nil
        // The callback may still be on its way out of its last call: its few bytes are left be.
        client = nil
        self.device = nil
    }

    private func listen(_ id: AudioObjectID) {
        for where_ in [
            address(kAudioDevicePropertyDeviceIsAlive),
            address(kAudioDevicePropertyNominalSampleRate),
            address(kAudioDevicePropertyStreamConfiguration, inputScope),
        ] {
            var where_ = where_
            let block: AudioObjectPropertyListenerBlock = { [weak self] _, _ in self?.changed() }
            if AudioObjectAddPropertyListenerBlock(id, &where_, control, block) == 0 {
                listeners.append((where_, block))
            }
        }
    }

    private func alive() -> Bool {
        guard let device else { return false }
        return read(device.id, address(kAudioDevicePropertyDeviceIsAlive), UInt32(0)) == 1
    }

    private func changed() {
        guard !stopped, !restarting, let device, let client else { return }
        guard alive() else { return restart() }
        // Core Audio goes on calling at the new rate by itself. Opening a headset can change its
        // rate, and so can closing it: starting again for that could go round for ever. If the
        // calls do stop, the watchdog sees it.
        guard let rate = read(device.id, address(kAudioDevicePropertyNominalSampleRate), 0.0),
            rate > 0, rate != client.pointee.run.rate
        else { return }
        client.pointee.run.rate = rate
        log("device changed reason=format")
    }

    private func watch() {
        guard !stopped, !restarting else { return }
        let count = load(counters, .callbacks)
        if count != seen {
            seen = count
            seenAt = now()
            fruitless = 0
            return
        }
        guard now() - seenAt >= 2 else { return }
        fruitless += 1
        guard fruitless <= 5 else {
            stop()
            end("stalled")
            return
        }
        restart()
    }

    /// Open the device again: by its identity, for it may have a new number (coreaudiod
    /// restarted, a hub reset). It gets two seconds to come back. One the user chose that
    /// doesn't has been unplugged, and its recording ends; the system's default is whatever the
    /// system now says it is.
    private func restart() {
        guard let uid = device?.uid else { return }
        restarting = true
        close()
        attempt(uid, until: now() + 2)
    }

    private func attempt(_ uid: String, until deadline: Double) {
        guard !stopped else { return }
        let same = inputs().first { $0.uid == uid }
        let next = same ?? (followsDefault ? defaultInput() : nil)
        if let next, open(next) == nil {
            restarting = false
            log("device changed reason=\(same == nil ? "default" : "stalled")")
            return
        }
        guard now() < deadline else {
            stopped = true
            watchdog?.cancel()
            end(same == nil ? "unplugged" : "stalled")
            return
        }
        control.asyncAfter(deadline: .now() + 0.1) { [weak self] in
            self?.attempt(uid, until: deadline)
        }
    }
}

/// A generated input for the tests, which opens nothing: it calls the same callback a device
/// would, at the pace a device would, and everything behind it is what records.
///
///   --test count | tone     samples that count up (each says which it is), or a 440 Hz tone
///   --seconds S             ends by itself after S seconds of sound (else runs until stopped)
///   --rate R                the device's rate (default 48000); 16000 is written unconverted
///   --frames N              frames in a callback (default 512)
///   --channels C            channels, interleaved, all the same (default 1)
///   --pace P                P times faster than real time, its clock included
///   --opening S             S seconds of zeros first, as a headset being switched on
///   --skip AT:FRAMES        the device skips FRAMES frames at AT seconds
///   --switch AT:RATE:GAP    it becomes another device at RATE after GAP seconds of nothing;
///                           with no gap, the same one at another rate
///   --pause AT:SECONDS      no callbacks for SECONDS; the device's count stands still
///   --unplug AT             it is unplugged
///   --permission P          granted (default) | denied | restricted | asked | asked-denied
final class TestInput: Input {
    private let options: [String: String]
    private var done = false
    private let ended = DispatchSemaphore(value: 0)

    init(_ options: [String: String]) { self.options = options }

    private func number(_ name: String, _ standard: Double) -> Double {
        options[name].flatMap(Double.init) ?? standard
    }
    private func event(_ name: String) -> [Double] {
        (options[name] ?? "").split(separator: ":").compactMap { Double($0) }
    }

    func start() {
        ifAllowed { [self] in
            log("opening")
            let thread = Thread { [self] in run() }
            thread.qualityOfService = .userInteractive
            thread.start()
        }
    }

    func stop() {
        done = true
        _ = ended.wait(timeout: .now() + 1)
    }

    private func run() {
        var rate = number("rate", 48000)
        let frames = Int(number("frames", 512))
        let channels = Int(number("channels", 1))
        let opening = number("opening", 0)
        let length = options["seconds"].flatMap(Double.init) ?? .infinity
        let counting = options["test"] == "count"
        var skip = event("skip"), change = event("switch"), hold = event("pause")
        let unplug = options["unplug"].flatMap(Double.init) ?? .infinity
        let data = UnsafeMutablePointer<Float>.allocate(capacity: frames * channels)
        var list = AudioBufferList(
            mNumberBuffers: 1,
            mBuffers: AudioBuffer(
                mNumberChannels: UInt32(channels), mDataByteSize: UInt32(frames * channels * 4), mData: data))
        let client = UnsafeMutablePointer<Client>.allocate(capacity: 1)
        func opened(_ number: Int32) {
            client.initialize(
                to: Client(
                    run: Run(samples: samples, blocks: blocks, counters: counters, number: number, rate: rate),
                    stored: stored))
        }
        opened(1)
        let begin = now()
        var clock = 0.0  // seconds since the start, on the device's clock
        var sampleTime = 0.0
        var value = 0  // which sample of sound this is
        let total = length.isFinite ? Int((length * rate).rounded()) : Int.max
        while !done && value < total {
            if clock >= unplug { break }
            if skip.count == 2, clock >= skip[0] {
                sampleTime += skip[1]
                value += Int(skip[1])
                clock += skip[1] / rate
                skip = []
            }
            if hold.count == 2, clock >= hold[0] {
                clock += hold[1]
                hold = []
            }
            if change.count == 3, clock >= change[0] {
                clock += change[2]
                rate = change[1]
                sampleTime = 0
                opened(change[2] > 0 ? 2 : 1)
                change = []
            }
            let size = min(frames, total - value)
            for frame in 0..<size {
                var sample: Float = 0
                if clock + Double(frame) / rate >= opening {
                    sample =
                        counting
                        ? Float((value + frame) % 32767 + 1) / 32768
                        : Float(0.25 * sin(2 * .pi * 440 * Double(value + frame) / rate))
                }
                for channel in 0..<channels { data[frame * channels + channel] = sample }
            }
            // A device hands a buffer over once it is full.
            let due = begin + clock + Double(size) / rate
            while now() < due && !done { usleep(UInt32(max(50, min(5000, (due - now()) / pace * 1e6)))) }
            list.mBuffers.mDataByteSize = UInt32(size * channels * 4)
            var time = AudioTimeStamp()
            time.mSampleTime = sampleTime
            time.mHostTime = UInt64((begin + clock) / secondsPerTick)
            time.mFlags = [.sampleTimeValid, .hostTimeValid]
            var other = AudioTimeStamp()
            var none = AudioBufferList()
            _ = capture(0, &other, &list, &time, &none, &other, client)
            sampleTime += Double(size)
            value += size
            clock += Double(size) / rate
        }
        ended.signal()
        if !done { end(clock >= unplug ? "unplugged" : "stopped") }
    }
}

// ---- run ----------------------------------------------------------------------------------------
var options: [String: String] = [:]
var arguments = Array(CommandLine.arguments.dropFirst())
while let argument = arguments.first {
    arguments.removeFirst()
    guard argument.hasPrefix("--") else { fail("unknown argument \(argument)") }
    let name = String(argument.dropFirst(2))
    if name == "list" {
        let chosen = defaultInput()?.uid
        for input in inputs() {
            let line: [String: Any] = [
                "name": input.name, "uid": input.uid, "default": input.uid == chosen,
                "rate": read(input.id, address(kAudioDevicePropertyNominalSampleRate), 0.0) ?? 0,
            ]
            if let json = try? JSONSerialization.data(withJSONObject: line, options: [.sortedKeys]) {
                print(String(decoding: json, as: UTF8.self))
            }
        }
        exit(0)
    }
    guard !arguments.isEmpty else { fail("--\(name) needs a value") }
    options[name] = arguments.removeFirst()
}

pace = options["test"] != nil ? max(1, Double(options["pace"] ?? "") ?? 1) : 1
signal(SIGPIPE, SIG_IGN)
let input: Input = options["test"] != nil ? TestInput(options) : Microphone(options["device"] ?? "default")

let writer = Writer()
let writing = Thread { writer.loop() }
writing.qualityOfService = .userInitiated
writing.start()

// Stopping never waits for a device that hangs: what was captured is written all the same.
let signals = DispatchQueue(label: "talkies.mic.signals", qos: .userInitiated)
var stopping = false
for stopSignal in [SIGINT, SIGTERM] {
    signal(stopSignal, SIG_IGN)
    let source = DispatchSource.makeSignalSource(signal: stopSignal, queue: signals)
    source.setEventHandler {
        guard !stopping else { return }
        stopping = true
        let closed = DispatchSemaphore(value: 0)
        control.async {
            input.stop()
            closed.signal()
        }
        _ = closed.wait(timeout: .now() + 0.5)
        _ = add(1 - load(counters, .finished), counters, .finished)
    }
    source.resume()
    _ = Unmanaged.passRetained(source)
}
control.async { input.start() }
dispatchMain()
