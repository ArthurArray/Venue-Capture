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
                    Text(controller.tourAimOK ? (o.tiers == 3 ? "Siège au centre, assez près" : "Objet au centre")
                         : (o.tiers == 3 ? String(format: "Siège au centre (point jaune), à moins de %.1f m",
                                                  controller.settings.volumes.siege_distance_max_m)
                            : "Gardez l'objet au centre (point jaune)"))
                        .font(.caption)
                        .foregroundStyle(controller.tourAimOK ? .green : .orange)
                }
                if o.tiers == 3 {
                    tier("Accroupi, à hauteur d'assise", o.progress(0))
                    tier("Debout", o.progress(1))
                    tier("Bras levé, vue plongeante", o.progress(2))
                    Button("Autre siège modèle (autre type)") { controller.nextTourObject() }
                        .font(.caption).buttonStyle(.bordered)
                } else {
                    tier("Tour à hauteur de l'objet", o.progress(0))
                    tier("Tour plus haut, vue plongeante", o.progress(1))
                    Button("Objet suivant") { controller.nextTourObject() }
                        .font(.caption).buttonStyle(.bordered)
                }
            } else if controller.pass == .siege {
                Text("Touchez l'assise d'UN siège représentatif, en bout de rang si possible. Il sera dupliqué sur toutes les places : on le photographie de très près, sous trois hauteurs.")
                    .font(.caption)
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

/// Passe « Compléter le lieu » : part modélisée, carte vue de dessus, ce qu'il reste à faire.
struct CompletePanel: View {
    @ObservedObject var controller: ARCaptureController
    @ObservedObject var store: CaptureStore

    var body: some View {
        let s = controller.venueSummary
        let goal = store.settings.modele.objectif_pct / 100
        HStack(alignment: .top, spacing: 8) {
            VenueMap(controller: controller, cell: Float(max(0.25, store.settings.modele.carte_cellule_m)))
                .frame(width: 120, height: 120)
            VStack(alignment: .leading, spacing: 3) {
                HStack {
                    Text("Lieu modélisé : \(Int(s.progress * 100)) %").font(.caption.weight(.bold))
                    Text("objectif \(Int(goal * 100)) %").font(.caption2)
                        .foregroundStyle(s.progress >= goal ? .green : .orange)
                }
                if store.venueKind == .complexe {
                    ZoneChips(controller: controller, goal: goal)
                } else {
                HStack(spacing: 6) {
                    ForEach(VenuePart.allCases, id: \.self) { p in
                        let v = s.part(p)
                        VStack(spacing: 0) {
                            Text(p.label).font(.caption2)
                            Text(v.map { "\(Int($0 * 100)) %" } ?? "–").font(.caption2.weight(.bold))
                        }
                        .padding(.horizontal, 4).padding(.vertical, 2)
                        .background((v ?? 0) >= goal ? Color.green.opacity(0.7)
                                    : (v == nil ? Color.black.opacity(0.4) : Color.orange.opacity(0.7)),
                                    in: RoundedRectangle(cornerRadius: 4))
                    }
                }
                }
                ConfidenceLine(summary: s, settings: store.settings.modele, reprise: controller.repriseZones)
                if let n = controller.photosLeftEstimate, s.progress < goal {
                    Text("Encore ≈ \(n) photos à ce rythme · \(store.photos.count) prises").font(.caption2)
                } else {
                    Text("\(store.photos.count) photos prises").font(.caption2)
                }
                Text(controller.venueAdvice).font(.caption2).fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 0)
        }
        .foregroundStyle(.white)
        .padding(6)
        .background(.black.opacity(0.55), in: RoundedRectangle(cornerRadius: 8))
    }
}

/// Carte vue de dessus du lieu : vert = modélisé, orange = à compléter, violet = caché,
/// bleu = surface unie ou sombre, rouge = jamais photographié ; point blanc = vous ;
/// cercle jaune = zone conseillée.
struct VenueMap: View {
    @ObservedObject var controller: ARCaptureController
    let cell: Float

    var body: some View {
        Canvas { ctx, size in
            let cells = controller.venueMap
            var pts = cells.keys.map { SIMD2<Float>(Float($0.x), Float($0.y)) }
            if let p = controller.cameraXZ { pts.append(p / cell) }
            guard let f = pts.first else { return }
            var lo = f, hi = f
            for p in pts { lo = simd_min(lo, p); hi = simd_max(hi, p) }
            hi += SIMD2(1, 1)
            let span = max(hi.x - lo.x, hi.y - lo.y, 4)
            let k = Float(min(size.width, size.height)) / span
            for (c, st) in cells {
                let r = CGRect(x: CGFloat((Float(c.x) - lo.x) * k), y: CGFloat((Float(c.y) - lo.y) * k),
                               width: CGFloat(max(1, k - 0.5)), height: CGFloat(max(1, k - 0.5)))
                let color: Color
                switch st {
                case .ok: color = .green.opacity(0.75)
                case .faible: color = .orange
                case .masque: color = .purple
                case .lisse: color = .blue
                default: color = .red.opacity(0.85)
                }
                ctx.fill(Path(r), with: .color(color))
            }
            // lieu complexe : centre du terrain, limites et numéros des blocs
            if let l = controller.layout {
                let c = (l.center / cell - lo) * k
                let cp = CGPoint(x: CGFloat(c.x), y: CGFloat(c.y))
                let rad = CGFloat(span * k)
                let w = 2 * Float.pi / Float(l.sectors)
                for i in 0..<l.sectors {
                    // azimut a : direction (sin a, -cos a) en (x, z) ; z vers le bas de la carte
                    let a = l.originAz + (Float(i) - 0.5) * w
                    var line = Path()
                    line.move(to: cp)
                    line.addLine(to: CGPoint(x: cp.x + CGFloat(sin(a)) * rad, y: cp.y - CGFloat(cos(a)) * rad))
                    ctx.stroke(line, with: .color(.white.opacity(0.25)), lineWidth: 0.5)
                    let am = l.originAz + Float(i) * w
                    let rl = CGFloat(min(size.width, size.height)) * 0.4
                    let lx = min(max(cp.x + CGFloat(sin(am)) * rl, 6), size.width - 6)
                    let ly = min(max(cp.y - CGFloat(cos(am)) * rl, 6), size.height - 6)
                    ctx.draw(Text("\(i + 1)").font(.system(size: 8, weight: .bold)).foregroundColor(.white),
                             at: CGPoint(x: lx, y: ly))
                }
                ctx.stroke(Path(ellipseIn: CGRect(x: cp.x - 3, y: cp.y - 3, width: 6, height: 6)),
                           with: .color(.cyan), lineWidth: 1.5)
            }
            // endroits cachés derrière un obstacle (app ≥ 0.17.0)
            for o in controller.openObstacles {
                let side = Float(controller.store.settings.obstacles.carre_m) / cell * k
                for p in o.points {
                    let q = (SIMD2(p.x, p.z) / cell - lo) * k
                    ctx.fill(Path(CGRect(x: CGFloat(q.x - side / 2), y: CGFloat(q.y - side / 2),
                                         width: CGFloat(side), height: CGFloat(side))), with: .color(.purple.opacity(0.7)))
                }
            }
            if let t = controller.targetXZ {
                let q = (t / cell - lo) * k
                ctx.stroke(Path(ellipseIn: CGRect(x: CGFloat(q.x) - 7, y: CGFloat(q.y) - 7, width: 14, height: 14)),
                           with: .color(.yellow), lineWidth: 2)
            }
            if let p = controller.cameraXZ {
                let q = (p / cell - lo) * k
                ctx.fill(Path(ellipseIn: CGRect(x: CGFloat(q.x) - 4, y: CGFloat(q.y) - 4, width: 8, height: 8)),
                         with: .color(.white))
            }
        }
        .background(Color.black.opacity(0.4), in: RoundedRectangle(cornerRadius: 6))
    }
}

/// Rappel compact de la part du lieu déjà modélisée (passes Liaison, Marche, Tour).
struct VenueBadge: View {
    @ObservedObject var controller: ARCaptureController

    var body: some View {
        let p = controller.venueSummary.progress
        Text("Lieu modélisé : \(Int(p * 100)) % · passe « Compléter » pour finir")
            .font(.caption2.weight(.semibold))
            .foregroundStyle(.white)
            .padding(.horizontal, 8).padding(.vertical, 3)
            .background(.black.opacity(0.55), in: Capsule())
    }
}

/// Confiance (app ≥ 0.6.0) : précision attendue du relief, surfaces unies, reprise.
struct ConfidenceLine: View {
    let summary: VenueCoverage.Summary
    let settings: CaptureSettings.Modele
    var reprise: Int = 0

    var body: some View {
        let s = summary
        let target = settings.precision_cible_mm
        VStack(alignment: .leading, spacing: 1) {
            HStack(spacing: 6) {
                if let m = s.sigmaMedianMm {
                    Text(String(format: "Précision attendue ≈ %.1f cm", Double(m) / 10))
                        .foregroundStyle(Double(m) <= target ? .green : .orange)
                }
                Text(String(format: "%.0f %% à ± %.0f cm", s.precisionOkPct * 100, target / 10))
            }
            if s.lisse > 0 {
                Text(String(format: "Surfaces unies ou sombres : %.0f %%", s.lissePct * 100))
                    .foregroundStyle(s.lissePct * 100 > settings.lisse_alerte_pct ? .blue : .white)
            }
            if reprise > 0 {
                Text("Reprise : \(s.redoOk) / \(s.redoTotal) cubes refaits (\(reprise) zones)")
                    .foregroundStyle(s.redoTotal > 0 && s.redoOk >= s.redoTotal ? .green : .red)
            }
        }
        .font(.caption2)
    }
}

/// Lieu complexe : avancement par zone (terrain, blocs × niveaux, charpente). Toucher une
/// zone la fait viser par la flèche ; la toucher à nouveau rend la main au choix automatique.
struct ZoneChips: View {
    @ObservedObject var controller: ARCaptureController
    let goal: Double

    var body: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 4) {
                if controller.zoneStats.isEmpty {
                    Text("Zones : balayez le terrain et les tribunes").font(.caption2)
                }
                ForEach(controller.zoneStats) { z in
                    Button {
                        controller.focusZone = controller.focusZone == z.key ? nil : z.key
                    } label: {
                        VStack(spacing: 0) {
                            Text(z.name).font(.caption2)
                            Text("\(Int(z.progress * 100)) %").font(.caption2.weight(.bold))
                        }
                        .padding(.horizontal, 4).padding(.vertical, 2)
                        .background(z.progress >= goal ? Color.green.opacity(0.7) : Color.orange.opacity(0.7),
                                    in: RoundedRectangle(cornerRadius: 4))
                        .overlay(RoundedRectangle(cornerRadius: 4)
                            .stroke(Color.yellow, lineWidth: controller.focusZone == z.key ? 2 : 0))
                    }
                    .foregroundStyle(.white)
                }
            }
        }
    }
}

/// Passes Tours, Escaliers, Charpente : une case par bloc, carte et zones.
struct ComplexPassPanel: View {
    @ObservedObject var controller: ARCaptureController
    @ObservedObject var store: CaptureStore

    var body: some View {
        let goal = store.settings.modele.objectif_pct / 100
        VStack(alignment: .leading, spacing: 4) {
            HStack(alignment: .top, spacing: 8) {
                VenueMap(controller: controller, cell: Float(max(0.25, store.settings.modele.carte_cellule_m)))
                    .frame(width: 110, height: 110)
                VStack(alignment: .leading, spacing: 3) {
                    if controller.layout == nil {
                        Text("Balayez le terrain pour situer le centre, ou touchez « Centre ici » en préparation.")
                            .font(.caption2)
                    }
                    ForEach(controller.ringRows) { r in
                        VStack(alignment: .leading, spacing: 1) {
                            if let h = r.hint { Text(h).font(.caption2.bold()) }
                            Text("\(r.label) : \(r.doneCount) / \(r.activeCount) blocs").font(.caption2)
                            HStack(spacing: 2) {
                                ForEach(0..<r.done.count, id: \.self) { i in
                                    Text("\(i + 1)")
                                        .font(.system(size: 8, weight: .bold))
                                        .frame(width: 15, height: 13)
                                        .background(!r.active[i] ? Color.gray.opacity(0.3)
                                                    : (r.done[i] ? Color.green.opacity(0.8) : Color.orange.opacity(0.8)),
                                                    in: RoundedRectangle(cornerRadius: 2))
                                }
                            }
                        }
                    }
                    Text(controller.venueAdvice).font(.caption2).fixedSize(horizontal: false, vertical: true)
                }
                Spacer(minLength: 0)
            }
            ZoneChips(controller: controller, goal: goal)
        }
        .foregroundStyle(.white)
        .padding(6)
        .background(.black.opacity(0.55), in: RoundedRectangle(cornerRadius: 8))
    }
}

// MARK: Points de vigilance (app ≥ 0.9.0)

private func vigilanceIcon(_ l: VigilanceItem.Level) -> (String, Color) {
    switch l {
    case .bloquant: return ("exclamationmark.octagon.fill", .red)
    case .important: return ("exclamationmark.triangle.fill", .yellow)
    case .conseil: return ("lightbulb.fill", .white)
    }
}

/// Le point de vigilance le plus important, en une ligne ; le toucher ouvre la liste.
struct VigilanceLine: View {
    let item: VigilanceItem
    let more: Int
    let open: () -> Void

    var body: some View {
        let icon = vigilanceIcon(item.level)
        Button(action: open) {
            HStack(spacing: 6) {
                Image(systemName: icon.0).foregroundStyle(icon.1)
                Text(item.title).font(.caption.weight(.semibold)).lineLimit(2).multilineTextAlignment(.leading)
                Spacer(minLength: 0)
                if more > 0 { Text("+\(more)").font(.caption2) }
                Image(systemName: "chevron.right").font(.caption2)
            }
            .foregroundStyle(.white)
            .padding(6)
            .background(.black.opacity(0.6), in: RoundedRectangle(cornerRadius: 8))
        }
    }
}

/// Endroit caché visé (ou en cours), avec le choix « Accès impossible » (app ≥ 0.17.0).
struct ObstacleLine: View {
    let zone: ObstacleZone
    let inside: Bool
    let refuse: () -> Void

    var body: some View {
        HStack(spacing: 6) {
            Image(systemName: "eye.slash.fill").foregroundStyle(.purple)
            Text(inside
                 ? "Photographiez le dos de l'objet, puis ce qu'il cachait (\(zone.photos) / \(zone.photos_voulues))"
                 : String(format: "Endroit caché de %.0f m² : suivez la flèche", zone.surface_m2))
                .font(.caption.weight(.semibold))
            Spacer(minLength: 0)
            Button("Accès impossible", action: refuse)
                .font(.caption2)
                .buttonStyle(.bordered)
        }
        .foregroundStyle(.white)
        .padding(6)
        .background(.black.opacity(0.6), in: RoundedRectangle(cornerRadius: 8))
    }
}

/// Liste des points de vigilance : ce qui posera problème au maillage, et que faire.
/// « Y aller » fait viser la flèche (passe Compléter ou passes du lieu complexe).
struct VigilanceSheet: View {
    @ObservedObject var controller: ARCaptureController
    @ObservedObject var store: CaptureStore
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationView {
            List {
                Section {
                    Text("L'app repère pendant le scan ce qui gênera le maillage : relief, éléments fins, sièges identiques, reflets, raccords entre zones, mires, éclairage. Aux endroits difficiles, elle demande plus de photos (points jaunes) et la flèche y passe en priorité.")
                        .font(.footnote)
                }
                if controller.vigilanceItems.isEmpty {
                    Section { Text("Rien à signaler pour l'instant.").foregroundStyle(.green) }
                }
                ForEach(controller.vigilanceItems) { item in
                    let icon = vigilanceIcon(item.level)
                    Section {
                        VStack(alignment: .leading, spacing: 6) {
                            HStack(alignment: .top) {
                                Image(systemName: icon.0).foregroundStyle(icon.1 == .white ? .gray : icon.1)
                                Text(item.title).font(.subheadline.weight(.semibold))
                            }
                            Text(item.detail).font(.footnote)
                            if item.target != nil {
                                Button(controller.focusItemID == item.id ? "La flèche y conduit (toucher pour arrêter)" : "Y aller") {
                                    controller.focusItemID = controller.focusItemID == item.id ? nil : item.id
                                    if controller.focusItemID != nil {
                                        if !controller.pass.isComplexWalk { controller.pass = .completer }
                                        dismiss()
                                    }
                                }
                                .buttonStyle(.bordered)
                            }
                            if item.id.hasPrefix("obstacle:"), let n = Int(item.id.dropFirst(9)) {
                                Button("Accès impossible") { controller.setObstacle(n, inaccessible: true) }
                                    .buttonStyle(.bordered)
                            }
                        }
                    }
                }
                let refused = store.obstacles.filter { $0.etat == "inaccessible" && $0.ar_frame == store.arFrame }
                if !refused.isEmpty {
                    Section("Endroits notés inaccessibles") {
                        ForEach(refused) { o in
                            HStack {
                                Text(String(format: "Endroit caché de %.0f m²", o.surface_m2))
                                Spacer()
                                Button("Rétablir") { controller.setObstacle(o.id, inaccessible: false) }
                                    .buttonStyle(.bordered)
                            }
                            .font(.footnote)
                        }
                    }
                }
                Section("Mires repérées par l'iPhone") {
                    if let why = controller.mires.unavailable {
                        Text("Reconnaissance indisponible : \(why).").font(.footnote)
                    } else if controller.miresFound.isEmpty {
                        Text("Aucune pour l'instant : passez à 1-2 m de chaque mire.").font(.footnote)
                    } else {
                        ForEach(controller.miresFound, id: \.self) { n in
                            let k = controller.mires.photosPerMire[n] ?? 0
                            HStack {
                                Text("Mire n° \(n)")
                                Spacer()
                                Text("\(k) / \(store.settings.mires.photos_min_par_mire) photos")
                                    .foregroundStyle(k >= store.settings.mires.photos_min_par_mire ? .green : .orange)
                            }
                            .font(.footnote)
                        }
                        if let d = controller.mires.maxDrift {
                            Text(String(format: "Plus grande dérive mesurée : %.0f cm (mire n° %ld, après %.0f m)",
                                        d.meters * 100, d.number, d.path))
                                .font(.footnote)
                        }
                    }
                }
            }
            .navigationTitle("Points de vigilance")
            .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Fermer") { dismiss() } } }
        }
    }
}
