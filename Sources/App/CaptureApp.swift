import SwiftUI

@main
struct CaptureApp: App {
    @StateObject private var library = CaptureLibrary()

    var body: some Scene {
        WindowGroup {
            HomeView()
                .environmentObject(library)
                // QR code d'appairage de l'aperçu en direct (venuecapture://apparier?…)
                .onOpenURL { url in LivePairingStore.shared.handle(url) }
        }
    }
}
