import Foundation

@main
enum RecordingRemoteTests {
    static var checks = 0
    static func check(_ value: Bool, _ message: String) {
        precondition(value, message)
        checks += 1
    }

    static func main() {
        let r = 0x15
        let f8 = 0x41
        let chord = RecordingRemoteGate.control | RecordingRemoteGate.shift
        var gate = RecordingRemoteGate()
        check(gate.begin(code: r, modifiers: chord, shortcut: .chord, time: 1, eligible: false) == .pass,
              "Disabled or editor focus passes through")
        check(gate.begin(code: r, modifiers: 0, shortcut: .chord, time: 1, eligible: true) == .pass,
              "Typing R does not record")
        check(gate.begin(code: r, modifiers: chord | RecordingRemoteGate.otherModifier,
                         shortcut: .chord, time: 1, eligible: true) == .pass,
              "Extra command or option modifier passes through")
        check(gate.begin(code: r, modifiers: chord, shortcut: .chord, time: 1, eligible: true) == .toggle,
              "Configured chord records once")
        check(gate.begin(code: r, modifiers: chord, shortcut: .chord, time: 3, eligible: true) == .consume,
              "Long held key cannot stop its recording")
        check(!gate.end(code: f8), "Other key release cannot unlatch the remote")
        check(gate.end(code: r), "Release consumes the handled key")
        check(gate.begin(code: r, modifiers: chord, shortcut: .chord, time: 3.1, eligible: true) == .toggle,
              "A later deliberate press toggles")
        check(gate.end(code: r), "Second press releases")
        check(gate.begin(code: r, modifiers: chord, shortcut: .chord, time: 3.2, eligible: true) == .consume,
              "Switch bounce cannot toggle")
        check(gate.end(code: r), "Bounced press releases")
        check(gate.begin(code: r, modifiers: chord, shortcut: .chord, time: 4, eligible: true) == .toggle,
              "A fresh press works after debounce")
        gate.reset()
        check(gate.begin(code: r, modifiers: chord, shortcut: .chord, time: 6, eligible: true) == .consume,
              "Holding through focus loss cannot trigger on returning")
        check(gate.end(code: r), "First release after returning clears held state")
        check(gate.begin(code: r, modifiers: chord, shortcut: .chord, time: 6.1, eligible: true) == .toggle,
              "Fresh remote press works after returning")
        check(gate.end(code: r), "Restored chord releases")
        check(gate.begin(code: r, modifiers: chord, shortcut: .f8, time: 7, eligible: true) == .pass,
              "Changing preference disables old shortcut")
        check(gate.begin(code: f8, modifiers: chord, shortcut: .f8, time: 7, eligible: true) == .pass,
              "F8 with modifiers passes through")
        check(gate.begin(code: f8, modifiers: 0, shortcut: .f8, time: 7, eligible: true) == .toggle,
              "Unmodified F8 remote works")
        check(gate.begin(code: f8, modifiers: 0, shortcut: .f8, time: 8, eligible: false) == .pass,
              "Losing eligibility yields to input")
        check(gate.begin(code: f8, modifiers: 0, shortcut: .f8, time: 9, eligible: true) == .consume,
              "Held F8 across an editor stays blocked")
        check(gate.end(code: f8), "F8 releases")
        check(gate.begin(code: f8, modifiers: 0, shortcut: .f8, time: 6, eligible: true) == .consume,
              "A backwards clock cannot trigger a toggle")
        print("RecordingRemoteTests passed \(checks) checks")
    }
}
