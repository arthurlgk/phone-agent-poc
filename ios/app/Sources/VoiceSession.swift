import UIKit
import AVFoundation
import LiveKit
import SwiftUI

/// One conversation: joins the room, sends the microphone, plays the agent, and answers its screen calls.
@MainActor final class VoiceSession: ObservableObject {
    static let shared = VoiceSession()

    enum Stage: Equatable { case idle, starting(String), live, failed(String) }
    struct Line: Identifiable, Equatable { let id: String; let mine: Bool; var text: String }

    @Published private(set) var stage = Stage.idle
    @Published private(set) var lines: [Line] = []
    @Published private(set) var agent = "listening" // listening, thinking or speaking
    @Published private(set) var working = false     // the agent works the screen right now

    private let control = PhoneControl.shared
    private var room: Room?
    private var task: Task<Void, Never>?
    private var calls = 0
    private lazy var events = Events(self)

    private init() {
        // PhoneControl owns the audio session: LiveKit would end it after a talk and iOS would stop the app.
        AudioManager.shared.audioSession.isAutomaticConfigurationEnabled = false
        control.onStop = { [weak self] why in self?.end(.failed(why)) }
        control.onAudioBack = { [weak self] in self?.restartMicrophone() }
    }

    /// The voice engine stops when another app takes the sound. Turning the microphone off and on starts it again.
    private func restartMicrophone() {
        guard stage == .live, let room else { return }
        Task {
            do {
                try await room.localParticipant.setMicrophone(enabled: false)
                try await room.localParticipant.setMicrophone(enabled: true)
                control.say("microphone on again")
            } catch { control.say("microphone failed: \(error.localizedDescription)") }
        }
    }

    func talk() {
        guard task == nil, room == nil else { return }
        lines = []; agent = "listening"
        stage = .starting("Getting ready")
        task = Task {
            do { try await connect() } catch is CancellationError {} catch {
                control.say("talk failed: \(error.localizedDescription)")
                end(.failed(error.localizedDescription))
            }
            task = nil
        }
    }

    func stop() { end(.idle) }

    static let dataOff = "Self Start Data Off", dataOn = "Self Start Data On"

    /// Start with no Wi-Fi. iOS's developer service answers on cellular only while cellular data is off
    /// (the same order as StikDebug and SideStore use): VPN on with data on, then two user-made Shortcuts
    /// turn cellular data off and on around the start. Each Shortcut comes back here by x-success.
    func startAnywhere() {
        guard task == nil, room == nil else { return }
        stage = .starting("Getting ready")
        task = Task {
            if await PhoneControl.network().wifi { task = nil; startControl(); return }
            defer { task = nil }
            do {
                stage = .starting("Turning on the local VPN")
                try await control.vpnOnly()
                stage = .starting("Turning cellular data off for a moment")
                control.say("running shortcut: \(Self.dataOff)")
                runShortcut(Self.dataOff, then: "start")
            } catch {
                stage = .failed(error.localizedDescription)
            }
        }
    }

    /// selfstart://start (data is off now), selfstart://ready (data is on again), selfstart://shortcut-failed.
    func handle(_ url: URL) {
        control.say("opened by \(url.absoluteString)")
        switch url.host {
        case "start":
            guard task == nil else { return }
            stage = .starting("Starting phone control. Allow it if iOS asks.")
            task = Task {
                var why: String?
                do { try await control.turnOn { self.stage = .starting($0) } } catch { why = error.localizedDescription }
                if let why { control.say("start failed: \(why)") }
                stage = .starting("Turning cellular data on again")
                pending = why
                runShortcut(Self.dataOn, then: "ready")
                task = nil
            }
        case "ready":
            stage = pending.map { .failed($0) } ?? .idle
            pending = nil
        default:
            let q = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems ?? []
            func item(_ n: String) -> String? { q.first { $0.name == n }?.value }
            let name = item("step") == "ready" ? Self.dataOn : Self.dataOff
            let why = item("cancel") != nil ? "it was stopped" : item("errorMessage") ?? "no reason given"
            stage = .failed("The Shortcut “\(name)” did not run (\(why)). Check its name in Setup > Start with no Wi-Fi. "
                + "If cellular data is off, turn it on in Settings > Cellular.")
        }
    }

    private var pending: String?

    private func runShortcut(_ name: String, then next: String) {
        var c = URLComponents(string: "shortcuts://x-callback-url/run-shortcut")!
        c.queryItems = [URLQueryItem(name: "name", value: name), URLQueryItem(name: "x-success", value: "selfstart://\(next)"),
                        URLQueryItem(name: "x-error", value: "selfstart://shortcut-failed?step=\(next)"),
                        URLQueryItem(name: "x-cancel", value: "selfstart://shortcut-failed?step=\(next)&cancel=1")]
        UIApplication.shared.open(c.url!)
    }

    /// Phone control only, with no call to the agent: it needs no internet. For a start with cellular data off.
    func startControl() {
        guard task == nil, room == nil else { return }
        stage = .starting("Getting ready")
        task = Task {
            do {
                try await control.turnOn { self.stage = .starting($0) }
                stage = .idle
            } catch is CancellationError {} catch {
                control.say("start failed: \(error.localizedDescription)")
                stage = .failed(error.localizedDescription)
            }
            task = nil
        }
    }

    private func end(_ s: Stage) {
        task?.cancel()
        let old = room
        room = nil; working = false; calls = 0
        stage = s
        if let old { Task { await old.disconnect() } }
    }

    private func connect() async throws {
        guard let signIn = SignIn.load() else { throw Problem("Add your access code in Setup first.") }
        #if targetEnvironment(simulator) // -nomic: test without the Mac's microphone
        let mic = !CommandLine.arguments.contains("-nomic")
        #else
        let mic = true
        #endif
        if mic { guard await AVCaptureDevice.requestAccess(for: .audio) else {
            throw Problem("Self Start needs the microphone. Turn it on in Settings > Apps > Self Start.")
        } }
        try await control.turnOn { self.stage = .starting($0) }
        try Task.checkCancellation()
        stage = .starting("Calling the agent")
        let ticket = try await signIn.ticket()
        try Task.checkCancellation()

        let r = Room(delegate: events)
        room = r
        try await register(r)
        try await r.connect(url: ticket.url, token: ticket.token)
        if mic { try await r.localParticipant.setMicrophone(enabled: true) }
        for _ in 0 ..< 60 where !r.remoteParticipants.values.contains(where: { $0.kind == .agent }) {
            try await Task.sleep(nanoseconds: 250_000_000)
        }
        try Task.checkCancellation()
        guard r.remoteParticipants.values.contains(where: { $0.kind == .agent }) else {
            throw Problem("The agent did not join. Try again.")
        }
        control.say("talk started")
        stage = .live
    }

    /// The device side of PROTOCOL.md. Only the agent may read the screen or tap.
    private func register(_ r: Room) async throws {
        let wda = control.wda
        @Sendable func fromAgent(_ id: Participant.Identity) throws {
            guard r.remoteParticipants[id]?.kind == .agent else { throw Problem("not the agent") }
        }
        try await r.registerRpcMethod("device.observe") { call in
            try fromAgent(call.callerIdentity)
            let t = Date()
            func ms() -> Int { Int(Date().timeIntervalSince(t) * 1000) }
            do {
                let s = try await self.during { try await wda.observe() }
                PhoneControl.log("read \(s.app) \(s.elements.count) items \(ms()) ms")
                return s.json()
            } catch {
                let why = (error as? WDAError)?.text ?? error.localizedDescription
                PhoneControl.log("read failed \(ms()) ms: \(why.prefix(200))")
                await self.control.checkPermission(why)
                throw Problem(why)
            }
        }
        try await r.registerRpcMethod("device.act") { call in
            try fromAgent(call.callerIdentity)
            let d = (try? JSONSerialization.jsonObject(with: Data(call.payload.utf8))) as? [String: Any] ?? [:]
            let cmd = Command(d["command"] as? [String: Any] ?? [:]), id = d["snapshot_id"] as? String ?? ""
            let t = Date()
            let out = try await self.during { await wda.act(id, cmd) }
            if !out.ok { await self.control.checkPermission(out.detail ?? "") }
            PhoneControl.log("act \(cmd.op) \(cmd.app ?? "") ok=\(out.ok) \(out.error ?? "") \((out.detail ?? "").prefix(200)) \(Int(Date().timeIntervalSince(t) * 1000)) ms")
            return out.json
        }
        try await r.registerRpcMethod("device.screenshot") { call in
            try fromAgent(call.callerIdentity)
            let jpeg = try await self.during { try await wda.screenshotJPEG() }
            let w = try await r.localParticipant.streamBytes(options: StreamByteOptions(
                topic: "device.screenshot", destinationIdentities: [call.callerIdentity], mimeType: "image/jpeg", name: "screen.jpg"))
            try await w.write(jpeg)
            try await w.close()
            return "{\"ok\":true}"
        }
        try await r.registerTextStreamHandler(for: "lk.transcription") { reader, who in
            let mine = who == r.localParticipant.identity
            let id = reader.info.attributes["lk.segment_id"] ?? reader.info.id
            var text = ""
            for try await part in reader {
                text += part
                await self.show(Line(id: id, mine: mine, text: text))
            }
        }
    }

    private func during<T: Sendable>(_ work: @Sendable () async throws -> T) async throws -> T {
        calls += 1; working = true
        defer { calls = max(0, calls - 1); working = calls > 0 }
        return try await work()
    }

    private func show(_ l: Line) {
        guard room != nil, !l.text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return }
        if let i = lines.firstIndex(where: { $0.id == l.id }) { lines[i].text = l.text } else { lines.append(l) }
    }

    fileprivate func changed(_ r: Room, agentState: String) { if r === room { agent = agentState } }
    fileprivate func left(_ r: Room, _ why: String) {
        guard r === room else { return }
        control.say("talk ended: \(why)")
        end(.failed(why))
    }

    private final class Events: NSObject, RoomDelegate, @unchecked Sendable {
        weak var owner: VoiceSession?
        init(_ o: VoiceSession) { owner = o }
        func room(_ room: Room, participant: Participant, didUpdateAttributes _: [String: String]) {
            guard participant.kind == .agent, let s = participant.attributes["lk.agent.state"] else { return }
            Task { @MainActor [owner] in owner?.changed(room, agentState: s) }
        }
        func room(_ room: Room, participantDidDisconnect p: RemoteParticipant) {
            guard p.kind == .agent else { return }
            Task { @MainActor [owner] in owner?.left(room, "The agent left. Tap Talk to call it again.") }
        }
        func room(_ room: Room, didDisconnectWithError error: LiveKitError?) {
            guard error != nil else { return }
            Task { @MainActor [owner] in owner?.left(room, "The connection was lost. Tap Talk to try again.") }
        }
    }
}
