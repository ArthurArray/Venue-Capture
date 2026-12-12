import AVFoundation
import SwiftUI
import UIKit

/// Scanner du QR code d'appairage, dans l'app (≥ 0.14.0) : plus besoin de l'appareil photo d'iOS.
/// Ne garde que les liens `venuecapture://` ; tout autre QR code est ignoré avec un message.
struct QRScannerSheet: View {
    @Environment(\.dismiss) private var dismiss
    @State private var hint = "Viser le QR code affiché par l'ordinateur (fenêtre « Aperçu en direct »)."
    @State private var denied = false
    let onLink: (URL) -> Void

    var body: some View {
        NavigationStack {
            ZStack {
                Color.black.ignoresSafeArea()
                if denied {
                    VStack(spacing: 12) {
                        Image(systemName: "camera.fill").font(.largeTitle)
                        Text("L'app n'a pas accès à la caméra.")
                        Button("Ouvrir les Réglages") {
                            if let u = URL(string: UIApplication.openSettingsURLString) { UIApplication.shared.open(u) }
                        }
                    }
                    .foregroundStyle(.white)
                } else {
                    QRCameraView(
                        onCode: { code in
                            guard let u = URL(string: code), u.scheme?.lowercased() == "venuecapture" else {
                                hint = "Ce QR code n'est pas celui de Venue Capture."
                                return false
                            }
                            UINotificationFeedbackGenerator().notificationOccurred(.success)
                            onLink(u)
                            dismiss()
                            return true
                        },
                        onDenied: { denied = true })
                    .ignoresSafeArea()
                    RoundedRectangle(cornerRadius: 18)
                        .stroke(.white.opacity(0.9), lineWidth: 3)
                        .frame(width: 250, height: 250)
                    VStack {
                        Spacer()
                        Text(hint)
                            .font(.callout)
                            .multilineTextAlignment(.center)
                            .padding(12)
                            .background(.ultraThinMaterial, in: RoundedRectangle(cornerRadius: 12))
                            .padding()
                    }
                }
            }
            .navigationTitle("Scanner le QR code")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Annuler") { dismiss() } }
            }
        }
    }
}

/// Caméra arrière + lecture des QR codes (AVFoundation, iOS 16).
struct QRCameraView: UIViewControllerRepresentable {
    /// Rend true si le code est accepté (la lecture s'arrête alors).
    let onCode: (String) -> Bool
    let onDenied: () -> Void

    func makeUIViewController(context: Context) -> Controller {
        let c = Controller()
        c.onCode = onCode
        c.onDenied = onDenied
        return c
    }

    func updateUIViewController(_ controller: Controller, context: Context) {}

    final class Controller: UIViewController, AVCaptureMetadataOutputObjectsDelegate {
        var onCode: ((String) -> Bool)?
        var onDenied: (() -> Void)?
        private let session = AVCaptureSession()
        private let queue = DispatchQueue(label: "fr.venuecapture.qr")
        private var preview: AVCaptureVideoPreviewLayer?
        private var done = false
        private var lastRefused: String?

        override func viewDidLoad() {
            super.viewDidLoad()
            view.backgroundColor = .black
            switch AVCaptureDevice.authorizationStatus(for: .video) {
            case .authorized: configure()
            case .notDetermined:
                AVCaptureDevice.requestAccess(for: .video) { ok in
                    DispatchQueue.main.async { ok ? self.configure() : self.onDenied?() }
                }
            default: onDenied?()
            }
        }

        private func configure() {
            guard let device = AVCaptureDevice.default(.builtInWideAngleCamera, for: .video, position: .back),
                  let input = try? AVCaptureDeviceInput(device: device),
                  session.canAddInput(input) else { onDenied?(); return }
            session.addInput(input)
            let output = AVCaptureMetadataOutput()
            guard session.canAddOutput(output) else { return }
            session.addOutput(output)
            output.setMetadataObjectsDelegate(self, queue: .main)
            output.metadataObjectTypes = [.qr]
            let layer = AVCaptureVideoPreviewLayer(session: session)
            layer.videoGravity = .resizeAspectFill
            layer.frame = view.bounds
            view.layer.addSublayer(layer)
            preview = layer
            queue.async { self.session.startRunning() }
        }

        override func viewDidLayoutSubviews() {
            super.viewDidLayoutSubviews()
            preview?.frame = view.bounds
        }

        override func viewWillDisappear(_ animated: Bool) {
            super.viewWillDisappear(animated)
            queue.async { if self.session.isRunning { self.session.stopRunning() } }
        }

        func metadataOutput(_ output: AVCaptureMetadataOutput, didOutput objects: [AVMetadataObject],
                            from connection: AVCaptureConnection) {
            guard !done else { return }
            for case let o as AVMetadataMachineReadableCodeObject in objects {
                guard let s = o.stringValue, s != lastRefused else { continue }
                if onCode?(s) == true {
                    done = true
                    queue.async { self.session.stopRunning() }
                    return
                }
                lastRefused = s
            }
        }
    }
}
