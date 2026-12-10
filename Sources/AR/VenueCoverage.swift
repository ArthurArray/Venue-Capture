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
    // confiance (app ≥ 0.6.0)
    let precisionTargetMm: Float
    let sigmaPx: Float
    let stereoWidth: Float
    let detailMin: Float
    let lumaMin: Float
    let lidarSigmaMm: Float
    let lidarRange: Float
    /// cos de l'angle maximal entre la visée et la normale d'un sol, plafond ou mur.
    let cosIncidenceMin: Float
    /// Normales locales (relief, murs non plans).
    let normalsMin: Int
    let planarityMax: Float
    /// Points de vigilance (app ≥ 0.9.0) ; nil si désactivés.
    let vigilance: CaptureSettings.Vigilance?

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
        precisionTargetMm = Float(m.precision_cible_mm)
        sigmaPx = Float(max(0.05, m.precision_px))
        stereoWidth = Float(max(320, m.stereo_largeur_px))
        detailMin = Float(m.detail_min)
        lumaMin = Float(m.luminance_min)
        lidarSigmaMm = Float(m.lidar_precision_mm)
        lidarRange = Float(m.lidar_portee_m)
        cosIncidenceMin = cos(Float(s.couverture.lieu_angle_max_deg) * .pi / 180)
        normalsMin = max(4, s.lieu_complexe.normales_points_min)
        planarityMax = Float(s.lieu_complexe.normales_planeite_max)
        vigilance = s.vigilance.actif ? s.vigilance : nil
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
    var dists: [Float] = []       // distances de ces vues (m)
    var parallaxDeg: Float = 0
    var part: VenuePart = .volumes
    /// Précision attendue du relief (mm) : meilleure paire de vues, d'après la distance,
    /// l'écart angulaire et la résolution de la stéréo du traitement.
    var sigmaMm: Float = .infinity
    /// Plus fort détail (contraste local) vu dans les bonnes vues ; -1 = pas encore jugé.
    var detail: Float = -1
    /// Points LiDAR tombés dedans (mode LiDAR : profondeur mesurée, enregistrée).
    var lidar: Int = 0
    /// Moments des points (relatifs au centre du cube) : normale locale des murs courbes,
    /// des murs multiples et des gradins (lieu complexe, app ≥ 0.8.0).
    var mSum = SIMD3<Float>(0, 0, 0)
    var mSq = SIMD3<Float>(0, 0, 0)     // xx, yy, zz
    var mCross = SIMD3<Float>(0, 0, 0)  // xy, xz, yz
    var mCount = 0
    /// Normale locale (nil : trop peu de points ou cube non plan : marche, siège, angle).
    var normal: SIMD3<Float>?
    // Points de vigilance (app ≥ 0.9.0)
    /// Bonnes vues jugées pour le motif répété, et celles où il est répété.
    var repN: UInt16 = 0
    var repHits: UInt16 = 0
    /// Luminance relative à l'image (bloc / moyenne de l'image) la plus basse et la plus haute.
    var relLumaMin: Float = .infinity
    var relLumaMax: Float = 0
    /// Risques de forme (relief, élément fin), recalculés avec le pourtour.
    var geoRisks: UInt8 = 0

    mutating func addMoment(_ d: SIMD3<Float>) {
        mCount += 1
        mSum += d
        mSq += d * d
        mCross += SIMD3(d.x * d.y, d.x * d.z, d.y * d.z)
    }

    /// Normale du plan moyen des points du cube, s'ils sont assez plans.
    func fittedNormal(minPoints: Int, planarityMax: Float) -> SIMD3<Float>? {
        guard mCount >= minPoints else { return nil }
        let n = Float(mCount)
        let m = mSum / n
        let sq = mSq / n - m * m
        let cr = mCross / n - SIMD3(m.x * m.y, m.x * m.z, m.y * m.z)
        let c = simd_float3x3(SIMD3(sq.x, cr.x, cr.y), SIMD3(cr.x, sq.y, cr.z), SIMD3(cr.y, cr.z, sq.z))
        guard let e = smallestEigen(c), e.mid > 1e-4 else { return nil }   // étalé sur ≥ 1 cm
        return max(0, e.min) <= planarityMax * e.mid ? e.vector : nil
    }

    var known: Bool { support > 0 }

    mutating func addDirection(_ d: SIMD3<Float>, distance: Float, focalPx: Float, sigmaPx: Float) {
        for (i, e) in dirs.enumerated() {
            let c = max(-1, min(1, simd_dot(e, d)))
            let a = acos(c) * 180 / .pi
            parallaxDeg = max(parallaxDeg, a)
            let sinA = sqrt(max(0, 1 - c * c))
            if a > 1 {
                // erreur de profondeur d'une paire ≈ distance × (bruit angulaire) / sin(écart)
                let r = max(distance, dists[i])
                sigmaMm = min(sigmaMm, r * sigmaPx / focalPx / sinA * 1000)
            }
        }
        if dirs.count < 4 { dirs.append(d); dists.append(distance) }
    }

    mutating func clearViews() {
        views = 0; masked = 0; bestGsdMm = .infinity; dirs = []; dists = []; parallaxDeg = 0
        sigmaMm = .infinity; detail = -1
        repN = 0; repHits = 0; relLumaMin = .infinity; relLumaMax = 0
    }
}

/// Profondeur grossière vue par une photo, construite à partir des voxels connus :
/// sert à savoir si un voxel était caché derrière un autre (mode photos seules, sans LiDAR).
struct CoarseDepth {
    let cam: PhotoCamera
    let w: Int, h: Int
    var z: [Float]
    var photo: Int = 0            // numéro de la photo (ordre de la capture)
    var detail: DetailGrid? = nil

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
    /// Mode LiDAR (profondeur enregistrée et fusionnée au traitement) : les voxels qu'elle
    /// touche sont mesurés même sur une surface unie.
    var lidarRecorded = false
    /// Reprise (app ≥ 0.6.0) : voxels à refaire, avec le numéro de la première photo qui compte
    /// pour eux (les photos d'avant l'import sont ignorées pour ces voxels).
    private(set) var redo: [SIMD3<Int32>: Int] = [:]
    /// Lieu complexe (app ≥ 0.8.0) : murs reconnus sur le pourtour (multiples, courbes), normales
    /// locales pour l'angle de visée, zones par bloc et niveau. nil : salle « boîte », comme avant.
    var layout: VenueLayout?
    var complexRules: CaptureSettings.LieuComplexe?
    /// Pourtour : rayon du cube le plus éloigné du centre, par tranche d'azimut et de hauteur.
    private var envelope: [SIMD2<Int32>: Float] = [:]
    /// Raccords (app ≥ 0.9.0) : pour chaque photo du repère, un échantillon des cubes vus et
    /// leur nombre total, pour savoir quelles zones elle relie.
    private(set) var photoSeen: [(keys: [SIMD3<Int32>], total: Int)] = []
    /// Risques de forme : calcul étalé sur plusieurs appels (cubes par appel, position).
    private var geoCursor = 0
    var geoBatch = 8000

    init(rules: VenueRules) { self.rules = rules }

    var isComplex: Bool { layout != nil && complexRules != nil }

    func key(_ p: SIMD3<Float>) -> SIMD3<Int32> {
        SIMD3(Int32(floor(p.x / rules.voxel)), Int32(floor(p.y / rules.voxel)), Int32(floor(p.z / rules.voxel)))
    }

    func center(_ k: SIMD3<Int32>) -> SIMD3<Float> {
        (SIMD3<Float>(Float(k.x), Float(k.y), Float(k.z)) + 0.5) * rules.voxel
    }

    func reset() {
        voxels = [:]
        depths = []
        redo = [:]
        photoSeen = []
        dirty = true
    }

    /// Photos déjà prises oubliées (annulation, reprise) ; les voxels restent connus.
    func resetViews() {
        for k in Array(voxels.keys) {
            var v = voxels[k]!
            v.clearViews()
            voxels[k] = v
        }
        depths = []
        photoSeen = []
        dirty = true
    }

    /// Zones à reprendre (reprise.json du traitement), dans le repère AR courant : les voxels
    /// à moins de radius de ces points repartent de zéro, et un voxel est créé au centre de
    /// chaque zone (un trou du modèle n'a parfois aucun point AR).
    func setRedo(_ centers: [SIMD3<Float>], radius: Float, fromPhoto: Int) {
        redo = [:]
        let n = Int32(ceil(radius / rules.voxel))
        for c in centers {
            let kc = key(c)
            for dx in -n...n { for dy in -n...n { for dz in -n...n {
                let k = kc &+ SIMD3(dx, dy, dz)
                if simd_length(center(k) - c) <= radius { redo[k] = fromPhoto }
            } } }
            var v = voxels[kc] ?? VenueVoxel()
            v.support = max(v.support, rules.pointsMin)
            v.part = classify(center(kc), v)
            voxels[kc] = v
        }
        for k in Array(voxels.keys) where redo[k] != nil {
            var v = voxels[k]!
            v.clearViews()
            voxels[k] = v
        }
        dirty = true
    }

    var hasRedo: Bool { !redo.isEmpty }

    /// Ajoute des points de matière. Un voxel qui devient valide est confronté aux photos
    /// déjà prises : il hérite de leur couverture.
    func addPoints(_ pts: [SIMD3<Float>], lidar: Bool = false) {
        // normales locales : murs non plans (lieu complexe) et relief (points de vigilance)
        let moments = complexRules != nil || rules.vigilance != nil
        let nMin = rules.normalsMin
        for p in pts {
            let k = key(p)
            var v = voxels[k] ?? VenueVoxel()
            v.support += 1
            if lidar && lidarRecorded { v.lidar += 1 }
            if moments {
                v.addMoment(p - center(k))
                if v.mCount >= nMin, v.mCount % 4 == 0 || v.mCount == nMin {
                    v.normal = v.fittedNormal(minPoints: nMin, planarityMax: rules.planarityMax)
                }
            }
            if v.support == rules.pointsMin {
                v.part = classify(center(k), v)
                for d in depths where (redo[k] ?? 0) <= d.photo {
                    observe(&v, at: center(k), from: d, occlusion: true)
                }
                dirty = true
            }
            voxels[k] = v
        }
    }

    func isValid(_ v: VenueVoxel) -> Bool { v.support >= rules.pointsMin }

    func classify(_ p: SIMD3<Float>, _ v: VenueVoxel? = nil) -> VenuePart {
        if let f = floorY, p.y < f + 0.3 { return .sol }
        if let c = ceilingY, p.y > c - 0.4 { return .plafond }
        for (c, n) in walls where abs(simd_dot(p - c, n)) < 0.3 { return .murs }
        if isComplex, onEnvelope(p, normal: v?.normal) { return .murs }
        return .volumes
    }

    /// Tranche du pourtour (azimut, hauteur 1 m) d'un point.
    private func envelopeKey(_ p: SIMD3<Float>, _ l: VenueLayout, _ cr: CaptureSettings.LieuComplexe) -> SIMD2<Int32> {
        let w = Float(max(1, cr.enveloppe_secteur_deg)) * .pi / 180
        return SIMD2(Int32(floor((l.azimuth(p) + .pi) / w)), Int32(floor(p.y)))
    }

    /// Mur du pourtour : le plus loin du centre dans sa tranche, et vertical (ou sans normale
    /// fiable mais très près du bord). Reconnaît les murs multiples, en angle et en arc.
    private func onEnvelope(_ p: SIMD3<Float>, normal: SIMD3<Float>?) -> Bool {
        guard let l = layout, let cr = complexRules else { return false }
        guard let rmax = envelope[envelopeKey(p, l, cr)] else { return false }
        let r = simd_length(SIMD2(p.x - l.center.x, p.z - l.center.y))
        guard r >= rmax - Float(cr.enveloppe_marge_m), r > 2 else { return false }
        if let n = normal { return abs(n.y) < 0.35 }
        return r >= rmax - rules.voxel
    }

    /// Normale d'un sol, plafond ou mur (nil pour les volumes : gradins, objets).
    /// Lieu complexe : normale locale des points pour les murs hors plans ARKit (courbes,
    /// en biais) et pour les volumes plans (dessus des coursives, contremarches larges).
    func surfaceNormal(_ p: SIMD3<Float>, part: VenuePart, voxel: VenueVoxel? = nil) -> SIMD3<Float>? {
        switch part {
        case .sol: return SIMD3(0, 1, 0)
        case .plafond: return SIMD3(0, -1, 0)
        case .murs:
            for (c, n) in walls where abs(simd_dot(p - c, n)) < 0.3 { return n }
            return isComplex ? voxel?.normal : nil
        case .volumes: return isComplex ? voxel?.normal : nil
        }
    }

    /// Recalcule le pourtour (lieu complexe) puis le rôle de chaque cube.
    func reclassify() {
        if let l = layout, let cr = complexRules {
            var env: [SIMD2<Int32>: Float] = [:]
            for (k, v) in voxels where isValid(v) {
                let p = center(k)
                if let f = floorY, p.y < f + 0.3 { continue }
                if let c = ceilingY, p.y > c - 0.4 { continue }
                let r = simd_length(SIMD2(p.x - l.center.x, p.z - l.center.y))
                let ek = envelopeKey(p, l, cr)
                if r > (env[ek] ?? 0) { env[ek] = r }
            }
            envelope = env
        } else {
            envelope = [:]
        }
        for k in Array(voxels.keys) {
            var v = voxels[k]!
            guard isValid(v) else { continue }
            let part = classify(center(k), v)
            if part != v.part { v.part = part; voxels[k] = v; dirty = true }
        }
        updateGeoRisks()
    }

    // MARK: Points de vigilance (app ≥ 0.9.0)

    /// Risques de forme : élément fin (cubes voisins alignés sur une ligne : garde-corps, tube,
    /// poutre) et relief (cube non plan). Voisinage de 5 × 5 × 5 cubes (± 50 cm) : un élément
    /// fin y dessine une ligne (deuxième valeur propre ≤ fin_linearite_max × la première), un sol,
    /// un mur ou un gradin une surface. Calcul étalé : geoBatch cubes par appel.
    func updateGeoRisks() {
        guard let vg = rules.vigilance else { return }
        let keys = Array(voxels.keys)
        guard !keys.isEmpty else { return }
        if geoCursor >= keys.count { geoCursor = 0 }
        let end = min(keys.count, geoCursor + geoBatch)
        for k in keys[geoCursor..<end] {
            guard var v = voxels[k], isValid(v) else { continue }
            var r: RiskFlags = []
            if v.part != .sol && v.part != .plafond {
                if v.support >= vg.fin_points_min, let lin = lineness(k, maxNeighbors: vg.fin_voisins_max),
                   lin <= Float(vg.fin_linearite_max) {
                    r.insert(.fin)
                }
                if !r.contains(.fin), v.normal == nil, v.mCount >= rules.normalsMin { r.insert(.relief) }
            }
            if r.rawValue != v.geoRisks { v.geoRisks = r.rawValue; voxels[k] = v; dirty = true }
        }
        geoCursor = end
    }

    /// Rapport des deux plus grandes valeurs propres des cubes voisins (± 2 cubes) : proche de 0
    /// pour une ligne, de 1 pour une surface ; nil si trop peu ou trop de voisins.
    private func lineness(_ k: SIMD3<Int32>, maxNeighbors: Int) -> Float? {
        var pts: [SIMD3<Float>] = [SIMD3<Float>(0, 0, 0)]
        for dx in Int32(-2)...2 {
            for dy in Int32(-2)...2 {
                for dz in Int32(-2)...2 where dx != 0 || dy != 0 || dz != 0 {
                    if let w = voxels[k &+ SIMD3(dx, dy, dz)], isValid(w) {
                        pts.append(SIMD3(Float(dx), Float(dy), Float(dz)))
                        if pts.count > maxNeighbors + 1 { return nil }
                    }
                }
            }
        }
        guard pts.count >= 3 else { return nil }
        let n = Float(pts.count)
        let m = pts.reduce(SIMD3<Float>(0, 0, 0), +) / n
        var sq = SIMD3<Float>(0, 0, 0), cr = SIMD3<Float>(0, 0, 0)
        for p in pts {
            let d = p - m
            sq += d * d
            cr += SIMD3(d.x * d.y, d.x * d.z, d.y * d.z)
        }
        sq /= n
        cr /= n
        let c = simd_float3x3(SIMD3(sq.x, cr.x, cr.y), SIMD3(cr.x, sq.y, cr.z), SIMD3(cr.y, cr.z, sq.z))
        // valeurs propres d'une matrice symétrique 3 × 3 (méthode trigonométrique)
        let q = (sq.x + sq.y + sq.z) / 3
        let p1 = cr.x * cr.x + cr.y * cr.y + cr.z * cr.z
        let p2 = (sq.x - q) * (sq.x - q) + (sq.y - q) * (sq.y - q) + (sq.z - q) * (sq.z - q) + 2 * p1
        let pp = sqrt(p2 / 6)
        guard pp > 1e-6 else { return 1 }
        let b = (c - simd_float3x3(diagonal: SIMD3(repeating: q))) * (1 / pp)
        let phi = acos(max(-1, min(1, simd_determinant(b) / 2))) / 3
        let e1 = q + 2 * pp * cos(phi)
        let e3 = q + 2 * pp * cos(phi + 2 * .pi / 3)
        let e2 = 3 * q - e1 - e3
        return e1 > 1e-6 ? e2 / e1 : 1
    }

    /// Risques d'un cube : forme (relief, fin) et image (motif répété, reflet).
    func risks(_ v: VenueVoxel) -> RiskFlags {
        guard let vg = rules.vigilance else { return [] }
        var r = RiskFlags(rawValue: v.geoRisks)
        if v.repN >= 2, Float(v.repHits) >= Float(vg.repetition_part_vues) * Float(v.repN) { r.insert(.repetitif) }
        if v.relLumaMin >= 0.15, v.relLumaMax >= Float(vg.reflet_luminance_rel_min),
           v.relLumaMax / v.relLumaMin >= Float(vg.reflet_rapport) {
            r.insert(.reflet)
        }
        return r
    }

    /// Exigence d'un cube selon ses risques (vues, écart, précision, résolution).
    func requirement(_ r: RiskFlags) -> Exigence {
        var e = Exigence(views: rules.viewsMin, parallax: rules.parallaxMin, sigmaMm: rules.precisionTargetMm,
                         gsdMm: rules.gsdMax)
        guard let vg = rules.vigilance, !r.isEmpty else { return e }
        if r.contains(.relief) {
            e.views = max(e.views, vg.relief_vues_min)
            e.parallax = max(e.parallax, Float(vg.relief_parallaxe_deg))
            e.sigmaMm = min(e.sigmaMm, Float(vg.relief_precision_mm))
        }
        if r.contains(.fin) {
            e.views = max(e.views, vg.fin_vues_min)
            e.parallax = max(e.parallax, Float(vg.fin_parallaxe_deg))
            e.gsdMm = min(e.gsdMm, Float(vg.fin_mm_par_px_max))
        }
        if r.contains(.repetitif) {
            e.views = max(e.views, vg.repetition_vues_min)
            e.parallax = max(e.parallax, Float(vg.repetition_parallaxe_deg))
        }
        if r.contains(.reflet) {
            e.views = max(e.views, vg.reflet_vues_min)
            e.parallax = max(e.parallax, Float(vg.reflet_parallaxe_deg))
        }
        e.views = min(e.views, 4)   // 4 directions gardées par cube
        return e
    }

    /// Cube à risque pas encore modélisé : jaune dans l'image, prioritaire pour la flèche.
    func isVigilance(_ v: VenueVoxel) -> Bool {
        let st = state(v)
        return (st == .faible || st == .masque) && !risks(v).isEmpty
    }

    /// Raccords entre zones voisines (lieu complexe) : photos qui voient les deux zones à la fois,
    /// avec assez de cubes de chacune. Renvoie aussi les zones isolées (reliées à aucune autre).
    func zoneLinks(present: [VenueZoneKey]) -> (weak: [ZoneLink], isolated: [VenueZoneKey]) {
        guard let l = layout, let vg = rules.vigilance, present.count >= 2 else { return ([], []) }
        let presentSet = Set(present)
        var strength: [VenueZoneKey: [VenueZoneKey: Int]] = [:]
        for ph in photoSeen where !ph.keys.isEmpty {
            var counts: [VenueZoneKey: Int] = [:]
            for k in ph.keys {
                guard let v = voxels[k] else { continue }
                counts[l.zone(of: center(k), part: v.part), default: 0] += 1
            }
            let scale = Float(ph.total) / Float(ph.keys.count)
            let seen = counts.filter { presentSet.contains($0.key) && Float($0.value) * scale >= Float(vg.raccord_cubes_min) }
                .map { $0.key }
            guard seen.count >= 2 else { continue }
            for i in 0..<seen.count {
                for j in 0..<seen.count where j != i {
                    strength[seen[i], default: [:]][seen[j], default: 0] += 1
                }
            }
        }
        func s(_ a: VenueZoneKey, _ b: VenueZoneKey) -> Int { strength[a]?[b] ?? 0 }
        let need = max(1, vg.raccord_photos_min)
        // composantes reliées (raccords suffisants, voisines ou non)
        var parent = Dictionary(uniqueKeysWithValues: present.map { ($0, $0) })
        func find(_ x: VenueZoneKey) -> VenueZoneKey {
            var r = x
            while let p = parent[r], p != r { r = p }
            return r
        }
        for a in present {
            for (b, n) in strength[a] ?? [:] where n >= need && presentSet.contains(b) {
                let ra = find(a), rb = find(b)
                if ra != rb { parent[ra] = rb }
            }
        }
        var sizes: [VenueZoneKey: Int] = [:]
        for z in present { sizes[find(z), default: 0] += 1 }
        let main = sizes.max { $0.value < $1.value }?.key
        let isolated = present.filter { find($0) != main }
        // raccords faibles entre zones voisines
        func adjacent(_ a: VenueZoneKey, _ b: VenueZoneKey) -> Bool {
            switch (a.kind, b.kind) {
            case (.bloc, .bloc):
                if a.level == b.level {
                    let d = abs(a.sector - b.sector)
                    return d == 1 || d == l.sectors - 1
                }
                return a.sector == b.sector && abs(a.level - b.level) == 1
            case (.terrain, .bloc): return b.level == 0
            default: return false
            }
        }
        var weak: [ZoneLink] = []
        for (i, a) in present.enumerated() {
            for b in present[(i + 1)...] {
                let (x, y) = a.kind.rawValue <= b.kind.rawValue ? (a, b) : (b, a)
                guard adjacent(x, y) else { continue }
                let n = s(x, y)
                if n < need { weak.append(ZoneLink(a: x, b: y, photos: n)) }
            }
        }
        // charpente : reliée aux tribunes par au moins une zone
        if let ch = present.first(where: { $0.kind == .charpente }) {
            let best = present.filter { $0.kind == .bloc }.map { s(ch, $0) }.max() ?? 0
            if best < need, let top = present.filter({ $0.kind == .bloc }).max(by: { $0.level < $1.level }) {
                weak.append(ZoneLink(a: top, b: ch, photos: best))
            }
        }
        return (weak.sorted { $0.photos < $1.photos }, isolated)
    }

    /// Avancement par zone (lieu complexe) : terrain, blocs × niveaux, charpente.
    func zoneStats() -> [VenueZoneStat] {
        guard let l = layout else { return [] }
        var by: [VenueZoneKey: VenueZoneStat] = [:]
        for (k, v) in voxels where isValid(v) {
            let p = center(k)
            let z = l.zone(of: p, part: v.part)
            var s = by[z] ?? VenueZoneStat(key: z, name: l.name(z))
            s.total += 1
            s.sum += p
            if state(v) == .ok { s.ok += 1 }
            by[z] = s
        }
        let minN = complexRules?.zone_cubes_min ?? 15
        return by.values.filter { $0.total >= minN }.sorted {
            ($0.key.kind.rawValue, $0.key.level, $0.key.sector) < ($1.key.kind.rawValue, $1.key.level, $1.key.sector)
        }
    }

    /// Haut des tribunes (y) : 95e centile des cubes de gradins (blocs, hors murs et plafond).
    func tribuneTopY(layout l: VenueLayout, minVoxels: Int = 30) -> Float? {
        var ys: [Float] = []
        for (k, v) in voxels where isValid(v) && v.part != .murs && v.part != .plafond {
            let p = center(k)
            if l.zone(of: p, part: v.part).kind == .bloc { ys.append(p.y) }
        }
        guard ys.count >= minVoxels else { return nil }
        ys.sort()
        return ys[min(ys.count - 1, Int(Float(ys.count) * 0.95))]
    }

    /// Bord intérieur des tribunes, par secteur : distance au centre des premiers cubes de gradins
    /// (5e centile des cubes de blocs au-dessus du sol, hors murs et plafond) ; nil si inconnu.
    func tribuneInnerRadius(layout l: VenueLayout, minVoxels: Int = 10) -> [Float?] {
        var r = Array(repeating: [Float](), count: l.sectors)
        let fy = floorY ?? -.infinity
        for (k, v) in voxels where isValid(v) && v.part != .murs && v.part != .plafond {
            let p = center(k)
            guard p.y > fy + 0.3, l.zone(of: p, part: v.part).kind == .bloc else { continue }
            r[l.sector(p)].append(l.radialDistance(p))
        }
        return r.map { a in
            guard a.count >= minVoxels else { return nil }
            let s = a.sorted()
            return s[Int(Float(s.count) * 0.05)]
        }
    }

    /// Milieu (x, z) du sol principal vu par l'AR (centre du terrain), s'il est assez grand.
    func floorCenter(minVoxels: Int) -> SIMD2<Float>? {
        var lo = SIMD2<Float>(.infinity, .infinity), hi = -lo
        var n = 0
        for (k, v) in voxels where isValid(v) && v.part == .sol {
            let p = center(k)
            lo = simd_min(lo, SIMD2(p.x, p.z))
            hi = simd_max(hi, SIMD2(p.x, p.z))
            n += 1
        }
        return n >= minVoxels ? (lo + hi) / 2 : nil
    }

    /// Le cube appartient-il à la zone ?
    func inZone(_ k: SIMD3<Int32>, _ v: VenueVoxel, _ z: VenueZoneKey) -> Bool {
        guard let l = layout else { return true }
        return l.zone(of: center(k), part: v.part) == z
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
    /// photo : numéro de la photo dans la capture ; detail : détail de l'image par blocs.
    func integrate(_ cam: PhotoCamera, lidar: DepthView? = nil, lidarTolerance: Float = 0.15,
                   photo: Int = Int.max, detail: DetailGrid? = nil) {
        var d = coarseDepth(cam)
        d.photo = photo
        d.detail = detail
        depths.append(d)
        var seen: [SIMD3<Int32>] = []
        for k in Array(voxels.keys) {
            var v = voxels[k]!
            guard isValid(v) else { continue }
            if let from = redo[k], photo < from { continue }
            let p = center(k)
            if let l = lidar, let hidden = l.occludes(p, tolerance: lidarTolerance), hidden {
                if cam.project(p, margin: rules.margin) != nil { v.masked += 1; voxels[k] = v }
                continue
            }
            let before = v.views
            if observe(&v, at: p, from: d, occlusion: true) { voxels[k] = v }
            if v.views > before { seen.append(k) }
        }
        // raccords : échantillon des cubes vus par la photo
        let cap = max(50, rules.vigilance?.raccord_echantillon ?? 600)
        if seen.count > cap {
            let step = Double(seen.count) / Double(cap)
            seen = (0..<cap).map { seen[Int(Double($0) * step)] }
            photoSeen.append((seen, Int(Double(cap) * step)))
        } else {
            photoSeen.append((seen, seen.count))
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
        // sol, plafond, mur vus trop en biais : la stéréo ne les mesure pas (mesuré sur la salle
        // de synthèse : plafond vert reconstruit à 87 % sans ce critère, 94 % avec)
        var frontal = true
        if let n = surfaceNormal(p, part: v.part, voxel: v) {
            frontal = abs(simd_dot(simd_normalize(cam.position - p), n)) >= rules.cosIncidenceMin
        }
        if gsd <= rules.gsdMax && frontal {
            let focal = cam.fx * rules.stereoWidth / max(cam.width, 1)
            v.addDirection(simd_normalize(cam.position - p), distance: dist, focalPx: focal, sigmaPx: rules.sigmaPx)
            let fu = proj.0 / cam.width, fv = proj.1 / cam.height
            if let g = d.detail, let b = g.at(fu, fv) {
                // trop sombre : le bruit domine, la stéréo ne mesure rien de fiable
                v.detail = max(v.detail, b.luma < rules.lumaMin ? 0 : b.contrast)
                if let vg = rules.vigilance {
                    if let r = g.repeatAt(fu, fv), v.repN < 60000 {
                        v.repN += 1
                        if r >= Float(vg.repetition_seuil) { v.repHits += 1 }
                    }
                    if g.meanLuma > 8 {
                        let rel = b.luma / g.meanLuma
                        v.relLumaMin = min(v.relLumaMin, rel)
                        v.relLumaMax = max(v.relLumaMax, rel)
                    }
                }
            }
        }
        return true
    }

    /// Le LiDAR enregistré mesure ce voxel (portée courte, surface unie comprise).
    func lidarMeasured(_ v: VenueVoxel) -> Bool {
        lidarRecorded && v.lidar >= rules.pointsMin && v.dists.contains { $0 <= rules.lidarRange }
    }

    /// Précision attendue (mm), LiDAR compris ; .infinity = pas encore mesurable.
    func expectedSigma(_ v: VenueVoxel) -> Float {
        lidarMeasured(v) ? min(v.sigmaMm, rules.lidarSigmaMm) : v.sigmaMm
    }

    func state(_ v: VenueVoxel) -> CellState {
        if v.views == 0 { return v.masked > 0 ? .masque : .sombre }
        if lidarMeasured(v) { return .ok }
        // surface unie ou trop sombre dans toutes les bonnes vues : la stéréo n'y verra rien
        if v.detail >= 0 && v.detail < rules.detailMin { return .lisse }
        // exigence renforcée aux endroits difficiles (points de vigilance, app ≥ 0.9.0)
        let e = requirement(risks(v))
        let geometry = v.dirs.count >= e.views && v.parallaxDeg >= e.parallax && v.bestGsdMm <= e.gsdMm
        return geometry && v.sigmaMm <= e.sigmaMm ? .ok : .faible
    }

    /// Ce que la caméra apporterait si l'on déclenchait maintenant : nombre de voxels à
    /// compléter, visibles, non cachés et assez proches.
    func gain(_ cam: PhotoCamera) -> Int {
        let d = coarseDepth(cam)
        var n = 0
        let weight = max(1, Int((rules.vigilance?.poids_cible ?? 1).rounded()))
        for (k, v) in voxels where isValid(v) && state(v) != .ok {
            let p = center(k)
            let rk = risks(v)
            let e = requirement(rk)
            guard let proj = cam.project(p, margin: rules.margin), proj.2 <= rules.distanceMax,
                  proj.2 / cam.fx * 1000 <= rules.gsdMax else { continue }
            // surface unie : une vue de plus n'aide que de bien plus près (le motif apparaît)
            if state(v) == .lisse, proj.2 / cam.fx * 1000 > 0.6 * v.bestGsdMm { continue }
            if let n = surfaceNormal(p, part: v.part, voxel: v),
               abs(simd_dot(simd_normalize(cam.position - p), n)) < rules.cosIncidenceMin { continue }
            if let zb = d.depth(proj.0, proj.1) {
                let along = -(cam.transform.inverse * SIMD4<Float>(p, 1)).z
                if along > zb + 1.5 * rules.voxel + 0.03 * along { continue }
            }
            // une vue de plus n'aide que si elle s'écarte assez des vues déjà prises
            let dir = simd_normalize(cam.position - p)
            let far = v.dirs.allSatisfy { acos(max(-1, min(1, simd_dot($0, dir)))) * 180 / .pi >= e.parallax }
            // élément fin : une vue plus proche aide même sans nouvel angle
            let closer = v.bestGsdMm > e.gsdMm && proj.2 / cam.fx * 1000 <= e.gsdMm
            if far || closer { n += rk.isEmpty ? 1 : weight }
        }
        return n
    }

    struct Summary {
        var total = 0
        var ok = 0
        var faible = 0
        var sombre = 0
        var masque = 0
        var lisse = 0
        var byPart: [VenuePart: (ok: Int, total: Int)] = [:]
        /// Précision attendue médiane (mm) des voxels déjà mesurables, et part des voxels
        /// dont la précision attendue atteint la cible.
        var sigmaMedianMm: Float?
        var precisionOkPct: Double = 0
        var redoTotal = 0
        var redoOk = 0
        /// Points de vigilance : cubes concernés et cubes déjà modélisés, par risque (RiskFlags.index).
        var riskTotal = [0, 0, 0, 0]
        var riskOk = [0, 0, 0, 0]
        var vigilanceLeft = 0
        var progress: Double { total > 0 ? Double(ok) / Double(total) : 0 }
        var lissePct: Double { total > 0 ? Double(lisse) / Double(total) : 0 }
        func part(_ p: VenuePart) -> Double? {
            guard let t = byPart[p], t.total > 0 else { return nil }
            return Double(t.ok) / Double(t.total)
        }
    }

    func summary() -> Summary {
        var s = Summary()
        var sig: [Float] = []
        var precOk = 0
        for (k, v) in voxels where isValid(v) {
            s.total += 1
            let st = state(v)
            let e = expectedSigma(v)
            if e.isFinite { sig.append(e) }
            if e <= rules.precisionTargetMm { precOk += 1 }
            if redo[k] != nil { s.redoTotal += 1; if st == .ok { s.redoOk += 1 } }
            let rk = risks(v)
            if !rk.isEmpty {
                for f in RiskFlags.all where rk.contains(f) {
                    s.riskTotal[f.index] += 1
                    if st == .ok { s.riskOk[f.index] += 1 }
                }
                if st == .faible || st == .masque { s.vigilanceLeft += 1 }
            }
            var t: (ok: Int, total: Int) = s.byPart[v.part] ?? (ok: 0, total: 0)
            t.total += 1
            switch st {
            case .ok: s.ok += 1; t.ok += 1
            case .faible: s.faible += 1
            case .masque: s.masque += 1
            case .lisse: s.lisse += 1
            default: s.sombre += 1
            }
            s.byPart[v.part] = t
        }
        if !sig.isEmpty { sig.sort(); s.sigmaMedianMm = sig[sig.count / 2] }
        s.precisionOkPct = s.total > 0 ? Double(precOk) / Double(s.total) : 0
        return s
    }

    static func name(_ st: CellState) -> String {
        switch st {
        case .ok: return "ok"
        case .faible: return "faible"
        case .lisse: return "lisse"
        case .masque: return "masque"
        case .sombre: return "sombre"
        case .hors: return "hors"
        }
    }

    /// Voxels exportés pour le traitement (couverture_lieu.json) : centre (repère AR), état,
    /// précision attendue (mm, -1 inconnue), détail (-1 non jugé).
    func exportRows() -> [[Any]] {
        var out: [[Any]] = []
        out.reserveCapacity(voxels.count)
        for (k, v) in voxels where isValid(v) {
            let p = center(k)
            let e = expectedSigma(v)
            out.append([(p.x * 1000).rounded() / 1000, (p.y * 1000).rounded() / 1000, (p.z * 1000).rounded() / 1000,
                        Self.name(state(v)), e.isFinite ? (e * 10).rounded() / 10 : -1,
                        v.detail >= 0 ? (v.detail * 100).rounded() / 100 : -1, Int(risks(v).rawValue)])
        }
        return out
    }

    /// Zone à compléter la plus intéressante : beaucoup de voxels à compléter, pas trop loin.
    /// Renvoie son centre et le nombre de voxels concernés.
    /// Les cubes à risque (points de vigilance) comptent poids_cible fois ; risk : seulement ce risque.
    func nextTarget(from c: SIMD3<Float>, cell: Float, zone: VenueZoneKey? = nil,
                    risk: RiskFlags? = nil) -> (SIMD3<Float>, Int)? {
        var bins: [SIMD3<Int32>: (SIMD3<Float>, Int, Float)] = [:]
        let w = Float(rules.vigilance?.poids_cible ?? 1)
        for (k, v) in voxels where isValid(v) && state(v) != .ok {
            if let z = zone, !inZone(k, v, z) { continue }
            let rk = risks(v)
            if let r = risk, !rk.contains(r) { continue }
            let p = center(k)
            let b = SIMD3<Int32>(Int32(floor(p.x / cell)), Int32(floor(p.y / cell)), Int32(floor(p.z / cell)))
            let e = bins[b] ?? (SIMD3<Float>(0, 0, 0), 0, 0)
            bins[b] = (e.0 + p, e.1 + 1, e.2 + (rk.isEmpty ? 1 : w))
        }
        var best: (SIMD3<Float>, Int, Float)?
        for (_, e) in bins where e.1 >= 3 {
            let p = e.0 / Float(e.1)
            let score = e.2 / (1 + simd_length(p - c))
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
            case .lisse: return 1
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
