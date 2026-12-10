import Foundation
import simd

// Confiance du scan (app ≥ 0.6.0) : détail des photos, couverture exportée pour le
// traitement, zones à reprendre venues du traitement (reprise.json).

extension CaptureStore {
    private var detailURL: URL { folder.appendingPathComponent("detail", isDirectory: true) }

    /// Détail par blocs d'une photo, gardé pour recalculer la couverture (reprise, Annuler).
    /// Fichier detail/<photo>.u8 : colonnes, lignes, puis contraste × 10 et luminance (octets),
    /// puis (app ≥ 0.9.0) motif répété × 100.
    func saveDetail(_ g: DetailGrid, file: String) {
        var bytes: [UInt8] = [UInt8(min(255, g.cols)), UInt8(min(255, g.rows))]
        bytes += g.contrast.map { UInt8(max(0, min(255, ($0 * 10).rounded()))) }
        bytes += g.luma.map { UInt8(max(0, min(255, $0.rounded()))) }
        if g.repeatScore.count == g.cols * g.rows {
            bytes += g.repeatScore.map { UInt8(max(0, min(100, ($0 * 100).rounded()))) }
        }
        let url = detailURL
        DispatchQueue.global(qos: .utility).async {
            try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
            try? Data(bytes).write(to: url.appendingPathComponent(file + ".u8"), options: .atomic)
        }
    }

    func loadDetail(file: String) -> DetailGrid? {
        guard let d = try? Data(contentsOf: detailURL.appendingPathComponent(file + ".u8")), d.count > 2 else { return nil }
        let b = [UInt8](d)
        let cols = Int(b[0]), rows = Int(b[1]), n = cols * rows
        guard n > 0, b.count >= 2 + 2 * n else { return nil }
        let luma = b[(2 + n)..<(2 + 2 * n)].map { Float($0) }
        let rep = b.count >= 2 + 3 * n ? b[(2 + 2 * n)..<(2 + 3 * n)].map { Float($0) / 100 } : []
        return DetailGrid(cols: cols, rows: rows,
                          contrast: b[2..<(2 + n)].map { Float($0) / 10 },
                          luma: luma, repeatScore: rep,
                          meanLuma: luma.reduce(0, +) / Float(max(1, n)))
    }

    /// Couverture 3D exportée pour le traitement (couverture_lieu.json), repère AR courant.
    func writeVenueVoxels(_ rows: [[Any]], voxel: Float, frame: Int) {
        let url = folder.appendingPathComponent("couverture_lieu.json")
        DispatchQueue.global(qos: .utility).async {
            let obj: [String: Any] = [
                "version": 1, "app": AppVersion.app, "ar_frame": frame, "voxel_m": Double(voxel),
                "colonnes": ["x", "y", "z", "etat", "precision_mm", "detail", "risques"],
                "risques": ["relief = 1", "fin = 2", "repetitif = 4", "reflet = 8"],
                "voxels": rows,
            ]
            if let data = try? JSONSerialization.data(withJSONObject: obj) {
                try? data.write(to: url, options: .atomic)
            }
        }
    }

    // MARK: Reprise

    static let repriseFile = "reprise.json"

    /// Zones à reprendre du repère AR courant, et numéro de la première photo qui compte.
    func loadReprise() -> (points: [SIMD3<Float>], fromPhoto: Int, total: Int, verdict: String)? {
        let url = folder.appendingPathComponent(Self.repriseFile)
        guard let data = try? Data(contentsOf: url),
              let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return nil }
        let from = obj["depuis_photo"] as? Int ?? photos.count
        let total = (obj["zones"] as? [Any])?.count ?? 0
        let verdict = obj["verdict"] as? String ?? ""
        guard let frames = obj["reperes_ar"] as? [String: Any],
              let rows = frames[String(arFrame)] as? [[Double]] else {
            return ([], from, total, verdict)
        }
        let pts = rows.compactMap { r in r.count >= 3 ? SIMD3<Float>(Float(r[0]), Float(r[1]), Float(r[2])) : nil }
        return (pts, from, total, verdict)
    }
}

extension CaptureLibrary {
    /// Copie le reprise.json du traitement dans le dossier d'une capture. Les photos déjà
    /// prises ne comptent plus pour les zones à reprendre : seules les nouvelles les valident.
    static func importReprise(from src: URL, into folder: URL) -> String {
        let scoped = src.startAccessingSecurityScopedResource()
        defer { if scoped { src.stopAccessingSecurityScopedResource() } }
        guard let data = try? Data(contentsOf: src),
              var obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              obj["zones"] != nil else {
            return "Fichier non reconnu : choisissez le fichier …_reprise.json écrit par le traitement."
        }
        let images = folder.appendingPathComponent("images")
        let n = ((try? FileManager.default.contentsOfDirectory(atPath: images.path)) ?? [])
            .filter { $0.hasSuffix(".jpg") }.count
        obj["depuis_photo"] = n
        guard let out = try? JSONSerialization.data(withJSONObject: obj),
              (try? out.write(to: folder.appendingPathComponent(CaptureStore.repriseFile), options: .atomic)) != nil else {
            return "Impossible d'écrire la reprise dans la capture."
        }
        let zones = (obj["zones"] as? [Any])?.count ?? 0
        return zones == 0 ? "Reprise importée : aucune zone à reprendre."
            : "Reprise importée : \(zones) zones à reprendre. Reprenez la capture (▶︎) et recalez-vous."
    }
}
