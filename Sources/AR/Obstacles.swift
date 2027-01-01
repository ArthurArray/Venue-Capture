import Foundation
import simd

/// Endroits cachés derrière un obstacle (app ≥ 0.17.0, demande d'Arthur).
///
/// Mesuré sur l'arène d'essai : le mur derrière l'écran LED passe de 31 à 99 % de surface juste
/// à 5 cm quand on va le photographier de derrière. Les cubes du lieu ne suffisent pas à y
/// conduire : ce qu'aucune photo n'a vu n'a aucun point AR, donc aucun cube à compléter.
///
/// L'app raisonne donc sur la place libre, vue de dessus, par carrés : un carré est caché
/// quand plusieurs photos regardaient vers lui mais qu'un objet connu bouchait la vue, et que
/// presque aucune ne l'a vu d'assez près. Un groupe de carrés cachés, assez grand et où l'on
/// peut entrer de plain-pied, est un endroit où passer. L'intérieur des gradins est écarté :
/// il est caché par des marches qui montent.
struct ObstacleRules {
    let cell: Float
    let testHeight: Float
    let viewsMin: Int
    let hiddenMin: Int
    let seenRange: Float
    let hiddenRange: Float
    let areaMin: Float
    let zonesMax: Int
    let fillHeight: Float
    let eyeHeight: Float
    let visitedRadius: Float
    let stepsMax: Float
    let photosPerM2: Float
    let photosMin: Int
    let photosMax: Int
    let spreadDeg: Float
    let shotStep: Float
    let shotAngleDeg: Float
    let startPhotos: Int

    init(_ o: CaptureSettings.Obstacles) {
        cell = Float(max(0.25, o.carre_m))
        testHeight = Float(o.hauteur_m)
        viewsMin = max(1, o.vues_min)
        hiddenMin = max(1, o.cache_photos_min)
        seenRange = Float(o.vue_distance_max_m)
        hiddenRange = max(Float(o.vue_distance_max_m), Float(o.cache_distance_max_m))
        areaMin = Float(o.surface_min_m2)
        zonesMax = max(1, o.zones_max)
        fillHeight = Float(o.comblement_m)
        eyeHeight = Float(o.hauteur_oeil_m)
        visitedRadius = Float(max(0.5, o.passage_rayon_m))
        stepsMax = Float(o.gradins_part_max)
        photosPerM2 = Float(o.photos_par_m2)
        photosMin = max(1, o.photos_min)
        photosMax = max(o.photos_min, o.photos_max)
        spreadDeg = Float(o.ecart_visee_min_deg)
        shotStep = Float(o.pas_m)
        shotAngleDeg = Float(o.angle_deg)
        startPhotos = max(1, o.a_partir_de_photos)
    }
}

/// Endroit caché, suivi jusqu'à ce qu'il soit photographié ou déclaré inaccessible.
struct ObstacleZone: Codable, Identifiable, Hashable {
    var id: Int
    var ar_frame: Int
    /// Milieu de chaque carré, au sol (repère AR).
    var carres: [[Double]]
    var surface_m2: Double
    var photos: Int
    var photos_voulues: Int
    /// "a_faire", "fait" ou "inaccessible" (choix de l'opérateur).
    var etat: String

    var open: Bool { etat == "a_faire" }

    var points: [SIMD3<Float>] {
        carres.filter { $0.count == 3 }.map { SIMD3(Float($0[0]), Float($0[1]), Float($0[2])) }
    }

    /// Carré le plus proche du milieu : toujours dans la zone, même si elle est en L.
    var target: SIMD3<Float>? {
        let p = points
        guard !p.isEmpty else { return nil }
        let m = p.reduce(SIMD3<Float>(0, 0, 0), +) / Float(p.count)
        return p.min { simd_length($0 - m) < simd_length($1 - m) }
    }

    /// Un appareil placé là est-il dans la zone (ou juste au bord) ?
    func contains(_ c: SIMD3<Float>, reach: Float) -> Bool {
        points.contains { p in
            abs(c.y - p.y - 1.6) < 2 && simd_length(SIMD2(c.x - p.x, c.z - p.z)) <= reach
        }
    }
}

enum Obstacles {
    /// Niveaux de hauteur testés (64 cubes de 25 cm : 16 m), en bits d'un entier par carré.
    private static let levels = 64

    /// Groupes de carrés cachés, du plus grand au plus petit (points au sol).
    /// centers : cubes où l'AR a vu de la matière ; cams : photos du même repère.
    static func hidden(centers: [SIMD3<Float>], cams: [PhotoCamera], floorY: Float, ceilingY: Float?,
                       voxel: Float, charpente: Float, rules r: ObstacleRules) -> [[SIMD3<Float>]] {
        guard centers.count > 50, !cams.isEmpty else { return [] }
        var lo = SIMD2<Float>(.infinity, .infinity), hi = -lo
        for p in centers {
            lo = SIMD2(min(lo.x, p.x), min(lo.y, p.z))
            hi = SIMD2(max(hi.x, p.x), max(hi.y, p.z))
        }
        let c = r.cell
        let i0 = Int(floor(lo.x / c)) - 1, j0 = Int(floor(lo.y / c)) - 1
        let w = Int(floor(hi.x / c)) - i0 + 2, h = Int(floor(hi.y / c)) - j0 + 2
        guard w * h < 250_000 else { return [] }     // plus de 500 m de côté : suivi AR perdu
        func at(_ x: Float, _ z: Float) -> Int? {
            let i = Int(floor(x / c)) - i0, j = Int(floor(z / c)) - j0
            return i >= 0 && j >= 0 && i < w && j < h ? j * w + i : nil
        }
        func xz(_ k: Int) -> SIMD2<Float> {
            SIMD2((Float(k % w + i0) + 0.5) * c, (Float(k / w + j0) + 0.5) * c)
        }

        // matière par carré, et hauteur du dessus (sol, marche, scène, haut d'un écran), hors charpente
        let base = floorY - 1
        var top = Float.infinity
        if let cy = ceilingY { top = cy - floorY > 6 ? cy - charpente : cy - 0.4 }
        var occ = [UInt64](repeating: 0, count: w * h)
        var ground = [Float](repeating: floorY, count: w * h)
        var known = [Bool](repeating: false, count: w * h)
        let mid = (lo + hi) / 2
        var reach = [Float](repeating: 0, count: 72)
        func turn(_ d: SIMD2<Float>) -> Int { min(71, max(0, Int((atan2(d.x, d.y) + .pi) / (2 * .pi) * 72))) }
        for p in centers {
            guard let k = at(p.x, p.z) else { continue }
            let l = Int(floor((p.y - base) / voxel))
            if l >= 0 && l < levels { occ[k] |= 1 << UInt64(l) }
            if p.y < top { ground[k] = max(ground[k], p.y); known[k] = true }
            let d = SIMD2(p.x, p.z) - mid
            let a = turn(d)
            reach[a] = max(reach[a], simd_length(d))
        }
        // surface sombre ou unie : peu de points ; les petits vides en hauteur sont comblés
        let gap = max(1, Int(r.fillHeight / voxel))
        for k in occ.indices where occ[k] != 0 {
            let o = occ[k]
            var last = -1000
            for l in 0..<levels where o & (1 << UInt64(l)) != 0 {
                if l - last > 1 && l - last <= gap { for m in (last + 1)..<l { occ[k] |= 1 << UInt64(m) } }
                last = l
            }
        }

        // là où une photo a été prise, l'opérateur est passé : sol sous ses pieds, rien à y chercher
        var visited = [Bool](repeating: false, count: w * h)
        let n = Int(ceil(r.visitedRadius / c))
        for cam in cams {
            let p = cam.position
            guard at(p.x, p.z) != nil else { continue }
            let ci = Int(floor(p.x / c)) - i0, cj = Int(floor(p.z / c)) - j0
            for j in max(0, cj - n)...min(h - 1, cj + n) {
                for i in max(0, ci - n)...min(w - 1, ci + n) {
                    let k = j * w + i
                    guard simd_length(xz(k) - SIMD2(p.x, p.z)) < r.visitedRadius else { continue }
                    visited[k] = true
                    ground[k] = max(ground[k], p.y - r.eyeHeight)
                }
            }
        }

        // carrés à l'intérieur du lieu : il y a de la matière plus loin dans la même direction
        var cells: [Int] = []
        var inside = [Bool](repeating: false, count: w * h)
        for k in 0..<(w * h) {
            let d = xz(k) - mid
            if simd_length(d) < reach[turn(d)] - c { inside[k] = true; cells.append(k) }
        }

        // sol inconnu : celui, le plus bas, qui borde le vide (le haut d'une tribune n'est pas au
        // niveau du terrain)
        let sides = [(1, 0), (-1, 0), (0, 1), (0, -1)]
        func next(_ k: Int, _ e: (Int, Int), _ n: Int) -> Int? {
            let i = k % w + e.0 * n, j = k / w + e.1 * n
            return i >= 0 && j >= 0 && i < w && j < h ? j * w + i : nil
        }
        var filled = [Bool](repeating: false, count: w * h)
        for k0 in cells where !known[k0] && !visited[k0] && !filled[k0] {
            var comp: [Int] = [], stack = [k0]
            var low = Float.infinity
            filled[k0] = true
            while let k = stack.popLast() {
                comp.append(k)
                for e in sides {
                    guard let m = next(k, e, 1), inside[m] else { continue }
                    if known[m] || visited[m] { low = min(low, ground[m]) } else if !filled[m] { filled[m] = true; stack.append(m) }
                }
            }
            if low.isFinite { for k in comp { ground[k] = max(floorY, low) } }
        }

        // chaque photo : le carré est-il dans le champ, et la vue est-elle bouchée ?
        var seen = [Int](repeating: 0, count: w * h)
        var blocked = [Int](repeating: 0, count: w * h)
        for cam in cams {
            let inv = cam.transform.inverse
            let o = cam.position
            for k in cells where seen[k] < r.viewsMin {
                let g = xz(k)
                let p = SIMD3<Float>(g.x, ground[k] + r.testHeight, g.y)
                let d = p - o
                let dist = simd_length(d)
                guard dist > 0.5, dist < r.hiddenRange else { continue }
                let q = inv * SIMD4<Float>(p, 1)
                guard q.z < -0.1 else { continue }
                let u = cam.fx * q.x / -q.z + cam.cx, v = cam.fy * q.y / q.z + cam.cy
                guard u >= 0.025 * cam.width, u <= 0.975 * cam.width,
                      v >= 0.025 * cam.height, v <= 0.975 * cam.height else { continue }
                let dir = d / dist
                var t: Float = 0.4
                var wall = false
                while t < dist - 0.4 {
                    let s = o + dir * t
                    let l = Int(floor((s.y - base) / voxel))
                    if l >= 0 && l < levels, let m = at(s.x, s.z), occ[m] & (1 << UInt64(l)) != 0 { wall = true; break }
                    t += 0.25
                }
                if wall { blocked[k] += 1 } else if dist < r.seenRange { seen[k] += 1 }
            }
        }
        var cand = [Bool](repeating: false, count: w * h)
        for k in cells { cand[k] = seen[k] < r.viewsMin && blocked[k] >= r.hiddenMin && !visited[k] }

        // groupes de carrés voisins
        func step(_ a: Float, _ b: Float) -> Bool { a - b >= 0.15 && a - b <= 1.3 }
        var done = [Bool](repeating: false, count: w * h)
        var out: [[SIMD3<Float>]] = []
        for k0 in cells where cand[k0] && !done[k0] {
            var comp: [Int] = [], stack = [k0]
            done[k0] = true
            while let k = stack.popLast() {
                comp.append(k)
                for e in sides {
                    if let m = next(k, e, 1), cand[m], !done[m] { done[m] = true; stack.append(m) }
                }
            }
            guard Float(comp.count) * c * c >= r.areaMin else { continue }
            var border = 0, stairs = 0, doors = 0
            let far = max(1, Int((1 / c).rounded()))        // 1 m, en carrés
            for k in comp {
                for e in sides {
                    guard let a = next(k, e, 1), !cand[a] else { continue }
                    if ground[a] > ground[k] + 0.3 {
                        border += 1
                        // des marches qui descendent vers l'extérieur : c'est le dessous d'un gradin
                        if let b = next(a, e, far), let d = next(a, e, 2 * far),
                           step(ground[a], ground[b]), step(ground[b], ground[d]) { stairs += 1 }
                    }
                    // accès de plain-pied, par un carré vraiment vu, parcouru ou dont on connaît le sol
                    if inside[a], abs(ground[a] - ground[k]) <= 0.6,
                       visited[a] || seen[a] >= r.viewsMin || known[a] { doors += 1 }
                }
            }
            guard border >= 2, doors >= 2, Float(stairs) < r.stepsMax * Float(border) else { continue }
            // un seul sol par endroit : des carrés touchent le haut de l'objet lui-même
            let gy = comp.map { ground[$0] }.sorted()[comp.count / 4]
            out.append(comp.map { k in let g = xz(k); return SIMD3(g.x, gy, g.y) })
        }
        return Array(out.sorted { $0.count > $1.count }.prefix(r.zonesMax))
    }

    /// Met à jour les endroits suivis. Un endroit commencé, fait ou inaccessible garde ses carrés ;
    /// un endroit pas commencé disparaît si d'autres photos l'ont vu entre-temps.
    static func update(_ old: [ObstacleZone], found: [[SIMD3<Float>]], cams: [PhotoCamera], arFrame: Int,
                       rules r: ObstacleRules) -> [ObstacleZone] {
        func key(_ p: SIMD3<Float>) -> SIMD2<Int32> {
            SIMD2(Int32(floor(p.x / r.cell)), Int32(floor(p.z / r.cell)))
        }
        func make(_ id: Int, _ pts: [SIMD3<Float>]) -> ObstacleZone {
            let area = Float(pts.count) * r.cell * r.cell
            let need = min(r.photosMax, max(r.photosMin, Int((area * r.photosPerM2).rounded(.up))))
            return ObstacleZone(id: id, ar_frame: arFrame, carres: pts.map { p in
                [p.x, p.y, p.z].map { (Double($0) * 100).rounded() / 100 }
            }, surface_m2: (Double(area) * 10).rounded() / 10, photos: 0, photos_voulues: need, etat: "a_faire")
        }
        var out = old.filter { $0.ar_frame != arFrame }
        var free = found.map { (pts: $0, keys: Set($0.map(key))) }
        var nextID = (old.map(\.id).max() ?? -1) + 1
        for var z in old where z.ar_frame == arFrame {
            if z.etat != "inaccessible" { count(&z, cams, r) }
            let mine = Set(z.points.map(key))
            let hits = free.indices.filter { i in
                Double(free[i].keys.intersection(mine).count) >= 0.25 * Double(min(mine.count, free[i].keys.count))
            }
            if z.open && z.photos == 0 {
                guard let best = hits.first else { continue }
                var y = make(z.id, free[best].pts)
                count(&y, cams, r)
                z = y
            }
            for i in hits.reversed() { free.remove(at: i) }
            out.append(z)
        }
        for f in free {
            var z = make(nextID, f.pts)
            count(&z, cams, r)
            out.append(z)
            nextID += 1
        }
        return out
    }

    /// Photos prises dans la zone ; faite quand il y en a assez, tournées vers les deux côtés
    /// (l'objet, et ce qu'il cachait).
    private static func count(_ z: inout ObstacleZone, _ cams: [PhotoCamera], _ r: ObstacleRules) {
        var dirs: [SIMD2<Float>] = []
        var n = 0
        for cam in cams where z.contains(cam.position, reach: 2 * r.cell) {
            n += 1
            let f = -SIMD2(cam.transform.columns.2.x, cam.transform.columns.2.z)
            if simd_length(f) > 0.3 { dirs.append(simd_normalize(f)) }
        }
        z.photos = n
        let cosMax = cos(r.spreadDeg * .pi / 180)
        let spread = dirs.contains { a in dirs.contains { simd_dot(a, $0) <= cosMax } }
        z.etat = n >= z.photos_voulues && spread ? "fait" : "a_faire"
    }
}
