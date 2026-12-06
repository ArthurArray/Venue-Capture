import SwiftUI
import simd

/// Passe « Tour d'objet » : avancement des deux tours de l'objet en cours.
struct TourPanel: View {
    @ObservedObject var controller: ARCaptureController

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            if let o = controller.tourObject {
                HStack {
                    Text(o.name).font(.caption.weight(.bold))
                    Spacer()
                    Text(controller.tourAimOK ? "Objet au centre" : "Gardez l'objet au centre (point jaune)")
                        .font(.caption)
                        .foregroundStyle(controller.tourAimOK ? .green : .orange)
                }
                tier("Tour à hauteur de l'objet", o.progress(0))
                tier("Tour plus haut, vue plongeante", o.progress(1))
                Button("Objet suivant") { controller.nextTourObject() }
                    .font(.caption).buttonStyle(.bordered)
            } else {
                Text("Touchez l'objet dont vous allez faire le tour : poteau, régie, nez de scène, bout de gradin, pied de pont, enceinte posée.")
                    .font(.caption)
            }
        }
        .foregroundStyle(.white)
        .padding(6)
        .background(.black.opacity(0.55), in: RoundedRectangle(cornerRadius: 8))
    }

    private func tier(_ label: String, _ v: Double) -> some View {
        HStack {
            Text(label).font(.caption2)
            Spacer()
            ProgressView(value: v).tint(v >= 1 ? .green : .orange).frame(width: 110)
            Text("\(Int(v * 100)) %").font(.caption2.weight(.bold)).frame(width: 36, alignment: .trailing)
        }
    }
}

/// Passe « Marche » : carte vue de dessus des endroits parcourus et compteurs plafond / sol.
struct WalkPanel: View {
    @ObservedObject var controller: ARCaptureController
    @ObservedObject var store: CaptureStore

    var body: some View {
        let v = store.settings.volumes
        let cell = Float(max(0.2, v.marche_cellule_m))
        HStack(alignment: .top, spacing: 8) {
            Canvas { ctx, size in
                let cells = controller.walkCells
                var pts = cells.map { SIMD2<Float>(Float($0.x), Float($0.y)) }
                if let p = controller.walkPosition { pts.append(p / cell) }
                guard let fx = pts.first else { return }
                var lo = fx, hi = fx
                for p in pts { lo = simd_min(lo, p); hi = simd_max(hi, p) }
                hi += SIMD2(1, 1)
                let span = max(hi.x - lo.x, hi.y - lo.y, 4)
                let k = Float(min(size.width, size.height)) / span
                for c in cells {
                    let r = CGRect(x: CGFloat((Float(c.x) - lo.x) * k), y: CGFloat((Float(c.y) - lo.y) * k),
                                   width: CGFloat(k) - 1, height: CGFloat(k) - 1)
                    ctx.fill(Path(r), with: .color(.green.opacity(0.7)))
                }
                if let p = controller.walkPosition {
                    let q = (p / cell - lo) * k
                    let c = CGPoint(x: CGFloat(q.x), y: CGFloat(q.y))
                    ctx.fill(Path(ellipseIn: CGRect(x: c.x - 4, y: c.y - 4, width: 8, height: 8)), with: .color(.white))
                    let h = controller.walkHeading
                    var line = Path()
                    line.move(to: c)
                    line.addLine(to: CGPoint(x: c.x + CGFloat(sin(h)) * 12, y: c.y + CGFloat(cos(h)) * 12))
                    ctx.stroke(line, with: .color(.white), lineWidth: 2)
                }
            }
            .frame(width: 110, height: 110)
            .background(Color.black.opacity(0.4), in: RoundedRectangle(cornerRadius: 6))
            VStack(alignment: .leading, spacing: 3) {
                Text(String(format: "%.0f m² parcourus", Double(controller.walkCells.count) * Double(cell * cell)))
                    .font(.caption.weight(.bold))
                count("Vues vers le plafond", controller.ceilingShots, v.marche_vues_plafond_min)
                count("Vues vers le sol", controller.floorShots, v.marche_vues_plafond_min)
                Text("En crabe, face à ce que vous photographiez. Passez partout (allées, rangées, scène) et sous chaque pont ou IPN.")
                    .font(.caption2)
            }
            Spacer(minLength: 0)
        }
        .foregroundStyle(.white)
        .padding(6)
        .background(.black.opacity(0.55), in: RoundedRectangle(cornerRadius: 8))
    }

    private func count(_ label: String, _ n: Int, _ target: Int) -> some View {
        HStack(spacing: 4) {
            Image(systemName: n >= target ? "checkmark.circle.fill" : "circle")
                .foregroundStyle(n >= target ? .green : .orange)
            Text("\(label) : \(n) / \(target)").font(.caption2)
        }
    }
}
