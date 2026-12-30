import ARKit
import SwiftUI

struct ARViewContainer: UIViewRepresentable {
    let controller: ARCaptureController
    func makeUIView(context: Context) -> ARSCNView { controller.sceneView }
    func updateUIView(_ uiView: ARSCNView, context: Context) {}
}

struct CaptureView: View {
    @StateObject private var controller: ARCaptureController
    @ObservedObject private var store: CaptureStore
    @Environment(\.dismiss) private var dismiss
    @State private var showInstructions = true
    @State private var showFinish = false
    @State private var showZones = false
    @State private var showVigilance = false
    @Environment(\.scenePhase) private var scenePhase

    init(store: CaptureStore) {
        _store = ObservedObject(wrappedValue: store)
        _controller = StateObject(wrappedValue: ARCaptureController(store: store))
    }

    var body: some View {
        ZStack {
            ARViewContainer(controller: controller)
                .ignoresSafeArea()
                .onTapGesture { location in controller.handleTap(at: location) }

            Crosshair(controller: controller)

            VStack(spacing: 8) {
                topPanel
                Spacer()
                if let m = controller.message {
                    Text(m)
                        .font(.callout)
                        .padding(10)
                        .background(.black.opacity(0.7), in: RoundedRectangle(cornerRadius: 10))
                        .foregroundStyle(.white)
                        .onTapGesture { controller.message = nil }
                }
                progressPanel
                bottomBar
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 8)
        }
        .onAppear { controller.start() }
        .onDisappear { controller.pause() }
        .onChange(of: scenePhase) { phase in
            if phase != .active { controller.saveWorldMap(); store.writeJSON() }
        }
        .sheet(isPresented: $showFinish) {
            FinishView(store: store, controller: controller) { dismiss() }
        }
        .sheet(isPresented: $showZones) {
            ZoneSheet(store: store, controller: controller)
        }
        .sheet(isPresented: $showVigilance) {
            VigilanceSheet(controller: controller, store: store)
        }
    }

    // MARK: Haut : passes et consigne

    private var topPanel: some View {
        VStack(alignment: .leading, spacing: 6) {
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 6) {
                    ForEach(CapturePass.passes(for: store.venueKind)) { p in
                        Button {
                            controller.pass = p
                            showInstructions = true
                        } label: {
                            VStack(spacing: 1) {
                                Text(p.short).font(.caption.weight(.semibold))
                                if p.takesPhotos { Text("\(store.count(p))").font(.caption2) }
                            }
                            .padding(.horizontal, 10).padding(.vertical, 5)
                            .background(controller.pass == p ? Color.accentColor : Color.black.opacity(0.55),
                                        in: Capsule())
                            .foregroundStyle(.white)
                        }
                    }
                }
            }
            HStack {
                Text(controller.pass == .bandes && !controller.room.isDefined ? "Détail du lieu" : controller.pass.title)
                    .font(.headline)
                Button { showZones = true } label: {
                    Label(store.zoneName, systemImage: "square.stack.3d.up")
                        .font(.caption)
                        .padding(.horizontal, 8).padding(.vertical, 3)
                        .background(Color.white.opacity(0.2), in: Capsule())
                }
                Spacer()
                Image(systemName: controller.trackingOK ? "location.fill" : "location.slash")
                    .foregroundStyle(controller.trackingOK ? .green : .orange)
                Button { showVigilance = true } label: {
                    Label("\(controller.vigilanceItems.count)", systemImage: "exclamationmark.triangle.fill")
                        .font(.caption)
                        .foregroundStyle(controller.vigilanceItems.contains { $0.level < .conseil } ? .yellow : .white)
                }
                Button {
                    controller.setExposureLocked(!controller.exposureLocked)
                } label: {
                    Label(controller.exposureLocked ? "Expo verrouillée" : "Expo auto",
                          systemImage: controller.exposureLocked ? "lock.fill" : "lock.open")
                        .font(.caption)
                }
                Button { showInstructions.toggle() } label: { Image(systemName: "info.circle") }
            }
            .foregroundStyle(.white)
            if showInstructions {
                Text(controller.pass == .bandes && !controller.room.isDefined
                     ? "Pas de mur LED désigné : photographiez de près et de face tout ce qui pourra servir (murs candidats au LED, sol, plafond). Toutes les surfaces sont jugées avec les critères de détail."
                     : controller.pass.instruction(for: store.venueKind))
                    .font(.callout).foregroundStyle(.white)
            }
            if controller.relocalizing {
                HStack {
                    ProgressView().tint(.white)
                    Text("Recalage sur la capture précédente…").font(.caption)
                    Spacer()
                    Button("Nouveau repère") { controller.restartTracking() }
                        .font(.caption).buttonStyle(.bordered)
                }
                .foregroundStyle(.yellow)
            } else if !controller.trackingOK {
                Text("Suivi : \(controller.trackingText)").font(.caption).foregroundStyle(.orange)
            }
            if let link = controller.live {
                LiveBadge(link: link)
            }
            if controller.pass != .preparation && controller.pass != .maitresse {
                HStack(spacing: 10) {
                    legend(controller.pass == .completer ? Color.red : Color(white: 0.1), "non couvert")
                    legend(.orange, "à compléter")
                    legend(.green, "couvert")
                    legend(.purple, "masqué")
                    legend(.blue, "uni ou sombre")
                    legend(.yellow, "vigilance")
                }
                .font(.caption2)
            }
            if controller.pass == .preparation {
                HStack {
                    Text("Lieu : \(store.venueKind == .complexe ? "lieu complexe" : "salle")"
                         + (store.kindAuto ? (store.kindLocked || store.kindReason != nil ? " (reconnu)" : " (par défaut, en cours de reconnaissance)") : " (choisi)")
                         + (store.kindReason.map { " : \($0)" } ?? ""))
                        .font(.caption).foregroundStyle(.white)
                    Spacer()
                    Menu("Changer") {
                        Button(VenueKind.salle.label) { controller.setVenueKind(.salle, manual: true) }
                        Button(VenueKind.complexe.label) { controller.setVenueKind(.complexe, manual: true) }
                    }
                    .font(.caption)
                }
            }
            if controller.pass == .preparation && store.venueKind == .complexe {
                HStack {
                    Text(controller.layout?.manualCenter == true
                         ? "Centre posé : bloc 1 droit devant au moment du toucher."
                         : "\(controller.surfacesFound) surfaces détectées. Au centre du terrain, touchez « Centre ici ».")
                        .font(.caption)
                        .foregroundStyle(controller.layout?.manualCenter == true ? .green : .white)
                    Spacer()
                    Button("Centre ici") { controller.setCenterHere() }
                        .font(.caption).buttonStyle(.borderedProminent)
                }
            } else if controller.pass == .preparation {
                Text(controller.room.isDefined
                     ? "Mur LED choisi. Passez à « Échelle » quand les mires sont posées."
                     : "\(controller.surfacesFound) surfaces détectées. Si le mur LED est connu, touchez-le (facultatif) ; sinon, passez directement à « Échelle ».")
                    .font(.caption).foregroundStyle(controller.room.isDefined ? .green : .white)
            }
        }
        .padding(10)
        .background(.black.opacity(0.55), in: RoundedRectangle(cornerRadius: 12))
    }

    private func legend(_ c: Color, _ t: String) -> some View {
        HStack(spacing: 3) {
            RoundedRectangle(cornerRadius: 2).fill(c).frame(width: 10, height: 10)
                .overlay(RoundedRectangle(cornerRadius: 2).stroke(.white.opacity(0.5), lineWidth: 0.5))
            Text(t)
        }
    }

    // MARK: Progression

    @ViewBuilder private var progressPanel: some View {
        if let first = controller.vigilanceItems.first, first.level < .conseil || controller.pass == .preparation {
            VigilanceLine(item: first, more: controller.vigilanceItems.count - 1) { showVigilance = true }
        }
        if controller.pass == .bandes && !controller.room.isDefined {
            Text("Lieu en détail : \(Int(controller.detailProgress * 100)) %")
                .font(.caption.weight(.bold)).foregroundStyle(.white)
                .padding(6).frame(maxWidth: .infinity)
                .background(progressColor(controller.detailProgress), in: RoundedRectangle(cornerRadius: 8))
        } else if controller.pass == .bandes {
            HStack(spacing: 6) {
                ForEach(SurfaceKey.bandSurfaces, id: \.self) { s in
                    let v = controller.bandProgress[s]
                    VStack(spacing: 1) {
                        Text(s.label).font(.caption2)
                        Text(v.map { "\(Int($0 * 100)) %" } ?? "–").font(.caption.weight(.bold))
                    }
                    .frame(maxWidth: .infinity)
                    .padding(4)
                    .background(progressColor(v), in: RoundedRectangle(cornerRadius: 6))
                }
            }
            .foregroundStyle(.white)
        } else if controller.pass == .accroches {
            RigPanel(store: store, controller: controller)
        } else if controller.pass == .completer {
            if let o = controller.currentObstacle ?? controller.targetObstacle {
                ObstacleLine(zone: o, inside: controller.currentObstacle != nil) {
                    controller.setObstacle(o.id, inaccessible: true)
                }
            }
            CompletePanel(controller: controller, store: store)
        } else if controller.pass.isOrbit {
            VenueBadge(controller: controller)
            TourPanel(controller: controller)
        } else if controller.pass == .marche {
            VenueBadge(controller: controller)
            WalkPanel(controller: controller, store: store)
        } else if controller.pass.isComplexWalk {
            VenueBadge(controller: controller)
            ComplexPassPanel(controller: controller, store: store)
        } else if controller.pass == .liaison || controller.pass == .entree {
            HStack {
                Text("Lieu modélisé : \(Int(controller.venueSummary.progress * 100)) %")
                if controller.maskedArea >= 0.5 {
                    Text(String(format: "· masqué %.0f m²", controller.maskedArea)).foregroundStyle(.purple)
                }
                Spacer()
                Text("\(store.count(.liaison)) / \(store.settings.passes.photos_liaison_min) photos de liaison")
            }
            .font(.caption).foregroundStyle(.white)
            .padding(6)
            .background(.black.opacity(0.55), in: RoundedRectangle(cornerRadius: 8))
        }
    }

    private func progressColor(_ v: Double?) -> Color {
        guard let v = v else { return .black.opacity(0.5) }
        if v >= 0.95 { return .green.opacity(0.8) }
        if v >= 0.5 { return .orange.opacity(0.8) }
        return .black.opacity(0.6)
    }

    // MARK: Bas : déclencheur

    private var bottomBar: some View {
        HStack(alignment: .center) {
            VStack(alignment: .leading, spacing: 4) {
                if controller.pass.allowsAuto {
                    Toggle("Auto", isOn: $controller.autoCapture)
                        .toggleStyle(.button)
                        .tint(controller.autoCapture ? .green : .gray)
                }
                Button { controller.undoLast() } label: { Label("Annuler", systemImage: "arrow.uturn.backward") }
                    .font(.caption)
                    .disabled(store.photos.isEmpty)
            }
            .frame(width: 110, alignment: .leading)
            Spacer()
            Button { controller.capture() } label: {
                ZStack {
                    Circle().fill(.white).frame(width: 72, height: 72)
                    Circle().stroke(.black.opacity(0.3), lineWidth: 3).frame(width: 62, height: 62)
                    if controller.capturing { ProgressView() }
                }
            }
            .disabled(!controller.pass.takesPhotos || controller.capturing)
            .opacity(controller.pass.takesPhotos ? 1 : 0.3)
            Spacer()
            VStack(alignment: .trailing, spacing: 4) {
                Text("\(store.photos.count) photos").font(.caption)
                Button("Terminer") { showFinish = true }
                    .buttonStyle(.borderedProminent)
            }
            .frame(width: 110, alignment: .trailing)
        }
        .foregroundStyle(.white)
        .padding(10)
        .background(.black.opacity(0.55), in: RoundedRectangle(cornerRadius: 14))
    }
}

/// Viseur central : surface visée, distance, angle, résolution, niveau.
struct Crosshair: View {
    @ObservedObject var controller: ARCaptureController

    var body: some View {
        let s = controller.store.settings
        VStack(spacing: 6) {
            Image(systemName: "plus").font(.system(size: 28, weight: .light)).foregroundStyle(.white)
            if controller.pass == .maitresse {
                let ok = abs(controller.levelDeg) <= s.qualite.niveau_max_deg
                Text(String(format: "Niveau %.1f°   Visée %.0f°", controller.levelDeg, controller.pitchDeg))
                    .font(.caption.monospacedDigit())
                    .padding(6)
                    .background((ok ? Color.green : Color.red).opacity(0.75), in: Capsule())
                    .foregroundStyle(.white)
            } else if controller.pass == .completer {
                VStack(spacing: 2) {
                    if let b = controller.targetBearingDeg, let d = controller.targetDistance {
                        HStack(spacing: 4) {
                            Image(systemName: "arrow.up").rotationEffect(.degrees(Double(b)))
                            if let h = controller.targetHeightDelta, abs(h) > 1 {
                                Image(systemName: h > 0 ? "arrow.up.to.line" : "arrow.down.to.line")
                            }
                        }
                        .font(.title2.weight(.bold))
                        Text(String(format: controller.targetObstacle != nil ? "Endroit caché, passez derrière : %.0f m"
                                    : "Zone à compléter : %.0f m", d)
                             + (controller.targetHeightDelta.map { $0 > 1 ? ", en haut" : ($0 < -1 ? ", en bas" : "") } ?? ""))
                            .font(.caption2)
                    }
                    if let o = controller.currentObstacle {
                        Text("Endroit caché : \(o.photos) / \(o.photos_voulues) photos").font(.caption2.weight(.semibold))
                    }
                    Text(controller.aimGain >= s.modele.gain_min_voxels
                         ? "Cette vue apporte \(controller.aimGain) zones"
                         : "Cette vue n'apporte presque rien")
                        .font(.caption2.weight(.semibold))
                    if !controller.stable { Text("Ralentissez").font(.caption2) }
                    if let pp = controller.peoplePct, pp > s.personnes.alerte_pct {
                        Text("Personne dans le champ").font(.caption2.weight(.bold)).foregroundStyle(.yellow)
                    }
                }
                .padding(6)
                .background((controller.aimGain >= s.modele.gain_min_voxels ? Color.green : Color.black).opacity(0.65),
                            in: RoundedRectangle(cornerRadius: 8))
                .foregroundStyle(.white)
            } else if controller.pass != .preparation, let surf = controller.aimSurface {
                let angOK = (controller.aimAngleDeg ?? 90) <= Float(s.couverture.bande_angle_max_deg)
                let gsdOK = (controller.aimGsdMm ?? 99) <= Float(s.couverture.bande_mm_par_px_max)
                VStack(spacing: 2) {
                    Text(surf.label + (controller.aimInBand ? " · bande" : "")).font(.caption.weight(.semibold))
                    if let d = controller.aimDistance, let a = controller.aimAngleDeg, let g = controller.aimGsdMm {
                        Text(String(format: "%.1f m · %.0f° · %.1f mm/px", d, a, g)).font(.caption2.monospacedDigit())
                    }
                    if controller.pass == .bandes && controller.aimInBand {
                        Text(angOK ? (gsdOK ? "Bon cadrage" : "Approchez-vous") : "Mettez-vous plus de face")
                            .font(.caption2)
                    }
                    if !controller.stable { Text("Ralentissez").font(.caption2) }
                    if let pp = controller.peoplePct, pp > s.personnes.alerte_pct {
                        Text("Personne dans le champ").font(.caption2.weight(.bold)).foregroundStyle(.yellow)
                    }
                }
                .padding(6)
                .background((controller.pass == .bandes && controller.aimInBand
                             ? (angOK && gsdOK ? Color.green : Color.orange)
                             : Color.black).opacity(0.65),
                            in: RoundedRectangle(cornerRadius: 8))
                .foregroundStyle(.white)
            }
        }
        .allowsHitTesting(false)
    }
}

/// Visée des points d'accroche et des IPN, et des cotes prises au télémètre.
struct RigPanel: View {
    @ObservedObject var store: CaptureStore
    @ObservedObject var controller: ARCaptureController
    @State private var name = ""
    @State private var valeur = ""
    @FocusState private var saisie: Bool

    private func lireValeur(_ t: String) -> Double? {
        Double(t.replacingOccurrences(of: ",", with: ".").trimmingCharacters(in: .whitespaces))
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            if let p = controller.rigDraft {
                HStack {
                    TextField("Nom", text: $name, onCommit: { controller.renameRig(name) })
                        .textFieldStyle(.roundedBorder).foregroundStyle(.primary)
                        .frame(maxWidth: 140)
                        .onAppear { name = p.name }
                    Text(p.kind.label).font(.caption)
                    Spacer()
                    Button("Abandonner", role: .destructive) { controller.cancelRig() }.font(.caption)
                }
                if p.kind.isCote {
                    Text(p.kind.aide).font(.caption2).fixedSize(horizontal: false, vertical: true)
                }
                ForEach(p.ends.indices, id: \.self) { i in
                    endRow(p, i)
                }
                if p.kind.isCote {
                    HStack {
                        Text("Télémètre").font(.caption)
                        TextField("valeur en m (ex. 28,02)", text: $valeur)
                            .keyboardType(.decimalPad)
                            .focused($saisie)
                            .textFieldStyle(.roundedBorder).foregroundStyle(.primary)
                            .frame(maxWidth: 150)
                            .onChange(of: valeur) { t in controller.setRigValue(lireValeur(t)) }
                            .onAppear { valeur = p.valeur_m.map { String(format: "%.3f", $0) } ?? "" }
                        Text("m").font(.caption)
                    }
                }
                HStack {
                    if p.kind.endsCount == 2 && controller.rigEnd == 0 {
                        Button(p.kind == .poutre ? "Extrémité B" : "2e point") { controller.nextRigEnd() }
                            .buttonStyle(.bordered)
                    }
                    Spacer()
                    Button("Valider") {
                        saisie = false
                        controller.renameRig(name)
                        controller.finishRig()
                    }
                    .buttonStyle(.borderedProminent)
                    .disabled(p.kind.isCote && lireValeur(valeur) == nil)
                }
            } else {
                HStack {
                    Picker("Type", selection: $controller.rigKind) {
                        ForEach(RigPoint.Kind.reperes, id: \.self) { Text($0.label).tag($0) }
                    }
                    .pickerStyle(.segmented)
                    Button("Nouveau") {
                        if controller.rigKind.isCote { controller.rigKind = .point }
                        controller.startRig(); name = controller.rigDraft?.name ?? ""; valeur = ""
                    }
                    .buttonStyle(.borderedProminent)
                }
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack {
                        Text("Cote au télémètre").font(.caption)
                        ForEach(RigPoint.Kind.cotes, id: \.self) { k in
                            Button(k.label) {
                                controller.rigKind = k
                                controller.startRig(); name = controller.rigDraft?.name ?? ""; valeur = ""
                            }
                            .buttonStyle(.bordered).font(.caption)
                        }
                    }
                }
                let reps = store.points.filter { !$0.kind.isCote && $0.kind != .siege_modele }
                let cotes = store.points.filter { $0.kind.isCote }
                Text("\(reps.count) repères : " + reps.map(\.name).joined(separator: ", "))
                    .font(.caption).lineLimit(2)
                if !cotes.isEmpty {
                    Text("\(cotes.count) cotes : " + cotes.map { c in
                        c.name + (c.valeur_m.map { String(format: " %.3f m", $0) } ?? " ?")
                    }.joined(separator: ", "))
                    .font(.caption).lineLimit(2)
                }
            }
        }
        .foregroundStyle(.white)
        .padding(8)
        .background(.black.opacity(0.6), in: RoundedRectangle(cornerRadius: 10))
    }

    @ViewBuilder private func endRow(_ p: RigPoint, _ i: Int) -> some View {
        let label = p.kind.endsCount == 1 ? (p.kind.isCote ? "Point visé" : "Point")
            : (p.kind == .poutre ? (i == 0 ? "Extrémité A" : "Extrémité B") : (i == 0 ? "1er point" : "2e point"))
        let n = p.ends[i].sightings.count
        let t = controller.rigTriangulation(i)
        HStack {
            Image(systemName: controller.rigEnd == i ? "scope" : "circle")
            Text("\(label) : \(n) visée\(n > 1 ? "s" : "")").font(.caption)
            Spacer()
            if let t = t {
                let ok = controller.rigQualityOK(t)
                Text(t.fromHitOnly ? "surface touchée"
                     : String(format: "%.0f° · écart %.0f cm · h %.1f m", t.angleDeg, t.miss * 100, t.point.y))
                    .font(.caption2.monospacedDigit())
                    .padding(.horizontal, 6).padding(.vertical, 2)
                    .background((ok ? Color.green : Color.orange).opacity(0.8), in: Capsule())
            }
        }
    }
}

/// Zones d'un lieu sur plusieurs niveaux.
struct ZoneSheet: View {
    @ObservedObject var store: CaptureStore
    @ObservedObject var controller: ARCaptureController
    @Environment(\.dismiss) private var dismiss
    @State private var restart = false
    @State private var custom = ""
    @State private var customKind: ZoneKind = .piece

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    Toggle(isOn: $restart) {
                        VStack(alignment: .leading) {
                            Text("Redémarrer le suivi")
                            Text("À cocher après un ascenseur ou si le suivi est perdu. Sinon, marchez simplement vers la nouvelle zone en continuant à photographier : les zones restent reliées.")
                                .font(.caption).foregroundStyle(.secondary)
                        }
                    }
                }
                Section("Zones de cette capture") {
                    ForEach(store.zones) { z in
                        Button {
                            controller.setZone(z.id, restart: restart)
                            dismiss()
                        } label: {
                            HStack {
                                Image(systemName: z.type == .cage ? "stairs" : z.type == .piece ? "door.left.hand.open" : "square.stack.3d.up")
                                    .foregroundStyle(.secondary)
                                Text(z.name)
                                Spacer()
                                Text("\(store.photos.filter { ($0.zone ?? 0) == z.id }.count) photos")
                                    .font(.caption).foregroundStyle(.secondary)
                                if z.id == store.zone { Image(systemName: "checkmark") }
                            }
                        }
                    }
                }
                if !controller.passageStatus.isEmpty {
                    Section {
                        ForEach(controller.passageStatus, id: \.passage.id) { st in
                            HStack {
                                Image(systemName: st.ok ? "checkmark.circle.fill" : "exclamationmark.triangle.fill")
                                    .foregroundStyle(st.ok ? .green : .orange)
                                VStack(alignment: .leading) {
                                    Text("\(st.passage.type == "escalier" ? "Escalier" : "Porte") : "
                                         + "\(controller.zoneLabel(st.passage.de)) ↔ \(controller.zoneLabel(st.passage.vers))")
                                    Text("aller \(st.aller)/\(st.need) · retour \(st.retour)/\(st.need) photos de près")
                                        .font(.caption).foregroundStyle(.secondary)
                                }
                            }
                        }
                    } header: { Text("Passages") } footer: {
                        Text("Un passage relie deux pièces quand il est photographié de près dans les deux sens. Une mire de chaque côté aide beaucoup.")
                    }
                }
                Section("Nouvelle zone de la salle (fosse, gradins…)") {
                    ForEach(store.settings.zones.modeles.filter { m in !store.zones.contains { $0.name == m } },
                            id: \.self) { m in
                        Button(m) { add(m, .zone) }
                    }
                }
                Section {
                    ForEach(store.settings.zones.modeles_pieces.filter { m in !store.zones.contains { $0.name == m } },
                            id: \.self) { m in
                        Button(m) { add(m, .piece) }
                    }
                    ForEach(store.settings.zones.modeles_cages.filter { m in !store.zones.contains { $0.name == m } },
                            id: \.self) { m in
                        Button(m) { add(m, .cage) }
                    }
                } header: { Text("Autre pièce, cage d'escalier") } footer: {
                    Text("Choisissez-la au moment de passer la porte ou de prendre l'escalier, en continuant à marcher : l'app note le passage.")
                }
                Section("Autre nom") {
                    TextField("Nom", text: $custom)
                    Picker("Type", selection: $customKind) {
                        ForEach(ZoneKind.allCases, id: \.self) { Text($0.label).tag($0) }
                    }
                    Button("Ajouter") { add(custom, customKind) }
                        .disabled(custom.trimmingCharacters(in: .whitespaces).isEmpty)
                }
                Section {
                    Text("Pour relier des zones sans passage continu (ascenseur), photographiez depuis chaque zone une mire ou un détail commun, visible des deux côtés.")
                        .font(.caption).foregroundStyle(.secondary)
                }
            }
            .navigationTitle("Zones")
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Fermer") { dismiss() } } }
        }
    }

    private func add(_ name: String, _ kind: ZoneKind) {
        let z = store.addZone(name.trimmingCharacters(in: .whitespaces), kind: kind)
        controller.setZone(z.id, restart: restart)
        dismiss()
    }
}
