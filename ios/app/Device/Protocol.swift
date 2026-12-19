import CryptoKit
import Foundation

// Device protocol v1. The reference is phone_agent/protocol.py; see PROTOCOL.md. Change both together.

struct Element {
    var id: Int
    var type: String
    var label = ""
    var value = ""
    var hint = ""
    var rect: [Int] = [0, 0, 0, 0] // x, y, width, height in points
    var enabled = true
    var actions: [String] = ["tap"]

    var center: (Int, Int) { (rect[0] + rect[2] / 2, rect[1] + rect[3] / 2) }
    func same(as o: Element) -> Bool { type == o.type && label == o.label && rect == o.rect }
}

struct Screen {
    var app: String
    var width: Int
    var height: Int
    var elements: [Element]
    let snapshotID: String

    init(app: String, width: Int, height: Int, elements: [Element]) {
        self.app = app; self.width = width; self.height = height; self.elements = elements
        let raw = elements.map { "\($0.type):\($0.label):\($0.value):(\($0.rect.map(String.init).joined(separator: ", ")))" }
            .joined(separator: "|")
        snapshotID = String(Insecure.SHA1.hash(data: Data(raw.utf8)).map { String(format: "%02x", $0) }.joined().prefix(10))
    }

    /// Empty fields are left out: the worker has the same defaults. A LiveKit RPC answer to an older peer holds
    /// 15 KB, so the last elements go first when a screen is larger than that.
    func json(maxBytes: Int = 15000) -> String {
        var items = elements.map { e -> [String: Any] in
            var d: [String: Any] = ["id": e.id, "type": e.type, "rect": e.rect, "actions": e.actions]
            if !e.label.isEmpty { d["label"] = e.label }
            if !e.value.isEmpty { d["value"] = e.value }
            if !e.hint.isEmpty { d["hint"] = e.hint }
            if !e.enabled { d["enabled"] = false }
            return d
        }
        while true {
            let d: [String: Any] = ["v": 1, "platform": "ios", "app": app, "width": width, "height": height,
                                    "snapshot_id": snapshotID, "elements": items]
            let out = (try? JSONSerialization.data(withJSONObject: d, options: [.withoutEscapingSlashes])) ?? Data()
            if out.count <= maxBytes || items.isEmpty { return String(decoding: out, as: UTF8.self) }
            items.removeLast(max(1, items.count / 10))
        }
    }
}

struct Command {
    var op: String
    var target: Int?
    var text: String?
    var direction: String?
    var app: String?

    init(op: String, target: Int? = nil) { self.op = op; self.target = target }
    init(_ d: [String: Any]) {
        op = d["op"] as? String ?? ""
        target = d["target"] as? Int
        text = d["text"] as? String
        direction = d["direction"] as? String
        app = d["app"] as? String
    }
}

struct ActResult {
    var ok = true
    var error: String?
    var detail: String?
    static func fail(_ error: String, _ detail: String) -> ActResult { ActResult(ok: false, error: error, detail: detail) }
    var json: String {
        var d: [String: Any] = ["ok": ok]
        if let error { d["error"] = error }
        if let detail { d["detail"] = detail }
        return String(decoding: (try? JSONSerialization.data(withJSONObject: d)) ?? Data(), as: UTF8.self)
    }
}

enum Target { case element(Element), refused(ActResult) }

/// Find the element that the command meant, in the current screen. If the screen changed since the model planned,
/// the element must still be there with the same type, label and place.
func resolveTarget(_ target: Int?, planned: Screen?, current: Screen) -> Target {
    guard let target else { return .refused(.fail("no_target", "command needs #N")) }
    guard let planned, planned.snapshotID != current.snapshotID else {
        if let e = current.elements.first(where: { $0.id == target }) { return .element(e) }
        return .refused(.fail("no_target", "#\(target) not on screen"))
    }
    guard let old = planned.elements.first(where: { $0.id == target }) else {
        return .refused(.fail("no_target", "#\(target) not in snapshot \(planned.snapshotID)"))
    }
    if let e = current.elements.first(where: { $0.same(as: old) }) { return .element(e) }
    return .refused(.fail("stale_target", "#\(target) '\(old.label)' moved or is gone"))
}
