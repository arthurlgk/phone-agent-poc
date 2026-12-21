import SwiftUI

@main struct SelfStartApp: App {
    init() {
        _ = SignIn.load() // moves setup.json to the Keychain
        if CommandLine.arguments.contains("-talk") { VoiceSession.shared.talk() } // same as the Talk button
    }
    var body: some Scene { WindowGroup { TalkView().onOpenURL { VoiceSession.shared.handle($0) } } }
}

private extension Color {
    static func pair(_ light: UInt32, _ dark: UInt32) -> Color {
        Color(UIColor { t in
            let h = t.userInterfaceStyle == .dark ? dark : light
            return UIColor(red: CGFloat(h >> 16 & 255) / 255, green: CGFloat(h >> 8 & 255) / 255, blue: CGFloat(h & 255) / 255, alpha: 1)
        })
    }
    static let ground = pair(0xE9F0EE, 0x10211F)
    static let ink = pair(0x14302C, 0xE4EFEC)
    static let quiet = pair(0x526B66, 0x93ADA7)
    static let go = pair(0x0B6E5B, 0x2FA88E)
    static let halt = pair(0xB3372B, 0xD95B4C)
}

/// One screen: what the agent does now, what was said, and one large button in reach of the thumb.
struct TalkView: View {
    @ObservedObject var voice = VoiceSession.shared
    @ObservedObject var control = PhoneControl.shared
    @State private var setup = false

    private var headline: String {
        switch voice.stage {
        case .idle: "What should your phone do?"
        case .starting: "One moment"
        case .failed: "Stopped"
        case .live: voice.working ? "Working on your phone" : voice.agent == "speaking" ? "Speaking" : voice.agent == "thinking" ? "Thinking" : "Listening"
        }
    }
    private var detail: String {
        switch voice.stage {
        case .idle: control.on
            ? "Phone control is on, so Talk also works on cellular. Tap Talk, then say it."
            : "Tap Talk, then say it. For example: “Open Settings and find Wi-Fi.” The first start needs Wi-Fi."
        case let .starting(s), let .failed(s): s
        case .live: "Keep talking in any app. Come back here to stop."
        }
    }
    private var busy: Bool { if case .starting = voice.stage { true } else { voice.stage == .live } }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Button("Setup") { setup = true }
                Spacer()
                if control.on, !busy { Button("Turn off phone control") { Task { await control.turnOff() } } }
                if !control.on, !busy { Button("Start phone control") { voice.startAnywhere() } }
            }.font(.subheadline).tint(.quiet).frame(minHeight: 44)
            Text(headline).font(.system(.largeTitle, design: .rounded, weight: .semibold)).foregroundStyle(Color.ink)
                .contentTransition(.opacity)
            Text(detail).font(.body).foregroundStyle(Color.quiet).fixedSize(horizontal: false, vertical: true)
            if case let .failed(why) = voice.stage, why.contains("Shortcut") {
                Button("Add the Shortcuts") { setup = true }.buttonStyle(.bordered).tint(.go)
            }
            ScrollViewReader { proxy in
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 14) {
                        ForEach(voice.lines) { l in
                            Text(l.text).font(.title3).foregroundStyle(l.mine ? Color.quiet : .ink)
                                .frame(maxWidth: .infinity, alignment: l.mine ? .trailing : .leading)
                                .multilineTextAlignment(l.mine ? .trailing : .leading)
                                .accessibilityLabel("\(l.mine ? "You" : "Agent"): \(l.text)").id(l.id)
                        }
                    }.padding(.vertical, 12)
                }.onChange(of: voice.lines) { if let id = voice.lines.last?.id { proxy.scrollTo(id, anchor: .bottom) } }
            }
            Button { busy ? voice.stop() : voice.talk() } label: {
                Text(busy ? "Stop" : "Talk").font(.system(size: 34, weight: .semibold, design: .rounded))
                    .frame(maxWidth: .infinity, minHeight: 132).foregroundStyle(.white)
                    .background(busy ? Color.halt : .go, in: RoundedRectangle(cornerRadius: 44, style: .continuous))
            }.buttonStyle(.plain)
        }
        .padding(.horizontal, 20).padding(.bottom, 8)
        .background(Color.ground.ignoresSafeArea())
        .sheet(isPresented: $setup) { SetupView() }
    }
}

struct SetupView: View {
    @ObservedObject var control = PhoneControl.shared
    @Environment(\.dismiss) private var dismiss
    @State private var url = ""
    @State private var code = ""
    @State private var saved = SignIn.load() != nil

    var body: some View {
        NavigationStack {
            Form {
                Section("This iPhone") {
                    LabeledContent("Pairing", value: control.isPaired ? "Done" : "Not paired")
                    LabeledContent("Phone control", value: control.on ? "On" : "Off")
                    LabeledContent("Access code", value: saved ? "Saved" : "Missing")
                }
                PairSection()
                Section("Change the access code") {
                    TextField("Service address (https://…)", text: $url).keyboardType(.URL)
                    SecureField("Access code", text: $code)
                    Button("Save") { saved = SignIn(url: url, code: code).save(); url = ""; code = "" }
                        .disabled(!url.hasPrefix("https://") || code.isEmpty)
                }.textInputAutocapitalization(.never).autocorrectionDisabled()
                Section("Add the two Shortcuts") {
                    Text("Tap each one, choose Shortcuts, then tap Add Shortcut.").font(.callout)
                    ForEach([VoiceSession.dataOff, VoiceSession.dataOn], id: \.self) { name in
                        if let file = Bundle.main.url(forResource: name, withExtension: "shortcut") {
                            ShareLink(item: file) { Label("Add “\(name)”", systemImage: "plus.circle") }
                        }
                    }
                }
                Section("Start with no Wi-Fi") {
                    Text("""
                    On cellular, phone control can start only while cellular data is off for a moment. \
                    Self Start does this with two Shortcuts. Make them once in the Shortcuts app:
                    1. New Shortcut named “\(VoiceSession.dataOff)”, with one action: Set Cellular Data to Off.
                    2. New Shortcut named “\(VoiceSession.dataOn)”, with one action: Set Cellular Data to On.
                    Then tap “Start phone control” with the local VPN able to turn on (cellular data on).
                    """).font(.callout)
                }
                Section("Log") {
                    Text(control.lines.suffix(40).joined(separator: "\n")).font(.caption.monospaced()).textSelection(.enabled)
                }
            }
            .navigationTitle("Setup").navigationBarTitleDisplayMode(.inline)
            .toolbar { Button("Done") { dismiss() } }
        }
    }
}


struct PairSection: View {
    @ObservedObject var pairing = Pairing.shared

    var body: some View {
        Section("Pair this iPhone (no computer)") {
            switch pairing.state {
            case .idle, .failed:
                if case let .failed(why) = pairing.state { Text(why).font(.callout).foregroundStyle(.red) }
                Button("Pair this iPhone") { pairing.start() }
                Text("Needs Wi-Fi and Developer Mode. After you tap the button, open Settings > Privacy & Security > Developer Mode, and tap “Pair with \(Pairing.hostName)” under Other Devices.").font(.callout)
            case .waiting:
                Label("Waiting. Open Settings > Privacy & Security > Developer Mode, then tap “Pair with \(Pairing.hostName)”.", systemImage: "antenna.radiowaves.left.and.right").font(.callout)
            case let .code(code):
                Text("Type this code in Settings:").font(.callout)
                Text(code).font(.system(size: 40, weight: .semibold, design: .monospaced)).textSelection(.enabled)
            case .done:
                Label("Paired. You can start phone control now.", systemImage: "checkmark.circle")
            }
        }
    }
}
