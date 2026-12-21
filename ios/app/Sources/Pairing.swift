import Foundation
import UIKit
import UserNotifications

/// Pairs this iPhone with itself, with no computer (iOS 27 device-started pairing).
/// The app announces itself on Wi-Fi as a "pairable host". iOS lists it in
/// Settings > Privacy & Security > Developer Mode > Other Devices. The user taps it,
/// enters the passcode, then types the 6-digit code that this app shows.
@MainActor final class Pairing: NSObject, ObservableObject, NetServiceDelegate {
    static let shared = Pairing()
    static let serviceType = "_remotepairing-pairable-host._tcp."
    static let hostName = "Self Start"

    enum State: Equatable { case idle, waiting, code(String), done, failed(String) }
    @Published private(set) var state = State.idle
    private var service: NetService?
    private var task: UIBackgroundTaskIdentifier = .invalid

    func start() {
        guard state != .waiting else { return }
        UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound]) { _, _ in }
        guard let c = selfstart_pair_prepare(Self.hostName, 0),
              let prep = try? JSONSerialization.jsonObject(with: Data(String(cString: c).utf8)) as? [String: Any],
              let port = prep["port"] as? Int, let id = prep["identifier"] as? String,
              let txt = prep["txt"] as? [String: String]
        else { return fail("could not start the pairing host") }

        let s = NetService(domain: "local.", type: Self.serviceType, name: id, port: Int32(port))
        s.setTXTRecord(NetService.data(fromTXTRecord: txt.mapValues { Data($0.utf8) }))
        s.delegate = self
        s.publish()
        service = s
        state = .waiting
        PhoneControl.log("pairing: announced on port \(port); open Settings > Privacy & Security > Developer Mode")

        // iOS gives a background app about 30 s: enough to enter the code if the user is quick.
        task = UIApplication.shared.beginBackgroundTask(withName: "Pair this iPhone") { [weak self] in
            Task { @MainActor in self?.fail("time ran out in the background: open Self Start and try again") }
        }
        let tmp = PhoneControl.pairingFile + ".new"
        Task.detached {
            let r = selfstart_pair_accept(tmp) { p in
                guard let p else { return }
                let line = String(cString: p)
                PhoneControl.log("pairing: \(line)")
                if line.hasPrefix("CODE: ") { Task { @MainActor in Pairing.shared.show(String(line.dropFirst(6))) } }
            }
            await MainActor.run { Pairing.shared.finish(ok: r == 0, tmp: tmp) }
        }
    }

    private func show(_ code: String) {
        state = .code(code)
        let n = UNMutableNotificationContent()
        n.title = "Self Start pairing code"
        n.body = code
        n.sound = .default
        UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: "selfstart-pin", content: n, trigger: nil))
    }

    private func finish(ok: Bool, tmp: String) {
        stop()
        guard ok else { return fail("pairing did not finish; see the log") }
        let fm = FileManager.default
        try? fm.removeItem(atPath: PhoneControl.pairingFile)
        do { try fm.moveItem(atPath: tmp, toPath: PhoneControl.pairingFile) } catch { return fail("could not save the pairing file") }
        state = .done
        PhoneControl.shared.objectWillChange.send()
        PhoneControl.log("pairing: saved")
    }

    private func fail(_ why: String) {
        stop()
        state = .failed(why)
        PhoneControl.log("pairing: \(why)")
    }

    private func stop() {
        service?.stop(); service = nil
        UNUserNotificationCenter.current().removeDeliveredNotifications(withIdentifiers: ["selfstart-pin"])
        if task != .invalid { UIApplication.shared.endBackgroundTask(task); task = .invalid }
    }

    nonisolated func netService(_ sender: NetService, didNotPublish errorDict: [String: NSNumber]) {
        Task { @MainActor in self.fail("could not announce on Wi-Fi (\(errorDict)). Allow Local Network for Self Start in Settings > Apps") }
    }
}
