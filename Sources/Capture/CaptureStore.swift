import ARKit
import CoreImage
import Foundation
import UIKit

/// Une photo enregistrée, telle qu'écrite dans capture.json.
struct PhotoRecord: Codable {
    var file: String
    var role: String
    var pass: String
    var surface: String?
    /// Gravité dans le repère caméra COLMAP (x droite, y bas, z avant), comme vcap l'attend.
    var gravity_cam: [Double]
    /// Pose ARKit caméra -> monde, 4 × 4, lignes. Monde ARKit : Y vers le haut, mètres.
    var ar_transform: [[Double]]
    /// fx, fy, cx, cy en pixels, à la résolution de la photo.
    var intrinsics: [Double]
    var size: [Int]
    var sharpness: Double
    var clipped_pct: Double
    var tracking: String
    var timestamp: Double
    var depth: String?
    var depth_size: [Int]?
    /// Confiance ARKit de chaque pixel de profondeur (u8 : 0 faible, 1 moyenne, 2 haute).
    var depth_confidence: String? = nil
    /// Pose ARKit de la trame qui a fourni la profondeur (elle précède la photo de quelques ms).
    var depth_ar_transform: [[Double]]? = nil
    /// Zone du lieu (format 2) et repère AR de la pose (change si le suivi a été redémarré).
    var zone: Int?
    var ar_frame: Int?
    /// Distance de la surface visée au centre de l'image (m), si l'AR la connaît.
    var aim_m: Double?
    /// Masque des personnes (PNG, orientation du capteur, 255 = personne) et part de l'image couverte.
    var people_mask: String?
    var people_pct: Double?
    /// Passe « Tour d'objet » : nom de l'objet et centre visé (repère AR de la photo).
    var object: String? = nil
    var object_center: [Double]? = nil
}

/// Lieu où l'on capture : un dossier par capture dans Documents/Captures.
final class CaptureLibrary: ObservableObject {
    static var documentsURL: URL {
        FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
    }

    static var capturesURL: URL { documentsURL.appendingPathComponent("Captures", isDirectory: true) }

    @Published private(set) var captures: [URL] = []
    let settings: CaptureSettings
    let settingsSources: [String]

    init() {
        CaptureSettings.writeOverrideTemplateIfMissing()
        (settings, settingsSources) = CaptureSettings.load()
        try? FileManager.default.createDirectory(at: Self.capturesURL, withIntermediateDirectories: true)
        refresh()
    }

    func refresh() {
        let urls = (try? FileManager.default.contentsOfDirectory(
            at: Self.capturesURL, includingPropertiesForKeys: [.creationDateKey],
            options: [.skipsHiddenFiles])) ?? []
        captures = urls.filter { $0.hasDirectoryPath }.sorted { $0.lastPathComponent > $1.lastPathComponent }
    }

    /// kind nil : choix automatique (lieu complexe par défaut, salle si la préparation le montre).
    func newCapture(name: String, lidar: Bool, kind: VenueKind?) -> CaptureStore {
        let store = CaptureStore(venue: name, lidar: lidar, settings: settings, sources: settingsSources,
                                 kind: kind ?? .complexe)
        if kind == nil {
            store.kindAuto = true
            store.kindLocked = false
        }
        refresh()
        return store
    }

    /// Rouvre une capture enregistrée pour la compléter.
    func resume(_ folder: URL) -> CaptureStore? {
        CaptureStore(resume: folder, settings: settings, sources: settingsSources)
    }
}

/// Une capture en cours : photos, métadonnées, écriture de capture.json au fil de l'eau.
final class CaptureStore: ObservableObject {
    let venue: String
    let lidar: Bool
    let folder: URL
    let imagesURL: URL
    let settings: CaptureSettings
    let sources: [String]
    let created: Date
    let resumed: Bool
    /// Type de lieu (app ≥ 0.8.0) : salle « boîte » ou lieu complexe (arène, Zénith).
    @Published var venueKind: VenueKind
    /// Type choisi par l'app (par défaut) plutôt qu'à la main ; figé une fois décidé.
    var kindAuto = false
    var kindLocked = true
    /// Raison du choix automatique, écrite dans capture.json.
    var kindReason: String?
    /// Lieu complexe : centre du terrain (x, z), azimut du bloc 1, repère AR, posé à la main ou non.
    var layoutCenter: (center: SIMD2<Float>, originAz: Float, frame: Int, manual: Bool)?
    /// Lieu complexe : zones et coursives, écrites dans capture.json (information).
    var layoutInfo: [String: Any]?

    @Published private(set) var photos: [PhotoRecord] = []
    @Published var zones: [CaptureZone] = [CaptureZone(id: 0, name: "Salle")]
    @Published var zone = 0
    /// Portes et escaliers entre pièces (≥ 0.11.0).
    @Published var passages: [Passage] = []
    /// Endroits cachés derrière un obstacle (app ≥ 0.17.0) : à photographier, faits, inaccessibles.
    @Published var obstacles: [ObstacleZone] = []
    /// Repère AR courant : il change quand le suivi est redémarré sans relocalisation.
    @Published var arFrame = 0
    /// Plans détectés par ARKit (« repère:identifiant » -> description), exportés dans capture.json
    /// (plans_ar) : le traitement s'en sert pour compléter les murs unis (marqués devinés).
    var arPlanes: [String: [String: Any]] = [:]
    @Published var points: [RigPoint] = []
    var room: RoomModel?
    /// Résumé de la couverture 3D du lieu, écrit dans capture.json (information).
    var venueCoverage: [String: Any]?
    /// Mires repérées par l'iPhone, dérive du suivi (app ≥ 0.9.0), pour capture.json.
    var miresInfo: [String: Any]?
    /// Repère AR dans lequel le mur LED a été désigné.
    var roomFrame: Int?
    /// Mur LED relu d'une capture reprise (repère AR roomFrame).
    var savedRoom: (point: SIMD3<Float>, normal: SIMD3<Float>, floorY: Float?, anchor: UUID?)?
    private var nextIndex = 0

    private let ioQueue = DispatchQueue(label: "capture.io")
    private let ciContext = CIContext(options: [.useSoftwareRenderer: false])

    init(venue: String, lidar: Bool, settings: CaptureSettings, sources: [String], kind: VenueKind = .salle) {
        self.venue = venue
        self.lidar = lidar
        self.venueKind = kind
        self.settings = settings
        self.sources = sources
        self.created = Date()
        self.resumed = false
        let f = DateFormatter()
        f.dateFormat = "yyyyMMdd-HHmm"
        let safe = venue.isEmpty ? "lieu" : venue
            .replacingOccurrences(of: "/", with: "-")
            .replacingOccurrences(of: ":", with: "-")
        folder = CaptureLibrary.capturesURL.appendingPathComponent("\(safe)_\(f.string(from: Date()))", isDirectory: true)
        imagesURL = folder.appendingPathComponent("images", isDirectory: true)
        try? FileManager.default.createDirectory(at: imagesURL, withIntermediateDirectories: true)
    }

    /// Reprise : relit capture.json (format 1 ou 2).
    init?(resume folder: URL, settings: CaptureSettings, sources: [String]) {
        guard let data = try? Data(contentsOf: folder.appendingPathComponent("capture.json")),
              let dict = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return nil }
        self.folder = folder
        self.imagesURL = folder.appendingPathComponent("images", isDirectory: true)
        self.settings = settings
        self.sources = sources
        self.resumed = true
        venue = dict["venue"] as? String ?? folder.lastPathComponent
        lidar = dict["lidar"] as? Bool ?? false
        let lieu = dict["lieu"] as? [String: Any]
        venueKind = (lieu?["type"] as? String).flatMap { VenueKind(rawValue: $0) } ?? .salle
        kindAuto = (lieu?["type_choix"] as? String) == "auto"
        kindReason = lieu?["type_raison"] as? String
        if let c = lieu?["centre_ar"] as? [Double], c.count == 2 {
            layoutCenter = (SIMD2(Float(c[0]), Float(c[1])), Float(lieu?["bloc1_azimut_rad"] as? Double ?? 0),
                            lieu?["ar_frame"] as? Int ?? 0, lieu?["centre_manuel"] as? Bool ?? false)
        }
        created = (dict["created"] as? String).flatMap { ISO8601DateFormatter().date(from: $0) } ?? Date()
        let dec = JSONDecoder()
        func decode<T: Decodable>(_ type: T.Type, _ obj: Any?) -> T? {
            guard let obj = obj, let d = try? JSONSerialization.data(withJSONObject: obj) else { return nil }
            return try? dec.decode(type, from: d)
        }
        photos = decode([PhotoRecord].self, dict["images"]) ?? []
        if let z = decode([CaptureZone].self, dict["zones"]), !z.isEmpty { zones = z }
        points = decode([RigPoint].self, dict["points"]) ?? []
        passages = decode([Passage].self, dict["passages"]) ?? []
        obstacles = decode([ObstacleZone].self, dict["obstacles"]) ?? []
        for pl in dict["plans_ar"] as? [[String: Any]] ?? [] {
            if let f = pl["ar_frame"] as? Int, let id = pl["id"] as? String { arPlanes["\(f):\(id)"] = pl }
        }
        zone = dict["current_zone"] as? Int ?? photos.last?.zone ?? 0
        arFrame = dict["current_ar_frame"] as? Int ?? photos.last?.ar_frame ?? 0
        if let r = dict["room_ar"] as? [String: Any], let p = r["led_point_ar"] as? [Double],
           let n = r["led_normal_ar"] as? [Double], p.count == 3, n.count == 3 {
            savedRoom = (SIMD3(Float(p[0]), Float(p[1]), Float(p[2])), SIMD3(Float(n[0]), Float(n[1]), Float(n[2])),
                         (r["floor_y_ar"] as? Double).map { Float($0) },
                         (r["led_anchor"] as? String).flatMap { UUID(uuidString: $0) })
            roomFrame = r["ar_frame"] as? Int ?? 0
        }
        nextIndex = (photos.compactMap { Int($0.file.prefix(4)) }.max() ?? -1) + 1
        try? FileManager.default.createDirectory(at: imagesURL, withIntermediateDirectories: true)
    }

    // MARK: Zones et repères AR

    func addZone(_ name: String, kind: ZoneKind = .zone) -> CaptureZone {
        let z = CaptureZone(id: (zones.map(\.id).max() ?? -1) + 1, name: name, kind: kind)
        zones.append(z)
        return z
    }

    var zoneName: String { zones.first { $0.id == zone }?.name ?? "Zone \(zone)" }

    /// Nouveau repère AR (suivi redémarré sans relocalisation).
    func newARFrame() {
        arFrame = max(arFrame, photos.compactMap(\.ar_frame).max() ?? 0) + 1
        writeJSON()
    }

    func worldMapURL(_ frame: Int) -> URL { folder.appendingPathComponent("carte_ar_\(frame).arworldmap") }

    func saveWorldMap(_ map: ARWorldMap, frame: Int) {
        ioQueue.async { [weak self] in
            guard let self = self,
                  let data = try? NSKeyedArchiver.archivedData(withRootObject: map, requiringSecureCoding: true)
            else { return }
            try? data.write(to: self.worldMapURL(frame), options: .atomic)
        }
    }

    func loadWorldMap(_ frame: Int) -> ARWorldMap? {
        guard let data = try? Data(contentsOf: worldMapURL(frame)) else { return nil }
        return try? NSKeyedUnarchiver.unarchivedObject(ofClass: ARWorldMap.self, from: data)
    }

    /// Photos prises dans un repère AR (pour reconstruire la couverture).
    func photos(inFrame f: Int) -> [PhotoRecord] { photos.filter { ($0.ar_frame ?? 0) == f } }

    // MARK: Points d'accroche

    func upsert(_ p: RigPoint) {
        if let i = points.firstIndex(where: { $0.id == p.id }) { points[i] = p } else { points.append(p) }
        writeJSON()
    }

    func removePoint(_ id: String) {
        points.removeAll { $0.id == id }
        writeJSON()
    }

    func nextPointName(_ kind: RigPoint.Kind) -> String {
        let prefix = kind.prefix
        var n = points.filter { $0.kind == kind }.count + 1
        while points.contains(where: { $0.name == "\(prefix)\(n)" }) { n += 1 }
        return "\(prefix)\(n)"
    }

    /// Nom du prochain objet de la passe « Tour d'objet ».
    func nextObjectName() -> String {
        let used = Set(photos.compactMap { $0.object })
        var i = used.count + 1
        while used.contains("Objet \(i)") { i += 1 }
        return "Objet \(i)"
    }

    func count(_ pass: CapturePass) -> Int { photos.filter { $0.pass == pass.rawValue }.count }

    func count(surface: SurfaceKey) -> Int {
        photos.filter { $0.pass == CapturePass.bandes.rawValue && $0.surface == surface.rawValue }.count
    }

    /// Enregistre une photo (JPEG + métadonnées). L'écriture se fait hors du fil principal.
    func save(frame: ARFrame, pass: CapturePass, surface: SurfaceKey?, quality: FrameQuality,
              depthFrame: ARFrame?, aim: Float? = nil, peopleMask: CVPixelBuffer? = nil,
              object: (String, SIMD3<Float>)? = nil, completion: @escaping (PhotoRecord) -> Void) {
        let index = nextIndex
        nextIndex += 1
        let name = String(format: "%04d_%@", index, pass.rawValue)
        let cam = frame.camera
        let t = cam.transform
        let k = cam.intrinsics
        let res = cam.imageResolution
        let rows: [[Double]] = (0..<4).map { r in (0..<4).map { c in Double(t[c][r]) } }
        // gravité : (0, -1, 0) monde -> caméra ARKit -> caméra COLMAP (y et z inversés)
        let rot = simd_float3x3(SIMD3(t.columns.0.x, t.columns.0.y, t.columns.0.z),
                                SIMD3(t.columns.1.x, t.columns.1.y, t.columns.1.z),
                                SIMD3(t.columns.2.x, t.columns.2.y, t.columns.2.z))
        let d = rot.transpose * SIMD3<Float>(0, -1, 0)
        let record = PhotoRecord(
            file: name + ".jpg", role: pass.role, pass: pass.rawValue,
            surface: surface?.rawValue ?? (pass == .entree ? SurfaceKey.mur_entree.rawValue : nil),
            gravity_cam: [Double(d.x), Double(-d.y), Double(-d.z)],
            ar_transform: rows,
            intrinsics: [Double(k[0][0]), Double(k[1][1]), Double(k[2][0]), Double(k[2][1])],
            size: [Int(res.width), Int(res.height)],
            sharpness: quality.sharpness, clipped_pct: quality.clippedPct,
            tracking: Self.trackingName(cam.trackingState),
            timestamp: frame.timestamp, depth: nil, depth_size: nil, zone: zone, ar_frame: arFrame,
            aim_m: aim.map { Double($0) },
            object: object?.0, object_center: object.map { o in [o.1.x, o.1.y, o.1.z].map { Double($0) } })

        let pixelBuffer = frame.capturedImage
        let saveDepth = lidar && settings.lidar.enregistrer_profondeur
        let depthMap = saveDepth ? depthFrame?.sceneDepth?.depthMap : nil
        let confMap = saveDepth ? depthFrame?.sceneDepth?.confidenceMap : nil
        let depthPose: [[Double]]? = depthFrame.map { df in
            let dt = df.camera.transform
            return (0..<4).map { r in (0..<4).map { c in Double(dt[c][r]) } }
        }
        let jpegQuality = settings.qualite.qualite_jpeg
        ioQueue.async { [weak self] in
            guard let self = self else { return }
            var rec = record
            let image = CIImage(cvPixelBuffer: pixelBuffer)
            let cs = CGColorSpace(name: CGColorSpace.sRGB)!
            let opts = [CIImageRepresentationOption(rawValue: kCGImageDestinationLossyCompressionQuality as String): jpegQuality]
            if let jpeg = self.ciContext.jpegRepresentation(of: image, colorSpace: cs, options: opts) {
                try? jpeg.write(to: self.imagesURL.appendingPathComponent(rec.file))
            }
            if let mask = peopleMask, let (png, pct) = Self.maskPNG(mask), pct > 0 {
                let mn = name + "_personnes.png"
                try? png.write(to: self.imagesURL.appendingPathComponent(mn))
                rec.people_mask = mn
                rec.people_pct = pct
            } else if peopleMask != nil {
                rec.people_pct = 0
            }
            if let depth = depthMap, let (data, w, h) = Self.float32Data(depth) {
                let dn = name + "_depth.f32"
                try? data.write(to: self.imagesURL.appendingPathComponent(dn))
                rec.depth = dn
                rec.depth_size = [w, h]
                rec.depth_ar_transform = depthPose
                if let conf = confMap, let (cdata, cw, ch) = Self.uint8Data(conf), cw == w, ch == h {
                    let cn = name + "_conf.u8"
                    try? cdata.write(to: self.imagesURL.appendingPathComponent(cn))
                    rec.depth_confidence = cn
                }
            }
            DispatchQueue.main.async {
                self.photos.append(rec)
                self.writeJSON()
                completion(rec)
            }
        }
    }

    /// Supprime la dernière photo (bouton « Annuler »), et la visée qui l'utilisait.
    @discardableResult
    func removeLast() -> PhotoRecord? {
        guard let last = photos.popLast() else { return nil }
        for i in points.indices {
            for e in points[i].ends.indices {
                points[i].ends[e].sightings.removeAll { $0.photo == last.file }
            }
        }
        try? FileManager.default.removeItem(at: imagesURL.appendingPathComponent(last.file))
        if let d = last.depth { try? FileManager.default.removeItem(at: imagesURL.appendingPathComponent(d)) }
        if let m = last.people_mask { try? FileManager.default.removeItem(at: imagesURL.appendingPathComponent(m)) }
        writeJSON()
        return last
    }

    func writeJSON() {
        let s = settings.mires
        var roomDict: [String: Any] = [:]
        if let r = room, r.isDefined {
            roomDict = ["led_point_ar": [r.ledPoint.x, r.ledPoint.y, r.ledPoint.z].map { Double($0) },
                        "led_normal_ar": [r.ledNormal.x, r.ledNormal.y, r.ledNormal.z].map { Double($0) }]
            if let fy = r.floorY { roomDict["floor_y_ar"] = Double(fy) }
            roomDict["ar_frame"] = roomFrame ?? 0
            if let a = r.ledAnchorID { roomDict["led_anchor"] = a.uuidString }
        } else if let sr = savedRoom {
            roomDict = ["led_point_ar": [sr.point.x, sr.point.y, sr.point.z].map { Double($0) },
                        "led_normal_ar": [sr.normal.x, sr.normal.y, sr.normal.z].map { Double($0) },
                        "ar_frame": roomFrame ?? 0]
            if let fy = sr.floorY { roomDict["floor_y_ar"] = Double(fy) }
            if let a = sr.anchor { roomDict["led_anchor"] = a.uuidString }
        }
        func json<T: Encodable>(_ v: T) -> Any? {
            guard let d = try? JSONEncoder().encode(v) else { return nil }
            return try? JSONSerialization.jsonObject(with: d)
        }
        let images: [[String: Any]] = photos.compactMap {
            guard let data = try? JSONEncoder().encode($0) else { return nil }
            return (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
        }
        let dict: [String: Any] = [
            "format": "vcap-capture",
            "version": AppVersion.captureFormat,
            "app": "\(AppVersion.name) \(AppVersion.app)",
            "device": UIDevice.current.model + " " + UIDevice.current.systemVersion,
            "mode": "application",
            "venue": venue,
            "created": ISO8601DateFormatter().string(from: created),
            "lidar": lidar,
            "led_wall": "mur_fond",
            "world": "ARKit, Y vers le haut, mètres ; images dans l'orientation du capteur",
            "room_ar": roomDict,
            "scale": ["charuco": ["squares": s.carres, "square_m": s.carre_m, "marker_m": s.marqueur_m,
                                  "dictionary": s.dictionnaire, "boards": s.mires]],
            "settings": settings.asDictionary(),
            "settings_sources": sources,
            "images": images,
            "zones": json(zones) ?? [Any](),
            "points": json(points) ?? [Any](),
            "passages": json(passages) ?? [Any](),
            "obstacles": json(obstacles) ?? [Any](),
            "current_zone": zone,
            "current_ar_frame": arFrame,
            "venue_coverage": venueCoverage ?? [String: Any](),
            "lieu": lieuDict(),
            "mires_ar": miresInfo ?? [String: Any](),
            "plans_ar": Array(arPlanes.values),
            "ar_frames": "Chaque photo porte ar_frame : les poses d'un même repère sont cohérentes entre elles. "
                + "Un nouveau repère commence quand le suivi est redémarré (ascenseur, reprise sans relocalisation).",
        ]
        guard let data = try? JSONSerialization.data(withJSONObject: dict, options: [.prettyPrinted, .sortedKeys])
        else { return }
        try? data.write(to: folder.appendingPathComponent("capture.json"), options: .atomic)
    }

    /// Type de lieu et plan des zones (lieu complexe), pour capture.json.
    private func lieuDict() -> [String: Any] {
        var d: [String: Any] = ["type": venueKind.rawValue, "type_choix": kindAuto ? "auto" : "manuel"]
        if let r = kindReason { d["type_raison"] = r }
        if let c = layoutCenter {
            d["centre_ar"] = [Double(c.center.x), Double(c.center.y)]
            d["bloc1_azimut_rad"] = Double(c.originAz)
            d["ar_frame"] = c.frame
            d["centre_manuel"] = c.manual
        }
        if let i = layoutInfo { for (k, v) in i { d[k] = v } }
        return d
    }

    /// Zip du dossier de capture, pour AirDrop ou l'app Fichiers.
    func makeZip() -> URL? {
        writeJSON()
        var result: URL?
        var err: NSError?
        NSFileCoordinator().coordinate(readingItemAt: folder, options: .forUploading, error: &err) { zipURL in
            let dest = FileManager.default.temporaryDirectory.appendingPathComponent(folder.lastPathComponent + ".zip")
            try? FileManager.default.removeItem(at: dest)
            if (try? FileManager.default.copyItem(at: zipURL, to: dest)) != nil { result = dest }
        }
        return result
    }

    static func trackingName(_ s: ARCamera.TrackingState) -> String {
        switch s {
        case .normal: return "normal"
        case .notAvailable: return "indisponible"
        case .limited(let r):
            switch r {
            case .excessiveMotion: return "limité : mouvement trop rapide"
            case .insufficientFeatures: return "limité : pas assez de détails"
            case .initializing: return "limité : initialisation"
            case .relocalizing: return "limité : relocalisation"
            @unknown default: return "limité"
            }
        }
    }

    /// Part de l'image occupée par des personnes (%), échantillonnée.
    static func peoplePercent(_ buffer: CVPixelBuffer, step: Int = 4) -> Double {
        CVPixelBufferLockBaseAddress(buffer, .readOnly)
        defer { CVPixelBufferUnlockBaseAddress(buffer, .readOnly) }
        guard let base = CVPixelBufferGetBaseAddress(buffer) else { return 0 }
        let w = CVPixelBufferGetWidth(buffer), h = CVPixelBufferGetHeight(buffer)
        let bpr = CVPixelBufferGetBytesPerRow(buffer)
        let p = base.assumingMemoryBound(to: UInt8.self)
        var n = 0, k = 0
        for y in stride(from: 0, to: h, by: step) {
            for x in stride(from: 0, to: w, by: step) {
                k += 1
                if p[y * bpr + x] != 0 { n += 1 }
            }
        }
        return k > 0 ? Double(n) / Double(k) * 100 : 0
    }

    /// Masque des personnes en PNG (gris 8 bits, 255 = personne) et part couverte (%).
    private static func maskPNG(_ buffer: CVPixelBuffer) -> (Data, Double)? {
        let pct = peoplePercent(buffer, step: 1)
        guard pct > 0 else { return (Data(), 0) }
        let image = CIImage(cvPixelBuffer: buffer)
        let ctx = CIContext()
        guard let cg = ctx.createCGImage(image, from: image.extent, format: .L8,
                                         colorSpace: CGColorSpaceCreateDeviceGray()) else { return nil }
        guard let png = UIImage(cgImage: cg).pngData() else { return nil }
        return (png, pct)
    }

    private static func uint8Data(_ buffer: CVPixelBuffer) -> (Data, Int, Int)? {
        CVPixelBufferLockBaseAddress(buffer, .readOnly)
        defer { CVPixelBufferUnlockBaseAddress(buffer, .readOnly) }
        guard let base = CVPixelBufferGetBaseAddress(buffer) else { return nil }
        let w = CVPixelBufferGetWidth(buffer), h = CVPixelBufferGetHeight(buffer)
        let bpr = CVPixelBufferGetBytesPerRow(buffer)
        var data = Data(capacity: w * h)
        for y in 0..<h {
            data.append(Data(bytes: base.advanced(by: y * bpr), count: w))
        }
        return (data, w, h)
    }

    private static func float32Data(_ buffer: CVPixelBuffer) -> (Data, Int, Int)? {
        CVPixelBufferLockBaseAddress(buffer, .readOnly)
        defer { CVPixelBufferUnlockBaseAddress(buffer, .readOnly) }
        guard let base = CVPixelBufferGetBaseAddress(buffer) else { return nil }
        let w = CVPixelBufferGetWidth(buffer), h = CVPixelBufferGetHeight(buffer)
        let bpr = CVPixelBufferGetBytesPerRow(buffer)
        var data = Data(capacity: w * h * 4)
        for y in 0..<h {
            data.append(Data(bytes: base.advanced(by: y * bpr), count: w * 4))
        }
        return (data, w, h)
    }
}
