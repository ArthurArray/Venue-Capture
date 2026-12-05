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
    }

    private var checks: [Check] {
        let s = store.settings
        var out: [Check] = []
        out.append(Check(ok: controller.room.isDefined, text: "Mur LED désigné"))
        let minScale = s.mires.photos_min_par_mire * s.mires.mires.count
        out.append(Check(ok: store.count(.echelle) >= minScale,
                         text: "Échelle : \(store.count(.echelle)) / \(minScale) photos de mires"))
        out.append(Check(ok: store.count(.maitresse) >= s.passes.photos_maitresse_min,
                         text: "Photo maîtresse : \(store.count(.maitresse))"))
        for surf in SurfaceKey.bandSurfaces {
            let v = controller.bandProgress[surf] ?? 0
            out.append(Check(ok: v >= 0.95,
                             text: "Bande \(surf.label) : \(Int(v * 100)) % couverte, \(store.count(surface: surf)) photos"))
        }
        out.append(Check(ok: store.count(.liaison) >= s.passes.photos_liaison_min,
                         text: "Liaison : \(store.count(.liaison)) / \(s.passes.photos_liaison_min) photos"))
        out.append(Check(ok: store.count(.entree) > 0 || !s.passes.mur_entree_obligatoire,
                         text: "Mur d'entrée : \(store.count(.entree)) photos"
                            + (store.count(.entree) == 0 ? " (profondeur estimée)" : "")))
        return out
    }

    var body: some View {
        NavigationStack {
            List {
                Section("Bilan") {
                    ForEach(checks) { c in
                        Label(c.text, systemImage: c.ok ? "checkmark.circle.fill" : "exclamationmark.triangle.fill")
                            .foregroundStyle(c.ok ? Color.green : Color.orange)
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
                    Text("Sur le Mac ou le media server : python -m ledcap <dossier> -o lieu.ledcap")
                        .font(.caption).foregroundStyle(.secondary)
                }
            }
            .navigationTitle("Terminer")
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Continuer") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Quitter") {
                        store.writeJSON()
                        dismiss()
                        onClose()
                    }
                }
            }
        }
    }
}
