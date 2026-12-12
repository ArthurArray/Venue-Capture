import Foundation
import simd

/// Pièces et passages (app ≥ 0.11.0).
///
/// Un lieu a souvent plusieurs pièces : la salle de concert (avec ses gradins), qui compte le
/// plus, puis couloirs, halls, loges, cages d'escalier. Chaque pièce est une zone de la capture
/// (`CaptureZone`, type `piece` ou `cage`). Quand l'opérateur passe d'une pièce à l'autre sans
/// redémarrer le suivi, l'app note le **passage** (porte, escalier) : endroit et sens de marche.
/// Pour que le traitement relie les deux pièces, le passage doit être photographié dans les deux
/// sens : de près, des photos « aller » qui voient la pièce suivante par la porte, et des photos
/// « retour » qui voient la pièce d'où l'on vient.
enum ZoneKind: String, Codable, CaseIterable {
    /// Partie de la salle (fosse, gradins, grill) : pas de passage à photographier.
    case zone
    /// Autre pièce (couloir, hall, loge…) reliée par une porte.
    case piece
    /// Cage d'escalier : reliée par un escalier, photographiée palier par palier.
    case cage

    var label: String {
        switch self {
        case .zone: return "Partie de la salle"
        case .piece: return "Autre pièce"
        case .cage: return "Cage d'escalier"
        }
    }
}

struct Passage: Codable, Identifiable, Hashable {
    var id: Int
    /// Zones reliées (sens de la première traversée).
    var de: Int
    var vers: Int
    /// "porte" ou "escalier".
    var type: String
    var ar_frame: Int
    /// Position de l'appareil au moment du changement de pièce (repère AR).
    var position: [Double]
    /// Sens de marche horizontal (de → vers), unitaire.
    var direction: [Double]

    var p: SIMD3<Float> { SIMD3(Float(position[0]), Float(position[1]), Float(position[2])) }
    var d: SIMD3<Float> { SIMD3(Float(direction[0]), Float(direction[1]), Float(direction[2])) }
}

/// Bilan d'un passage : photos de près dans chaque sens.
struct PassageStatus {
    let passage: Passage
    let aller: Int
    let retour: Int
    let need: Int
    var ok: Bool { aller >= need && retour >= need }
}

enum Pieces {
    /// Photos d'un passage : même repère AR, à moins de `passage_rayon_m`, visée horizontale à
    /// moins de `passage_angle_max_deg` du sens de marche (aller) ou de l'inverse (retour).
    static func status(_ p: Passage, photos: [PhotoRecord], rules r: CaptureSettings.Pieces) -> PassageStatus {
        let c = Float(cos(r.passage_angle_max_deg * .pi / 180))
        var aller = 0, retour = 0
        for ph in photos where (ph.ar_frame ?? 0) == p.ar_frame {
            guard let cam = PhotoCamera(record: ph) else { continue }
            let pos = cam.position
            guard simd_distance(SIMD2(pos.x, pos.z), SIMD2(p.p.x, p.p.z)) <= Float(r.passage_rayon_m),
                  abs(pos.y - p.p.y) <= Float(r.passage_hauteur_max_m) else { continue }
            let t = cam.transform
            var f = -SIMD3(t.columns.2.x, 0, t.columns.2.z)
            guard simd_length(f) > 1e-3 else { continue }
            f = simd_normalize(f)
            let k = simd_dot(f, p.d)
            if k >= c { aller += 1 } else if k <= -c { retour += 1 }
        }
        return PassageStatus(passage: p, aller: aller, retour: retour, need: r.passage_photos_sens_min)
    }

    /// Paliers d'une cage d'escalier : hauteurs des photos regroupées.
    static func paliers(zone: Int, photos: [PhotoRecord], rules r: CaptureSettings.Pieces) -> [Float] {
        var ys: [Float] = []
        for ph in photos where (ph.zone ?? 0) == zone {
            if let cam = PhotoCamera(record: ph) { ys.append(cam.position.y) }
        }
        // un palier = une tranche de hauteur (cage_palier_ecart_m) avec au moins cage_photos_palier_min photos
        let h = Float(max(0.3, r.cage_palier_ecart_m))
        var bins: [Int: [Float]] = [:]
        for y in ys { bins[Int((y / h).rounded()), default: []].append(y) }
        return bins.values.filter { $0.count >= r.cage_photos_palier_min }
            .map { $0.reduce(0, +) / Float($0.count) }.sorted()
    }
}
