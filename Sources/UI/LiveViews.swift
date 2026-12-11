import SwiftUI

/// État de l'aperçu en direct, en haut de l'écran de capture (app ≥ 0.11.0).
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
            Text("\(link.sentImages) img · \(link.sentPhotos) photos")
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
    @AppStorage(LiveLink.defaultsCode) private var code = ""
    let port: Int

    var body: some View {
        Section("Aperçu en direct sur ordinateur (facultatif)") {
            Toggle("Envoyer un aperçu pendant le scan", isOn: $enabled)
            if enabled {
                TextField("Adresse de l'ordinateur (ex. 100.101.102.103)", text: $address)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .keyboardType(.URL)
                TextField("Code affiché par l'ordinateur", text: $code)
                    .textInputAutocapitalization(.characters)
                    .autocorrectionDisabled()
                if !address.isEmpty, LiveLink.endpointURL(address, port: port) == nil {
                    Text("Adresse illisible.").font(.caption).foregroundStyle(.orange)
                }
                Text("Ouvrir « Aperçu en direct » dans l'application bureau : elle affiche son adresse et son code. En 4G, installer Tailscale sur l'iPhone et l'ordinateur (même compte) et saisir l'adresse Tailscale de l'ordinateur (100.x.x.x). Le scan complet reste enregistré sur l'iPhone en pleine qualité ; une coupure réseau ne le gêne pas.")
                    .font(.caption).foregroundStyle(.secondary)
            }
        }
    }
}
