import simd

/// Choix automatique du type de lieu (app ≥ 0.8.0, demande d'Arthur : « l'app choisit seule »).
///
/// Par défaut, lieu complexe (le cas le plus fréquent). Pendant la préparation, les plans détectés
/// par ARKit sont examinés : un seul signe de lieu complexe le confirme pour toute la capture ;
/// une salle n'est retenue que si on a vu un sol, au moins 3 murs plans selon 2 directions
/// perpendiculaires, et aucun signe de lieu complexe. Le choix se fige à la sortie de la préparation.
struct VenueKindDetector {
    struct Plane {
        let center: SIMD3<Float>
        let normal: SIMD3<Float>
        let width: Float
        let height: Float
        let vertical: Bool
        let facingDown: Bool?
        var area: Float { width * height }
    }

    enum Verdict: Equatable {
        case complexe(String)
        case salle(String)
        case incertain(String)
    }

    let rules: CaptureSettings.LieuComplexe

    func judge(_ planes: [Plane]) -> Verdict {
        let up = planes.filter { !$0.vertical && $0.facingDown != true }
        guard let floor = up.max(by: { $0.area < $1.area }), floor.area >= 4 else {
            return .incertain("Sol pas encore trouvé.")
        }
        let fy = floor.center.y
        let ceiling = planes.filter { !$0.vertical && $0.facingDown == true }.map { $0.center.y }.max()
        // 1. coursive : grand plan horizontal large, nettement au-dessus du sol
        for p in up where p.center.y > fy + Float(rules.coursive_hauteur_min_m)
            && p.area >= Float(rules.coursive_surface_min_m2) && min(p.width, p.height) >= Float(rules.coursive_largeur_min_m)
            && (ceiling.map { p.center.y < $0 - 0.5 } ?? true) {
            return .complexe(String(format: "coursive ou balcon à +%.1f m", p.center.y - fy))
        }
        // 2. gradins : marches montant de plus de auto_gradins_hauteur_m
        let steps = up.filter { $0.center.y > fy + 0.15 }.map { $0.center.y - fy }
        if let hi = steps.max(), hi >= Float(rules.auto_gradins_hauteur_m), steps.count >= 4 {
            return .complexe(String(format: "gradins jusqu'à +%.1f m", hi))
        }
        // 3. murs : plus de 2 directions, ou 2 directions non perpendiculaires (arc, pans coupés)
        let walls = planes.filter { $0.vertical && $0.area >= 2 }
        var dirs: [Float] = []   // angles en degrés, modulo 180
        for w in walls {
            var a = atan2(w.normal.x, w.normal.z) * 180 / .pi
            a = a < 0 ? a + 180 : a
            if a >= 180 { a -= 180 }
            if !dirs.contains(where: { angleGap($0, a) <= Float(rules.auto_murs_tolerance_deg) }) { dirs.append(a) }
        }
        if dirs.count > 2 {
            return .complexe("\(dirs.count) directions de murs (murs en angle ou en arc)")
        }
        if dirs.count == 2, abs(angleGap(dirs[0], dirs[1]) - 90) > Float(rules.auto_murs_tolerance_deg) {
            return .complexe("murs non perpendiculaires")
        }
        // 4. dimensions : grande portée au sol ou grande hauteur
        let span = max(floor.width, floor.height)
        if span > Float(rules.auto_portee_salle_max_m) {
            return .complexe(String(format: "sol de %.0f m", span))
        }
        if let c = ceiling, c - fy > Float(rules.auto_hauteur_salle_max_m) {
            return .complexe(String(format: "plafond à %.0f m", c - fy))
        }
        let big = walls.filter { $0.area >= 4 }
        if big.count >= 3 {
            return .salle("sol et \(big.count) murs plans à angle droit, sans gradins ni coursive")
        }
        return .incertain("Pas assez de murs vus pour reconnaître une salle.")
    }

    private func angleGap(_ a: Float, _ b: Float) -> Float {
        let d = abs(a - b).truncatingRemainder(dividingBy: 180)
        return min(d, 180 - d)
    }
}
