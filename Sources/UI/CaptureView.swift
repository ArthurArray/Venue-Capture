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
        .sheet(isPresented: $showFinish) {
            FinishView(store: store, controller: controller) { dismiss() }
        }
    }

    // MARK: Haut : passes et consigne

    private var topPanel: some View {
        VStack(alignment: .leading, spacing: 6) {
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 6) {
                    ForEach(CapturePass.allCases) { p in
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
                Text(controller.pass.title).font(.headline)
                Spacer()
                Image(systemName: controller.trackingOK ? "location.fill" : "location.slash")
                    .foregroundStyle(controller.trackingOK ? .green : .orange)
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
                Text(controller.pass.instruction).font(.callout).foregroundStyle(.white)
            }
            if !controller.trackingOK {
                Text("Suivi : \(controller.trackingText)").font(.caption).foregroundStyle(.orange)
            }
            if controller.pass == .preparation {
                Text(controller.room.isDefined
                     ? "Mur LED choisi. Passez à « Échelle » quand les mires sont posées."
                     : "\(controller.surfacesFound) surfaces détectées. Touchez le mur LED.")
                    .font(.caption).foregroundStyle(controller.room.isDefined ? .green : .yellow)
            }
        }
        .padding(10)
        .background(.black.opacity(0.55), in: RoundedRectangle(cornerRadius: 12))
    }

    // MARK: Progression

    @ViewBuilder private var progressPanel: some View {
        if controller.pass == .bandes {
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
        } else if controller.pass == .liaison || controller.pass == .entree {
            HStack {
                Text("Lieu couvert : \(Int(controller.venueProgress * 100)) %")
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
