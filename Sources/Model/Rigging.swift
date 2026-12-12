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
    /// Point estimé dans le repère AR (pour l'affichage) ; vcap recalcule dans le repère de la salle.
    var ar_point: [Double]?
    var ar_frame: Int?
    var miss_m: Double?
    var angle_deg: Double?
}

/// Point d'accroche ou IPN (poutre : deux extrémités), ou cote prise au télémètre (≥ 0.7.0) :
/// visée(s) pour situer la cote, valeur lue au télémètre tapée à la main.
struct RigPoint: Codable, Identifiable {
    enum Kind: String, Codable, CaseIterable {
        case point, poutre
        case cote_distance, cote_giron, cote_contremarche, cote_hauteur
        /// Entraxe des sièges (≥ 0.10.0) : distance mesurée sur plusieurs places d'un même rang.
        case cote_entraxe
        /// Siège modèle (≥ 0.10.0) : point touché sur le siège scanné de près (passe « Siège modèle »).
        case siege_modele

        static let reperes: [Kind] = [.point, .poutre]
        static let cotes: [Kind] = [.cote_distance, .cote_hauteur, .cote_giron, .cote_contremarche, .cote_entraxe]

        var label: String {
            switch self {
            case .point: return "Point"
            case .poutre: return "Poutre IPN"
            case .cote_distance: return "Distance"
            case .cote_giron: return "Giron"
            case .cote_contremarche: return "Contremarche"
            case .cote_hauteur: return "Hauteur"
            case .cote_entraxe: return "Entraxe"
            case .siege_modele: return "Siège modèle"
            }
        }
        var isCote: Bool { rawValue.hasPrefix("cote_") }
        var endsCount: Int { (self == .poutre || self == .cote_distance || self == .cote_entraxe) ? 2 : 1 }
        var prefix: String {
            switch self {
            case .point: return "P"
            case .poutre: return "IPN"
            case .cote_distance: return "D"
            case .cote_giron: return "G"
            case .cote_contremarche: return "CM"
            case .cote_hauteur: return "H"
            case .cote_entraxe: return "E"
            case .siege_modele: return "Siège modèle "
            }
        }
        /// Ce qu'il faut viser, puis taper.
        var aide: String {
            switch self {
            case .point, .poutre, .siege_modele: return ""
            case .cote_distance:
                return "Visez les deux bouts mesurés au télémètre (lignes du terrain, angles de murs…), puis tapez la distance lue."
            case .cote_giron:
                return "Visez le nez d'une marche du gradin mesuré, puis tapez le giron (profondeur d'un rang)."
            case .cote_contremarche:
                return "Visez le nez d'une marche du gradin mesuré, puis tapez la contremarche (hauteur d'un rang)."
            case .cote_hauteur:
                return "Visez le point mesuré (dessous de poutre, dessus de coursive…), puis tapez sa hauteur au-dessus du sol."
            case .cote_entraxe:
                return "Sur un même rang, mesurez du bord d'un siège au même bord d'un siège éloigné (10 places ou plus), visez les deux bouts, puis tapez la distance : le traitement la divise par le nombre de places."
            }
        }
    }

    var id: String
    var name: String
    var kind: Kind
    var zone: Int
    var ends: [RigEnd]
    var note: String = ""
    /// Valeur lue au télémètre (m), pour une cote.
    var valeur_m: Double?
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
    /// Type (≥ 0.11.0) : partie de la salle, autre pièce, cage d'escalier ; absent = partie de la salle.
    var kind: ZoneKind? = nil

    var type: ZoneKind { kind ?? .zone }
}
