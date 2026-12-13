import ARKit
import CoreImage
import Foundation
import ImageIO
import UIKit

/// Aperçu en direct sur un ordinateur (app ≥ 0.12.0), facultatif.
///
/// L'iPhone continue d'enregistrer toute la capture en pleine qualité, exactement comme sans
/// aperçu. En plus, il envoie à l'application bureau (« Aperçu en direct ») :
/// - environ une image allégée par seconde, avec sa pose ARKit et ses points (suivis, LiDAR) ;
/// - une vignette de chaque photo prise ;
/// - les cubes du lieu dont l'état de couverture a changé.
/// Une seule requête à la fois : si le réseau (4G, Tailscale) ne suit pas, les images de
/// l'aperçu sont sautées. Une coupure ne gêne jamais la capture.
///
/// Fidélité de l'aperçu (app ≥ 0.15.0) : la couverture montrée sur l'ordinateur est celle que
/// l'iPhone calcule avec TOUTES les photos enregistrées en pleine qualité (celles de l'export),
/// jamais avec ce que le réseau a laissé passer. Chaque photo part d'abord en « fiche » (nom,
/// pose : quelques centaines d'octets) qui n'est jamais abandonnée ; la vignette, elle, peut
/// être sautée (elle ne sert qu'à colorer). Chaque envoi porte le bilan de l'iPhone (photos
/// enregistrées, cubes par état) : si l'ordinateur ne trouve pas le même, il demande de tout
/// renvoyer. Les images d'aperçu (1 par seconde) ne comptent jamais comme des vues.
///
/// Chaque envoi est chiffré et signé avec la clé de l'ordinateur appairé (LivePairing,
/// AES-256-GCM), compteur et heure inclus contre le rejeu ; la réponse aussi.
/// En clair dans le paquet chiffré : « VCD1 », longueur du JSON (UInt32 gros-boutiste), JSON, JPEG.
final class LiveLink: ObservableObject {
    static let defaultsEnabled = "apercu_direct_actif"
    static let defaultsAddress = "apercu_direct_adresse"

    enum Status { case connecting, ok, slow, error }

    @Published var status: Status = .connecting
    @Published var statusText = "Aperçu : connexion…"
    @Published var sentImages = 0
    @Published var sentPhotos = 0
    @Published var pendingPhotos = 0
    /// L'ordinateur a vérifié qu'il montre la même couverture que l'iPhone.
    @Published var inSync = false
    @Published var latencyMs: Int?

    private(set) var endpoint: URL
    private let endpoints: [URL]
    private var endpointIndex = 0
    private let pairing: LivePairing
    private var counter = 0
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
    /// Fiches de toutes les photos enregistrées (renvoyées en entier si l'ordinateur le demande),
    /// fiches et annulations pas encore reçues par l'ordinateur.
    private var photoCards: [[String: Any]] = []
    private var pendingCards: [[String: Any]] = []
    private var pendingRemoved: [String] = []
    private var cardsComplete = false
    private var voxelsComplete = false
    private var photosTotal = 0
    private var lastImageTime: TimeInterval = 0
    private var lastVoxelTime: TimeInterval = 0
    private var sentStates: [SIMD3<Int32>: Int] = [:]
    private var pendingVoxels: [SIMD3<Int32>: [Double]] = [:]
    private var voxelSize: Double = 0
    private var lastSuccess = Date.distantPast
    private var failures = 0

    /// Lien prêt si l'aperçu est activé et l'iPhone appairé à un ordinateur (QR code).
    /// Adresses : celle saisie (facultative), sinon celles du QR code, essayées tour à tour.
    static func make(settings: CaptureSettings, captureName: String) -> LiveLink? {
        let cfg = settings.apercu_direct
        let d = UserDefaults.standard
        let enabled = d.object(forKey: defaultsEnabled) as? Bool ?? cfg.actif
        guard enabled, let pairing = LivePairingStore.shared.pairing else { return nil }
        let typed = (d.string(forKey: defaultsAddress) ?? "").trimmingCharacters(in: .whitespaces)
        var raw = [typed, cfg.adresse].filter { !$0.isEmpty }
        // en 4G, seuls le tunnel (https://….trycloudflare.com) et Tailscale (100.x) passent : d'abord
        raw += pairing.addresses.enumerated().sorted { (rank($0.element), $0.offset) < (rank($1.element), $1.offset) }
            .map(\.element)
        var urls: [URL] = []
        for a in raw {
            if let u = endpointURL(a, port: pairing.port), !urls.contains(u) { urls.append(u) }
        }
        guard !urls.isEmpty else { return nil }
        return LiveLink(endpoints: urls, pairing: pairing, cfg: cfg, captureName: captureName)
    }

    static func rank(_ a: String) -> Int {
        if a.lowercased().hasPrefix("https://") { return 0 }
        return isTailscale(a) ? 1 : 2
    }

    static func isTailscale(_ a: String) -> Bool {
        let p = a.split(separator: ".").compactMap { Int($0) }
        return p.count == 4 && p[0] == 100 && (64...127).contains(p[1])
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

    private init(endpoints: [URL], pairing: LivePairing, cfg: CaptureSettings.ApercuDirect, captureName: String) {
        self.endpoints = endpoints
        self.endpoint = endpoints[0]
        self.pairing = pairing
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
        // fiche : jamais abandonnée, elle suffit pour compter la photo et la placer
        var card: [String: Any] = ["fichier": file, "passe": pass.rawValue, "repere": arFrame, "t": frame.timestamp]
        card["pose"] = json["pose"]
        photoCards.append(card)
        pendingCards.append(card)
        encode(frame.capturedImage, width: cfg.largeur_photo_px, scale: imageScale(frame.camera, cfg.largeur_photo_px),
               json: json) { [weak self] json, jpeg in
            guard let self = self else { return }
            self.photos.append((json, jpeg))
            if self.photos.count > max(1, self.cfg.photos_en_attente_max) { self.photos.removeFirst() }
            self.pendingPhotos = self.photos.count
            self.pump()
        }
    }

    /// Photo annulée sur l'iPhone : l'ordinateur la retire aussi.
    func photoRemoved(_ file: String) {
        photoCards.removeAll { $0["fichier"] as? String == file }
        pendingCards.removeAll { $0["fichier"] as? String == file }
        photos.removeAll { $0.json["fichier"] as? String == file }
        pendingPhotos = photos.count
        pendingRemoved.append(file)
        pump()
    }

    /// Cubes du lieu dont l'état a changé depuis le dernier envoi.
    /// photosTotal : photos enregistrées dans la capture (bilan comparé par l'ordinateur).
    func voxels(_ venue: VenueCoverage, now: TimeInterval, photosTotal: Int) {
        self.photosTotal = photosTotal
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
        // un changement attend même quand aucune image ne part (relocalisation, annulation)
        pump()
    }

    /// Bilan de ce que l'ordinateur doit avoir une fois le paquet en cours reçu : cubes par état
    /// (codes 0-5, d'après les états déjà mis en partance) et photos enregistrées.
    private func summary() -> [String: Any] {
        var n = [Int](repeating: 0, count: 6)
        for code in sentStates.values {
            let st = code / 1000
            if st >= 0 && st < n.count { n[st] += 1 }
        }
        // photos : celles dont la fiche est partie (comparées) ; photos_capture : toute la capture,
        // reprise comprise (affichée)
        return ["photos": photoCards.count, "photos_capture": photosTotal, "etats": n]
    }

    /// L'ordinateur ne montre pas la même chose (redémarré, réponse perdue) : tout renvoyer.
    private func resendAll() {
        sentStates.removeAll()
        pendingVoxels.removeAll()
        voxelsComplete = true
        pendingCards = photoCards
        cardsComplete = true
        lastVoxelTime = 0
    }

    /// Nouveau repère AR : l'ordinateur range la suite à part.
    func resetVoxels() {
        sentStates.removeAll()
        pendingVoxels.removeAll()
        voxelsComplete = true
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
        } else if !pendingVoxels.isEmpty || !pendingCards.isEmpty || !pendingRemoved.isEmpty
                    || (voxelsComplete && !sentStates.isEmpty) {
            item = (["type": "voxels"], nil)
        } else {
            return
        }
        // une vignette renvoyée après un échec ne garde rien de son premier envoi
        for k in ["voxels", "voxels_complet", "voxel_m", "photos_meta", "photos_complet", "photos_retirees", "bilan"] {
            item.json[k] = nil
        }
        item.json["capture"] = captureName
        item.json["session"] = sessionID
        counter += 1
        item.json["compteur"] = counter
        item.json["heure"] = Date().timeIntervalSince1970
        var carried: [SIMD3<Int32>: [Double]] = [:]
        let carriedComplete = voxelsComplete
        if !pendingVoxels.isEmpty || voxelsComplete {
            carried = pendingVoxels
            pendingVoxels.removeAll()
            item.json["voxel_m"] = voxelSize
            item.json["voxels"] = carried.values.map { $0 }
            // envoi complet : seulement si tous les états ont déjà été recalculés
            if voxelsComplete && !sentStates.isEmpty {
                item.json["voxels_complet"] = true
                voxelsComplete = false
            }
        }
        // fiches des photos et annulations : dans chaque envoi, petites, jamais abandonnées
        let cards = pendingCards, removed = pendingRemoved, cardsAll = cardsComplete
        pendingCards.removeAll()
        pendingRemoved.removeAll()
        cardsComplete = false
        if !cards.isEmpty || cardsAll { item.json["photos_meta"] = cards }
        if cardsAll { item.json["photos_complet"] = true }
        if !removed.isEmpty { item.json["photos_retirees"] = removed }
        // bilan seulement quand l'ordinateur aura tout l'état (pas au milieu d'un renvoi complet)
        if !voxelsComplete { item.json["bilan"] = summary() }
        let sentComplete = item.json["voxels_complet"] != nil
        let hasSummary = item.json["bilan"] != nil
        guard let plain = Self.packet(item.json, jpeg: item.jpeg), let body = pairing.seal(plain) else {
            for (k, v) in carried where pendingVoxels[k] == nil { pendingVoxels[k] = v }
            if carriedComplete && sentComplete { voxelsComplete = true }
            pendingCards = cards + pendingCards
            if cardsAll { cardsComplete = true }
            pendingRemoved = removed + pendingRemoved
            return
        }
        var req = URLRequest(url: endpoint)
        req.httpMethod = "POST"
        req.setValue("application/octet-stream", forHTTPHeaderField: "Content-Type")
        busy = true
        let t0 = Date()
        let kind = item.json["type"] as? String ?? ""
        let retry = kind == "photo" ? item : nil
        http.uploadTask(with: req, from: body) { [weak self] data, response, error in
            DispatchQueue.main.async {
                guard let self = self else { return }
                self.busy = false
                let code = (response as? HTTPURLResponse)?.statusCode ?? 0
                // réponse chiffrée avec la même clé : sinon ce n'est pas notre ordinateur
                let reply = data.flatMap { self.pairing.unseal($0) }
                    .flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
                if error == nil, code == 200, let reply = reply {
                    self.failures = 0
                    self.lastSuccess = Date()
                    let ms = Int(Date().timeIntervalSince(t0) * 1000)
                    self.latencyMs = ms
                    if kind == "photo" { self.sentPhotos += 1 } else if kind == "image" { self.sentImages += 1 }
                    // l'ordinateur ne connaît pas cette session (redémarré) ou ne montre pas le même
                    // bilan que l'iPhone : tout renvoyer
                    if reply["tout_renvoyer"] as? Bool == true {
                        self.resendAll()
                        self.inSync = false
                    } else if hasSummary {
                        self.inSync = true
                    }
                    self.setStatus(ms > 3000 ? .slow : .ok,
                                   ms > 3000 ? "Aperçu lent (\(ms / 1000) s)" : "Aperçu en direct")
                } else {
                    self.failures += 1
                    // les cubes non reçus repartiront avec le prochain envoi
                    for (k, v) in carried where self.pendingVoxels[k] == nil { self.pendingVoxels[k] = v }
                    if carriedComplete && sentComplete { self.voxelsComplete = true }
                    let later = Set(self.pendingCards.compactMap { $0["fichier"] as? String })
                    self.pendingCards = cards.filter { c in
                        let f = c["fichier"] as? String ?? ""
                        return self.photoCards.contains { $0["fichier"] as? String == f } && !later.contains(f)
                    } + self.pendingCards
                    if cardsAll { self.cardsComplete = true }
                    self.pendingRemoved = removed + self.pendingRemoved
                    if let r = retry, self.photos.count < self.cfg.photos_en_attente_max {
                        self.photos.insert(r, at: 0)
                        self.pendingPhotos = self.photos.count
                    }
                    let why: String
                    if code == 401 { why = "clé refusée (appairer de nouveau avec le QR code)" }
                    else if code == 200 { why = "réponse d'un autre ordinateur" }
                    else if code != 0 { why = "erreur \(code)" }
                    else {
                        why = (self.endpoint.host ?? "").hasSuffix("trycloudflare.com")
                            ? "tunnel injoignable (ordinateur arrêté ou relancé ? rescanner son QR code)"
                            : (error as NSError?)?.localizedDescription ?? "pas de réponse"
                        // ordinateur injoignable à cette adresse : essayer la suivante du QR code
                        if self.endpoints.count > 1, self.failures % 2 == 0 {
                            self.endpointIndex = (self.endpointIndex + 1) % self.endpoints.count
                            self.endpoint = self.endpoints[self.endpointIndex]
                        }
                    }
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
