import CoreVideo
import Foundation

/// Mesures rapides sur le plan de luminance de l'image (format YCbCr bi-planaire d'ARKit).
struct FrameQuality {
    /// Variance du laplacien sur une version sous-échantillonnée : plus c'est haut, plus c'est net.
    var sharpness: Double
    /// Pourcentage de pixels écrêtés (noirs ou blancs purs).
    var clippedPct: Double

    static func measure(_ buffer: CVPixelBuffer, targetWidth: Int = 640) -> FrameQuality {
        CVPixelBufferLockBaseAddress(buffer, .readOnly)
        defer { CVPixelBufferUnlockBaseAddress(buffer, .readOnly) }
        guard CVPixelBufferGetPlaneCount(buffer) >= 1,
              let base = CVPixelBufferGetBaseAddressOfPlane(buffer, 0) else {
            return FrameQuality(sharpness: 0, clippedPct: 0)
        }
        let w = CVPixelBufferGetWidthOfPlane(buffer, 0)
        let h = CVPixelBufferGetHeightOfPlane(buffer, 0)
        let bpr = CVPixelBufferGetBytesPerRowOfPlane(buffer, 0)
        let p = base.assumingMemoryBound(to: UInt8.self)
        let step = max(1, w / targetWidth)
        var sum = 0.0, sum2 = 0.0, n = 0.0
        var clipped = 0, total = 0
        var y = step
        while y < h - step {
            var x = step
            let row = p + y * bpr
            while x < w - step {
                let c = Int(row[x])
                let lap = 4 * c - Int(row[x - step]) - Int(row[x + step])
                    - Int((p + (y - step) * bpr)[x]) - Int((p + (y + step) * bpr)[x])
                let l = Double(lap)
                sum += l
                sum2 += l * l
                n += 1
                if c <= 3 || c >= 252 { clipped += 1 }
                total += 1
                x += step
            }
            y += step
        }
        guard n > 0 else { return FrameQuality(sharpness: 0, clippedPct: 0) }
        let mean = sum / n
        return FrameQuality(sharpness: sum2 / n - mean * mean,
                            clippedPct: Double(clipped) / Double(max(total, 1)) * 100)
    }
}

/// Détail de l'image par blocs (app ≥ 0.6.0) : la stéréo du traitement ne mesure une surface
/// que si elle porte assez de motif. Image moyennée par carrés (le bruit du capteur s'efface),
/// puis, par bloc, moyenne de |laplacien| (contraste local) et luminance moyenne (0-255).
struct DetailGrid {
    let cols: Int
    let rows: Int
    var contrast: [Float]
    var luma: [Float]
    /// Motif répété par bloc (0-1, app ≥ 0.9.0) ; vide si non mesuré (anciennes captures).
    var repeatScore: [Float] = []
    /// Luminance moyenne de l'image : les reflets se jugent en luminance relative.
    var meanLuma: Float = 0

    /// Bloc qui contient le point (u, v) exprimé en fractions de l'image (0-1).
    func at(_ fu: Float, _ fv: Float) -> (contrast: Float, luma: Float)? {
        let i = Int(fu * Float(cols)), j = Int(fv * Float(rows))
        guard i >= 0, j >= 0, i < cols, j < rows else { return nil }
        return (contrast[j * cols + i], luma[j * cols + i])
    }

    /// - Parameters:
    ///   - average: côté des carrés de moyenne, en pixels de l'image d'origine.
    static func measure(_ buffer: CVPixelBuffer, cols: Int = 32, rows: Int = 24, average: Int = 12) -> DetailGrid? {
        CVPixelBufferLockBaseAddress(buffer, .readOnly)
        defer { CVPixelBufferUnlockBaseAddress(buffer, .readOnly) }
        guard CVPixelBufferGetPlaneCount(buffer) >= 1,
              let base = CVPixelBufferGetBaseAddressOfPlane(buffer, 0) else { return nil }
        let w = CVPixelBufferGetWidthOfPlane(buffer, 0)
        let h = CVPixelBufferGetHeightOfPlane(buffer, 0)
        let bpr = CVPixelBufferGetBytesPerRowOfPlane(buffer, 0)
        let p = base.assumingMemoryBound(to: UInt8.self)
        let a = max(2, average * w / 1920)      // carrés à l'échelle d'une image 1920 px
        let sw = w / a, sh = h / a
        guard sw >= 8, sh >= 6 else { return nil }
        // 1. image moyennée
        var small = [Float](repeating: 0, count: sw * sh)
        let inv = 1 / Float(a * a)
        for sy in 0..<sh {
            for sx in 0..<sw {
                var s = 0
                for y in (sy * a)..<(sy * a + a) {
                    let row = p + y * bpr
                    for x in (sx * a)..<(sx * a + a) { s += Int(row[x]) }
                }
                small[sy * sw + sx] = Float(s) * inv
            }
        }
        // 2. par bloc : |laplacien| moyen et luminance moyenne
        var contrast = [Float](repeating: 0, count: cols * rows)
        var luma = [Float](repeating: 0, count: cols * rows)
        var count = [Float](repeating: 0, count: cols * rows)
        for y in 0..<sh {
            for x in 0..<sw {
                let c = small[y * sw + x]
                let b = min(rows - 1, y * rows / sh) * cols + min(cols - 1, x * cols / sw)
                luma[b] += c
                count[b] += 1
                guard x > 0, y > 0, x < sw - 1, y < sh - 1 else { continue }
                let lap = 4 * c - small[y * sw + x - 1] - small[y * sw + x + 1]
                    - small[(y - 1) * sw + x] - small[(y + 1) * sw + x]
                contrast[b] += abs(lap)
            }
        }
        for b in 0..<(cols * rows) where count[b] > 0 {
            contrast[b] /= count[b]
            luma[b] /= count[b]
        }
        // 3. motif répété (sièges identiques, grilles), app ≥ 0.9.0
        let rep = repetition(small: small, width: sw, height: sh, cols: cols, rows: rows)
        return DetailGrid(cols: cols, rows: rows, contrast: contrast, luma: luma, repeatScore: rep,
                          meanLuma: luma.reduce(0, +) / Float(max(1, luma.count)))
    }
}
