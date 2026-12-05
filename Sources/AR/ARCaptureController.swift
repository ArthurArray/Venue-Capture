import ARKit
import AVFoundation
import Combine
import SceneKit
import UIKit

/// Pilote la session AR : détection des surfaces, choix du mur LED, prises de vue
/// (manuelles ou automatiques), contrôles qualité et carte de couverture.
final class ARCaptureController: NSObject, ObservableObject, ARSessionDelegate {
    let sceneView = ARSCNView(frame: .zero)
    let store: CaptureStore
    let settings: CaptureSettings
    let rules: CoverageRules
    let room = RoomModel()
    let lidarSupported = ARWorldTrackingConfiguration.supportsFrameSemantics(.sceneDepth)

    // État affiché
    @Published var pass: CapturePass = .preparation { didSet { passChanged() } }
    @Published var autoCapture: Bool
    @Published var trackingOK = false
    @Published var trackingText = "Initialisation…"
    @Published var exposureLocked = false
    @Published var capturing = false
    @Published var message: String?
    @Published var levelDeg: Double = 0        // inclinaison latérale de l'image
    @Published var pitchDeg: Double = 0        // élévation de la visée
    @Published var aimSurface: SurfaceKey?
    @Published var aimDistance: Float?
    @Published var aimAngleDeg: Float?
    @Published var aimGsdMm: Float?
    @Published var aimInBand = false
    @Published var bandProgress: [SurfaceKey: Double] = [:]
    @Published var venueProgress: Double = 0
    @Published var surfacesFound = 0
    @Published var stable = false

    private var coverages: [UUID: SurfaceCoverage] = [:]
    private var overlays: [UUID: SCNNode] = [:]
    private var lastShotTransform: simd_float4x4?
    private var lastShotTime: TimeInterval = 0
    private var prevTransform: simd_float4x4?
    private var prevTime: TimeInterval = 0
    private var linSpeed: Float = 0
    private var angSpeedDeg: Float = 0
    private var lastAimTime: TimeInterval = 0
    private var lastRenderTime: TimeInterval = 0
    private var sharpnessByPass: [CapturePass: [Double]] = [:]
    private var lastDepthFrame: ARFrame?
    private var cameraY: Float = 1.5
    private var cameraPosition = SIMD3<Float>(0, 0, 0)
    private var latestCamera: ARCamera?
    private var anchorsByID: [UUID: ARAnchor] = [:]
    /// Rapport entre la photo pleine résolution et le flux vidéo (mesuré à chaque photo).
    private var hiResScale: Float = 0

    init(store: CaptureStore) {
        self.store = store
        self.settings = store.settings
        self.rules = CoverageRules(store.settings)
        self.autoCapture = store.settings.declenchement.auto_par_defaut
        super.init()
        store.room = room
        sceneView.session.delegate = self
        sceneView.automaticallyUpdatesLighting = false
        sceneView.rendersCameraGrain = false
    }

    // MARK: Session

    func start() {
        let config = ARWorldTrackingConfiguration()
        config.planeDetection = [.horizontal, .vertical]
        config.worldAlignment = .gravity
        if let fmt = ARWorldTrackingConfiguration.recommendedVideoFormatForHighResolutionFrameCapturing {
            config.videoFormat = fmt
        }
        if store.lidar && lidarSupported {
            config.frameSemantics.insert(.sceneDepth)
            if ARWorldTrackingConfiguration.supportsSceneReconstruction(.mesh) {
                config.sceneReconstruction = .mesh
            }
        }
        sceneView.session.run(config)
        UIApplication.shared.isIdleTimerDisabled = true
    }

    func pause() {
        sceneView.session.pause()
        UIApplication.shared.isIdleTimerDisabled = false
    }

    /// Verrouille exposition et balance des blancs : toutes les photos auront le même rendu.
    func setExposureLocked(_ lock: Bool) {
        guard let device = ARWorldTrackingConfiguration.configurableCaptureDeviceForPrimaryCamera else {
            message = "Verrouillage de l'exposition indisponible sur cet appareil"
            return
        }
        do {
            try device.lockForConfiguration()
            if lock {
                if device.isExposureModeSupported(.locked) { device.exposureMode = .locked }
                if device.isWhiteBalanceModeSupported(.locked) { device.whiteBalanceMode = .locked }
            } else {
                if device.isExposureModeSupported(.continuousAutoExposure) { device.exposureMode = .continuousAutoExposure }
                if device.isWhiteBalanceModeSupported(.continuousAutoWhiteBalance) {
                    device.whiteBalanceMode = .continuousAutoWhiteBalance
                }
            }
            device.unlockForConfiguration()
            exposureLocked = lock
        } catch {
            message = "Impossible de verrouiller l'exposition : \(error.localizedDescription)"
        }
    }

    // MARK: Ancres (surfaces)

    func session(_ session: ARSession, didAdd anchors: [ARAnchor]) { updateAnchors(anchors) }
    func session(_ session: ARSession, didUpdate anchors: [ARAnchor]) { updateAnchors(anchors) }

    func session(_ session: ARSession, didRemove anchors: [ARAnchor]) {
        for a in anchors {
            coverages[a.identifier] = nil
            anchorsByID[a.identifier] = nil
            overlays[a.identifier]?.removeFromParentNode()
            overlays[a.identifier] = nil
        }
        surfacesFound = coverages.count
    }

    private func updateAnchors(_ anchors: [ARAnchor]) {
        for case let plane as ARPlaneAnchor in anchors {
            anchorsByID[plane.identifier] = plane
            let cov = coverages[plane.identifier] ?? SurfaceCoverage(
                anchorID: plane.identifier, transform: plane.transform,
                isVertical: plane.alignment == .vertical, cellSize: Float(settings.couverture.taille_cellule_m))
            cov.transform = plane.transform
            cov.center = plane.center
            cov.extentW = plane.planeExtent.width
            cov.extentH = plane.planeExtent.height
            cov.extentRot = plane.planeExtent.rotationOnYAxis
            if ARPlaneAnchor.isClassificationSupported {
                switch plane.classification {
                case .floor: cov.classification = .sol
                case .ceiling: cov.classification = .plafond
                default: cov.classification = nil
                }
            }
            cov.dirty = true
            coverages[plane.identifier] = cov
            if plane.alignment == .horizontal {
                let y = cov.centerWorld.y
                if y < cameraY - 0.8, room.floorY.map({ y < $0 }) ?? true { room.floorY = y }
            }
        }
        surfacesFound = coverages.count
    }

    /// Touche sur l'écran : en préparation, désigne le mur LED.
    func handleTap(at point: CGPoint) {
        guard pass == .preparation else { return }
        guard let q = sceneView.raycastQuery(from: point, allowing: .existingPlaneGeometry, alignment: .vertical),
              let hit = sceneView.session.raycast(q).first,
              let anchor = hit.anchor, let cov = coverages[anchor.identifier] else {
            message = "Aucun mur détecté ici : balayez-le lentement puis touchez-le à nouveau"
            return
        }
        room.setLED(cov, cameraPosition: cameraPosition)
        for c in coverages.values { c.dirty = true }
        store.writeJSON()
        message = "Mur LED choisi. Posez les mires à plus de \(String(format: "%.0f", settings.mires.distance_min_mur_led_m)) m de ce mur."
    }

    // MARK: Images

    func session(_ session: ARSession, didUpdate frame: ARFrame) {
        let cam = frame.camera
        latestCamera = cam
        let t = cam.transform
        cameraPosition = SIMD3(t.columns.3.x, t.columns.3.y, t.columns.3.z)
        cameraY = cameraPosition.y
        if store.lidar, frame.sceneDepth != nil { lastDepthFrame = frame }

        // vitesses (lissées)
        if let p = prevTransform, frame.timestamp > prevTime {
            let dt = Float(frame.timestamp - prevTime)
            let pp = SIMD3(p.columns.3.x, p.columns.3.y, p.columns.3.z)
            linSpeed = 0.8 * linSpeed + 0.2 * simd_length(cameraPosition - pp) / dt
            angSpeedDeg = 0.8 * angSpeedDeg + 0.2 * Self.angleDeg(p, t) / dt
        }
        prevTransform = t
        prevTime = frame.timestamp

        let now = frame.timestamp
        if now - lastAimTime > 0.1 {
            lastAimTime = now
            updateTracking(cam.trackingState)
            updateLevel(t)
            updateAim(frame)
            let d = settings.declenchement
            stable = linSpeed < Float(d.vitesse_max_m_s) && angSpeedDeg < Float(d.rotation_max_deg_s)
            if shouldAutoCapture(now: now, camera: cam) { capture(auto: true) }
        }
        if now - lastRenderTime > 0.3 {
            lastRenderTime = now
            refreshOverlays()
        }
    }

    private func updateTracking(_ s: ARCamera.TrackingState) {
        if case .normal = s { trackingOK = true } else { trackingOK = false }
        trackingText = CaptureStore.trackingName(s)
    }

    private func updateLevel(_ t: simd_float4x4) {
        // Axe X de l'image (côté long du capteur) : horizontal si le téléphone est de niveau, à l'horizontale.
        levelDeg = Double(asin(max(-1, min(1, t.columns.0.y)))) * 180 / .pi
        pitchDeg = Double(asin(max(-1, min(1, -t.columns.2.y)))) * 180 / .pi
    }

    private func updateAim(_ frame: ARFrame) {
        let center = CGPoint(x: sceneView.bounds.midX, y: sceneView.bounds.midY)
        guard let q = sceneView.raycastQuery(from: center, allowing: .existingPlaneGeometry, alignment: .any),
              let hit = sceneView.session.raycast(q).first,
              let anchor = hit.anchor, let cov = coverages[anchor.identifier] else {
            aimSurface = nil; aimDistance = nil; aimAngleDeg = nil; aimGsdMm = nil; aimInBand = false
            return
        }
        let p = SIMD3(hit.worldTransform.columns.3.x, hit.worldTransform.columns.3.y, hit.worldTransform.columns.3.z)
        let toCam = cameraPosition - p
        let dist = simd_length(toCam)
        let cosA = abs(simd_dot(simd_normalize(toCam), cov.normalWorld))
        let fx = frame.camera.intrinsics[0][0]
        // Résolution au sol estimée pour la photo pleine résolution
        let scale = hiResScale > 0 ? hiResScale : 4032 / Float(frame.camera.imageResolution.width)
        aimSurface = cov.surface
        aimDistance = dist
        aimAngleDeg = acos(min(1, cosA)) * 180 / .pi
        aimGsdMm = dist / (fx * scale) / max(cosA, 0.05) * 1000
        aimInBand = room.inBand(p, surface: cov.surface, depth: rules.bandDepth)
    }

    // MARK: Déclenchement

    private func shouldAutoCapture(now: TimeInterval, camera: ARCamera) -> Bool {
        guard autoCapture, pass.allowsAuto, trackingOK, stable, !capturing, room.isDefined else { return false }
        let d = settings.declenchement
        guard now - lastShotTime > d.intervalle_min_s else { return false }
        if pass == .bandes {
            guard let s = aimSurface, SurfaceKey.bandSurfaces.contains(s), aimInBand,
                  let ang = aimAngleDeg, ang <= Float(settings.couverture.bande_angle_max_deg),
                  let g = aimGsdMm, g <= Float(settings.couverture.bande_mm_par_px_max),
                  let dist = aimDistance else { return false }
            guard let last = lastShotTransform else { return true }
            // pas : largeur couverte × (1 − recouvrement)
            let res = camera.imageResolution
            let fy = camera.intrinsics[1][1]
            let footprint = dist * Float(res.height) / fy
            let step = footprint * Float(1 - d.recouvrement_bandes)
            return Self.distance(last, camera.transform) >= step
                || Self.angleDeg(last, camera.transform) >= Float(d.angle_liaison_deg)
        }
        guard let last = lastShotTransform else { return true }
        return Self.distance(last, camera.transform) >= Float(d.pas_liaison_m)
            || Self.angleDeg(last, camera.transform) >= Float(d.angle_liaison_deg)
    }

    /// Prend une photo pleine résolution, la contrôle, l'enregistre et met à jour la couverture.
    func capture(auto: Bool = false) {
        guard pass.takesPhotos, !capturing else { return }
        if !trackingOK && !auto {
            message = "Suivi AR \(trackingText) : la photo sera moins bien située"
        }
        if pass == .maitresse {
            let q = settings.qualite
            if abs(levelDeg) > q.niveau_max_deg {
                message = "Tenez le téléphone à l'horizontale et de niveau (niveau vert)"
                return
            }
            if abs(pitchDeg) > q.inclinaison_max_deg {
                message = String(format: "Visée inclinée de %.0f° : la photo est prise, mais une visée horizontale est préférable", pitchDeg)
            }
        }
        capturing = true
        let surface = (pass == .bandes) ? aimSurface : nil
        let currentPass = pass
        sceneView.session.captureHighResolutionFrame { [weak self] frame, error in
            DispatchQueue.main.async {
                guard let self = self else { return }
                guard let frame = frame ?? self.sceneView.session.currentFrame else {
                    self.capturing = false
                    self.message = "Échec de la prise de vue : \(error?.localizedDescription ?? "inconnu")"
                    return
                }
                self.process(frame: frame, pass: currentPass, surface: surface, auto: auto)
            }
        }
    }

    private func process(frame: ARFrame, pass: CapturePass, surface: SurfaceKey?, auto: Bool) {
        let quality = FrameQuality.measure(frame.capturedImage)
        let q = settings.qualite
        var history = sharpnessByPass[pass] ?? []
        if q.rejeter_floues, history.count >= 3 {
            let median = history.sorted()[history.count / 2]
            if quality.sharpness < median * q.nettete_min_relative {
                capturing = false
                lastShotTime = frame.timestamp
                message = auto ? nil : "Photo floue, recommencez en restant immobile"
                return
            }
        }
        history.append(quality.sharpness)
        sharpnessByPass[pass] = Array(history.suffix(30))
        if quality.clippedPct > q.ecretage_max_pct {
            message = String(format: "Attention : %.0f %% de l'image est brûlée ou bouchée", quality.clippedPct)
        }
        lastShotTransform = frame.camera.transform
        lastShotTime = frame.timestamp
        if let video = latestCamera?.imageResolution.width, video > 0 {
            hiResScale = Float(frame.camera.imageResolution.width / video)
        }
        let cam = PhotoCamera(transform: frame.camera.transform,
                              fx: frame.camera.intrinsics[0][0], fy: frame.camera.intrinsics[1][1],
                              cx: frame.camera.intrinsics[2][0], cy: frame.camera.intrinsics[2][1],
                              width: Float(frame.camera.imageResolution.width),
                              height: Float(frame.camera.imageResolution.height))
        store.save(frame: frame, pass: pass, surface: surface, quality: quality,
                   depthFrame: lastDepthFrame) { [weak self] _ in
            guard let self = self else { return }
            for c in self.coverages.values { c.integrate(cam, rules: self.rules) }
            self.capturing = false
            if !auto { UIImpactFeedbackGenerator(style: .light).impactOccurred() }
        }
    }

    func undoLast() {
        store.removeLast()
        message = "Dernière photo supprimée (la carte de couverture n'est pas recalculée)"
    }

    private func passChanged() {
        lastShotTransform = nil
        message = nil
        for c in coverages.values { c.dirty = true }
    }

    // MARK: Carte de couverture

    private func refreshOverlays() {
        var bandOk: [SurfaceKey: Int] = [:], bandTotal: [SurfaceKey: Int] = [:]
        var venueOk = 0, venueTotal = 0
        for cov in coverages.values {
            let newSurface = room.classify(cov, cameraY: cameraY)
            if newSurface != cov.surface { cov.surface = newSurface; cov.dirty = true }
            guard let range = cov.cellRange() else { continue }
            let (ri, rj) = range
            let nx = ri.count, ny = rj.count
            var pixels = [UInt8](repeating: 0, count: nx * ny * 4)
            for (ci, i) in ri.enumerated() {
                for (cj, j) in rj.enumerated() {
                    let (lx, lz) = cov.cellCenter(i, j)
                    guard cov.contains(lx, lz) else { continue }
                    let p = cov.worldPoint(lx, lz)
                    let band = room.inBand(p, surface: cov.surface, depth: rules.bandDepth)
                    let cell = cov.cells[SurfaceCoverage.key(i, j)]
                    let st = cov.state(cell, inBand: band && pass == .bandes, rules: rules)
                    if band {
                        bandTotal[cov.surface, default: 0] += 1
                        if cov.state(cell, inBand: true, rules: rules) == .ok { bandOk[cov.surface, default: 0] += 1 }
                    }
                    venueTotal += 1
                    if cov.state(cell, inBand: false, rules: rules) == .ok { venueOk += 1 }
                    let rgba = color(state: st, band: band, ledWall: cov.surface == .mur_fond)
                    let o = (cj * nx + ci) * 4
                    // alpha prémultiplié
                    let al = Int(rgba.3)
                    pixels[o] = UInt8(Int(rgba.0) * al / 255)
                    pixels[o + 1] = UInt8(Int(rgba.1) * al / 255)
                    pixels[o + 2] = UInt8(Int(rgba.2) * al / 255)
                    pixels[o + 3] = rgba.3
                }
            }
            guard cov.dirty else { continue }
            cov.dirty = false
            updateOverlayNode(cov, ri: ri, rj: rj, pixels: pixels)
        }
        var bp: [SurfaceKey: Double] = [:]
        for (k, tot) in bandTotal where tot > 0 { bp[k] = Double(bandOk[k] ?? 0) / Double(tot) }
        bandProgress = bp
        venueProgress = venueTotal > 0 ? Double(venueOk) / Double(venueTotal) : 0
    }

    private func color(state: CellState, band: Bool, ledWall: Bool) -> (UInt8, UInt8, UInt8, UInt8) {
        let a = UInt8(max(0, min(1, settings.couverture.opacite)) * 255)
        if pass == .preparation {
            return ledWall ? (40, 120, 255, a) : (120, 200, 255, a / 2)
        }
        if pass == .bandes && !band { return (128, 128, 128, a / 5) }
        switch state {
        case .ok: return (40, 200, 90, a / 2)
        case .faible: return (255, 170, 0, a)
        case .sombre: return (10, 10, 25, UInt8(min(255, Int(a) + 60)))
        case .hors: return (0, 0, 0, 0)
        }
    }

    private func updateOverlayNode(_ cov: SurfaceCoverage, ri: ClosedRange<Int32>, rj: ClosedRange<Int32>,
                                   pixels: [UInt8]) {
        guard let anchor = anchorsByID[cov.anchorID], let anchorNode = sceneView.node(for: anchor) else {
            cov.dirty = true
            return
        }
        let nx = ri.count, ny = rj.count
        let c = CGFloat(cov.cellSize)
        let node: SCNNode
        if let existing = overlays[cov.anchorID] {
            node = existing
        } else {
            node = SCNNode()
            node.eulerAngles.x = -.pi / 2
            node.renderingOrder = 10
            anchorNode.addChildNode(node)
            overlays[cov.anchorID] = node
        }
        let plane = SCNPlane(width: CGFloat(nx) * c, height: CGFloat(ny) * c)
        let mat = SCNMaterial()
        mat.diffuse.contents = Self.image(pixels: pixels, width: nx, height: ny)
        mat.diffuse.magnificationFilter = .nearest
        mat.diffuse.minificationFilter = .nearest
        mat.lightingModel = .constant
        mat.isDoubleSided = true
        mat.writesToDepthBuffer = false
        mat.transparencyMode = .aOne
        plane.materials = [mat]
        node.geometry = plane
        let x0 = Float(ri.lowerBound) * cov.cellSize, z0 = Float(rj.lowerBound) * cov.cellSize
        node.simdPosition = SIMD3(x0 + Float(nx) * cov.cellSize / 2, 0.003, z0 + Float(ny) * cov.cellSize / 2)
    }

    private static func image(pixels: [UInt8], width: Int, height: Int) -> UIImage? {
        var px = pixels
        guard let ctx = CGContext(data: &px, width: width, height: height, bitsPerComponent: 8,
                                  bytesPerRow: width * 4, space: CGColorSpaceCreateDeviceRGB(),
                                  bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue),
              let cg = ctx.makeImage() else { return nil }
        return UIImage(cgImage: cg)
    }

    // MARK: Outils

    static func distance(_ a: simd_float4x4, _ b: simd_float4x4) -> Float {
        simd_length(SIMD3(a.columns.3.x - b.columns.3.x, a.columns.3.y - b.columns.3.y, a.columns.3.z - b.columns.3.z))
    }

    /// Angle entre les directions de visée de deux poses, en degrés.
    static func angleDeg(_ a: simd_float4x4, _ b: simd_float4x4) -> Float {
        let fa = -SIMD3(a.columns.2.x, a.columns.2.y, a.columns.2.z)
        let fb = -SIMD3(b.columns.2.x, b.columns.2.y, b.columns.2.z)
        return acos(max(-1, min(1, simd_dot(fa, fb)))) * 180 / .pi
    }
}
