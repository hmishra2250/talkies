import Combine
import Foundation
import WatchConnectivity

@MainActor
final class WatchTransfer: NSObject, ObservableObject, WCSessionDelegate {
    static let shared = WatchTransfer()
    @Published private(set) var statuses: [String: String] = [:]
    private let record = WatchTransferRecord()
    private let session: WCSession? = WCSession.isSupported() ? .default : nil

    private override init() {
        super.init()
        session?.delegate = self
        session?.activate()
    }

    func send(_ clip: Clip) {
        guard let session, session.activationState == .activated else {
            statuses[clip.id] = "Open Talkies on the paired iPhone, then try again."
            return
        }
        guard session.isCompanionAppInstalled else {
            statuses[clip.id] = "Install Talkies on the paired iPhone first."
            return
        }
        guard !isQueued(clip) else {
            statuses[clip.id] = "Queued for iPhone. The original stays here."
            return
        }
        guard FileManager.default.isReadableFile(atPath: clip.url.path) else {
            statuses[clip.id] = "This recording could not be read. The original stays here."
            return
        }
        record.forget(clip.id)
        session.transferFile(clip.url, metadata: WatchTransferPayload.metadata(for: clip))
        statuses[clip.id] = "Queued for iPhone. Transfer can wait until the devices connect."
    }

    /// A live status, or what the phone confirmed before this app was last closed.
    func status(_ clip: Clip) -> String? {
        statuses[clip.id] ?? (record.imported(clip.id)
            ? "Imported on iPhone earlier. Check it is still there before deleting this copy." : nil)
    }

    /// Opt-in. The system keeps a queued file until the devices connect.
    func saved(_ url: URL) {
        guard record.sendsWhenSaved,
              let clip = try? Library.list().first(where: { $0.url.lastPathComponent == url.lastPathComponent }) else { return }
        send(clip)
    }

    func deleted(_ clip: Clip) {
        statuses[clip.id] = nil
        record.forget(clip.id)
    }

    func isQueued(_ clip: Clip) -> Bool {
        session?.outstandingFileTransfers.contains { $0.file.metadata?["id"] as? String == clip.id } ?? false
    }

    func canDelete(_ clip: Clip) -> Bool { !isQueued(clip) }

    nonisolated func session(_ session: WCSession, activationDidCompleteWith activationState: WCSessionActivationState, error: Error?) {
        guard error != nil else { return }
        Task { @MainActor [weak self] in
            self?.objectWillChange.send()
        }
    }

    nonisolated func session(_ session: WCSession, didFinish fileTransfer: WCSessionFileTransfer, error: Error?) {
        guard let id = fileTransfer.file.metadata?["id"] as? String else { return }
        let status = error == nil
            ? "Delivered to iPhone. Waiting for its import confirmation. Original kept here."
            : "Transfer failed. The original stays here. Tap Send to iPhone to retry."
        Task { @MainActor [weak self] in
            guard let self, !self.record.imported(id) else { return }
            self.statuses[id] = status
        }
    }

    nonisolated func session(_ session: WCSession, didReceiveUserInfo userInfo: [String: Any] = [:]) {
        guard let receipt = WatchTransferPayload.receipt(userInfo) else { return }
        Task { @MainActor [weak self] in
            if receipt.accepted { self?.record.accept(receipt.id) }
            self?.statuses[receipt.id] = receipt.accepted
                ? "Imported on iPhone. The original stays on this watch."
                : "iPhone could not import this recording. Original kept here. \(receipt.message ?? "Try sending again.")"
        }
    }
}
