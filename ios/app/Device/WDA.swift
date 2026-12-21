import Foundation
import ImageIO
import UniformTypeIdentifiers

// Reads and works this iPhone through the test runner (WebDriverAgent) on 127.0.0.1:8100.
// A port of bridge_ios/wda.py; tests/test_swift_parity.py checks that both give the same result.

private let actionable: [String: [String]] = [
    "Button": ["tap"], "Cell": ["tap"], "Link": ["tap"], "Switch": ["tap"], "Tab": ["tap"], "Icon": ["tap"],
    "MenuItem": ["tap"], "SegmentedControl": ["tap"], "Slider": ["swipe"], "Image": ["tap"],
    "TextField": ["tap", "type"], "SecureTextField": ["tap", "type"], "SearchField": ["tap", "type"],
    "TextView": ["tap", "type"], "Key": ["tap"],
]
private let spinners: Set = ["ActivityIndicator"]
private let skipped: Set = ["Application", "Window", "Other", "Group", "ScrollView", "Table", "CollectionView",
                            "NavigationBar", "TabBar", "Toolbar", "Keyboard", "StatusBar"]
private let owners: Set = ["Button", "Cell", "Link", "Switch", "Tab", "Icon", "MenuItem", "TextField",
                           "SecureTextField", "SearchField", "TextView"]
private let fields: Set = ["TextField", "SecureTextField", "SearchField", "TextView"]
private let appIDs = [
    "settings": "com.apple.Preferences", "notes": "com.apple.mobilenotes", "safari": "com.apple.mobilesafari",
    "messages": "com.apple.MobileSMS", "mail": "com.apple.mobilemail", "maps": "com.apple.Maps",
    "photos": "com.apple.mobileslideshow", "camera": "com.apple.camera", "clock": "com.apple.mobiletimer",
    "calendar": "com.apple.mobilecal", "reminders": "com.apple.reminders", "phone": "com.apple.mobilephone",
    "contacts": "com.apple.MobileAddressBook", "app store": "com.apple.AppStore", "music": "com.apple.Music",
    "weather": "com.apple.weather", "calculator": "com.apple.calculator", "files": "com.apple.DocumentsApp",
    "wallet": "com.apple.Passbook", "health": "com.apple.Health", "facetime": "com.apple.facetime",
    "uber": "com.ubercab.UberClient", "whatsapp": "net.whatsapp.WhatsApp", "airbnb": "com.airbnb.app",
]
/// Names that people say but that iOS does not give: the name in another language, or an old name.
/// Used only when the app is on the phone.
private let otherNames = [
    "小红书": "com.xingin.discover", "xiaohongshu": "com.xingin.discover", "red": "com.xingin.discover",
    "微信": "com.tencent.xin", "weixin": "com.tencent.xin", "抖音": "com.ss.iphone.ugc.Aweme",
    "douyin": "com.ss.iphone.ugc.Aweme", "支付宝": "com.alipay.iphoneclient", "alipay": "com.alipay.iphoneclient",
    "淘宝": "com.taobao.taobao4iphone", "美团": "com.meituan.imeituan", "大众点评": "com.dianping.dpscope",
    "哔哩哔哩": "tv.danmaku.bilianime", "b站": "tv.danmaku.bilianime", "高德地图": "com.autonavi.amap",
    "拼多多": "com.xunmeng.pinduoduo", "京东": "com.360buy.jdmobile", "网易云音乐": "com.netease.cloudmusic",
    "qq": "com.tencent.mqq", "twitter": "com.atebits.Tweetie2",
]

/// Links that call, text or mail someone: never from the agent.
private let blockedSchemes: Set = ["tel", "telprompt", "sms", "facetime", "facetime-audio", "mailto"]

/// Apps that "open" restarts, so they show their top screen and not the page the user left them on.
private let freshStart: Set = ["com.apple.Preferences"]

private func str(_ v: Any?) -> String {
    switch v {
    case let s as String: s
    case let n as NSNumber: n == 0 ? "" : n.stringValue
    default: ""
    }
}
private func num(_ v: Any?) -> Int { (v as? NSNumber).map { Int($0.doubleValue) } ?? 0 }
private func isOff(_ v: Any?) -> Bool { (v as? String) == "0" || (v as? NSNumber) == 0 }
private func has(_ s: String, _ part: String) -> Bool { s.range(of: part, options: .literal) != nil }

/// An SF Symbol name ("chevron.forward") or an asset name ("mealType3140Colorful").
private func decorativeImage(_ label: String) -> Bool {
    if label.isEmpty { return true }
    if has(label, " ") { return false }
    return has(label, ".") || label.contains { $0.isNumber }
}

/// Walks the WDA tree and keeps one line for each thing a person would see or touch.
struct Flattener {
    let width: Int, height: Int
    var out: [Element] = []
    var app: String?
    var below = false

    mutating func walk(_ node: [String: Any], owner: String? = nil) {
        let kind = node["type"] as? String ?? ""
        let name = str(node["label"]).isEmpty ? str(node["name"]) : str(node["label"])
        if kind == "Application", app == nil {
            let raw = str(node["rawIdentifier"])
            app = raw.isEmpty ? name : raw
        }
        let visible = !isOff(node["isVisible"] ?? node["visible"])
        let value = str(node["value"])
        let r = node["rect"] as? [String: Any] ?? [:]
        let rect = [num(r["x"]), num(r["y"]), num(r["width"]), num(r["height"])]
        let cx = rect[0] + rect[2] / 2, cy = rect[1] + rect[3] / 2
        let onScreen = width == 0 || (0 ..< width ~= cx && 0 ..< height ~= cy)
        var keep = visible && rect[2] > 0 && rect[3] > 0 && !skipped.contains(kind)
            && (actionable[kind] != nil || spinners.contains(kind) || !name.isEmpty || !value.isEmpty)
        if kind == "Image", decorativeImage(name) { keep = false }
        if kind == "Cell" || kind == "Switch", name.isEmpty { keep = false }
        // A row speaks for its children: their text is already in its label.
        if let owner, !fields.contains(kind), name.isEmpty || has(owner, name) { keep = false }
        if keep, !onScreen {
            if height > 0, cy >= height { below = true }
            keep = false
        }
        var childOwner = owner
        if keep {
            out.append(Element(id: out.count + 1, type: kind, label: name, value: value == name ? "" : value,
                               hint: str(node["placeholderValue"]), rect: rect,
                               enabled: !isOff(node["isEnabled"] ?? node["enabled"]),
                               actions: spinners.contains(kind) ? [] : actionable[kind] ?? ["tap"]))
            if owners.contains(kind), !name.isEmpty { childOwner = name }
        }
        for child in node["children"] as? [[String: Any]] ?? [] { walk(child, owner: childOwner) }
    }
}

func screenFromSource(_ source: [String: Any], width: Int, height: Int) -> Screen {
    var f = Flattener(width: width, height: height)
    f.walk(source)
    var els = f.out
    let keys = els.filter { $0.type == "Key" }
    if keys.count > 5 { // the keyboard: one line, not 30 keys
        els.removeAll { $0.type == "Key" }
        els.append(Element(id: 0, type: "Keyboard", label: "keyboard is open", rect: keys[0].rect, actions: []))
    }
    if f.below {
        els.append(Element(id: 0, type: "More", label: "more items below: swipe up to see them",
                           rect: [0, height - 1, 1, 1], actions: []))
    }
    for i in els.indices { els[i].id = i + 1 }
    let app = f.app ?? ""
    return Screen(app: app.isEmpty ? "Home Screen" : app, width: width, height: height, elements: els)
}

/// Finds an app by the name that the user says. Names come from this iPhone, for example "WeChat".
struct AppNames {
    private var names: [(key: String, name: String, bundle: String)] = []
    var count: Int { Set(names.map(\.bundle)).count }

    static func key(_ s: String) -> String { String(s.lowercased().filter { $0.isLetter || $0.isNumber }) }
    mutating func add(_ name: String, _ bundle: String) { names.append((Self.key(name), name, bundle)) }

    enum Match { case bundle(String), none([String]) }
    func find(_ said: String) -> Match {
        if let b = appIDs[said.lowercased()] { return .bundle(b) }
        let k = Self.key(said)
        if let b = otherNames[said.lowercased()] ?? otherNames[k], names.isEmpty || names.contains(where: { $0.bundle == b }) {
            return .bundle(b)
        }
        if let hit = names.first(where: { $0.key == k || $0.bundle == said }) { return .bundle(hit.bundle) }
        if names.isEmpty || said.contains(".") { return .bundle(said) } // a bundle id, or no list: let iOS decide
        // "Teams" for "Microsoft Teams", "Insta" for "Instagram": only when exactly one app fits.
        let near = k.count < 3 ? [] : names.filter { $0.key.contains(k) || ($0.key.count > 3 && k.contains($0.key)) }
        if Set(near.map(\.bundle)).count == 1 { return .bundle(near[0].bundle) }
        let close = near + names.filter { Self.distance($0.key, k) <= max(1, k.count / 3) }
        var seen = Set<String>()
        return .none(close.filter { seen.insert($0.bundle).inserted }.prefix(5).map(\.name))
    }

    /// Names of the apps that the user installed, for the model to choose from.
    var installed: [String] {
        var seen = Set<String>()
        return names.filter { !$0.bundle.hasPrefix("com.apple.") && seen.insert($0.bundle).inserted }.map(\.name).sorted()
    }

    private static func distance(_ a: String, _ b: String) -> Int {
        let b = Array(b)
        var row = Array(0 ... b.count)
        for (i, x) in a.enumerated() {
            var last = row[0]
            row[0] = i + 1
            for j in b.indices { (last, row[j + 1]) = (row[j + 1], min(last + (x == b[j] ? 0 : 1), row[j] + 1, row[j + 1] + 1)) }
        }
        return row[b.count]
    }
}

struct WDAError: LocalizedError {
    let text: String
    var errorDescription: String? { "Phone control did not answer: \(text.prefix(300))" }
}

actor WDA {
    private let base: String
    private let settle: Double
    private let http: URLSession
    private var session: String?
    private(set) var size = (0, 0)
    private var recent: [Screen] = []        // the last 5 snapshots, so a command can name the one it planned on
    private var apps = AppNames()
    private var inflight: Task<Screen, Error>? // the runner reads one tree at a time: share the read
    private var acted = false                // an action ran since the last read: the next read must settle first
    private var actedOp = ""
    private var before = ""
    private var freshID = "", freshAt = Date.distantPast

    init(base: String = "http://127.0.0.1:8100", settle: Double = 0.35) {
        self.base = base; self.settle = settle
        let c = URLSessionConfiguration.ephemeral
        c.timeoutIntervalForRequest = 15 // less than the agent's limit, so it gets our answer
        http = URLSession(configuration: c)
    }

    func setApps(_ a: AppNames) { apps = a }

    @discardableResult
    private func call(_ method: String, _ path: String, _ body: [String: Any]? = nil) async throws -> Any? {
        try await callRaw(method, path, body)["value"]
    }

    private func callRaw(_ method: String, _ path: String, _ body: [String: Any]? = nil) async throws -> [String: Any] {
        var r = URLRequest(url: URL(string: base + path)!)
        r.httpMethod = method
        if let body {
            r.httpBody = try JSONSerialization.data(withJSONObject: body)
            r.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        let (data, resp) = try await http.data(for: r)
        let d = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] ?? [:]
        let err = (d["value"] as? [String: Any])?["error"]
        if (resp as? HTTPURLResponse)?.statusCode ?? 500 >= 400 || err != nil {
            throw WDAError(text: "WDA \(method) \(path): \(String(describing: d["value"] ?? "no value"))")
        }
        return d
    }

    func isReady() async -> Bool {
        ((try? await call("GET", "/status")) as? [String: Any])?["ready"] as? Bool ?? false
    }

    func start() async throws {
        let r = try await callRaw("POST", "/session", ["capabilities": ["alwaysMatch": [String: Any]()]])
        guard let id = r["sessionId"] as? String ?? (r["value"] as? [String: Any])?["sessionId"] as? String
        else { throw WDAError(text: "no session id") }
        session = id
        // No waiting for "idle": a moving app is never idle, and settledRead() waits for the screen itself.
        // The deadline frees the runner when the app on screen is frozen; without it one read blocks for ever.
        try await call("POST", s("/appium/settings"), ["settings": [
            "waitForIdleTimeout": 0, "animationCoolOffTimeout": 0, "accessibilityDeadline": 5]])
        let s = try await call("GET", s("/window/size")) as? [String: Any] ?? [:]
        size = (num(s["width"]), num(s["height"]))
        inflight = nil; acted = false; freshID = ""
    }

    private func s(_ path: String) -> String { "/session/\(session ?? "none")\(path)" }

    func observe() async throws -> Screen {
        if let inflight { return try await inflight.value }
        let settleFirst = acted
        acted = false
        let t = Task { settleFirst ? try await settledRead() : try await read() }
        inflight = t
        defer { if inflight == t { inflight = nil } }
        return try await t.value
    }

    /// After an action the screen animates. Wait, then read once. Read again only if nothing changed yet, or after
    /// a scroll, which keeps gliding: then read until two reads agree.
    private func settledRead() async throws -> Screen {
        let scrolled = actedOp == "swipe", old = before
        try await Task.sleep(nanoseconds: UInt64(settle * (actedOp == "link" ? 3 : 1) * 1e9))
        var screen = try await read()
        for _ in 0 ..< 2 {
            if !scrolled, screen.snapshotID != old { return screen }
            try await Task.sleep(nanoseconds: 250_000_000)
            let again = try await read()
            if scrolled, again.snapshotID == screen.snapshotID { return again }
            screen = again
        }
        return screen
    }

    private func read() async throws -> Screen {
        let v = try await call("GET", "/source?format=json&excluded_attributes=visible,accessible") as? [String: Any] ?? [:]
        let screen = screenFromSource(v, width: size.0, height: size.1)
        recent.removeAll { $0.snapshotID == screen.snapshotID }
        recent.append(screen)
        if recent.count > 5 { recent.removeFirst() }
        freshID = screen.snapshotID; freshAt = Date()
        return screen
    }

    private func snapshot(_ id: String) -> Screen? { recent.first { $0.snapshotID == id } }

    /// A JPEG at point size, about 50 to 100 KB.
    func screenshotJPEG() async throws -> Data {
        guard let b64 = try await call("GET", "/screenshot") as? String,
              let png = Data(base64Encoded: b64, options: .ignoreUnknownCharacters),
              let src = CGImageSourceCreateWithData(png as CFData, nil),
              let img = CGImageSourceCreateThumbnailAtIndex(src, 0, [
                  kCGImageSourceCreateThumbnailFromImageAlways: true,
                  kCGImageSourceThumbnailMaxPixelSize: 720, // enough to read; half the bytes of full size
              ] as CFDictionary)
        else { throw WDAError(text: "bad screenshot") }
        let out = NSMutableData()
        guard let dst = CGImageDestinationCreateWithData(out, UTType.jpeg.identifier as CFString, 1, nil)
        else { throw WDAError(text: "no jpeg writer") }
        CGImageDestinationAddImage(dst, img, [kCGImageDestinationLossyCompressionQuality: 0.6] as CFDictionary)
        guard CGImageDestinationFinalize(dst) else { throw WDAError(text: "jpeg failed") }
        return out as Data
    }

    func act(_ snapshotID: String, _ cmd: Command) async -> ActResult {
        before = freshID
        var r = await tryAct(snapshotID, cmd)
        if r.error == "device_error", (r.detail ?? "").lowercased().contains("session") {
            try? await start() // another client or a runner restart replaced our session
            r = await tryAct(snapshotID, cmd)
        }
        acted = true; actedOp = cmd.op; inflight = nil
        return r
    }

    private func tryAct(_ id: String, _ cmd: Command) async -> ActResult {
        do { return try await perform(id, cmd) }
        catch let e as WDAError { return .fail("device_error", String(e.text.prefix(300))) }
        catch { return .fail("device_error", String(error.localizedDescription.prefix(300))) }
    }

    private func drag(_ a: (Int, Int), _ b: (Int, Int)) async throws {
        try await call("POST", s("/wda/dragfromtoforduration"),
                       ["fromX": a.0, "fromY": a.1, "toX": b.0, "toY": b.1, "duration": 0.1])
    }

    private func perform(_ id: String, _ cmd: Command) async throws -> ActResult {
        let (w, h) = size
        func at(_ n: Int, _ part: Double) -> Int { Int(Double(n) * part) }
        switch cmd.op {
        case "tap", "type":
            // The screen the command was planned on is usually the one just read: then tap at once.
            let planned = snapshot(id)
            let fresh = freshID == id && !acted && Date().timeIntervalSince(freshAt) < 3
            let current: Screen
            if fresh, let planned { current = planned } else { current = try await observe() }
            switch resolveTarget(cmd.target, planned: planned, current: current) {
            case let .refused(r): return r
            case let .element(e):
                try await call("POST", s("/wda/tap"), ["x": e.center.0, "y": e.center.1])
                if cmd.op == "type" {
                    try await Task.sleep(nanoseconds: 300_000_000)
                    // Replace the text that is in the field. Its hint and label are not typed text.
                    let old = [e.hint, e.label].contains(e.value) ? "" : e.value
                    let keys = Array(repeating: "\u{8}", count: old.count) + (cmd.text ?? "").map { String($0) }
                    try await call("POST", s("/wda/keys"), ["value": keys])
                }
            }
        case "swipe":
            let dir = cmd.direction ?? "up"
            if cmd.target != nil { // inside one element, for example a list row to show Delete
                let planned = snapshot(id)
                switch resolveTarget(cmd.target, planned: planned, current: try await observe()) {
                case let .refused(r): return r
                case let .element(e):
                    let (x, y, ew, eh) = (e.rect[0], e.rect[1], e.rect[2], e.rect[3]), (cx, cy) = e.center
                    switch dir {
                    case "left": try await drag((x + at(ew, 0.85), cy), (x + at(ew, 0.15), cy))
                    case "right": try await drag((x + at(ew, 0.15), cy), (x + at(ew, 0.85), cy))
                    case "down": try await drag((cx, y + at(eh, 0.15)), (cx, y + at(eh, 0.85)))
                    default: try await drag((cx, y + at(eh, 0.85)), (cx, y + at(eh, 0.15)))
                    }
                }
            } else {
                switch dir {
                case "left": try await drag((at(w, 0.85), h / 2), (at(w, 0.15), h / 2))
                case "right": try await drag((at(w, 0.15), h / 2), (at(w, 0.85), h / 2))
                case "down": try await drag((w / 2, at(h, 0.25)), (w / 2, at(h, 0.75)))
                default: try await drag((w / 2, at(h, 0.75)), (w / 2, at(h, 0.25)))
                }
            }
        case "back": // iOS has no back key: swipe in from the left edge
            try await drag((2, h / 2), (at(w, 0.7), h / 2))
        case "home":
            try await call("POST", "/wda/homescreen")
            // The call returns at once, but WDA reports the old app for about 1 s more.
            let end = Date().addingTimeInterval(2.5)
            while Date() < end {
                let front = try? await call("GET", "/wda/activeAppInfo") as? [String: Any]
                if front == nil || front?["bundleId"] as? String == "com.apple.springboard" { break }
                try await Task.sleep(nanoseconds: 100_000_000)
            }
        case "open":
            let bundle: String
            switch apps.find(cmd.app ?? "") {
            case let .bundle(b): bundle = b
            case let .none(close):
                return .fail("no_app", "no app named '\(cmd.app ?? "")' on this phone"
                    + (close.isEmpty ? "" : ". Close names: \(close.joined(separator: ", "))")
                    + ". Apps the user installed: \(apps.installed.prefix(120).joined(separator: ", "))")
            }
            if freshStart.contains(bundle) { try await call("POST", s("/wda/apps/terminate"), ["bundleId": bundle]) }
            try await call("POST", s("/wda/apps/launch"), ["bundleId": bundle, "shouldWaitForQuiescence": false])
        case "link" where !blockedSchemes.contains((cmd.text ?? "").split(separator: ":").first.map { $0.lowercased() } ?? ""):
            try await call("POST", s("/url"), ["url": cmd.text ?? ""])
        default:
            return .fail("unsupported", cmd.op)
        }
        return ActResult()
    }
}
