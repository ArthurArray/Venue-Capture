import ARKit
import CoreImage
import Foundation
import ImageIO
import UIKit

/// Aperçu en direct sur un ordinateur (app ≥ 0.11.0), facultatif.
///
/// L'iPhone continue d'enregistrer toute la capture en pleine qualité, exactement comme sans
/// aperçu. En plus, il envoie à l'application bureau (« Aperçu en direct ») :
/// - environ une image allégée par seconde, avec sa pose ARKit et ses points (suivis, LiDAR) ;
/// - une vignette de chaque photo prise ;
/// - les cubes du lieu dont l'état de couverture a changé.
/// Une seule requête à la fois : si le réseau (4G, Tailscale) ne suit pas, les images de
/// l'aperçu sont sautées. Une coupure ne gêne jamais la capture.
///
/// Paquet : « VCD1 », longueur du JSON (UInt32 gros-boutiste), JSON, puis JPEG éventuel.
final class LiveLink: ObservableObject {
    static let defaultsEnabled = "apercu_direct_actif"
    static let defaultsAddress = "apercu_direct_adresse"
    static let defaultsCode = "apercu_direct_code"

    enum Status { case connecting, ok, slow, error }

    @Published var status: Status = .connecting
    @Published var statusText = "Aperçu : connexion…"
    @Published var sentImages = 0
    @Published var sentPhotos = 0
    @Published var pendingPhotos = 0
    @Published var latencyMs: Int?

    let endpoint: URL
    private let code: String
    private let cfg: CaptureSettings.ApercuDirect
    private let captureName: String
    private let sessionID = UUID().uuidString
    private let http: URLSession
    private let work = DispatchQueue(label: "fr.venuecapture.direct", qos: .utility)
    private let ci = CIContext(options: [.useSoftwareRenderer: false])

    // État lu et modifié sur le fil principal uniquement.
    private var busy = false
    private var encoding = false
    private var nextLive: (json: [String: Any], jpeg: Data?)?
    private var photos: [(json: [String: Any], jpeg: Data?)] = []
    private var lastImageTime: TimeInterval = 0
    private var lastVoxelTime: TimeInterval = 0
    private var sentStates: [SIMD3<Int32>: Int] = [:]
    private var pendingVoxels: [SIMD3<Int32>: [Double]] = [:]
    private var voxelSize: Double = 0
    private var lastSuccess = Date.distantPast
    private var failures = 0

    /// Lien prêt si l'aperçu est activé (écran d'accueil ou réglages) et qu'une adresse est donnée.
    static func make(settings: CaptureSettings, captureName: String) -> LiveLink? {
        let cfg = settings.apercu_direct
        let d = UserDefaults.standard
        let enabled = d.object(forKey: defaultsEnabled) as? Bool ?? cfg.actif
        guard enabled else { return nil }
        let typed = (d.string(forKey: defaultsAddress) ?? "").trimmingCharacters(in: .whitespaces)
        let address = typed.isEmpty ? cfg.adresse : typed
        let typedCode = (d.string(forKey: defaultsCode) ?? "").trimmingCharacters(in: .whitespaces)
        guard let url = endpointURL(address, port: cfg.port_defaut) else { return nil }
        return LiveLink(endpoint: url, code: typedCode.isEmpty ? cfg.code : typedCode, cfg: cfg,
                        captureName: captureName)
    }

    /// « 100.1.2.3 », « 100.1.2.3:8765 », « pc.tailnet.ts.net » ou une URL complète.
    static func endpointURL(_ raw: String, port: Int) -> URL? {
        var s = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !s.isEmpty else { return nil }
        if !s.contains("://") { s = "http://" + s }
        guard var c = URLComponents(string: s), let host = c.host, !host.isEmpty else { return nil }
        if c.port == nil && c.scheme == "http" { c.port = port }
        c.path = "/api/paquet"
        return c.url
    }

    private init(endpoint: URL, code: String, cfg: CaptureSettings.ApercuDirect, captureName: String) {
        self.endpoint = endpoint
        self.code = code
        self.cfg = cfg
        self.captureName = captureName
        let conf = URLSessionConfiguration.ephemeral
        conf.timeoutIntervalForRequest = max(2, cfg.delai_max_s)
        conf.timeoutIntervalForResource = max(4, cfg.delai_max_s * 2)
        conf.waitsForConnectivity = false
        conf.allowsCellularAccess = true
        conf.httpMaximumConnectionsPerHost = 1
        http = URLSession(configuration: conf)
    }

    // MARK: Entrées (fil principal)

    /// Image du flux vidéo : au plus images_par_s par seconde, et jamais si la précédente attend.
    func frame(_ frame: ARFrame, pass: CapturePass, arFrame: Int, zone: Int, trackingOK: Bool) {
        let now = frame.timestamp
        guard now - lastImageTime >= 1 / max(0.1, cfg.images_par_s), !encoding, nextLive == nil else { return }
        lastImageTime = now
        var json = header(kind: "image", camera: frame.camera, timestamp: now, pass: pass,
                          arFrame: arFrame, zone: zone)
        json["suivi_ok"] = trackingOK
        json["points"] = Self.flatten(Self.sample(frame.rawFeaturePoints?.points ?? [], cfg.points_ar_max))
        if let d = ARCaptureController.depthView(frame) {
            json["points_lidar"] = Self.flatten(Self.lidarPoints(d, max: cfg.points_lidar_max))
        }
        encoding = true
        encode(frame.capturedImage, width: cfg.largeur_image_px, scale: imageScale(frame.camera, cfg.largeur_image_px),
               json: json) { [weak self] json, jpeg in
            guard let self = self else { return }
            self.encoding = false
            self.nextLive = (json, jpeg)
            self.pump()
        }
    }

    /// Photo prise (pleine résolution sur l'iPhone) : une vignette part pour l'aperçu.
    func photo(_ frame: ARFrame, file: String, pass: CapturePass, arFrame: Int, zone: Int) {
        var json = header(kind: "photo", camera: frame.camera, timestamp: frame.timestamp, pass: pass,
                          arFrame: arFrame, zone: zone)
        json["fichier"] = file
        encode(frame.capturedImage, width: cfg.largeur_photo_px, scale: imageScale(frame.camera, cfg.largeur_photo_px),
               json: json) { [weak self] json, jpeg in
            guard let self = self else { return }
            self.photos.append((json, jpeg))
            if self.photos.count > max(1, self.cfg.photos_en_attente_max) { self.photos.removeFirst() }
            self.pendingPhotos = self.photos.count
            self.pump()
        }
    }

    /// Cubes du lieu dont l'état a changé depuis le dernier envoi.
    func voxels(_ venue: VenueCoverage, now: TimeInterval) {
        guard now - lastVoxelTime >= cfg.voxels_toutes_les_s else { return }
        lastVoxelTime = now
        voxelSize = Double(venue.rules.voxel)
        for (k, v) in venue.voxels where venue.isValid(v) {
            let code = Self.stateCode(venue.state(v)) * 1000 + Int(venue.risks(v).rawValue)
            if sentStates[k] == code { continue }
            sentStates[k] = code
            let p = venue.center(k)
            pendingVoxels[k] = [Self.mm(p.x), Self.mm(p.y), Self.mm(p.z), Double(code / 1000), Double(code % 1000)]
        }
        // cubes disparus (annulation, nouveau repère)
        if sentStates.count > venue.voxels.count {
            for k in sentStates.keys where venue.voxels[k].map({ !venue.isValid($0) }) ?? true {
                sentStates[k] = nil
                let p = venue.center(k)
                pendingVoxels[k] = [Self.mm(p.x), Self.mm(p.y), Self.mm(p.z), -1, 0]
            }
        }
    }

    /// Nouveau repère AR : l'ordinateur range la suite à part.
    func resetVoxels() {
        sentStates.removeAll()
        pendingVoxels.removeAll()
    }

    // MARK: Envoi

    private func pump() {
        guard !busy else { return }
        var item: (json: [String: Any], jpeg: Data?)
        if !photos.isEmpty {
            item = photos.removeFirst()
            pendingPhotos = photos.count
        } else if let l = nextLive {
            item = l
            nextLive = nil
        } else if !pendingVoxels.isEmpty {
            item = (["type": "voxels"], nil)
        } else {
            return
        }
        item.json["capture"] = captureName
        item.json["session"] = sessionID
        var carried: [SIMD3<Int32>: [Double]] = [:]
        if !pendingVoxels.isEmpty {
            carried = pendingVoxels
            pendingVoxels.removeAll()
            item.json["voxel_m"] = voxelSize
            item.json["voxels"] = carried.values.map { $0 }
        }
        guard let body = Self.packet(item.json, jpeg: item.jpeg) else { return }
        var req = URLRequest(url: endpoint)
        req.httpMethod = "POST"
        req.setValue("application/octet-stream", forHTTPHeaderField: "Content-Type")
        req.setValue(code, forHTTPHeaderField: "X-VC-Code")
        busy = true
        let t0 = Date()
        let kind = item.json["type"] as? String ?? ""
        let retry = kind == "photo" ? item : nil
        http.uploadTask(with: req, from: body) { [weak self] data, response, error in
            DispatchQueue.main.async {
                guard let self = self else { return }
                self.busy = false
                let code = (response as? HTTPURLResponse)?.statusCode ?? 0
                if error == nil, code == 200 {
                    self.failures = 0
                    self.lastSuccess = Date()
                    let ms = Int(Date().timeIntervalSince(t0) * 1000)
                    self.latencyMs = ms
                    if kind == "photo" { self.sentPhotos += 1 } else if kind == "image" { self.sentImages += 1 }
                    let reply = data.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
                    // l'ordinateur ne connaît pas cette session (redémarré) : tout renvoyer
                    if reply?["tout_renvoyer"] as? Bool == true { self.sentStates.removeAll() }
                    self.setStatus(ms > 3000 ? .slow : .ok,
                                   ms > 3000 ? "Aperçu lent (\(ms / 1000) s)" : "Aperçu en direct")
                } else {
                    self.failures += 1
                    // les cubes non reçus repartiront avec le prochain envoi
                    for (k, v) in carried where self.pendingVoxels[k] == nil { self.pendingVoxels[k] = v }
                    if let r = retry, self.photos.count < self.cfg.photos_en_attente_max {
                        self.photos.insert(r, at: 0)
                        self.pendingPhotos = self.photos.count
                    }
                    let why: String
                    if code == 401 { why = "code refusé par l'ordinateur" }
                    else if code != 0 { why = "erreur \(code)" }
                    else { why = (error as NSError?)?.localizedDescription ?? "pas de réponse" }
                    self.setStatus(.error, "Aperçu coupé : \(why)")
                }
                // après une erreur, on laisse passer un peu de temps avant de réessayer
                let delay = self.failures == 0 ? 0 : min(5.0, 0.5 * Double(self.failures))
                DispatchQueue.main.asyncAfter(deadline: .now() + delay) { [weak self] in self?.pump() }
            }
        }.resume()
    }

    private func setStatus(_ s: Status, _ text: String) {
        if status != s { status = s }
        if statusText != text { statusText = text }
    }

    // MARK: Utilitaires

    private func header(kind: String, camera: ARCamera, timestamp: TimeInterval, pass: CapturePass,
                        arFrame: Int, zone: Int) -> [String: Any] {
        let t = camera.transform
        let k = camera.intrinsics
        return [
            "type": kind,
            "t": timestamp,
            "passe": pass.rawValue,
            "repere": arFrame,
            "zone": zone,
            // caméra -> monde, lignes ; convention ARKit (x droite, y haut, -z vers l'avant)
            "pose": (0..<4).map { r in (0..<4).map { c in Double(t[c][r]) } },
            // intrinsèques à la résolution du capteur ; « echelle » les ramène à l'image envoyée
            "K": [Double(k[0][0]), Double(k[1][1]), Double(k[2][0]), Double(k[2][1])],
            "taille_capteur": [Int(camera.imageResolution.width), Int(camera.imageResolution.height)],
        ]
    }

    private func imageScale(_ camera: ARCamera, _ width: Int) -> CGFloat {
        min(1, CGFloat(width) / max(1, camera.imageResolution.width))
    }

    /// JPEG allégé, calculé hors du fil principal ; le tampon de l'image n'est gardé qu'une fois.
    private func encode(_ buffer: CVPixelBuffer, width: Int, scale: CGFloat, json: [String: Any],
                        done: @escaping ([String: Any], Data?) -> Void) {
        let quality = cfg.qualite_jpeg
        work.async { [ci] in
            let img = CIImage(cvPixelBuffer: buffer).transformed(by: CGAffineTransform(scaleX: scale, y: scale))
            let space = CGColorSpace(name: CGColorSpace.sRGB) ?? CGColorSpaceCreateDeviceRGB()
            let key = CIImageRepresentationOption(rawValue: kCGImageDestinationLossyCompressionQuality as String)
            let opts: [CIImageRepresentationOption: Any] = [key: quality]
            let jpeg = ci.jpegRepresentation(of: img, colorSpace: space, options: opts)
            var j = json
            j["echelle"] = Double(scale)
            j["taille"] = [Int((img.extent.width).rounded()), Int((img.extent.height).rounded())]
            DispatchQueue.main.async { done(j, jpeg) }
        }
    }

    static func packet(_ json: [String: Any], jpeg: Data?) -> Data? {
        guard let j = try? JSONSerialization.data(withJSONObject: json) else { return nil }
        var out = Data("VCD1".utf8)
        var n = UInt32(j.count).bigEndian
        out.append(Data(bytes: &n, count: 4))
        out.append(j)
        if let jpeg = jpeg { out.append(jpeg) }
        return out
    }

    static func mm(_ v: Float) -> Double { (Double(v) * 1000).rounded() / 1000 }

    static func sample(_ pts: [SIMD3<Float>], _ maxCount: Int) -> [SIMD3<Float>] {
        guard maxCount > 0 else { return [] }
        guard pts.count > maxCount else { return pts }
        let step = Double(pts.count) / Double(maxCount)
        return (0..<maxCount).map { pts[Int(Double($0) * step)] }
    }

    static func flatten(_ pts: [SIMD3<Float>]) -> [Double] {
        var out: [Double] = []
        out.reserveCapacity(pts.count * 3)
        for p in pts { out.append(mm(p.x)); out.append(mm(p.y)); out.append(mm(p.z)) }
        return out
    }

    static func lidarPoints(_ d: DepthView, max maxCount: Int) -> [SIMD3<Float>] {
        guard maxCount > 0 else { return [] }
        let step = Swift.max(2, Int((Double(d.width * d.height) / Double(maxCount)).squareRoot().rounded(.up)))
        var pts: [SIMD3<Float>] = []
        var v = step / 2
        while v < d.height {
            var u = step / 2
            while u < d.width {
                let z = d.values[v * d.width + u]
                if z.isFinite, z > 0.2, z < 5 {
                    let pc = SIMD4<Float>((Float(u) - d.cx) / d.fx * z, -(Float(v) - d.cy) / d.fy * z, -z, 1)
                    let w = d.transform * pc
                    pts.append(SIMD3(w.x, w.y, w.z))
                }
                u += step
            }
            v += step
        }
        return pts
    }

    /// 0 hors, 1 sombre, 2 à compléter, 3 couvert, 4 masqué, 5 uni (mêmes noms que venue_voxels).
    static func stateCode(_ s: CellState) -> Int {
        switch s {
        case .hors: return 0
        case .sombre: return 1
        case .faible: return 2
        case .ok: return 3
        case .masque: return 4
        case .lisse: return 5
        }
    }
}
