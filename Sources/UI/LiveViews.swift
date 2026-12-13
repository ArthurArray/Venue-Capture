import SwiftUI

/// État de l'aperçu en direct, en haut de l'écran de capture (app ≥ 0.12.0).
struct LiveBadge: View {
    @ObservedObject var link: LiveLink

    private var color: Color {
        switch link.status {
        case .ok: return .green
        case .slow: return .yellow
        case .connecting: return .white
        case .error: return .orange
        }
    }

    var body: some View {
        HStack(spacing: 6) {
            Image(systemName: link.status == .error ? "wifi.exclamationmark" : "dot.radiowaves.left.and.right")
            Text(link.statusText)
            if let ms = link.latencyMs, link.status != .error { Text("\(ms) ms") }
            // la couverture de l'ordinateur est celle de l'iPhone (toutes les photos) : vérifiée ou pas
            if link.status != .error {
                Image(systemName: link.inSync ? "checkmark.circle" : "arrow.triangle.2.circlepath")
            }
            Text("\(link.sentImages) img · \(link.sentPhotos) vignettes")
            if link.pendingPhotos > 0 { Text("(\(link.pendingPhotos) en attente)") }
        }
        .font(.caption2)
        .foregroundStyle(color)
        .lineLimit(1)
        .minimumScaleFactor(0.7)
    }
}

/// Réglage sur l'écran d'accueil : facultatif, désactivé par défaut.
struct LiveSettingsSection: View {
    @AppStorage(LiveLink.defaultsEnabled) private var enabled = false
    @AppStorage(LiveLink.defaultsAddress) private var address = ""
    @ObservedObject private var store = LivePairingStore.shared
    @State private var pasted = ""
    @State private var scanning = false
    @State private var scanned: URL?
    let port: Int

    var body: some View {
        Section("Aperçu en direct sur ordinateur (facultatif)") {
            Toggle("Envoyer un aperçu pendant le scan", isOn: $enabled)
            if enabled {
                if let p = store.pairing {
                    LabeledContent("Appairé à", value: p.name)
                    LabeledContent("Clé", value: p.fingerprint)
                    if !p.addresses.isEmpty {
                        Text("Adresses : " + p.addresses.joined(separator: ", "))
                            .font(.caption).foregroundStyle(.secondary)
                    }
                    Button {
                        scanning = true
                    } label: {
                        Label("Rescanner le QR code (nouvelle adresse)", systemImage: "qrcode.viewfinder")
                    }
                    Button("Oublier cet ordinateur", role: .destructive) { store.forget() }
                } else {
                    Button {
                        scanning = true
                    } label: {
                        Label("Scanner le QR code de l'ordinateur", systemImage: "qrcode.viewfinder")
                            .font(.headline)
                    }
                    Text("Sur l'ordinateur : application bureau > « Aperçu en direct… » affiche le QR code.")
                        .font(.caption).foregroundStyle(.secondary)
                    HStack {
                        TextField("…ou coller le lien d'appairage", text: $pasted)
                            .textInputAutocapitalization(.never)
                            .autocorrectionDisabled()
                        Button("OK") {
                            if let u = URL(string: pasted.trimmingCharacters(in: .whitespacesAndNewlines)) {
                                store.handle(u)
                            }
                            pasted = ""
                        }
                        .disabled(pasted.isEmpty)
                    }
                }
                TextField("Autre adresse (facultatif)", text: $address)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .keyboardType(.URL)
                if !address.isEmpty, LiveLink.endpointURL(address, port: port) == nil {
                    Text("Adresse illisible.").font(.caption).foregroundStyle(.orange)
                }
                Text("Chaque envoi est chiffré avec la clé de l'ordinateur appairé : une autre copie de l'app ne peut ni l'utiliser ni lire l'aperçu. En 4G, l'ordinateur ouvre un tunnel temporaire sans compte : son adresse change à chaque ouverture de l'aperçu, rescanner alors son QR code depuis l'app (la clé reste la même). Le scan complet reste enregistré sur l'iPhone en pleine qualité ; une coupure réseau ne le gêne pas.")
                    .font(.caption).foregroundStyle(.secondary)
            }
        }
        // le lien est traité une fois la feuille fermée, pour que l'alerte de confirmation s'affiche
        .sheet(isPresented: $scanning, onDismiss: {
            if let u = scanned { scanned = nil; store.handle(u) }
        }) {
            QRScannerSheet { url in scanned = url }
        }
    }
}
