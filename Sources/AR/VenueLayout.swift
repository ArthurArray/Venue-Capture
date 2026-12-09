import Foundation
import simd

/// Plan d'un lieu complexe (arène, Zénith, palais des sports), app ≥ 0.8.0.
///
/// Une salle « boîte » se lit par faces (sol, plafond, murs). Un lieu complexe a des
/// tribunes tout autour, plusieurs niveaux, des coursives, des murs multiples ou courbes :
/// on le découpe en zones qui parlent à l'opérateur sur place :
/// - « Terrain » : le sol principal (terrain, fosse, parterre) ;
/// - « Charpente et plafond » : ce qui est au-dessus des tribunes ;
/// - des blocs : secteurs angulaires autour du centre du terrain × niveaux (coursives).
///
/// Le bloc 1 est droit devant au démarrage (ou au moment de « Centre ici »), les numéros
/// tournent dans le sens des aiguilles d'une montre, vu de dessus. Repère AR : Y vers le haut.
struct VenueLayout {
    var center: SIMD2<Float>          // (x, z) du centre du terrain
    var manualCenter = false
    /// Azimut (radians) du milieu du bloc 1, mesuré depuis -Z du repère AR vers +X.
    var originAz: Float = 0
    var sectors: Int
    var names: [String] = []
    var floorY: Float?
    var ceilingY: Float?
    /// Hauteurs (Y AR) des coursives, croissantes : chacune ouvre un niveau.
    var walkwaysY: [Float] = []
    var charpenteDepth: Float = 2.5
    var charpenteAboveWalkway: Float = 4.0

    /// Azimut d'un point autour du centre (0 = devant au démarrage, croissant vers la droite).
    func azimuth(_ p: SIMD3<Float>) -> Float {
        atan2(p.x - center.x, -(p.z - center.y))
    }

    /// Secteur (0…sectors-1) d'un point.
    func sector(_ p: SIMD3<Float>) -> Int {
        let w = 2 * Float.pi / Float(max(1, sectors))
        var a = azimuth(p) - originAz + w / 2
        a = a.truncatingRemainder(dividingBy: 2 * .pi)
        if a < 0 { a += 2 * .pi }
        return min(sectors - 1, max(0, Int(a / w)))
    }

    /// Direction horizontale du centre vers le point (rayon), nil au centre.
    func radial(_ p: SIMD3<Float>) -> SIMD2<Float>? {
        let d = SIMD2(p.x - center.x, p.z - center.y)
        let l = simd_length(d)
        return l > 0.3 ? d / l : nil
    }

    /// Distance horizontale au centre.
    func radialDistance(_ p: SIMD3<Float>) -> Float {
        simd_length(SIMD2(p.x - center.x, p.z - center.y))
    }

    /// Niveau (0 = bas) d'une hauteur : nombre de coursives en dessous.
    func level(_ y: Float) -> Int {
        walkwaysY.filter { y >= $0 - 0.2 }.count
    }

    func sectorName(_ s: Int) -> String {
        if s < names.count, !names[s].trimmingCharacters(in: .whitespaces).isEmpty { return names[s] }
        return "Bloc \(s + 1)"
    }

    func levelName(_ l: Int) -> String {
        guard !walkwaysY.isEmpty else { return "" }
        if l == 0 { return "niveau bas" }
        if l == walkwaysY.count { return walkwaysY.count == 1 ? "niveau haut" : "niveau \(l + 1) (haut)" }
        return "niveau \(l + 1)"
    }

    /// Hauteur au-delà de laquelle on est dans la charpente.
    var charpenteY: Float? {
        if let c = ceilingY { return c - charpenteDepth }
        if let top = walkwaysY.last { return top + charpenteAboveWalkway }
        return nil
    }

    /// Zone d'un cube : clé stable (pour les compteurs) et rôle.
    func zone(of p: SIMD3<Float>, part: VenuePart) -> VenueZoneKey {
        if part == .sol { return VenueZoneKey(kind: .terrain, sector: -1, level: -1) }
        if part == .plafond { return VenueZoneKey(kind: .charpente, sector: -1, level: -1) }
        // les murs du pourtour restent dans leur bloc, même au-dessus des tribunes
        if part != .murs, let cy = charpenteY, p.y >= cy { return VenueZoneKey(kind: .charpente, sector: -1, level: -1) }
        return VenueZoneKey(kind: .bloc, sector: sector(p), level: level(p.y))
    }

    func name(_ k: VenueZoneKey) -> String {
        switch k.kind {
        case .terrain: return "Terrain"
        case .charpente: return "Charpente et plafond"
        case .bloc:
            let l = levelName(k.level)
            return l.isEmpty ? sectorName(k.sector) : "\(sectorName(k.sector)) · \(l)"
        }
    }

    /// Regroupe des hauteurs proches (plans de coursive, photos de la passe Coursives).
    static func clusterHeights(_ ys: [Float], tolerance: Float) -> [Float] {
        let s = ys.sorted()
        var out: [[Float]] = []
        for y in s {
            if let last = out.last?.last, y - last <= tolerance { out[out.count - 1].append(y) } else { out.append([y]) }
        }
        return out.map { $0.reduce(0, +) / Float($0.count) }
    }
}

struct VenueZoneKey: Hashable {
    enum Kind: Int { case terrain, bloc, charpente }
    let kind: Kind
    let sector: Int
    let level: Int
}

/// Avancement d'une zone (cubes modélisés / cubes connus).
struct VenueZoneStat: Identifiable {
    let key: VenueZoneKey
    let name: String
    var ok = 0
    var total = 0
    var sum = SIMD3<Float>(0, 0, 0)
    var id: String { name }
    var progress: Double { total > 0 ? Double(ok) / Double(total) : 0 }
    var centroid: SIMD3<Float> { total > 0 ? sum / Float(total) : sum }
}

/// Plus petite valeur propre d'une matrice de covariance 3×3 et son vecteur (normale d'un
/// nuage local), avec la valeur propre moyenne pour juger de la planéité.
/// Méthode trigonométrique (matrice symétrique), sans dépendance.
func smallestEigen(_ a: simd_float3x3) -> (min: Float, mid: Float, vector: SIMD3<Float>)? {
    let a00 = a[0][0], a11 = a[1][1], a22 = a[2][2]
    let a01 = a[1][0], a02 = a[2][0], a12 = a[2][1]
    let p1 = a01 * a01 + a02 * a02 + a12 * a12
    let q = (a00 + a11 + a22) / 3
    let p2 = (a00 - q) * (a00 - q) + (a11 - q) * (a11 - q) + (a22 - q) * (a22 - q) + 2 * p1
    let p = sqrt(p2 / 6)
    guard p > 1e-9 else { return nil }   // nuage isotrope : pas de normale
    let b = (a - simd_float3x3(diagonal: SIMD3(repeating: q))) * (1 / p)
    let r = max(-1, min(1, simd_determinant(b) / 2))
    let phi = acos(r) / 3
    let e1 = q + 2 * p * cos(phi)
    let e3 = q + 2 * p * cos(phi + 2 * .pi / 3)
    let e2 = 3 * q - e1 - e3
    let m = a - simd_float3x3(diagonal: SIMD3(repeating: e3))
    let r0 = m[0], r1 = m[1], r2 = m[2]   // symétrique : colonnes = lignes
    let c = [simd_cross(r0, r1), simd_cross(r0, r2), simd_cross(r1, r2)]
    guard let best = c.max(by: { simd_length_squared($0) < simd_length_squared($1) }),
          simd_length_squared(best) > 1e-20 else { return nil }
    return (e3, e2, simd_normalize(best))
}
