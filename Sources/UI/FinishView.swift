import SwiftUI

/// Bilan de la capture, points manquants et export.
struct FinishView: View {
    @ObservedObject var store: CaptureStore
    @ObservedObject var controller: ARCaptureController
    var onClose: () -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var zip: URL?
    @State private var zipping = false

    private struct Check: Identifiable {
        let id = UUID()
        let ok: Bool
        let text: String
        var info = false
    }

    private var checks: [Check] {
        let s = store.settings
        var out: [Check] = []
        let led = controller.room.isDefined
        out.append(led ? Check(ok: true, text: "Mur LED désigné")
                       : Check(ok: true, text: "Mur LED : à choisir plus tard (photo face au futur mur, puis champ « Photo maîtresse » de Venue Capture sur le Mac). Sans lui : lieu entier seulement.", info: true))
        // mires : celles que l'iPhone a reconnues, sinon 2 en salle et toute la planche en lieu complexe
        let nMires = !controller.miresFound.isEmpty ? controller.miresFound.count
            : (store.venueKind == .complexe ? s.mires.mires.count : min(2, s.mires.mires.count))
        let minScale = s.mires.photos_min_par_mire * nMires
        out.append(Check(ok: store.count(.echelle) >= minScale,
                         text: "Échelle : \(store.count(.echelle)) / \(minScale) photos de mires"))
        if led || store.count(.maitresse) > 0 {
            out.append(Check(ok: store.count(.maitresse) >= s.passes.photos_maitresse_min,
                             text: "Photo maîtresse : \(store.count(.maitresse))"))
        }
        if !led {
            out.append(Check(ok: controller.detailProgress >= 0.8,
                             text: "Lieu en détail : \(Int(controller.detailProgress * 100)) %, \(store.count(.bandes)) photos"))
        }
        for surf in SurfaceKey.bandSurfaces where led {
            let v = controller.bandProgress[surf] ?? 0
            out.append(Check(ok: v >= 0.95,
                             text: "Bande \(surf.label) : \(Int(v * 100)) % couverte, \(store.count(surface: surf)) photos"))
        }
        let vs = controller.venueSummary
        let goal = s.modele.objectif_pct / 100
        var venueText = "Lieu modélisé : \(Int(vs.progress * 100)) % (objectif \(Int(goal * 100)) %)"
        let late = VenuePart.allCases.compactMap { p in vs.part(p).map { (p, $0) } }.filter { $0.1 < goal }
        if !late.isEmpty {
            venueText += " · à compléter : " + late.map { "\($0.0.label) \(Int($0.1 * 100)) %" }.joined(separator: ", ")
                + ". Passe « Compléter le lieu »."
        }
        out.append(Check(ok: vs.progress >= goal, text: venueText))
        // lieu complexe : zones en retard (terrain, blocs × niveaux, charpente)
        if store.venueKind == .complexe {
            let lateZones = controller.zoneStats.filter { $0.progress < goal }
            out.append(Check(ok: lateZones.isEmpty && !controller.zoneStats.isEmpty,
                             text: controller.zoneStats.isEmpty ? "Zones : aucune encore (centre du terrain non situé)"
                                : lateZones.isEmpty ? "Toutes les zones (\(controller.zoneStats.count)) atteignent l'objectif"
                                : "Zones à compléter : " + lateZones.map { "\($0.name) \(Int($0.progress * 100)) %" }
                                    .joined(separator: ", ")))
            for p in [CapturePass.tours, .escaliers, .charpente] where store.count(p) == 0 {
                out.append(Check(ok: false, text: "Passe « \(p.title) » : aucune photo"))
            }
            if controller.weakLinks.isEmpty && controller.isolatedZones.isEmpty && controller.zoneStats.count >= 2 {
                out.append(Check(ok: true, text: "Raccords entre zones suffisants"))
            }
        }
        // confiance : ce que le traitement pourra vraiment mesurer
        let target = s.modele.precision_cible_mm
        if let m = vs.sigmaMedianMm {
            out.append(Check(ok: vs.precisionOkPct >= goal,
                             text: String(format: "Précision attendue : %.1f cm en médiane, %.0f %% du lieu à ± %.0f cm (cible Depence)",
                                          Double(m) / 10, vs.precisionOkPct * 100, target / 10)))
        }
        if vs.lisse > 0 {
            out.append(Check(ok: vs.lissePct * 100 <= s.modele.lisse_alerte_pct,
                             text: String(format: "Surfaces unies ou trop sombres : %.0f %% du lieu (bleu). ", vs.lissePct * 100)
                                + (store.lidar ? "Le LiDAR les mesure à moins de 5 m."
                                   : "La photo seule les devinera : approchez-vous, éclairez, posez des mires ou utilisez le mode LiDAR.")))
        }
        if controller.trackingJumps > 0 {
            out.append(Check(ok: false, text: "Suivi AR : \(controller.trackingJumps) saut(s) détecté(s). La carte de couverture peut être décalée par endroits : vérifiez que les zones vertes sont bien en face des vraies surfaces. Le traitement recale les photos lui-même."))
        }
        if controller.repriseZones > 0 {
            out.append(Check(ok: vs.redoTotal > 0 && vs.redoOk >= vs.redoTotal,
                             text: "Reprise : \(vs.redoOk) / \(vs.redoTotal) cubes refaits (\(controller.repriseZones) zones signalées par le traitement)"))
        }
        let ready = vs.progress >= goal && vs.precisionOkPct >= goal && vs.lissePct * 100 <= s.modele.lisse_alerte_pct
            && !controller.vigilanceItems.contains { $0.level == .bloquant }
        out.insert(Check(ok: ready, text: ready
                         ? "Prêt pour Depence : le lieu est couvert et mesurable à la précision voulue. Le contrôle final se fait au traitement (rapport « Fidélité du modèle »)."
                         : "Pas encore prêt pour Depence : voir les lignes orange ci-dessous."), at: 0)
        out.append(Check(ok: store.count(.liaison) >= s.passes.photos_liaison_min,
                         text: "Liaison : \(store.count(.liaison)) / \(s.passes.photos_liaison_min) photos"))
        out.append(Check(ok: store.count(.entree) > 0 || !s.passes.mur_entree_obligatoire,
                         text: "Mur d'entrée : \(store.count(.entree)) photos"
                            + (store.count(.entree) == 0 ? " (profondeur estimée)" : "")))
        if store.zones.count > 1 {
            let frames = Set(store.photos.map { $0.ar_frame ?? 0 }).count
            out.append(Check(ok: true, text: "Zones : " + store.zones.map(\.name).joined(separator: ", ")
                             + (frames > 1 ? " (\(frames) repères AR, à relier par mires ou liaison)" : "")))
        }
        // pièces et passages (≥ 0.11.0)
        let st = store.passages.map { Pieces.status($0, photos: store.photos, rules: s.pieces) }
        if !st.isEmpty {
            let ok = st.filter(\.ok).count
            out.append(Check(ok: ok == st.count,
                             text: "Passages entre pièces : \(ok) / \(st.count) photographiés dans les deux sens"
                                + (ok == st.count ? "" : " (voir « Points de vigilance »)")))
        }
        let seules = store.zones.filter { z in z.type != .zone && store.photos.contains { ($0.zone ?? 0) == z.id }
            && !store.passages.contains { $0.de == z.id || $0.vers == z.id } }
        if !seules.isEmpty {
            out.append(Check(ok: false, text: "Pièces sans passage noté : " + seules.map(\.name).joined(separator: ", ")
                             + " (reliez-les par une mire vue des deux côtés)"))
        }
        for z in store.zones where z.type == .cage && store.photos.contains(where: { ($0.zone ?? 0) == z.id }) {
            let n = Pieces.paliers(zone: z.id, photos: store.photos, rules: s.pieces).count
            out.append(Check(ok: n >= 2, text: "\(z.name) : \(n) palier(s) photographié(s)"))
        }
        // siège modèle (≥ 0.10.0) : scanné de près, dupliqué sur toutes les places par le traitement
        let sieges = store.points.filter { $0.kind == .siege_modele }
        let nSiege = store.count(.siege)
        let minSiege = 3 * max(1, s.volumes.siege_secteurs_min)
        if sieges.isEmpty {
            out.append(Check(ok: true, text: "Pas de siège modèle : si le lieu a des sièges fixes, la passe « Siège modèle » "
                             + "(un siège photographié de près) les fait tous modéliser au millimètre.", info: true))
        } else {
            out.append(Check(ok: nSiege >= minSiege,
                             text: "Siège modèle : \(nSiege) photos de près" + (nSiege >= minSiege ? "" : " (au moins \(minSiege) : trois tours)")))
            if !store.points.contains(where: { $0.kind == .cote_entraxe && $0.valeur_m != nil }) {
                out.append(Check(ok: true, text: "Pas de cote « Entraxe » : le traitement la mesurera sur le scan ; "
                                 + "au télémètre sur 10 places, elle est plus sûre.", info: true))
            }
        }
        let reps = store.points.filter { !$0.kind.isCote && $0.kind != .siege_modele }
        if !reps.isEmpty {
            let complete = reps.filter { p in p.ends.allSatisfy { $0.sightings.count >= 2 || $0.ar_point != nil } }
            out.append(Check(ok: complete.count == reps.count,
                             text: "Points d'accroche : \(complete.count) / \(reps.count) bien visés"))
        }
        let cotes = store.points.filter { $0.kind.isCote }
        if !cotes.isEmpty {
            let ok = cotes.filter { p in p.valeur_m != nil && p.ends.allSatisfy { $0.sightings.count >= 1 } }
            out.append(Check(ok: ok.count == cotes.count,
                             text: "Cotes au télémètre : \(ok.count) / \(cotes.count) visées et saisies"))
        } else {
            out.append(Check(ok: true, text: "Aucune cote au télémètre : prenez-en au moins une longue (terrain, salle) "
                             + "et le giron et la contremarche de chaque gradin, pour un modèle Depence vérifié.",
                             info: true))
        }
        // points de vigilance (app ≥ 0.9.0) : bloquants et importants
        for item in controller.vigilanceItems where item.level < .conseil {
            out.append(Check(ok: false, text: "Vigilance : " + item.title))
        }
        let vs2 = controller.venueSummary
        let riskTotal = vs2.riskTotal.reduce(0, +)
        if riskTotal > 0 {
            out.append(Check(ok: vs2.vigilanceLeft == 0,
                             text: "Points difficiles (relief, fins, motifs répétés, reflets) : \(vs2.vigilanceLeft) cubes encore jaunes"))
        }
        return out
    }

    var body: some View {
        NavigationStack {
            List {
                Section("Bilan") {
                    ForEach(checks) { c in
                        Label(c.text, systemImage: c.info ? "info.circle.fill"
                              : (c.ok ? "checkmark.circle.fill" : "exclamationmark.triangle.fill"))
                            .foregroundStyle(c.info ? Color.blue : (c.ok ? Color.green : Color.orange))
                    }
                }
                Section("Export") {
                    Text("\(store.photos.count) photos dans \(store.folder.lastPathComponent)")
                    if let zip = zip {
                        ShareLink(item: zip) { Label("Envoyer (AirDrop, Fichiers…)", systemImage: "square.and.arrow.up") }
                    } else {
                        Button {
                            zipping = true
                            DispatchQueue.global(qos: .userInitiated).async {
                                let z = store.makeZip()
                                DispatchQueue.main.async { zip = z; zipping = false }
                            }
                        } label: {
                            Label(zipping ? "Préparation…" : "Préparer le zip", systemImage: "archivebox")
                        }
                        .disabled(zipping)
                    }
                    Text("Sur le Mac ou le media server : application Venue Capture, ou python -m vcap <dossier> -o lieu.vcap")
                        .font(.caption).foregroundStyle(.secondary)
                }
            }
            .navigationTitle("Terminer")
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Continuer") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Quitter") {
                        controller.writeVenueVoxels()
                        store.writeJSON()
                        dismiss()
                        onClose()
                    }
                }
            }
        }
    }
}
