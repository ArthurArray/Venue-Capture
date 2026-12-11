import ARKit
import SwiftUI
import UniformTypeIdentifiers

struct HomeView: View {
    @EnvironmentObject var library: CaptureLibrary
    @State private var venue = ""
    @State private var lidar = false
    @State private var kind: VenueKind? = nil
    @State private var active: CaptureStore?
    @ObservedObject private var pairing = LivePairingStore.shared

    private var lidarSupported: Bool { ARWorldTrackingConfiguration.supportsFrameSemantics(.sceneDepth) }

    var body: some View {
        NavigationStack {
            Form {
                Section("Nouvelle capture") {
                    TextField("Nom du lieu (ex. Espace 3000, fosse)", text: $venue)
                    Picker("Type de lieu", selection: $kind) {
                        Text("Automatique (conseillé)").tag(VenueKind?.none)
                        ForEach(VenueKind.allCases) { k in Text(k.label).tag(Optional(k)) }
                    }
                    Text(kind?.detail ?? "L'app reconnaît le lieu pendant la préparation : lieu complexe par défaut, salle si elle ne voit que 4 murs à angle droit, sans gradins ni coursive.")
                        .font(.caption).foregroundStyle(.secondary)
                    Toggle(isOn: $lidar) {
                        VStack(alignment: .leading) {
                            Text("Mode LiDAR (facultatif)")
                            Text(lidarSupported
                                 ? "Enregistre aussi la profondeur. Plus de données, portée d'environ 5 m."
                                 : "Non disponible sur cet iPhone. Le mode photo seul suffit.")
                                .font(.caption).foregroundStyle(.secondary)
                        }
                    }
                    .disabled(!lidarSupported)
                    Button {
                        active = library.newCapture(name: venue.trimmingCharacters(in: .whitespaces),
                                                    lidar: lidar && lidarSupported, kind: kind)
                    } label: {
                        Label("Commencer", systemImage: "camera.viewfinder")
                    }
                    .disabled(!ARWorldTrackingConfiguration.isSupported)
                }

                Section("Captures enregistrées") {
                    if library.captures.isEmpty {
                        Text("Aucune capture").foregroundStyle(.secondary)
                    }
                    ForEach(library.captures, id: \.self) { url in
                        SavedCaptureRow(url: url) {
                            active = library.resume(url)
                        }
                    }
                }

                LiveSettingsSection(port: library.settings.apercu_direct.port_defaut)

                Section("Version et réglages") {
                    LabeledContent("App", value: "\(AppVersion.name) \(AppVersion.app)")
                    LabeledContent("Format de capture", value: "\(AppVersion.captureFormat)")
                    LabeledContent("Réglages", value: library.settingsSources.joined(separator: " + "))
                    Text("Pour changer un réglage : app Fichiers > Sur mon iPhone > Venue Capture, renommer capture_settings_exemple.json en capture_settings.json et modifier les valeurs.")
                        .font(.caption).foregroundStyle(.secondary)
                }
            }
            .navigationTitle("Venue Capture")
            .fullScreenCover(item: $active, onDismiss: { library.refresh() }) { store in
                CaptureView(store: store)
            }
            .onAppear { library.refresh() }
            .alert("Aperçu en direct", isPresented: Binding(get: { pairing.message != nil },
                                                             set: { if !$0 { pairing.message = nil } })) {
                Button("OK", role: .cancel) {}
            } message: {
                Text(pairing.message ?? "")
            }
        }
    }
}

extension CaptureStore: Identifiable {
    var id: String { folder.path }
}

struct SavedCaptureRow: View {
    let url: URL
    var onResume: () -> Void
    @State private var zip: URL?
    @State private var importing = false
    @State private var importMessage: String?

    private var photoCount: Int {
        let images = url.appendingPathComponent("images")
        return ((try? FileManager.default.contentsOfDirectory(atPath: images.path)) ?? [])
            .filter { $0.hasSuffix(".jpg") }.count
    }

    var body: some View {
        HStack {
            VStack(alignment: .leading) {
                Text(url.lastPathComponent)
                Text("\(photoCount) photos").font(.caption).foregroundStyle(.secondary)
            }
            Spacer()
            Button(action: onResume) { Image(systemName: "play.circle") }
                .buttonStyle(.borderless)
            // zones à reprendre, écrites par le traitement (…_reprise.json)
            Button { importing = true } label: { Image(systemName: "arrow.uturn.backward.circle") }
                .buttonStyle(.borderless)
            if let zip = zip {
                ShareLink(item: zip) { Image(systemName: "square.and.arrow.up") }
            } else {
                Button { zip = Self.makeZip(url) } label: { Image(systemName: "archivebox") }
                    .buttonStyle(.borderless)
            }
        }
        .fileImporter(isPresented: $importing, allowedContentTypes: [.json]) { result in
            if case .success(let src) = result {
                importMessage = CaptureLibrary.importReprise(from: src, into: url)
            }
        }
        .alert("Reprise", isPresented: Binding(get: { importMessage != nil }, set: { if !$0 { importMessage = nil } })) {
            Button("OK", role: .cancel) {}
        } message: {
            Text(importMessage ?? "")
        }
    }

    static func makeZip(_ folder: URL) -> URL? {
        var result: URL?
        var err: NSError?
        NSFileCoordinator().coordinate(readingItemAt: folder, options: .forUploading, error: &err) { zipURL in
            let dest = FileManager.default.temporaryDirectory.appendingPathComponent(folder.lastPathComponent + ".zip")
            try? FileManager.default.removeItem(at: dest)
            if (try? FileManager.default.copyItem(at: zipURL, to: dest)) != nil { result = dest }
        }
        return result
    }
}
