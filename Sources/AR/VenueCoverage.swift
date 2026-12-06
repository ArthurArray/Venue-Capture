import Foundation
import simd

/// Réglages de la couverture du lieu entier (section « modele » de capture_defaults.json).
struct VenueRules {
    let voxel: Float
    let pointsMin: Int
    let distanceMax: Float
    let gsdMax: Float
    let viewsMin: Int
    let parallaxMin: Float
    let margin: Float
    let zbufW: Int
    let zbufH: Int

    init(_ s: CaptureSettings) {
        let m = s.modele
        voxel = Float(max(0.05, m.voxel_m))
        pointsMin = max(1, m.points_min)
        distanceMax = Float(m.distance_max_m)
        gsdMax = Float(s.couverture.lieu_mm_par_px_max)
        viewsMin = max(1, s.couverture.lieu_vues_min)
        parallaxMin = Float(s.couverture.lieu_parallaxe_min_deg)
        margin = Float(s.couverture.marge_image)
        zbufW = max(16, m.profondeur_largeur_px)
        zbufH = max(12, m.profondeur_largeur_px * 3 / 4)
    }
}

/// Grandes familles du lieu, pour dire ce qu'il reste à faire.
enum VenuePart: String, CaseIterable {
    case sol, murs, plafond, volumes

    var label: String {
        switch self {
        case .sol: return "Sol"
        case .murs: return "Murs"
        case .plafond: return "Plafond"
        case .volumes: return "Volumes"
        }
    }
}

/// Un cube de l'espace (voxel) où l'AR a vu de la matière.
struct VenueVoxel {
    var support: Int = 0          // points AR (ou LiDAR) tombés dedans
    var views: Int = 0            // photos qui le voient, assez près
    var masked: Int = 0           // photos où il était dans le champ mais caché
    var bestGsdMm: Float = .infinity
    var dirs: [SIMD3<Float>] = [] // directions voxel -> caméra des bonnes vues, 4 au plus
    var parallaxDeg: Float = 0
    var part: VenuePart = .volumes

    var known: Bool { support > 0 }

    mutating func addDirection(_ d: SIMD3<Float>) {
        for e in dirs {
            let a = acos(max(-1, min(1, simd_dot(e, d)))) * 180 / .pi
            parallaxDeg = max(parallaxDeg, a)
        }
        if dirs.count < 4 { dirs.append(d) }
    }
}

/// Profondeur grossière vue par une photo, construite à partir des voxels connus :
/// sert à savoir si un voxel était caché derrière un autre (mode photos seules, sans LiDAR).
struct CoarseDepth {
    let cam: PhotoCamera
    let w: Int, h: Int
    var z: [Float]

    func depth(_ u: Float, _ v: Float) -> Float? {
        let i = Int(u / cam.width * Float(w)), j = Int(v / cam.height * Float(h))
        guard i >= 0, j >= 0, i < w, j < h else { return nil }
        let d = z[j * w + i]
        return d.isFinite ? d : nil
    }
}

/// Couverture 3D du lieu entier : sol, murs, plafond, mais aussi gradins, scène, régie,
/// ponts et sièges, que les surfaces planes détectées par ARKit ne représentent pas.
///
/// La matière est connue par les points suivis par ARKit (et la profondeur LiDAR s'il y en
/// a) ; chaque photo « voit » les voxels de son champ qui ne sont pas cachés par d'autres.
/// Un voxel est modélisé quand assez de photos le voient de près, sous des angles assez
/// écartés pour mesurer le relief.
final class VenueCoverage {
    let rules: VenueRules
    private(set) var voxels: [SIMD3<Int32>: VenueVoxel] = [:]
    private(set) var depths: [CoarseDepth] = []
    var floorY: Float?
    var ceilingY: Float?
    /// Surfaces verticales détectées (point, normale) : ce qui les touche compte comme « murs ».
    var walls: [(SIMD3<Float>, SIMD3<Float>)] = []
    var dirty = true

    init(rules: VenueRules) { self.rules = rules }

    func key(_ p: SIMD3<Float>) -> SIMD3<Int32> {
        SIMD3(Int32(floor(p.x / rules.voxel)), Int32(floor(p.y / rules.voxel)), Int32(floor(p.z / rules.voxel)))
    }

    func center(_ k: SIMD3<Int32>) -> SIMD3<Float> {
        (SIMD3<Float>(Float(k.x), Float(k.y), Float(k.z)) + 0.5) * rules.voxel
    }

    func reset() {
        voxels = [:]
        depths = []
        dirty = true
    }

    /// Photos déjà prises oubliées (annulation, reprise) ; les voxels restent connus.
    func resetViews() {
        for k in Array(voxels.keys) {
            var v = voxels[k]!
            v.views = 0; v.masked = 0; v.bestGsdMm = .infinity; v.dirs = []; v.parallaxDeg = 0
            voxels[k] = v
        }
        depths = []
        dirty = true
    }

    /// Ajoute des points de matière. Un voxel qui devient valide est confronté aux photos
    /// déjà prises : il hérite de leur couverture.
    func addPoints(_ pts: [SIMD3<Float>]) {
        for p in pts {
            let k = key(p)
            var v = voxels[k] ?? VenueVoxel()
            v.support += 1
            if v.support == rules.pointsMin {
                v.part = classify(center(k))
                for d in depths { observe(&v, at: center(k), from: d, occlusion: true) }
                dirty = true
            }
            voxels[k] = v
        }
    }

    func isValid(_ v: VenueVoxel) -> Bool { v.support >= rules.pointsMin }

    func classify(_ p: SIMD3<Float>) -> VenuePart {
        if let f = floorY, p.y < f + 0.3 { return .sol }
        if let c = ceilingY, p.y > c - 0.4 { return .plafond }
        for (c, n) in walls where abs(simd_dot(p - c, n)) < 0.3 { return .murs }
        return .volumes
    }

    func reclassify() {
        for k in Array(voxels.keys) {
            var v = voxels[k]!
            guard isValid(v) else { continue }
            let part = classify(center(k))
            if part != v.part { v.part = part; voxels[k] = v; dirty = true }
        }
    }

    /// Profondeur grossière d'une photo, à partir des voxels connus (z-buffer à petite résolution).
    func coarseDepth(_ cam: PhotoCamera) -> CoarseDepth {
        let w = rules.zbufW, h = rules.zbufH
        var z = [Float](repeating: .infinity, count: w * h)
        let inv = cam.transform.inverse
        let half = rules.voxel / 2
        for (k, v) in voxels where isValid(v) {
            let pc = inv * SIMD4<Float>(center(k), 1)
            let d = -pc.z
            guard d > 0.1, d < rules.distanceMax * 1.5 else { continue }
            let u = (cam.fx * pc.x / d + cam.cx) / cam.width * Float(w)
            let vv = (cam.fy * (-pc.y) / d + cam.cy) / cam.height * Float(h)
            // demi-taille du voxel à l'écran, en pixels du z-buffer
            let r = min(3, Int(cam.fx * half / d / cam.width * Float(w)))
            let i0 = Int(u), j0 = Int(vv)
            guard i0 + r >= 0, j0 + r >= 0, i0 - r < w, j0 - r < h else { continue }
            for j in max(0, j0 - r)...min(h - 1, j0 + r) {
                for i in max(0, i0 - r)...min(w - 1, i0 + r) where d < z[j * w + i] {
                    z[j * w + i] = d
                }
            }
        }
        return CoarseDepth(cam: cam, w: w, h: h, z: z)
    }

    /// Ajoute une photo : chaque voxel visible et non caché gagne une vue.
    func integrate(_ cam: PhotoCamera, lidar: DepthView? = nil, lidarTolerance: Float = 0.15) {
        let d = coarseDepth(cam)
        depths.append(d)
        for k in Array(voxels.keys) {
            var v = voxels[k]!
            guard isValid(v) else { continue }
            let p = center(k)
            if let l = lidar, let hidden = l.occludes(p, tolerance: lidarTolerance), hidden {
                if cam.project(p, margin: rules.margin) != nil { v.masked += 1; voxels[k] = v }
                continue
            }
            if observe(&v, at: p, from: d, occlusion: true) { voxels[k] = v }
        }
        dirty = true
    }

    /// Le voxel est-il vu par la photo ? Met à jour ses compteurs ; renvoie true s'il a changé.
    @discardableResult
    private func observe(_ v: inout VenueVoxel, at p: SIMD3<Float>, from d: CoarseDepth, occlusion: Bool) -> Bool {
        let cam = d.cam
        guard let proj = cam.project(p, margin: rules.margin) else { return false }
        let dist = proj.2
        guard dist <= rules.distanceMax else { return false }
        if occlusion, let zb = d.depth(proj.0, proj.1) {
            let along = -(cam.transform.inverse * SIMD4<Float>(p, 1)).z
            if along > zb + 1.5 * rules.voxel + 0.03 * along {
                v.masked += 1
                return true
            }
        }
        let gsd = dist / cam.fx * 1000
        v.views += 1
        v.bestGsdMm = min(v.bestGsdMm, gsd)
        if gsd <= rules.gsdMax { v.addDirection(simd_normalize(cam.position - p)) }
        return true
    }

    func state(_ v: VenueVoxel) -> CellState {
        if v.views == 0 { return v.masked > 0 ? .masque : .sombre }
        return v.dirs.count >= rules.viewsMin && v.parallaxDeg >= rules.parallaxMin ? .ok : .faible
    }

    /// Ce que la caméra apporterait si l'on déclenchait maintenant : nombre de voxels à
    /// compléter, visibles, non cachés et assez proches.
    func gain(_ cam: PhotoCamera) -> Int {
        let d = coarseDepth(cam)
        var n = 0
        for (k, v) in voxels where isValid(v) && state(v) != .ok {
            let p = center(k)
            guard let proj = cam.project(p, margin: rules.margin), proj.2 <= rules.distanceMax,
                  proj.2 / cam.fx * 1000 <= rules.gsdMax else { continue }
            if let zb = d.depth(proj.0, proj.1) {
                let along = -(cam.transform.inverse * SIMD4<Float>(p, 1)).z
                if along > zb + 1.5 * rules.voxel + 0.03 * along { continue }
            }
            // une vue de plus n'aide que si elle s'écarte assez des vues déjà prises
            let dir = simd_normalize(cam.position - p)
            let far = v.dirs.allSatisfy { acos(max(-1, min(1, simd_dot($0, dir)))) * 180 / .pi >= rules.parallaxMin }
            if far { n += 1 }
        }
        return n
    }

    struct Summary {
        var total = 0
        var ok = 0
        var faible = 0
        var sombre = 0
        var masque = 0
        var byPart: [VenuePart: (ok: Int, total: Int)] = [:]
        var progress: Double { total > 0 ? Double(ok) / Double(total) : 0 }
        func part(_ p: VenuePart) -> Double? {
            guard let t = byPart[p], t.total > 0 else { return nil }
            return Double(t.ok) / Double(t.total)
        }
    }

    func summary() -> Summary {
        var s = Summary()
        for v in voxels.values where isValid(v) {
            s.total += 1
            let st = state(v)
            var t: (ok: Int, total: Int) = s.byPart[v.part] ?? (ok: 0, total: 0)
            t.total += 1
            switch st {
            case .ok: s.ok += 1; t.ok += 1
            case .faible: s.faible += 1
            case .masque: s.masque += 1
            default: s.sombre += 1
            }
            s.byPart[v.part] = t
        }
        return s
    }

    /// Zone à compléter la plus intéressante : beaucoup de voxels à compléter, pas trop loin.
    /// Renvoie son centre et le nombre de voxels concernés.
    func nextTarget(from c: SIMD3<Float>, cell: Float) -> (SIMD3<Float>, Int)? {
        var bins: [SIMD3<Int32>: (SIMD3<Float>, Int)] = [:]
        for (k, v) in voxels where isValid(v) && state(v) != .ok {
            let p = center(k)
            let b = SIMD3<Int32>(Int32(floor(p.x / cell)), Int32(floor(p.y / cell)), Int32(floor(p.z / cell)))
            let e = bins[b] ?? (SIMD3<Float>(0, 0, 0), 0)
            bins[b] = (e.0 + p, e.1 + 1)
        }
        var best: (SIMD3<Float>, Int, Float)?
        for (_, e) in bins where e.1 >= 3 {
            let p = e.0 / Float(e.1)
            let score = Float(e.1) / (1 + simd_length(p - c))
            if best == nil || score > best!.2 { best = (p, e.1, score) }
        }
        return best.map { ($0.0, $0.1) }
    }

    /// Carte vue de dessus : pour chaque carré, le pire état des voxels de sa colonne.
    func topMap(cell: Float) -> [SIMD2<Int32>: CellState] {
        var out: [SIMD2<Int32>: CellState] = [:]
        func rank(_ s: CellState) -> Int {
            switch s {
            case .ok: return 0
            case .faible: return 2
            case .masque: return 3
            case .sombre: return 4
            case .hors: return -1
            }
        }
        for (k, v) in voxels where isValid(v) {
            let p = center(k)
            let c = SIMD2<Int32>(Int32(floor(p.x / cell)), Int32(floor(p.z / cell)))
            let st = state(v)
            if let e = out[c], rank(e) >= rank(st) { continue }
            out[c] = st
        }
        return out
    }
}
