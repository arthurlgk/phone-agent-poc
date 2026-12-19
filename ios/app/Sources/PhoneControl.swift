import AVFoundation
import NetworkExtension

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
    private var player: AVAudioPlayer?
    private var observers: [NSObjectProtocol] = []

    func say(_ s: String) { Self.log(s) }
    nonisolated static func log(_ s: String) {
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
        step("Starting phone control. Enter your passcode if iOS asks.")
        startRunner()
        for _ in 0 ..< 120 {
            try await Task.sleep(nanoseconds: 500_000_000)
            if !running {
                throw Problem(imageMissing
                    ? "iOS removed the developer files after a restart. Connect the iPhone to your Mac once, then try again."
                    : "Phone control did not start. \(lastError)")
            }
            if await wda.isReady() {
                try await wda.start()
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

    private func startRunner() {
        guard !running else { return }
        running = true; imageMissing = false; lastError = ""
        let (file, host, bundle) = (Self.pairingFile, host, runnerBundle)
        Thread.detachNewThread {
            let r = selfstart_run(file, host, bundle) { p in if let p { PhoneControl.log(String(cString: p)) } }
            PhoneControl.log("runner session ended (\(r))")
            Task { @MainActor in PhoneControl.shared.ended() }
        }
    }

    private func ended() {
        running = false
        if on { on = false; onStop?("Phone control stopped. Tap Talk to start it again.") }
    }

    /// Routes only 10.7.0.1, and loops it back to this phone. No other traffic goes through it.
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
        // After an app restart iOS can report "connected" for an extension that is gone: always start it again.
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
                Task { @MainActor in
                    PhoneControl.shared.say("audio interruption \(began ? "began" : "ended")")
                    if !began, PhoneControl.shared.on { try? PhoneControl.shared.prepareAudio() }
                }
            })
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

struct Problem: LocalizedError {
    let errorDescription: String?
    init(_ s: String) { errorDescription = s }
}
