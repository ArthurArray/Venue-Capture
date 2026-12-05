import SwiftUI

@main
struct CaptureApp: App {
    @StateObject private var library = CaptureLibrary()

    var body: some Scene {
        WindowGroup {
            HomeView()
                .environmentObject(library)
        }
    }
}
