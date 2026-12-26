// talkies-ocr: the text a window shows, read from its pixels with Apple's Vision framework.
//
// Talkies spells names as the window being dictated into shows them. It reads that window
// through Accessibility first; many apps (Electron and other custom-drawn ones, remote desktops,
// PDFs, images) expose little or nothing there. When the user has turned on "Read the screen
// when an app shows no text" in Settings, the daemon runs this for such an app: it captures the
// app's front window with ScreenCaptureKit, recognises its text on this Mac with Vision, and
// prints the lines as a JSON array. Nothing is saved: the image stays in memory, and the text
// goes to the daemon on a pipe, which keeps only the names and terms for that one dictation.
//
//   swiftc -O ocr.swift -o talkies-ocr
//   talkies-ocr --pid 1234 --window 567   print ["line", ...], top to bottom; [] when it can't
//   talkies-ocr --preflight     print authorized | denied, without asking
//   talkies-ocr --request       ask for Screen Recording (macOS shows its prompt once)
//
// Capturing a window needs the Screen Recording permission. macOS asks the responsible app
// (Talkies, which launched this); without it this prints [] and exits 3.
import CoreGraphics
import Foundation
import ImageIO
import ScreenCaptureKit
import Vision

setvbuf(stdout, nil, _IOFBF, 1 << 16)
setvbuf(stderr, nil, _IONBF, 0)

let maxLines = 300
let maxCharacters = 8000

func log(_ message: String) {
    FileHandle.standardError.write(("talkies-ocr: " + message + "\n").data(using: .utf8)!)
}

func emit(_ lines: [String]) {
    let data = (try? JSONSerialization.data(withJSONObject: lines)) ?? Data("[]".utf8)
    FileHandle.standardOutput.write(data)
    FileHandle.standardOutput.write(Data("\n".utf8))
}

// The window dictated into, by the number the daemon took from the window server when the
// dictation started; nothing when it is gone or no longer the app's, never another window.
func window(_ number: CGWindowID, of pid: pid_t) async throws -> SCWindow? {
    let content = try await SCShareableContent.excludingDesktopWindows(
        true, onScreenWindowsOnly: true)
    return content.windows.first {
        $0.windowID == number && $0.owningApplication?.processID == pid && $0.isOnScreen
    }
}

func capture(_ window: SCWindow) async throws -> CGImage {
    let filter = SCContentFilter(desktopIndependentWindow: window)
    let configuration = SCStreamConfiguration()
    let scale = CGFloat(filter.pointPixelScale)
    configuration.width = max(1, Int(window.frame.width * scale))
    configuration.height = max(1, Int(window.frame.height * scale))
    configuration.showsCursor = false
    return try await SCScreenshotManager.captureImage(
        contentFilter: filter, configuration: configuration)
}

func recognise(_ image: CGImage, fast: Bool) throws -> [String] {
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = fast ? .fast : .accurate
    // Names are what Talkies wants: the language model would "correct" them into words.
    request.usesLanguageCorrection = false
    try VNImageRequestHandler(cgImage: image, options: [:]).perform([request])
    // Rows top to bottom (Vision's origin is the bottom left), each left to right: lines whose
    // middles are within 1% of the height share a row.
    var rows: [[VNRecognizedTextObservation]] = []
    for observation in (request.results ?? []).sorted(by: {
        $0.boundingBox.midY > $1.boundingBox.midY
    }) {
        if let first = rows.last?.first,
            first.boundingBox.midY - observation.boundingBox.midY <= 0.01
        {
            rows[rows.count - 1].append(observation)
        } else {
            rows.append([observation])
        }
    }
    let observations = rows.flatMap { $0.sorted { $0.boundingBox.minX < $1.boundingBox.minX } }
    var lines: [String] = []
    var characters = 0
    for observation in observations {
        guard let text = observation.topCandidates(1).first?.string, !text.isEmpty else { continue }
        lines.append(text)
        characters += text.count
        if lines.count >= maxLines || characters >= maxCharacters { break }
    }
    return lines
}

let arguments = CommandLine.arguments
if arguments.contains("--preflight") {
    print(CGPreflightScreenCaptureAccess() ? "authorized" : "denied")
    exit(0)
}
if arguments.contains("--request") {
    print(CGRequestScreenCaptureAccess() ? "authorized" : "denied")
    exit(0)
}
func value(_ flag: String) -> String? {
    guard let index = arguments.firstIndex(of: flag), index + 1 < arguments.count else { return nil }
    return arguments[index + 1]
}
// A file was selected deliberately. It needs no Screen Recording permission.
if let file = value("--file") {
    guard let source = CGImageSourceCreateWithURL(URL(fileURLWithPath: file) as CFURL, nil),
        let image = CGImageSourceCreateImageAtIndex(source, 0, nil)
    else { emit([]); exit(2) }
    do { emit(try recognise(image, fast: false)) }
    catch { emit([]); exit(2) }
    exit(0)
}
guard let pid = value("--pid").flatMap({ pid_t($0) }),
    let number = value("--window").flatMap({ CGWindowID($0) })
else {
    log("usage: talkies-ocr --pid PID --window NUMBER | --preflight | --request")
    exit(2)
}
let fast = arguments.contains("--fast")
if !CGPreflightScreenCaptureAccess() {
    emit([])
    exit(3)  // never prompts from here: only Settings asks
}

// ScreenCaptureKit needs this process's window server connection made first (it asserts in
// CGS_REQUIRE_INIT without it, in a tool with no NSApplication).
_ = CGMainDisplayID()
Task {
    var status: Int32 = 0
    do {
        if let target = try await window(number, of: pid) {
            emit(try recognise(try await capture(target), fast: fast))
        } else {
            emit([])
        }
    } catch {
        log("\(error.localizedDescription)")
        emit([])
        status = 1
    }
    exit(status)
}
dispatchMain()
