import ARKit
import SwiftUI

struct HomeView: View {
    @EnvironmentObject var library: CaptureLibrary
    @State private var venue = ""
    @State private var lidar = false
    @State private var active: CaptureStore?

    private var lidarSupported: Bool { ARWorldTrackingConfiguration.supportsFrameSemantics(.sceneDepth) }

    var body: some View {
        NavigationStack {
            Form {
                Section("Nouvelle capture") {
                    TextField("Nom du lieu (ex. Espace 3000, fosse)", text: $venue)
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
                                                    lidar: lidar && lidarSupported)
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

                Section("Version et réglages") {
                    LabeledContent("App", value: "\(AppVersion.name) \(AppVersion.app)")
                    LabeledContent("Format de capture", value: "\(AppVersion.captureFormat)")
                    LabeledContent("Réglages", value: library.settingsSources.joined(separator: " + "))
                    Text("Pour changer un réglage : app Fichiers > Sur mon iPhone > Capture LED Wall, renommer capture_settings_exemple.json en capture_settings.json et modifier les valeurs.")
                        .font(.caption).foregroundStyle(.secondary)
                }
            }
            .navigationTitle("Capture LED Wall")
            .fullScreenCover(item: $active, onDismiss: { library.refresh() }) { store in
                CaptureView(store: store)
            }
            .onAppear { library.refresh() }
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
            if let zip = zip {
                ShareLink(item: zip) { Image(systemName: "square.and.arrow.up") }
            } else {
                Button { zip = Self.makeZip(url) } label: { Image(systemName: "archivebox") }
                    .buttonStyle(.borderless)
            }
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
