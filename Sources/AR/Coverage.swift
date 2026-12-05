import Foundation
import simd

/// Caméra d'une photo prise : pose ARKit (monde aligné sur la gravité, Y vers le haut)
/// et intrinsèques à la résolution de la photo.
struct PhotoCamera {
    let transform: simd_float4x4   // caméra -> monde (convention ARKit : -Z vers l'avant)
    let fx: Float, fy: Float, cx: Float, cy: Float
    let width: Float, height: Float

    /// Caméra d'une photo déjà enregistrée (reprise, recalcul après « Annuler »).
    init?(record r: PhotoRecord) {
        guard r.ar_transform.count == 4, r.intrinsics.count == 4, r.size.count == 2 else { return nil }
        var m = simd_float4x4()
        for row in 0..<4 {
            guard r.ar_transform[row].count == 4 else { return nil }
            for col in 0..<4 { m[col][row] = Float(r.ar_transform[row][col]) }
        }
        transform = m
        fx = Float(r.intrinsics[0]); fy = Float(r.intrinsics[1])
        cx = Float(r.intrinsics[2]); cy = Float(r.intrinsics[3])
        width = Float(r.size[0]); height = Float(r.size[1])
    }

    init(transform: simd_float4x4, fx: Float, fy: Float, cx: Float, cy: Float, width: Float, height: Float) {
        self.transform = transform
        self.fx = fx; self.fy = fy; self.cx = cx; self.cy = cy
        self.width = width; self.height = height
    }

    var position: SIMD3<Float> { SIMD3(transform.columns.3.x, transform.columns.3.y, transform.columns.3.z) }

    /// Projette un point monde ; renvoie (u, v en pixels, distance) ou nil s'il est hors champ.
    func project(_ p: SIMD3<Float>, margin: Float) -> (Float, Float, Float)? {
        let pc = transform.inverse * SIMD4<Float>(p, 1)
        let z = -pc.z
        guard z > 0.1 else { return nil }
        let u = fx * pc.x / z + cx
        let v = fy * (-pc.y) / z + cy
        let mx = width * margin, my = height * margin
        guard u >= mx, u <= width - mx, v >= my, v <= height - my else { return nil }
        return (u, v, simd_length(SIMD3(pc.x, pc.y, pc.z)))
    }
}

/// État d'une cellule pour l'affichage.
enum CellState { case hors, sombre, faible, ok }

struct CellCoverage {
    var views: Int = 0
    var bestGsdMm: Float = .infinity
    var goodBand: Int = 0      // vues qui satisfont les critères « bande »
    var goodVenue: Int = 0     // vues qui satisfont les critères « lieu »
}

/// Couverture d'une surface plane détectée par ARKit, en cellules carrées
/// repérées dans le repère local de l'ancre (plan X-Z).
final class SurfaceCoverage {
    let anchorID: UUID
    var transform: simd_float4x4
    var center = SIMD3<Float>(0, 0, 0)
    var extentW: Float = 0
    var extentH: Float = 0
    var extentRot: Float = 0
    var isVertical: Bool
    var classification: SurfaceKey?      // classification ARKit si disponible (LiDAR)
    var surface: SurfaceKey = .autre
    var cells: [Int64: CellCoverage] = [:]
    let cellSize: Float
    var dirty = true

    init(anchorID: UUID, transform: simd_float4x4, isVertical: Bool, cellSize: Float) {
        self.anchorID = anchorID
        self.transform = transform
        self.isVertical = isVertical
        self.cellSize = cellSize
    }

    var normalWorld: SIMD3<Float> {
        simd_normalize(SIMD3(transform.columns.1.x, transform.columns.1.y, transform.columns.1.z))
    }

    var centerWorld: SIMD3<Float> { worldPoint(center.x, center.z) }

    func worldPoint(_ lx: Float, _ lz: Float) -> SIMD3<Float> {
        let p = transform * SIMD4<Float>(lx, 0, lz, 1)
        return SIMD3(p.x, p.y, p.z)
    }

    static func key(_ i: Int32, _ j: Int32) -> Int64 {
        (Int64(i) << 32) | Int64(UInt32(bitPattern: j))
    }

    /// Le point local (lx, lz) est-il dans le rectangle (tourné) de l'étendue du plan ?
    func contains(_ lx: Float, _ lz: Float) -> Bool {
        let dx = lx - center.x, dz = lz - center.z
        let c = cos(-extentRot), s = sin(-extentRot)
        let rx = c * dx - s * dz, rz = s * dx + c * dz
        return abs(rx) <= extentW / 2 && abs(rz) <= extentH / 2
    }

    /// Cellules (indices) couvrant la boîte englobante de l'étendue.
    func cellRange() -> (ClosedRange<Int32>, ClosedRange<Int32>)? {
        guard extentW > 0, extentH > 0 else { return nil }
        let r = 0.5 * sqrt(extentW * extentW + extentH * extentH)
        let i0 = Int32(floor((center.x - r) / cellSize)), i1 = Int32(floor((center.x + r) / cellSize))
        let j0 = Int32(floor((center.z - r) / cellSize)), j1 = Int32(floor((center.z + r) / cellSize))
        guard i1 >= i0, j1 >= j0 else { return nil }
        return (i0...i1, j0...j1)
    }

    func cellCenter(_ i: Int32, _ j: Int32) -> (Float, Float) {
        ((Float(i) + 0.5) * cellSize, (Float(j) + 0.5) * cellSize)
    }

    /// Ajoute une photo : chaque cellule visible enregistre résolution et angle.
    func integrate(_ cam: PhotoCamera, rules: CoverageRules) {
        guard let range = cellRange() else { return }
        let (ri, rj) = range
        let n = normalWorld
        let camPos = cam.position
        for i in ri {
            for j in rj {
                let (lx, lz) = cellCenter(i, j)
                guard contains(lx, lz) else { continue }
                let p = worldPoint(lx, lz)
                guard let proj = cam.project(p, margin: rules.margin) else { continue }
                let dist = proj.2
                let toCam = simd_normalize(camPos - p)
                let cosA = max(abs(simd_dot(toCam, n)), 0.05)
                let gsdMm = dist / cam.fx / cosA * 1000
                let k = Self.key(i, j)
                var c = cells[k] ?? CellCoverage()
                c.views += 1
                c.bestGsdMm = min(c.bestGsdMm, gsdMm)
                if gsdMm <= rules.bandGsdMax && cosA >= rules.bandCosMin { c.goodBand += 1 }
                if gsdMm <= rules.venueGsdMax && cosA >= rules.venueCosMin { c.goodVenue += 1 }
                cells[k] = c
            }
        }
        dirty = true
    }

    func resetCells() {
        cells = [:]
        dirty = true
    }

    func state(_ c: CellCoverage?, inBand: Bool, rules: CoverageRules) -> CellState {
        guard let c = c, c.views > 0 else { return .sombre }
        if inBand { return c.goodBand >= rules.bandViewsMin ? .ok : .faible }
        return c.goodVenue >= rules.venueViewsMin ? .ok : .faible
    }
}

/// Critères de couverture, issus des réglages.
struct CoverageRules {
    let bandGsdMax: Float
    let bandCosMin: Float
    let bandViewsMin: Int
    let venueGsdMax: Float
    let venueCosMin: Float
    let venueViewsMin: Int
    let margin: Float
    let bandDepth: Float

    init(_ s: CaptureSettings) {
        let c = s.couverture
        bandGsdMax = Float(c.bande_mm_par_px_max)
        bandCosMin = Float(cos(c.bande_angle_max_deg * .pi / 180))
        bandViewsMin = c.bande_vues_min
        venueGsdMax = Float(c.lieu_mm_par_px_max)
        venueCosMin = Float(cos(c.lieu_angle_max_deg * .pi / 180))
        venueViewsMin = c.lieu_vues_min
        margin = Float(c.marge_image)
        bandDepth = Float(c.bande_m)
    }
}

/// Le repère de la salle, défini par le mur LED choisi.
final class RoomModel {
    var ledAnchorID: UUID?
    var ledPoint = SIMD3<Float>(0, 0, 0)
    /// Normale horizontale du mur LED, orientée vers l'intérieur de la salle.
    var ledNormal = SIMD3<Float>(0, 0, 1)
    var floorY: Float?

    var isDefined: Bool { ledAnchorID != nil }

    /// Droite du spectateur qui regarde le mur LED.
    var right: SIMD3<Float> {
        let forward = -ledNormal
        return simd_normalize(simd_cross(forward, SIMD3<Float>(0, 1, 0)))
    }

    func setLED(_ s: SurfaceCoverage, cameraPosition: SIMD3<Float>) {
        ledAnchorID = s.anchorID
        ledPoint = s.centerWorld
        var n = s.normalWorld
        n.y = 0
        n = simd_normalize(n)
        if simd_dot(n, cameraPosition - ledPoint) < 0 { n = -n }
        ledNormal = n
    }

    /// Mur LED relu d'une capture reprise.
    func restore(point: SIMD3<Float>, normal: SIMD3<Float>, floorY: Float?, anchor: UUID?) {
        ledAnchorID = anchor ?? UUID()
        ledPoint = point
        ledNormal = normal
        self.floorY = floorY
    }

    func reset() {
        ledAnchorID = nil
        floorY = nil
    }

    /// Distance d'un point au plan du mur LED (positive dans la salle).
    func depthFromLED(_ p: SIMD3<Float>) -> Float { simd_dot(p - ledPoint, ledNormal) }

    func classify(_ s: SurfaceCoverage, cameraY: Float) -> SurfaceKey {
        if s.anchorID == ledAnchorID { return .mur_fond }
        if let c = s.classification, c == .sol || c == .plafond { return c }
        let n = s.normalWorld
        let cw = s.centerWorld
        if !s.isVertical {
            if let fy = floorY { return cw.y < fy + 0.5 ? .sol : .plafond }
            return cw.y < cameraY ? .sol : .plafond
        }
        guard isDefined else { return .autre }
        var nh = n
        nh.y = 0
        if simd_length(nh) < 1e-3 { return .autre }
        nh = simd_normalize(nh)
        let d = abs(simd_dot(nh, ledNormal))
        if d > 0.9 {
            return abs(depthFromLED(cw)) < 0.3 ? .mur_fond : .mur_entree
        }
        if d < 0.35 {
            return simd_dot(cw - ledPoint, right) < 0 ? .mur_gauche : .mur_droit
        }
        return .autre
    }

    /// Le point appartient-il à la bande à prolonger de sa surface ?
    func inBand(_ p: SIMD3<Float>, surface: SurfaceKey, depth: Float) -> Bool {
        guard isDefined else { return false }
        switch surface {
        case .mur_fond: return true
        case .sol, .plafond, .mur_gauche, .mur_droit:
            let d = depthFromLED(p)
            return d >= -0.05 && d <= depth
        default: return false
        }
    }
}
