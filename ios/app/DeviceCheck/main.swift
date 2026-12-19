import Foundation

// Mac test tool for the Device code. Reads one request per line, writes one answer per line.
//   {"source":{...},"width":w,"height":h}            -> Screen JSON
//   {"base":"http://..."}                            -> opens a session there
//   {"observe":true} | {"snapshot_id":"..","command":{..}} | {"screenshot":true}
var wda: WDA?
while let line = readLine() {
    let d = (try? JSONSerialization.jsonObject(with: Data(line.utf8))) as? [String: Any] ?? [:]
    var out = "{}"
    do {
        if let s = d["source"] as? [String: Any] {
            out = screenFromSource(s, width: d["width"] as! Int, height: d["height"] as! Int).json()
        } else if let b = d["base"] as? String {
            wda = WDA(base: b, settle: 0.01); try await wda!.start()
        } else if d["observe"] != nil {
            out = try await wda!.observe().json()
        } else if d["screenshot"] != nil {
            out = "{\"jpeg\":\(try await wda!.screenshotJPEG().count)}"
        } else if let c = d["command"] as? [String: Any] {
            out = await wda!.act(d["snapshot_id"] as? String ?? "", Command(c)).json
        }
    } catch { out = "{\"error\":\"\(error)\"}" }
    print(out); fflush(stdout)
}
