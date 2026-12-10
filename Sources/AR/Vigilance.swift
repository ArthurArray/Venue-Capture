import ARKit
import CoreVideo
import Foundation
import ImageIO
import simd

// Points de vigilance (app ≥ 0.9.0, demande d'Arthur : « que l'app sache ce qui pourra poser
// problème et sur quels points s'attarder »).
//
// La photogrammétrie échoue toujours aux mêmes endroits. L'app les repère pendant la capture,
// exige davantage de photos à ces endroits et y conduit la flèche :
// - relief : marches, sièges, arêtes, angles (cube non plan) ;
// - élément fin : garde-corps, câble, tube de pont (cube presque isolé) ;
// - motif répété : rangées de sièges identiques, bardage, grilles (l'appariement se trompe) ;
// - reflet : sol verni, vitre, métal (la luminosité change avec l'angle de vue) ;
// et, pour le lieu entier : raccords faibles entre zones (le modèle se coupe en morceaux),
// mires ChArUco repérées par l'iPhone (dérive du suivi, niveaux sans mire), éclairage qui
// scintille. Seuils : section « vigilance » de capture_defaults.json (non calibrés sur iPhone).

/// Risques d'un cube.
struct RiskFlags: OptionSet, Hashable {
    let rawValue: UInt8
    static let relief = RiskFlags(rawValue: 1)
    static let fin = RiskFlags(rawValue: 2)
    static let repetitif = RiskFlags(rawValue: 4)
    static let reflet = RiskFlags(rawValue: 8)

    static let all: [RiskFlags] = [.relief, .fin, .repetitif, .reflet]

    /// Nom court, pour la liste et l'export (couverture_lieu.json, capture.json).
    var key: String {
        switch self {
        case .relief: return "relief"
        case .fin: return "fin"
        case .repetitif: return "repetitif"
        case .reflet: return "reflet"
        default: return "?"
        }
    }

    var label: String {
        switch self {
        case .relief: return "Relief (marches, sièges, arêtes)"
        case .fin: return "Éléments fins (garde-corps, câbles, ponts)"
        case .repetitif: return "Motif répété (sièges identiques, grilles)"
        case .reflet: return "Reflets (sol verni, vitres, métal)"
        default: return "?"
        }
    }

    var advice: String {
        switch self {
        case .relief:
            return "Trois vues au moins, bien écartées : un pas de côté de 1 à 2 m entre deux photos, à moins de 8 m, et une vue plus haute ou plus basse pour voir le dessus et le devant des marches."
        case .fin:
            return "Approchez-vous (moins de 5 m) et tournez autour : trois angles différents, sur un fond qui contraste (pas le ciel ni un projecteur)."
        case .repetitif:
            return "Gardez dans chaque photo un repère unique (escalier, panneau, numéro de bloc, mire, garde-corps) et variez les angles : l'app demande des vues plus écartées ici."
        case .reflet:
            return "Changez franchement d'angle (plus en biais, plus haut) pour que le reflet bouge, évitez d'avoir les projecteurs en face ; si possible, éteignez ce qui se reflète."
        default:
            return ""
        }
    }

    /// Indice 0…3 (compteurs).
    var index: Int {
        switch self {
        case .relief: return 0
        case .fin: return 1
        case .repetitif: return 2
        default: return 3
        }
    }
}

/// Ce qu'un cube doit réunir pour être « modélisé », selon ses risques.
struct Exigence {
    var views: Int
    var parallax: Float
    var sigmaMm: Float
    var gsdMm: Float
}

// MARK: Motif répété (dans l'image)

extension DetailGrid {
    /// Autocorrélation d'une fenêtre carrée de l'image moyennée : score de périodicité (0 = aucune,
    /// ~1 = motif parfaitement répété). Un motif répété donne un second pic d'autocorrélation après
    /// un creux ; un dégradé, une arête ou une texture irrégulière n'en donnent pas.
    /// Réglé sur des images de synthèse (tests/vigilance_images_test.py : sièges vus de 6 à 20 m,
    /// bardage ; ni le mur uni, ni une texture irrégulière, ni une arête, ni un dégradé).
    static func periodicity(_ s: [Float], width sw: Int, x0: Int, y0: Int, size w: Int, maxLag: Int,
                            stdMin: Float, peakMin: Float, dipMin: Float) -> Float {
        let n = w * w
        var mean: Float = 0
        for y in y0..<(y0 + w) { for x in x0..<(x0 + w) { mean += s[y * sw + x] } }
        mean /= Float(n)
        var p = [Float](repeating: 0, count: n)
        var v: Float = 0
        for j in 0..<w {
            for i in 0..<w {
                let d = s[(y0 + j) * sw + x0 + i] - mean
                p[j * w + i] = d
                v += d * d
            }
        }
        v /= Float(n)
        guard v >= stdMin * stdMin, maxLag >= 3, maxLag < w else { return 0 }
        var best: Float = 0
        for axis in 0..<2 {
            var r = [Float](repeating: 0, count: maxLag + 1)
            for lag in 1...maxLag {
                var acc: Float = 0
                if axis == 0 {
                    for j in 0..<w { for i in 0..<(w - lag) { acc += p[j * w + i] * p[j * w + i + lag] } }
                } else {
                    for j in 0..<(w - lag) { for i in 0..<w { acc += p[j * w + i] * p[(j + lag) * w + i] } }
                }
                r[lag] = acc / Float(w * (w - lag)) / v
            }
            var lowest = r[1]
            for lag in 2...maxLag {
                if lag >= 3, r[lag] >= peakMin, lowest <= r[lag] - dipMin { best = max(best, r[lag]) }
                lowest = min(lowest, r[lag])
            }
        }
        return best
    }

    /// Score de motif répété par bloc, à partir de l'image moyennée (fenêtres de 32 px, pas de 8 px :
    /// chaque fenêtre note les blocs de sa partie centrale).
    static func repetition(small: [Float], width sw: Int, height sh: Int, cols: Int, rows: Int) -> [Float] {
        var rep = [Float](repeating: 0, count: cols * rows)
        let w = 32, st = 8
        guard sw >= w, sh >= w else { return rep }
        var y0 = 0
        while y0 + w <= sh {
            var x0 = 0
            while x0 + w <= sw {
                let s = periodicity(small, width: sw, x0: x0, y0: y0, size: w, maxLag: 16,
                                    stdMin: 4, peakMin: 0.45, dipMin: 0.45)
                if s > 0 {
                    // partie centrale de la fenêtre (étendue jusqu'au bord pour les fenêtres du bord)
                    let xa = x0 == 0 ? 0 : x0 + (w - st) / 2
                    let xb = x0 + w + st > sw ? sw : x0 + (w + st) / 2
                    let ya = y0 == 0 ? 0 : y0 + (w - st) / 2
                    let yb = y0 + w + st > sh ? sh : y0 + (w + st) / 2
                    let bx0 = xa * cols / sw, bx1 = min(cols - 1, max(bx0, (xb - 1) * cols / sw))
                    let by0 = ya * rows / sh, by1 = min(rows - 1, max(by0, (yb - 1) * rows / sh))
                    for by in by0...by1 {
                        for bx in bx0...bx1 { rep[by * cols + bx] = max(rep[by * cols + bx], s) }
                    }
                }
                x0 += st
            }
            y0 += st
        }
        return rep
    }

    /// Score de motif répété du bloc qui contient (u, v), en fractions de l'image ; nil si non mesuré.
    func repeatAt(_ fu: Float, _ fv: Float) -> Float? {
        guard repeatScore.count == cols * rows else { return nil }
        let i = Int(fu * Float(cols)), j = Int(fv * Float(rows))
        guard i >= 0, j >= 0, i < cols, j < rows else { return nil }
        return repeatScore[j * cols + i]
    }
}

// MARK: Éclairage qui scintille

/// Lampes et écrans LED pilotés en PWM, tubes fluorescents : avec l'obturateur ligne par ligne,
/// des bandes claires et sombres traversent l'image et défilent d'une image à l'autre. On compare
/// le profil de luminance par ligne de deux images successives, téléphone immobile : la scène ne
/// bouge pas, seules les bandes bougent.
enum Flicker {
    /// Luminance moyenne par ligne du capteur (bins lignes), divisée par la moyenne de l'image.
    static func rowProfile(_ buffer: CVPixelBuffer, bins: Int = 240) -> [Float]? {
        CVPixelBufferLockBaseAddress(buffer, .readOnly)
        defer { CVPixelBufferUnlockBaseAddress(buffer, .readOnly) }
        guard CVPixelBufferGetPlaneCount(buffer) >= 1,
              let base = CVPixelBufferGetBaseAddressOfPlane(buffer, 0) else { return nil }
        let w = CVPixelBufferGetWidthOfPlane(buffer, 0)
        let h = CVPixelBufferGetHeightOfPlane(buffer, 0)
        let bpr = CVPixelBufferGetBytesPerRowOfPlane(buffer, 0)
        guard h >= bins, w >= 64 else { return nil }
        let p = base.assumingMemoryBound(to: UInt8.self)
        let xs = max(1, w / 160)
        var out = [Float](repeating: 0, count: bins)
        var total: Float = 0
        for b in 0..<bins {
            let y = b * h / bins + (h / bins) / 2
            let row = p + y * bpr
            var s = 0, n = 0
            var x = xs / 2
            while x < w { s += Int(row[x]); n += 1; x += xs }
            out[b] = Float(s) / Float(max(n, 1))
            total += out[b]
        }
        let mean = total / Float(bins)
        guard mean > 8 else { return nil }   // image trop sombre pour juger
        return out.map { $0 / mean }
    }

    /// Amplitude (%) de la variation périodique entre deux profils, et si elle est périodique.
    static func compare(_ a: [Float], _ b: [Float]) -> (pct: Float, periodic: Bool) {
        let n = min(a.count, b.count)
        guard n >= 60 else { return (0, false) }
        let d = (0..<n).map { b[$0] - a[$0] }
        // retire la tendance lente (exposition, petit mouvement) : moyenne glissante sur n/4
        let half = n / 8
        var e = [Float](repeating: 0, count: n)
        for i in 0..<n {
            let lo = max(0, i - half), hi = min(n - 1, i + half)
            var s: Float = 0
            for j in lo...hi { s += d[j] }
            e[i] = d[i] - s / Float(hi - lo + 1)
        }
        let v = e.reduce(0) { $0 + $1 * $1 } / Float(n)
        guard v > 0 else { return (0, false) }
        let pct = sqrt(v) * 100
        var lowest: Float = 1
        var periodic = false
        for lag in 2..<(n / 3) {
            var acc: Float = 0
            for i in 0..<(n - lag) { acc += e[i] * e[i + lag] }
            let r = acc / Float(n - lag) / v
            if lag >= 4, r >= 0.4, lowest <= r - 0.6 { periodic = true; break }
            lowest = min(lowest, r)
        }
        return (pct, periodic)
    }
}

// MARK: Mires ChArUco repérées par l'iPhone

/// Les mires imprimées (planche M2) servent d'images de référence ARKit : l'iPhone sait où elles
/// sont, combien de photos les voient de près, et à chaque nouveau passage devant une mire déjà
/// repérée, de combien le suivi a dérivé (fermeture de boucle).
final class MireTracker {
    struct Sighting {
        let number: Int
        let position: SIMD3<Float>
        let path: Float
        let frame: Int
        let photos: Int
        let time: TimeInterval
    }

    struct Drift {
        let number: Int
        let meters: Float
        let path: Float
        let photos: Int
    }

    enum Event {
        case none
        case first(Int)
        case loop(Int, Float, Float)     // mire, écart (m), marche depuis le premier passage (m)
    }

    let settings: CaptureSettings
    private(set) var referenceImages: Set<ARReferenceImage> = []
    private(set) var ready = false
    private(set) var unavailable: String?
    /// Premier passage de chaque mire dans le repère AR courant.
    private(set) var first: [Int: Sighting] = [:]
    private(set) var sightings: [Sighting] = []
    private(set) var drifts: [Drift] = []
    /// Photos qui voient chaque mire assez près pour le traitement (repère courant).
    private(set) var photosPerMire: [Int: Int] = [:]
    private var lastSeen: [Int: TimeInterval] = [:]

    init(settings: CaptureSettings) { self.settings = settings }

    var enabled: Bool { settings.vigilance.actif && settings.vigilance.mires_detection }

    /// Côté de carré (m) de la mire n (1…8).
    func square(_ n: Int) -> Float {
        let f = settings.vigilance.mires_formats_carre_m
        return Float(n >= 1 && n <= f.count ? f[n - 1] : settings.mires.carre_m)
    }

    /// Charge les images (Resources/mires/mire_n.png) et les fait valider par ARKit ; une image
    /// refusée est simplement retirée (une image invalide ferait échouer toute la session).
    func prepare(_ done: @escaping () -> Void) {
        guard enabled else { unavailable = "désactivé dans les réglages"; done(); return }
        let count = max(0, min(settings.mires.mires.count, settings.vigilance.mires_formats_carre_m.count))
        var candidates: [ARReferenceImage] = []
        for n in 1...max(1, count) where count > 0 {
            let url = Bundle.main.url(forResource: "mire_\(n)", withExtension: "png")
                ?? Bundle.main.url(forResource: "mire_\(n)", withExtension: "png", subdirectory: "mires")
            guard let url = url, let src = CGImageSourceCreateWithURL(url as CFURL, nil),
                  let img = CGImageSourceCreateImageAtIndex(src, 0, nil) else { continue }
            let r = ARReferenceImage(img, orientation: .up, physicalWidth: CGFloat(square(n) * 5))
            r.name = "mire_\(n)"
            candidates.append(r)
        }
        guard !candidates.isEmpty else { unavailable = "images des mires absentes"; done(); return }
        let group = DispatchGroup()
        let lock = NSLock()
        var ok: Set<ARReferenceImage> = []
        for r in candidates {
            group.enter()
            r.validate { error in
                if error == nil { lock.lock(); ok.insert(r); lock.unlock() }
                group.leave()
            }
        }
        group.notify(queue: .main) { [weak self] in
            guard let self = self else { return }
            self.referenceImages = ok
            self.ready = true
            if ok.isEmpty { self.unavailable = "images refusées par ARKit" }
            done()
        }
    }

    static func number(_ name: String?) -> Int? {
        guard let name = name, name.hasPrefix("mire_") else { return nil }
        return Int(name.dropFirst(5))
    }

    /// Nouveau repère AR : les positions ne sont plus comparables.
    func resetFrame() {
        first = [:]
        photosPerMire = [:]
        lastSeen = [:]
    }

    /// Mire détectée par ARKit à la position p.
    func observe(_ n: Int, at p: SIMD3<Float>, path: Float, frame: Int, photos: Int, now: TimeInterval) -> Event {
        let vg = settings.vigilance
        if let t = lastSeen[n], now - t < vg.mires_redetection_s { return .none }
        lastSeen[n] = now
        let s = Sighting(number: n, position: p, path: path, frame: frame, photos: photos, time: now)
        sightings.append(s)
        guard let f = first[n] else {
            first[n] = s
            return .first(n)
        }
        let walked = path - f.path
        guard walked >= Float(vg.derive_parcours_min_m) else { return .none }
        let d = simd_length(p - f.position)
        drifts.append(Drift(number: n, meters: d, path: walked, photos: photos - f.photos))
        return .loop(n, d, walked)
    }

    /// Une photo : les mires repérées qu'elle voit d'assez près comptent une vue de plus.
    func countPhoto(_ cam: PhotoCamera) {
        let k = Float(settings.vigilance.mires_distance_photo_par_carre)
        for (n, s) in first {
            guard let pr = cam.project(s.position, margin: 0.05), pr.2 <= k * square(n) else { continue }
            photosPerMire[n, default: 0] += 1
        }
    }

    var maxDrift: Drift? { drifts.max { $0.meters < $1.meters } }

    func export() -> [String: Any] {
        [
            "detection": enabled ? (unavailable ?? "active") : "désactivée",
            "reperees": first.keys.sorted(),
            "passages": sightings.map { s -> [String: Any] in
                ["mire": s.number, "position_ar": [Double(s.position.x), Double(s.position.y), Double(s.position.z)],
                 "ar_frame": s.frame, "apres_photos": s.photos, "marche_m": Double((s.path * 10).rounded() / 10)]
            },
            "derives": drifts.map { d -> [String: Any] in
                ["mire": d.number, "ecart_cm": Double((d.meters * 1000).rounded() / 10),
                 "marche_m": Double(d.path.rounded()), "photos": d.photos]
            },
            "photos_par_mire": Dictionary(uniqueKeysWithValues: photosPerMire.map { ("\($0.key)", $0.value) }),
        ]
    }
}

// MARK: Liste des points de vigilance

/// Un point de vigilance affiché à l'opérateur : quoi, pourquoi, que faire, où.
struct VigilanceItem: Identifiable {
    enum Level: Int, Comparable {
        case bloquant = 0, important, conseil
        static func < (a: Level, b: Level) -> Bool { a.rawValue < b.rawValue }
    }
    let id: String
    let level: Level
    let title: String
    let detail: String
    /// Endroit vers lequel la flèche conduit si on touche le point.
    var target: SIMD3<Float>? = nil
}

/// Raccord entre deux zones voisines (lieu complexe) : photos qui voient les deux à la fois.
struct ZoneLink {
    let a: VenueZoneKey
    let b: VenueZoneKey
    let photos: Int
}
