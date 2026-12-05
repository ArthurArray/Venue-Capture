import Foundation
import simd

/// Une visée : rayon partant de l'appareil, dans le repère AR où elle a été prise.
struct Sighting: Codable {
    var ar_frame: Int
    var origin: [Double]
    var dir: [Double]
    /// Point touché par l'AR (surface détectée), quand la cible est assez proche.
    var hit: [Double]?
    var photo: String?

    var o: SIMD3<Float> { SIMD3(Float(origin[0]), Float(origin[1]), Float(origin[2])) }
    var d: SIMD3<Float> { simd_normalize(SIMD3(Float(dir[0]), Float(dir[1]), Float(dir[2]))) }
}

/// Une extrémité (point repéré par plusieurs visées).
struct RigEnd: Codable {
    var sightings: [Sighting] = []
    /// Point estimé dans le repère AR (pour l'affichage) ; ledcap recalcule dans le repère de la salle.
    var ar_point: [Double]?
    var ar_frame: Int?
    var miss_m: Double?
    var angle_deg: Double?
}

/// Point d'accroche ou IPN (poutre : deux extrémités).
struct RigPoint: Codable, Identifiable {
    enum Kind: String, Codable, CaseIterable {
        case point, poutre
        var label: String { self == .point ? "Point" : "Poutre IPN" }
    }

    var id: String
    var name: String
    var kind: Kind
    var zone: Int
    var ends: [RigEnd]
    var note: String = ""
}

/// Résultat de la triangulation d'une extrémité.
struct Triangulation {
    var point: SIMD3<Float>
    /// écart moyen des rayons au point (m)
    var miss: Float
    /// plus grand angle entre deux visées (degrés)
    var angleDeg: Float
    /// plus grande distance entre deux points de visée (m)
    var baseline: Float
    var fromHitOnly: Bool
}

enum RigMath {
    /// Point le plus proche de tous les rayons (moindres carrés).
    /// Avec une seule visée, on prend le point touché par l'AR s'il existe.
    static func triangulate(_ sightings: [Sighting], frame: Int) -> Triangulation? {
        let s = sightings.filter { $0.ar_frame == frame }
        guard !s.isEmpty else { return nil }
        if s.count == 1 {
            guard let h = s[0].hit else { return nil }
            return Triangulation(point: SIMD3(Float(h[0]), Float(h[1]), Float(h[2])), miss: 0, angleDeg: 0,
                                 baseline: 0, fromHitOnly: true)
        }
        var A = simd_float3x3(0)
        var b = SIMD3<Float>(0, 0, 0)
        for v in s {
            let d = v.d
            let m = matrix_identity_float3x3 - simd_float3x3(columns: (d * d.x, d * d.y, d * d.z))
            A += m
            b += m * v.o
        }
        guard abs(A.determinant) > 1e-6 else { return nil }
        let p = A.inverse * b
        var miss: Float = 0
        var maxAng: Float = 0
        var base: Float = 0
        for (i, v) in s.enumerated() {
            let w = p - v.o
            miss += simd_length(w - simd_dot(w, v.d) * v.d)
            for u in s[(i + 1)...] {
                maxAng = max(maxAng, acos(max(-1, min(1, simd_dot(u.d, v.d)))) * 180 / .pi)
                base = max(base, simd_length(u.o - v.o))
            }
        }
        // le point doit être devant chaque visée
        for v in s where simd_dot(p - v.o, v.d) <= 0 { return nil }
        return Triangulation(point: p, miss: miss / Float(s.count), angleDeg: maxAng, baseline: base,
                             fromHitOnly: false)
    }
}

/// Zone d'un lieu sur plusieurs niveaux (fosse, gradins, grill…).
struct CaptureZone: Codable, Identifiable, Hashable {
    var id: Int
    var name: String
}
