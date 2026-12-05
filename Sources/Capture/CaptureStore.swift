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
    /// Gravité dans le repère caméra COLMAP (x droite, y bas, z avant), comme ledcap-build l'attend.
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

    func newCapture(name: String, lidar: Bool) -> CaptureStore {
        let store = CaptureStore(venue: name, lidar: lidar, settings: settings, sources: settingsSources)
        refresh()
        return store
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
    let created = Date()

    @Published private(set) var photos: [PhotoRecord] = []
    var room: RoomModel?

    private let ioQueue = DispatchQueue(label: "capture.io")
    private let ciContext = CIContext(options: [.useSoftwareRenderer: false])

    init(venue: String, lidar: Bool, settings: CaptureSettings, sources: [String]) {
        self.venue = venue
        self.lidar = lidar
        self.settings = settings
        self.sources = sources
        let f = DateFormatter()
        f.dateFormat = "yyyyMMdd-HHmm"
        let safe = venue.isEmpty ? "lieu" : venue
            .replacingOccurrences(of: "/", with: "-")
            .replacingOccurrences(of: ":", with: "-")
        folder = CaptureLibrary.capturesURL.appendingPathComponent("\(safe)_\(f.string(from: Date()))", isDirectory: true)
        imagesURL = folder.appendingPathComponent("images", isDirectory: true)
        try? FileManager.default.createDirectory(at: imagesURL, withIntermediateDirectories: true)
    }

    func count(_ pass: CapturePass) -> Int { photos.filter { $0.pass == pass.rawValue }.count }

    func count(surface: SurfaceKey) -> Int {
        photos.filter { $0.pass == CapturePass.bandes.rawValue && $0.surface == surface.rawValue }.count
    }

    /// Enregistre une photo (JPEG + métadonnées). L'écriture se fait hors du fil principal.
    func save(frame: ARFrame, pass: CapturePass, surface: SurfaceKey?, quality: FrameQuality,
              depthFrame: ARFrame?, completion: @escaping (PhotoRecord) -> Void) {
        let index = photos.count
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
            timestamp: frame.timestamp, depth: nil, depth_size: nil)

        let pixelBuffer = frame.capturedImage
        let depthMap = (lidar && settings.lidar.enregistrer_profondeur) ? depthFrame?.sceneDepth?.depthMap : nil
        ioQueue.async { [weak self] in
            guard let self = self else { return }
            var rec = record
            let image = CIImage(cvPixelBuffer: pixelBuffer)
            let cs = CGColorSpace(name: CGColorSpace.sRGB)!
            let opts = [CIImageRepresentationOption(rawValue: kCGImageDestinationLossyCompressionQuality as String): 0.92]
            if let jpeg = self.ciContext.jpegRepresentation(of: image, colorSpace: cs, options: opts) {
                try? jpeg.write(to: self.imagesURL.appendingPathComponent(rec.file))
            }
            if let depth = depthMap, let (data, w, h) = Self.float32Data(depth) {
                let dn = name + "_depth.f32"
                try? data.write(to: self.imagesURL.appendingPathComponent(dn))
                rec.depth = dn
                rec.depth_size = [w, h]
            }
            DispatchQueue.main.async {
                self.photos.append(rec)
                self.writeJSON()
                completion(rec)
            }
        }
    }

    /// Supprime la dernière photo (bouton « Annuler »).
    func removeLast() {
        guard let last = photos.popLast() else { return }
        try? FileManager.default.removeItem(at: imagesURL.appendingPathComponent(last.file))
        if let d = last.depth { try? FileManager.default.removeItem(at: imagesURL.appendingPathComponent(d)) }
        writeJSON()
    }

    func writeJSON() {
        let s = settings.mires
        var roomDict: [String: Any] = [:]
        if let r = room, r.isDefined {
            roomDict = ["led_point_ar": [r.ledPoint.x, r.ledPoint.y, r.ledPoint.z].map { Double($0) },
                        "led_normal_ar": [r.ledNormal.x, r.ledNormal.y, r.ledNormal.z].map { Double($0) }]
            if let fy = r.floorY { roomDict["floor_y_ar"] = Double(fy) }
        }
        let images: [[String: Any]] = photos.compactMap {
            guard let data = try? JSONEncoder().encode($0) else { return nil }
            return (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
        }
        let dict: [String: Any] = [
            "format": "ledcap-capture",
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
        ]
        guard let data = try? JSONSerialization.data(withJSONObject: dict, options: [.prettyPrinted, .sortedKeys])
        else { return }
        try? data.write(to: folder.appendingPathComponent("capture.json"), options: .atomic)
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
