import AVFoundation
import Network
import NetworkExtension
import UIKit

/// Lets the app work this iPhone: turns on the local VPN, starts the test runner, and keeps both alive.
@MainActor final class PhoneControl: ObservableObject {
    static let shared = PhoneControl()
    nonisolated static let docs = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
    nonisolated static var pairingFile: String { docs.appendingPathComponent("rp_pairing.plist").path }

    @Published private(set) var on = false
    @Published private(set) var lines: [String] = []
    let wda = WDA()
    var isPaired: Bool { FileManager.default.fileExists(atPath: Self.pairingFile) }
    /// Called when the runner stops by itself.
    var onStop: ((String) -> Void)?

    private let host = "10.7.0.1:49152"
    private let runnerBundle = "ai.luka.gekai.WebDriverAgentRunner.xctrunner"
    private var running = false, imageMissing = false, lastError = ""
    private var apps = AppNames()
    private var player: AVAudioPlayer?
    /// Called when the sound is back after another app took it.
    var onAudioBack: (() -> Void)?
    private var observers: [NSObjectProtocol] = []
    private var recovery: Task<Void, Never>?
    private var resetting = false

    func say(_ s: String) { Self.log(s) }
    nonisolated static func log(_ s: String) {
        if s.hasPrefix("APP\t") { // the list of apps from the phone: not for the log
            let p = s.components(separatedBy: "\t")
            if p.count == 3 { Task { @MainActor in shared.apps.add(p[1], p[2]) } }
            return
        }
        let line = "\(Date().formatted(date: .omitted, time: .standard)) \(s)"
        Task { @MainActor in shared.note(line, s) }
    }

    private func note(_ line: String, _ s: String) {
        if s.hasPrefix("mounted images: ") { imageMissing = s.hasSuffix(": 0") }
        if s.hasPrefix("error: ") { lastError = String(s.dropFirst(7)) }
        lines.append(line)
        if lines.count > 300 { lines.removeFirst() }
        let url = Self.docs.appendingPathComponent("log.txt")
        if let h = try? FileHandle(forWritingTo: url) {
            h.seekToEndOfFile(); h.write(Data((line + "\n").utf8)); try? h.close()
        } else { try? Data((line + "\n").utf8).write(to: url) }
    }

    /// Ready to read the screen and tap. Reports each step in words for the user.
    func turnOn(_ step: (String) -> Void) async throws {
        if running, await wda.isReady() { return }
        #if targetEnvironment(simulator) // the runner is a fake one on the Mac (tests/fake_runner.py)
        try prepareAudio()
        try await wda.start()
        on = true
        return
        #else
        guard isPaired else { throw Problem("This iPhone is not paired yet. Connect it to your Mac once to pair it.") }
        try prepareAudio()
        step("Turning on the local VPN")
        try await vpnOn()
        let net = await Self.network()
        say("network: \(net.name)")
        step("Starting phone control. Enter your passcode if iOS asks.")
        startRunner()
        var again = true
        for _ in 0 ..< 120 {
            try await Task.sleep(nanoseconds: 500_000_000)
            if !running, again, !imageMissing { // a start right after the last runner ended can fail once
                again = false
                say("starting the runner again")
                try await Task.sleep(nanoseconds: 2_000_000_000)
                startRunner()
            } else if !running {
                throw Problem(imageMissing
                    ? "iOS removed the developer files after a restart. Connect the iPhone to your Mac once, then try again."
                    : !net.wifi
                    ? "Phone control starts only on Wi-Fi. Turn on Wi-Fi once, then it keeps working on cellular."
                    : "Phone control did not start. \(lastError)")
            }
            if await wda.isReady() {
                do { try await wda.start() } catch {
                    say("runner start failed: \(error.localizedDescription)")
                    throw Problem(net.wifi ? error.localizedDescription
                        : "Phone control starts only on Wi-Fi. Turn on Wi-Fi once, then it keeps working on cellular.")
                }
                await wda.setApps(apps)
                say("apps found: \(apps.count)")
                on = true
                return
            }
        }
        throw Problem("Phone control did not start. Unlock the iPhone and try again.")
        #endif
    }

    /// Stops the runner: it ends by itself when its connection through the VPN is gone.
    func turnOff() async {
        on = false
        let all = try? await NETunnelProviderManager.loadAllFromPreferences()
        all?.first?.connection.stopVPNTunnel()
        player?.stop()
        say("phone control off")
    }

    private static func answers(_ s: NETunnelProviderSession) async -> Bool {
        await withCheckedContinuation { done in
            let once = OnceFlag()
            do {
                try s.sendProviderMessage(Data("ping".utf8)) { r in if once.take() { done.resume(returning: r != nil) } }
            } catch { if once.take() { done.resume(returning: false) }; return }
            DispatchQueue.global().asyncAfter(deadline: .now() + 1.5) { if once.take() { done.resume(returning: false) } }
        }
    }

    /// iOS's developer service answers only while Wi-Fi is on. After it starts, cellular is enough.
    static func network() async -> (wifi: Bool, name: String) {
        await withCheckedContinuation { done in
            let m = NWPathMonitor()
            m.pathUpdateHandler = { path in
                m.cancel()
                let types = path.availableInterfaces.map(\.type)
                let wifi = types.contains(.wifi)
                let name = wifi ? "Wi-Fi" : types.contains(.cellular) ? "cellular" : path.status == .satisfied ? "other" : "none"
                done.resume(returning: (wifi, name))
            }
            m.start(queue: .global())
        }
    }

    private func startRunner() {
        guard !running else { return }
        running = true; imageMissing = false; lastError = ""; apps = AppNames()
        let (file, host, bundle) = (Self.pairingFile, host, runnerBundle)
        Thread.detachNewThread {
            let r = selfstart_run(file, host, bundle) { p in if let p { PhoneControl.log(String(cString: p)) } }
            PhoneControl.log("runner session ended (\(r))")
            Task { @MainActor in PhoneControl.shared.ended() }
        }
    }

    /// The runner can lose its testing permission (seen after Wi-Fi went off) while it still answers.
    /// Then every step fails. End it, and turn the local VPN on again while there is a network, so the
    /// next start can work, also with the cellular-data-off steps.
    func checkPermission(_ error: String) {
        guard error.contains("Not authorized for performing UI test"), on, !resetting else { return }
        resetting = true; on = false
        say("runner lost its testing permission; ending it")
        onStop?("Phone control lost its permission. Tap Talk or Start phone control to start it again.")
        Task {
            let all = try? await NETunnelProviderManager.loadAllFromPreferences()
            all?.first?.connection.stopVPNTunnel()
            for _ in 0 ..< 30 where running { try? await Task.sleep(nanoseconds: 200_000_000) }
            do { try await vpnOn() } catch { say("local vpn not on again: \(error.localizedDescription)") }
            resetting = false
        }
    }

    private func ended() {
        running = false
        if on { on = false; onStop?("Phone control stopped. Tap Talk to start it again.") }
    }

    /// Routes only 10.7.0.1, and loops it back to this phone. No other traffic goes through it.
    /// Only the local VPN, while there is still a network: iOS cannot start a VPN without one.
    func vpnOnly() async throws {
        try prepareAudio()
        try await vpnOn()
    }

    private func vpnOn() async throws {
        let m = try await NETunnelProviderManager.loadAllFromPreferences().first ?? NETunnelProviderManager()
        let p = NETunnelProviderProtocol()
        p.providerBundleIdentifier = "ai.luka.gekai.SelfStart.Tunnel"
        p.serverAddress = "This iPhone only"
        m.protocolConfiguration = p
        m.localizedDescription = "Self Start (local only)"
        m.isEnabled = true
        try await m.saveToPreferences()
        try await m.loadFromPreferences()
        // Keep a tunnel that is on and answers: iOS cannot start a VPN with no network, and the developer
        // service may start only with cellular data off. After an app restart iOS can report "connected" for
        // an extension that is gone, so ask it first.
        if m.connection.status == .connected, let s = m.connection as? NETunnelProviderSession, await Self.answers(s) {
            say("local vpn: on (kept)")
            return
        }
        m.connection.stopVPNTunnel()
        for _ in 0 ..< 20 where m.connection.status != .disconnected { try await Task.sleep(nanoseconds: 250_000_000) }
        try m.connection.startVPNTunnel()
        for _ in 0 ..< 60 where m.connection.status != .connected { try await Task.sleep(nanoseconds: 250_000_000) }
        guard m.connection.status == .connected else {
            throw Problem("The local VPN did not turn on. Turn off any other VPN, then try again.")
        }
        say("local vpn: on")
    }

    // MARK: audio

    /// One audio session for the voice and for the silent loop. The loop keeps the app, and with it the runner,
    /// alive while another app is on screen. Other apps keep their sound.
    private func prepareAudio() throws {
        let s = AVAudioSession.sharedInstance()
        #if targetEnvironment(simulator)
        if CommandLine.arguments.contains("-nomic") { return }
        #endif
        try s.setCategory(.playAndRecord, mode: .videoChat,
                          options: [.mixWithOthers, .defaultToSpeaker, .allowBluetoothHFP])
        try s.setActive(true)
        if player == nil { player = try AVAudioPlayer(data: Self.silence()) }
        player?.numberOfLoops = -1
        player?.play()
        guard observers.isEmpty else { return }
        for name in [AVAudioSession.interruptionNotification, AVAudioSession.mediaServicesWereResetNotification] {
            observers.append(NotificationCenter.default.addObserver(forName: name, object: nil, queue: .main) { n in
                let began = n.userInfo?[AVAudioSessionInterruptionTypeKey] as? UInt == AVAudioSession.InterruptionType.began.rawValue
                let reason = n.userInfo?[AVAudioSessionInterruptionReasonKey] as? UInt
                Task { @MainActor in
                    PhoneControl.log("audio interruption \(began ? "began, reason \(reason.map(String.init) ?? "?")" : "ended")")
                    PhoneControl.shared.takeAudioBack()
                }
            })
        }
    }

    /// Another app took the sound (a video, a call). Without sound iOS stops this app within seconds, and the
    /// runner with it. So ask for the time that iOS gives, and try to get the shared sound back until it works.
    private func takeAudioBack() {
        guard on, recovery == nil else { return }
        let bg = UIApplication.shared.beginBackgroundTask(withName: "sound") { PhoneControl.log("no background time left") }
        recovery = Task {
            for n in 1 ... 25 {
                do {
                    try prepareAudio()
                    if player?.isPlaying == true {
                        say("sound is back after \(n) tries")
                        onAudioBack?()
                        break
                    }
                } catch { if n == 1 || n == 25 { say("sound not back: \((error as NSError).code)") } }
                try? await Task.sleep(nanoseconds: 1_000_000_000)
            }
            recovery = nil
            UIApplication.shared.endBackgroundTask(bg)
        }
    }

    private static func silence() -> Data {
        let rate: UInt32 = 8000, bytes = rate * 2
        var d = Data("RIFF".utf8)
        func put<T: FixedWidthInteger>(_ v: T) { withUnsafeBytes(of: v.littleEndian) { d.append(contentsOf: $0) } }
        put(36 + bytes); d.append(Data("WAVEfmt ".utf8)); put(UInt32(16)); put(UInt16(1)); put(UInt16(1))
        put(rate); put(rate * 2); put(UInt16(2)); put(UInt16(16)); d.append(Data("data".utf8)); put(bytes)
        d.append(Data(count: Int(bytes)))
        return d
    }
}

final class OnceFlag: @unchecked Sendable {
    private let lock = NSLock(); private var done = false
    func take() -> Bool { lock.lock(); defer { lock.unlock() }; if done { return false }; done = true; return true }
}

struct Problem: LocalizedError {
    let errorDescription: String?
    init(_ s: String) { errorDescription = s }
}
