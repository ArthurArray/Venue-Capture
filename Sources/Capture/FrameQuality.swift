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
