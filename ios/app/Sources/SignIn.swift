import Foundation
import Security

/// The address of the sign-in service and the access code, kept in the Keychain of this iPhone.
struct SignIn: Codable {
    var url: String
    var code: String

    private static let query: [String: Any] = [kSecClass as String: kSecClassGenericPassword,
                                               kSecAttrService as String: "ai.luka.gekai.SelfStart.signin"]

    static func load() -> SignIn? {
        // setup.json can be copied to Documents from the Mac. It moves to the Keychain, and the file is removed.
        let file = PhoneControl.docs.appendingPathComponent("setup.json")
        if let d = try? Data(contentsOf: file), let s = try? JSONDecoder().decode(SignIn.self, from: d), s.save() {
            try? FileManager.default.removeItem(at: file)
        }
        var out: CFTypeRef?
        let q = query.merging([kSecReturnData as String: true]) { $1 }
        guard SecItemCopyMatching(q as CFDictionary, &out) == errSecSuccess, let d = out as? Data else { return nil }
        return try? JSONDecoder().decode(SignIn.self, from: d)
    }

    @discardableResult func save() -> Bool {
        guard let d = try? JSONEncoder().encode(self) else { return false }
        SecItemDelete(Self.query as CFDictionary)
        let q = Self.query.merging([kSecValueData as String: d,
                                    kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly]) { $1 }
        return SecItemAdd(q as CFDictionary, nil) == errSecSuccess
    }

    struct Ticket: Decodable { let url: String, room: String, token: String }

    /// A token for one new room, valid for a few minutes. The service also sends the agent to that room.
    func ticket() async throws -> Ticket {
        guard let u = URL(string: url)?.appendingPathComponent("session"), u.scheme == "https" || u.host == "127.0.0.1" else {
            throw Problem("The service address must start with https://")
        }
        var r = URLRequest(url: u, timeoutInterval: 15)
        r.httpMethod = "POST"
        r.setValue("Bearer \(code)", forHTTPHeaderField: "Authorization")
        let (d, resp) = try await URLSession.shared.data(for: r)
        switch (resp as? HTTPURLResponse)?.statusCode {
        case 200: return try JSONDecoder().decode(Ticket.self, from: d)
        case 401: throw Problem("The access code is wrong. Check it in Setup.")
        case 429: throw Problem("Too many tries. Wait a minute, then try again.")
        default: throw Problem("The sign-in service does not answer.")
        }
    }
}
