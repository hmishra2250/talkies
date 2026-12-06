// Talkies notifications for macOS: posts one notification as "Talkies", with Talkies' icon.
//
// The Python processes that want to notify (the menu bar app and the daemon) are not a bundle's
// main executable, so UserNotifications can't be used from them, and `osascript -e 'display
// notification'` shows Script Editor's name and icon. This is the main executable of a small
// bundle of its own (CFBundleName "Talkies", Talkies.icns, LSUIElement: no Dock icon, no window),
// built on this Mac with swiftc by macos_notify.py, like the window and the system audio helper.
//
//     "Talkies Notifications.app/Contents/MacOS/TalkiesNotify" --title T [--body B]
//
// Exit status: 0 posted (or the permission prompt was answered too late for this one to be
// news); 3 notifications for Talkies are off, or the prompt is still waiting for an answer (the
// caller shows nothing); 1 anything else (the caller falls back to osascript); 2 bad arguments.
// Launched without --title (when the user clicks one of its notifications), it simply quits.
//
// macOS (26) reports "denied" from the moment the permission prompt appears until the user
// allows it, and withdraws an unanswered prompt, leaving notifications off, when the process that
// asked quits. So the process that asks waits for the answer, however long it takes.

import Foundation
import UserNotifications

@main
enum TalkiesNotify {
    // A notification held up by the prompt longer than this is no longer news.
    static let fresh: TimeInterval = 30

    static func main() {
        let args = CommandLine.arguments
        func value(_ name: String) -> String? {
            guard let index = args.firstIndex(of: name), index + 1 < args.count else { return nil }
            return args[index + 1]
        }
        guard let title = value("--title"), !title.isEmpty else { exit(args.count > 1 ? 2 : 0) }
        let body = value("--body") ?? ""
        let center = UNUserNotificationCenter.current()
        Task {
            exit(await post(center: center, title: title, body: body))
        }
        dispatchMain()
    }

    static func post(center: UNUserNotificationCenter, title: String, body: String) async -> Int32 {
        let asked = Date()
        switch await center.notificationSettings().authorizationStatus {
        case .denied:
            return 3
        case .notDetermined:
            // Asked once, the first time Talkies has something to say: macOS remembers the
            // answer. Alerts only: no sound and no badge, like the notifications it replaces.
            guard (try? await center.requestAuthorization(options: [.alert])) == true else {
                return 3
            }
            if Date().timeIntervalSince(asked) > fresh { return 0 }
        default:
            break
        }
        let content = UNMutableNotificationContent()
        content.title = title
        content.body = body
        content.threadIdentifier = "talkies"
        // One identifier: a new notification replaces the last one in Notification Centre rather
        // than piling up under it (as notify-send --replace-id does on Linux).
        let request = UNNotificationRequest(identifier: "talkies", content: content, trigger: nil)
        do {
            try await center.add(request)
            return 0
        } catch {
            FileHandle.standardError.write(Data("\(error)\n".utf8))
            return 1
        }
    }
}
