import CryptoKit
import Foundation
import Security

/// Appairage de l'aperçu en direct (app ≥ 0.12.0) : la clé secrète d'UN ordinateur.
///
/// L'application bureau montre un QR code « venuecapture://apparier?… » ; l'appareil photo de
/// l'iPhone ouvre l'app avec ce lien. La clé (256 bits) est gardée dans le trousseau de l'iPhone,
/// jamais envoyée sur le réseau : chaque envoi est chiffré et signé avec (AES-256-GCM). Une autre
/// copie de l'app, appairée à un autre ordinateur, n'a pas cette clé : ses envois vont à son
/// ordinateur, et le nôtre les refuserait.
struct LivePairing: Equatable {
    let id: Data          // 8 octets, en clair dans chaque paquet (dit quelle clé utiliser)
    let key: Data         // 32 octets, secret
    let addresses: [String]
    let port: Int
    let name: String

    static let service = "fr.venuecapture.apercu"
    private static let defaultsInfo = "apercu_direct_appairage"

    /// Empreinte courte, affichée des deux côtés pour vérifier l'appairage (pas secrète).
    var fingerprint: String {
        let h = SHA256.hash(data: Data("venuecapture-apercu".utf8) + key)
        let hex = h.map { String(format: "%02X", $0) }.joined()
        return "\(hex.prefix(4))-\(hex.dropFirst(4).prefix(4))"
    }

    var symmetricKey: SymmetricKey { SymmetricKey(data: key) }

    /// Lien du QR code : venuecapture://apparier?v=1&id=<hex>&k=<base64url>&a=ip1,ip2&p=8765&n=<nom>
    static func parse(_ url: URL) -> LivePairing? {
        guard url.scheme?.lowercased() == "venuecapture", url.host?.lowercased() == "apparier",
              let items = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems else { return nil }
        func q(_ k: String) -> String? { items.first { $0.name == k }?.value }
        guard q("v") == "1", let idHex = q("id"), let id = Data(hex: idHex), id.count == 8,
              let k = q("k"), let key = Data(base64URL: k), key.count == 32 else { return nil }
        let addresses = (q("a") ?? "").split(separator: ",").map { String($0).trimmingCharacters(in: .whitespaces) }
            .filter { !$0.isEmpty }
        return LivePairing(id: id, key: key, addresses: addresses, port: Int(q("p") ?? "") ?? 8765,
                           name: q("n") ?? "ordinateur")
    }

    // MARK: Stockage : clé dans le trousseau, le reste dans les réglages de l'app

    static func load() -> LivePairing? {
        guard let info = UserDefaults.standard.dictionary(forKey: defaultsInfo),
              let idHex = info["id"] as? String, let id = Data(hex: idHex),
              let key = keychainRead(account: idHex), key.count == 32 else { return nil }
        return LivePairing(id: id, key: key, addresses: info["adresses"] as? [String] ?? [],
                           port: info["port"] as? Int ?? 8765, name: info["nom"] as? String ?? "ordinateur")
    }

    func save() -> Bool {
        LivePairing.forget()
        let idHex = id.hexString
        guard LivePairing.keychainWrite(account: idHex, data: key) else { return false }
        UserDefaults.standard.set(["id": idHex, "adresses": addresses, "port": port, "nom": name],
                                  forKey: LivePairing.defaultsInfo)
        return true
    }

    static func forget() {
        let q: [String: Any] = [kSecClass as String: kSecClassGenericPassword,
                                kSecAttrService as String: service]
        SecItemDelete(q as CFDictionary)
        UserDefaults.standard.removeObject(forKey: defaultsInfo)
    }

    private static func keychainWrite(account: String, data: Data) -> Bool {
        let q: [String: Any] = [kSecClass as String: kSecClassGenericPassword,
                                kSecAttrService as String: service,
                                kSecAttrAccount as String: account,
                                kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
                                kSecValueData as String: data]
        SecItemDelete(q as CFDictionary)
        return SecItemAdd(q as CFDictionary, nil) == errSecSuccess
    }

    private static func keychainRead(account: String) -> Data? {
        let q: [String: Any] = [kSecClass as String: kSecClassGenericPassword,
                                kSecAttrService as String: service,
                                kSecAttrAccount as String: account,
                                kSecReturnData as String: true,
                                kSecMatchLimit as String: kSecMatchLimitOne]
        var out: CFTypeRef?
        guard SecItemCopyMatching(q as CFDictionary, &out) == errSecSuccess else { return nil }
        return out as? Data
    }

    // MARK: Chiffrement (même format que venuecapture/direct.py)

    /// b"VCD2" + id + nonce + texte chiffré + étiquette ; données associées : les 12 premiers octets.
    func seal(_ plain: Data) -> Data? {
        let head = Data("VCD2".utf8) + id
        guard let box = try? AES.GCM.seal(plain, using: symmetricKey, authenticating: head),
              let combined = box.combined else { return nil }
        return head + combined
    }

    /// Réponse de l'ordinateur : b"VCR2" + id + nonce + JSON chiffré. nil si elle n'est pas de lui.
    func unseal(_ data: Data) -> Data? {
        guard data.count >= 4 + 8 + 12 + 16 else { return nil }
        let head = data.prefix(12)
        guard head.prefix(4) == Data("VCR2".utf8), head.suffix(8) == id,
              let box = try? AES.GCM.SealedBox(combined: data.dropFirst(12)) else { return nil }
        return try? AES.GCM.open(box, using: symmetricKey, authenticating: head)
    }
}

/// État partagé : appairage courant et message à afficher après un scan de QR code.
final class LivePairingStore: ObservableObject {
    static let shared = LivePairingStore()
    @Published var pairing: LivePairing? = LivePairing.load()
    @Published var message: String?

    /// Lien ouvert par l'appareil photo (QR code) ou collé à la main.
    @discardableResult
    func handle(_ url: URL) -> Bool {
        guard let p = LivePairing.parse(url) else {
            if url.scheme?.lowercased() == "venuecapture" {
                message = "Lien d'appairage illisible. Affichez de nouveau le QR code sur l'ordinateur."
            }
            return false
        }
        let sameKey = pairing?.id == p.id && pairing?.key == p.key
        guard p.save() else {
            message = "Impossible d'enregistrer la clé dans le trousseau de l'iPhone."
            return false
        }
        pairing = p
        UserDefaults.standard.set(true, forKey: LiveLink.defaultsEnabled)
        message = sameKey
            ? "Adresse de « \(p.name) » mise à jour (même clé \(p.fingerprint))."
            : "iPhone appairé à « \(p.name) ». Vérifiez que l'ordinateur affiche la même clé : \(p.fingerprint)."
        return true
    }

    func forget() {
        LivePairing.forget()
        pairing = nil
        message = nil
    }
}

extension Data {
    init?(hex: String) {
        let chars = Array(hex.utf8)
        guard chars.count % 2 == 0 else { return nil }
        var out = Data(capacity: chars.count / 2)
        var i = 0
        while i < chars.count {
            guard let b = UInt8(String(decoding: chars[i..<i + 2], as: UTF8.self), radix: 16) else { return nil }
            out.append(b)
            i += 2
        }
        self = out
    }

    init?(base64URL s: String) {
        var b = s.replacingOccurrences(of: "-", with: "+").replacingOccurrences(of: "_", with: "/")
        while b.count % 4 != 0 { b += "=" }
        self.init(base64Encoded: b)
    }

    var hexString: String { map { String(format: "%02x", $0) }.joined() }
}
