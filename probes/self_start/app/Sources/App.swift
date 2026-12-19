import SwiftUI
import AVFoundation
import Network
import NetworkExtension

@main struct SelfStartApp: App {
    init() {
        let a = CommandLine.arguments, m = Model.shared
        if let i = a.firstIndex(of: "-host"), i + 1 < a.count { m.host = a[i + 1] }
        NETunnelProviderManager.loadAllFromPreferences { l, _ in m.say("vpn state at launch: \(l?.first?.connection.status.rawValue ?? -1) (3 = connected)") }
        if a.contains("-autovpn") {
            m.vpnOn { if a.contains("-probe") { m.probe() }; if a.contains("-start") { m.start() } }
        }
        if a.contains("-autostatus") { m.checkStatus() }
        if a.contains("-autoprobe") { m.probe() }
        if a.contains("-autostart") { m.start() }
    }
    var body: some Scene { WindowGroup { ContentView() } }
}

final class Model: NSObject, ObservableObject, NetServiceDelegate {
    static let shared = Model()
    @Published var lines: [String] = []
    @Published var code = ""
    @Published var status = "unknown"
    @Published var paired = FileManager.default.fileExists(atPath: Model.rpf)
    @Published var host = "10.7.0.1:49152"
    @Published var vpn = "off"
    var svc: NetService?
    var player: AVAudioPlayer?
    static var rpf: String { FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0].appendingPathComponent("rp_pairing.plist").path }
    let bundle = "ai.luka.gekai.WebDriverAgentRunner.xctrunner"

    func say(_ s: String) {
        let t = Date().formatted(date: .omitted, time: .standard)
        DispatchQueue.main.async {
            if s.hasPrefix("CODE: ") { self.code = String(s.dropFirst(6)) }
            if s.hasPrefix("paired with") { self.paired = true; self.code = ""; self.svc?.stop() }
            self.lines.append("\(t) \(s)")
            if self.lines.count > 200 { self.lines.removeFirst() }
        }
        let line = "\(t) \(s)\n"
        let url = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0].appendingPathComponent("log.txt")
        if let h = try? FileHandle(forWritingTo: url) { h.seekToEndOfFile(); h.write(Data(line.utf8)); try? h.close() } else { try? Data(line.utf8).write(to: url) }
    }

    func pair(pinless: Bool) {
        keepAlive()
        let json = String(cString: selfstart_pair_prepare("Phone Agent (this iPhone)", pinless ? 1 : 0))
        guard let d = try? JSONSerialization.jsonObject(with: Data(json.utf8)) as? [String: Any],
              let port = d["port"] as? Int, let id = d["identifier"] as? String, let txt = d["txt"] as? [String: String] else { say("bad prepare json"); return }
        let s = NetService(domain: "local.", type: "_remotepairing-pairable-host._tcp.", name: String(id.prefix(30)), port: Int32(port))
        s.setTXTRecord(NetService.data(fromTXTRecord: txt.mapValues { Data($0.utf8) }))
        s.delegate = self
        s.publish()
        svc = s
        say("advertising on port \(port). Now open Settings > Developer > Paired Macs.")
        DispatchQueue.global().async { _ = selfstart_pair_accept(Model.rpf, { p in Model.shared.say(String(cString: p!)) }) }
    }
    func netServiceDidPublish(_ sender: NetService) { say("bonjour published: \(sender.name)") }
    func netService(_ sender: NetService, didNotPublish e: [String: NSNumber]) { say("bonjour publish failed: \(e)") }

    /// Local-only VPN: routes just 10.7.0.1 and loops it back to this phone.
    /// The first call shows the iOS "Add VPN Configurations" prompt.
    func vpnOn(then next: (() -> Void)? = nil) {
        Task { @MainActor in
            do {
                let all = try await NETunnelProviderManager.loadAllFromPreferences()
                let mgr = all.first ?? NETunnelProviderManager()
                let proto = NETunnelProviderProtocol()
                proto.providerBundleIdentifier = "ai.luka.gekai.SelfStart.Tunnel"
                proto.serverAddress = "This iPhone only"
                mgr.protocolConfiguration = proto
                mgr.localizedDescription = "Self Start (local only)"
                mgr.isEnabled = true
                try await mgr.saveToPreferences()
                try await mgr.loadFromPreferences()
                // After an app restart iOS can report "connected" for an extension that is gone.
                mgr.connection.stopVPNTunnel()
                for _ in 0..<20 where mgr.connection.status != .disconnected { try await Task.sleep(nanoseconds: 250_000_000) }
                try mgr.connection.startVPNTunnel()
                for _ in 0..<30 {
                    if mgr.connection.status == .connected { break }
                    try await Task.sleep(nanoseconds: 500_000_000)
                }
                vpn = mgr.connection.status == .connected ? "on" : "status \(mgr.connection.status.rawValue)"
            } catch { vpn = "error: \(error.localizedDescription)" }
            say("local vpn: \(vpn)")
            if vpn == "on" { next?() }
        }
    }

    func probe() {
        let h = host
        DispatchQueue.global().async { _ = selfstart_probe(Model.rpf, h, { p in Model.shared.say(String(cString: p!)) }) }
    }
    func start() {
        let h = host
        keepAlive()
        DispatchQueue.global().async {
            let r = selfstart_run(Model.rpf, h, self.bundle, { p in Model.shared.say(String(cString: p!)) })
            self.say("runner session ended (\(r))")
        }
    }
    func keepAlive() {
        // Silent audio keeps the app (and the runner connection) alive in the background.
        try? AVAudioSession.sharedInstance().setCategory(.playback, options: [.mixWithOthers])
        try? AVAudioSession.sharedInstance().setActive(true)
        let sr = 8000.0, n = Int(sr)
        var data = Data()
        func u32(_ v: UInt32) { var x = v.littleEndian; data.append(Data(bytes: &x, count: 4)) }
        func u16(_ v: UInt16) { var x = v.littleEndian; data.append(Data(bytes: &x, count: 2)) }
        data.append("RIFF".data(using: .ascii)!); u32(UInt32(36 + n * 2)); data.append("WAVEfmt ".data(using: .ascii)!)
        u32(16); u16(1); u16(1); u32(UInt32(sr)); u32(UInt32(sr * 2)); u16(2); u16(16)
        data.append("data".data(using: .ascii)!); u32(UInt32(n * 2)); data.append(Data(count: n * 2))
        player = try? AVAudioPlayer(data: data); player?.numberOfLoops = -1; player?.volume = 0; player?.play()
        say("keep-alive audio \(player?.isPlaying == true ? "on" : "failed")")
    }
    func checkStatus() {
        var r = URLRequest(url: URL(string: "http://127.0.0.1:8100/status")!); r.timeoutInterval = 3
        URLSession.shared.dataTask(with: r) { d, _, e in
            let s = d.flatMap { String(data: $0, encoding: .utf8) }.map { $0.contains("\"ready\" : true") || $0.contains("\"ready\":true") ? "ready" : "answered" } ?? "no answer (\(e?.localizedDescription ?? "?"))"
            DispatchQueue.main.async { self.status = s }
            self.say("127.0.0.1:8100/status: \(s)")
        }.resume()
    }
    func wifiIP() -> String? {
        var a: UnsafeMutablePointer<ifaddrs>?; guard getifaddrs(&a) == 0 else { return nil }; defer { freeifaddrs(a) }
        var p = a
        while let i = p {
            if String(cString: i.pointee.ifa_name) == "en0", i.pointee.ifa_addr.pointee.sa_family == UInt8(AF_INET) {
                var h = [CChar](repeating: 0, count: 64)
                getnameinfo(i.pointee.ifa_addr, socklen_t(i.pointee.ifa_addr.pointee.sa_len), &h, 64, nil, 0, NI_NUMERICHOST)
                return String(cString: h)
            }
            p = i.pointee.ifa_next
        }
        return nil
    }
}

struct ContentView: View {
    @ObservedObject var m = Model.shared
    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Self Start").font(.largeTitle.bold())
            Text(m.paired ? "Paired with this iPhone" : "Not paired yet").foregroundStyle(m.paired ? .green : .orange)
            if !m.code.isEmpty { Text("Code: \(m.code)").font(.system(size: 34, weight: .heavy, design: .rounded)) }
            HStack {
                Button("Pair (code)") { m.pair(pinless: false) }
                Button("Pair (no code)") { m.pair(pinless: true) }
            }.buttonStyle(.bordered)
            HStack {
                TextField("host:port", text: $m.host).textFieldStyle(.roundedBorder).font(.body.monospaced())
                Button("Wi-Fi IP") { if let ip = m.wifiIP() { m.host = "\(ip):49152" } }
            }
            HStack {
                Button("Probe") { m.probe() }
                Button("Start runner") { m.start() }.buttonStyle(.borderedProminent)
                Button("Status") { m.checkStatus() }
            }.buttonStyle(.bordered)
            HStack {
                Button("Turn on local VPN") { m.vpnOn() }.buttonStyle(.borderedProminent)
                Text("VPN: \(m.vpn)")
            }
            Text("Runner: \(m.status)")
            ScrollView { Text(m.lines.joined(separator: "\n")).font(.caption.monospaced()).frame(maxWidth: .infinity, alignment: .leading).textSelection(.enabled) }
        }.padding()
    }
}
