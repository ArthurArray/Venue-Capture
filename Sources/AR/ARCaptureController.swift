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
    /// Sans mur LED : part du lieu couverte avec les critères de détail (passe « Détail »).
    @Published var detailProgress: Double = 0
    @Published var venueProgress: Double = 0
    /// Surface masquée (m²) : vue nulle part, cachée par un objet. Il faut en faire le tour.
    @Published var maskedArea: Double = 0
    /// Part de l'image occupée par des personnes (%), nil si la segmentation est indisponible.
    @Published var peoplePct: Double?
    private(set) var peopleSegmentation = false
    @Published var surfacesFound = 0
    @Published var stable = false
    /// Reprise : ARKit cherche à se recaler sur la carte enregistrée.
    @Published var relocalizing = false
    /// Point d'accroche en cours de visée.
    @Published var rigDraft: RigPoint?
    @Published var rigEnd = 0
    @Published var rigKind: RigPoint.Kind = .point
    /// Passe « Tour d'objet » : objet en cours, secteurs remplis, secteur où se trouve le téléphone.
    @Published var tourObject: TourObject?
    @Published var tourSector: Int?
    @Published var tourAimOK = false
    /// Passe « Marche » : carrés parcourus (repère AR courant), position, vues plafond / sol.
    @Published var walkCells: Set<SIMD2<Int32>> = []
    @Published var walkPosition: SIMD2<Float>?
    @Published var walkHeading: Float = 0
    @Published var ceilingShots = 0
    @Published var floorShots = 0

    private var coverages: [UUID: SurfaceCoverage] = [:]
    private var overlays: [UUID: SCNNode] = [:]
    private var lastShotTransform: simd_float4x4?
    private var lastShotTime: TimeInterval = 0
    private var prevTransform: simd_float4x4?
    private var prevTime: TimeInterval = 0
    private var linSpeed: Float = 0
    private var angSpeedDeg: Float = 0
    private var lastAimTime: TimeInterval = 0
    private var lastCrabHint: TimeInterval = 0
    private var lastRenderTime: TimeInterval = 0
    private var sharpnessByPass: [CapturePass: [Double]] = [:]
    private var lastDepthFrame: ARFrame?
    private var cameraY: Float = 1.5
    private var cameraPosition = SIMD3<Float>(0, 0, 0)
    private var latestCamera: ARCamera?
    private var anchorsByID: [UUID: ARAnchor] = [:]
    /// Rapport entre la photo pleine résolution et le flux vidéo (mesuré à chaque photo).
    private var hiResScale: Float = 0
    /// Photos du repère AR courant, pour recalculer la couverture des surfaces détectées après coup.
    private var frameCameras: [PhotoCamera] = []
    private var photosSinceMap = 0
    private let rigRoot = SCNNode()
    private let tourRoot = SCNNode()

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
        sceneView.scene.rootNode.addChildNode(rigRoot)
        sceneView.scene.rootNode.addChildNode(tourRoot)
        if let r = store.savedRoom, store.roomFrame == store.arFrame {
            room.restore(point: r.point, normal: r.normal, floorY: r.floorY, anchor: r.anchor)
        }
        if store.resumed { pass = room.isDefined ? .liaison : .preparation }
    }

    // MARK: Session

    func start() {
        let config = makeConfig()
        if store.resumed, frameCameras.isEmpty, !store.photos.isEmpty {
            if let map = store.loadWorldMap(store.arFrame) {
                config.initialWorldMap = map
                relocalizing = true
                message = "Reprise : retournez là où vous étiez et filmez lentement le même endroit pour que l'app se recale."
            } else {
                // sans carte, les anciennes poses ne sont plus reliées au suivi : nouveau repère
                store.newARFrame()
                room.reset()
                message = "Pas de carte AR enregistrée : la couverture repart de zéro. Les photos déjà prises restent utilisées."
            }
            frameCameras = []
        }
        sceneView.session.run(config)
        UIApplication.shared.isIdleTimerDisabled = true
        refreshRigNodes()
    }

    private func makeConfig() -> ARWorldTrackingConfiguration {
        let config = ARWorldTrackingConfiguration()
        config.planeDetection = [.horizontal, .vertical]
        config.worldAlignment = .gravity
        if let fmt = ARWorldTrackingConfiguration.recommendedVideoFormatForHighResolutionFrameCapturing {
            config.videoFormat = fmt
        }
        if lidarSupported && (store.lidar || settings.couverture.occultation_profondeur) {
            // profondeur en direct : zones masquées ; enregistrée seulement en mode LiDAR
            config.frameSemantics.insert(.sceneDepth)
        }
        // personnes : masque enregistré avec chaque photo, ignoré par le traitement
        if settings.personnes.masquer,
           ARWorldTrackingConfiguration.supportsFrameSemantics(.personSegmentation) {
            var want = config.frameSemantics
            want.insert(.personSegmentation)
            if !ARWorldTrackingConfiguration.supportsFrameSemantics(want) && !store.lidar {
                // combinaison refusée : les personnes passent avant la profondeur en direct
                want.remove(.sceneDepth)
            }
            if ARWorldTrackingConfiguration.supportsFrameSemantics(want) { config.frameSemantics = want }
        }
        peopleSegmentation = config.frameSemantics.contains(.personSegmentation)
        if store.lidar && lidarSupported {
            if ARWorldTrackingConfiguration.supportsSceneReconstruction(.mesh) {
                config.sceneReconstruction = .mesh
            }
        }
        return config
    }

    func pause() {
        saveWorldMap()
        store.writeJSON()
        sceneView.session.pause()
        UIApplication.shared.isIdleTimerDisabled = false
    }

    /// Enregistre la carte AR du repère courant (reprise d'une capture interrompue).
    func saveWorldMap() {
        guard !relocalizing, !store.photos.isEmpty else { return }
        let frame = store.arFrame
        sceneView.session.getCurrentWorldMap { [weak self] map, _ in
            guard let self = self, let map = map else { return }
            self.store.saveWorldMap(map, frame: frame)
        }
        photosSinceMap = 0
    }

    /// Redémarre le suivi dans un nouveau repère (ascenseur, relocalisation impossible).
    func restartTracking() {
        saveWorldMap()
        store.newARFrame()
        room.reset()
        relocalizing = false
        frameCameras = []
        for n in overlays.values { n.removeFromParentNode() }
        overlays = [:]
        coverages = [:]
        anchorsByID = [:]
        lastShotTransform = nil
        surfacesFound = 0
        tourObject = nil
        rebuildVolumeState()
        sceneView.session.run(makeConfig(), options: [.resetTracking, .removeExistingAnchors])
        refreshRigNodes()
        message = room.isDefined ? nil
            : "Nouveau repère. Les photos de cette zone seront reliées aux autres par les mires et les photos de liaison."
    }

    /// Change de zone (fosse, gradins, grill…). restart : le suivi est redémarré.
    func setZone(_ id: Int, restart: Bool) {
        store.zone = id
        if restart { restartTracking() }
        store.writeJSON()
    }

    /// Recalcule la carte de couverture à partir des photos du repère courant.
    private func rebuildCoverage() {
        frameCameras = store.photos(inFrame: store.arFrame).compactMap { PhotoCamera(record: $0) }
        let occ = Array(coverages.values)
        for c in coverages.values {
            c.resetCells()
            for cam in frameCameras { c.integrate(cam, rules: rules, occluders: occ) }
        }
        rebuildVolumeState()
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
        guard !relocalizing else { return }
        for case let plane as ARPlaneAnchor in anchors {
            anchorsByID[plane.identifier] = plane
            let isNew = coverages[plane.identifier] == nil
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
            // surface apparue après des photos : elle hérite de leur couverture
            if isNew {
                let occ = Array(coverages.values)
                for cam in frameCameras { cov.integrate(cam, rules: rules, occluders: occ) }
            }
            if plane.alignment == .horizontal {
                let y = cov.centerWorld.y
                if y < cameraY - 0.8, room.floorY.map({ y < $0 }) ?? true { room.floorY = y }
            }
        }
        surfacesFound = coverages.count
    }

    /// Touche sur l'écran : en préparation, désigne le mur LED.
    func handleTap(at point: CGPoint) {
        if pass == .tour { selectTourObject(at: point); return }
        guard pass == .preparation else { return }
        guard let q = sceneView.raycastQuery(from: point, allowing: .existingPlaneGeometry, alignment: .vertical),
              let hit = sceneView.session.raycast(q).first,
              let anchor = hit.anchor, let cov = coverages[anchor.identifier] else {
            message = "Aucun mur détecté ici : balayez-le lentement puis touchez-le à nouveau"
            return
        }
        room.setLED(cov, cameraPosition: cameraPosition)
        store.roomFrame = store.arFrame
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
        if frame.sceneDepth != nil { lastDepthFrame = frame }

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
            updateVolumeAim(t)
            peoplePct = peopleSegmentation ? frame.segmentationBuffer.map { CaptureStore.peoplePercent($0) } : nil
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
        if relocalizing, trackingOK {
            relocalizing = false
            rebuildCoverage()
            refreshRigNodes()
            message = "Recalé : la couverture de la capture précédente est restaurée."
        }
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
        guard autoCapture, pass.allowsAuto, trackingOK, stable, !capturing else { return false }
        let d = settings.declenchement
        guard now - lastShotTime > d.intervalle_min_s else { return false }
        if let pp = peoplePct, pp > settings.personnes.bloquer_auto_pct { return false }
        if pass == .bandes {
            guard let s = aimSurface, SurfaceKey.bandSurfaces.contains(s) || !room.isDefined, aimInBand,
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
        if pass == .tour {
            guard tourAimOK, let o = tourObject, let k = tourSector, !o.filled.contains(k) else { return false }
            return true
        }
        guard let last = lastShotTransform else { return true }
        if pass == .marche {
            let v = settings.volumes
            let t = camera.transform
            if Self.angleDeg(last, t) >= Float(v.marche_angle_deg) { return true }
            guard v.marche_deplacement_lateral else {
                return Self.distance(last, t) >= Float(v.marche_pas_m)
            }
            // la stéréo a besoin d'un déplacement de côté par rapport à la visée :
            // en avançant droit vers ce que l'on photographie, les deux vues ne mesurent rien
            let d = SIMD3(t.columns.3.x - last.columns.3.x, t.columns.3.y - last.columns.3.y,
                          t.columns.3.z - last.columns.3.z)
            let fwd = -SIMD3(t.columns.2.x, t.columns.2.y, t.columns.2.z)
            let lateral = simd_length(d - simd_dot(d, fwd) * fwd)
            if lateral >= Float(v.marche_pas_m) { return true }
            if simd_length(d) >= 2 * Float(v.marche_pas_m), lateral < Float(v.marche_pas_m) / 2,
               now - lastCrabHint > 15 {
                lastCrabHint = now
                message = "Pour le relief, déplacez-vous de côté (en crabe) face à ce que vous photographiez, au lieu d'avancer vers lui."
            }
            return false
        }
        return Self.distance(last, camera.transform) >= Float(d.pas_liaison_m)
            || Self.angleDeg(last, camera.transform) >= Float(d.angle_liaison_deg)
    }

    /// Prend une photo pleine résolution, la contrôle, l'enregistre et met à jour la couverture.
    func capture(auto: Bool = false) {
        guard pass.takesPhotos, !capturing else { return }
        if relocalizing {
            message = "Attendez le recalage sur la capture précédente, ou choisissez « Nouveau repère »."
            return
        }
        if pass == .tour && tourObject == nil {
            message = "Touchez d'abord l'objet dont vous allez faire le tour."
            return
        }
        var hit: SIMD3<Float>?
        if pass == .accroches {
            guard trackingOK else {
                message = "Visée impossible : suivi AR \(trackingText)"
                return
            }
            hit = centerHit()
        }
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
                self.process(frame: frame, pass: currentPass, surface: surface, auto: auto, hit: hit)
            }
        }
    }

    private func process(frame: ARFrame, pass: CapturePass, surface: SurfaceKey?, auto: Bool,
                         hit: SIMD3<Float>? = nil) {
        let quality = FrameQuality.measure(frame.capturedImage)
        let q = settings.qualite
        var history = sharpnessByPass[pass] ?? []
        if q.rejeter_floues, history.count >= 3, pass != .accroches {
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
        let ray = pass == .accroches ? centerRay(frame) : nil
        let depthView = Self.depthView(sceneView.session.currentFrame ?? lastDepthFrame)
        let peopleMask = peopleSegmentation
            ? (frame.segmentationBuffer ?? sceneView.session.currentFrame?.segmentationBuffer) : nil
        let shotTransform = frame.camera.transform
        let object = pass == .tour ? tourObject.map { ($0.name, $0.center) } : nil
        store.save(frame: frame, pass: pass, surface: surface, quality: quality,
                   depthFrame: lastDepthFrame, aim: aimDistance ?? hit.map { simd_length($0 - self.cameraPosition) },
                   peopleMask: peopleMask, object: object) { [weak self] rec in
            guard let self = self else { return }
            self.registerVolumeShot(shotTransform, pass: pass)
            self.frameCameras.append(cam)
            let occ = Array(self.coverages.values)
            for c in self.coverages.values { c.integrate(cam, rules: self.rules, occluders: occ, depth: depthView) }
            if let ray = ray { self.addSighting(origin: ray.0, dir: ray.1, hit: hit, photo: rec.file) }
            self.capturing = false
            if let pp = rec.people_pct, pp > self.settings.personnes.alerte_pct {
                self.message = String(format: "Personne dans le champ (%.0f %% de l'image) : la zone sera ignorée, reprenez-la quand elle est libre.", pp)
            }
            if !auto { UIImpactFeedbackGenerator(style: .light).impactOccurred() }
            self.photosSinceMap += 1
            if self.photosSinceMap >= max(1, self.settings.reprise.carte_ar_toutes_les_n_photos) {
                self.saveWorldMap()
            }
        }
    }

    func undoLast() {
        store.removeLast()
        rebuildCoverage()
        if let d = rigDraft { rigDraft = store.points.first { $0.id == d.id } }
        refreshRigNodes()
        message = "Dernière photo supprimée"
    }

    private func passChanged() {
        lastShotTransform = nil
        message = nil
        refreshTourNodes()
        for c in coverages.values { c.dirty = true }
    }

    // MARK: Relief : tour d'objet et marche dans la salle

    /// Touche en passe « Tour » : l'objet visé devient le centre du tour.
    private func selectTourObject(at point: CGPoint) {
        guard let q = sceneView.raycastQuery(from: point, allowing: .estimatedPlane, alignment: .any),
              let h = sceneView.session.raycast(q).first else {
            message = "Objet non trouvé : approchez-vous, balayez-le lentement puis touchez-le à nouveau."
            return
        }
        let p = SIMD3(h.worldTransform.columns.3.x, h.worldTransform.columns.3.y, h.worldTransform.columns.3.z)
        let v = settings.volumes
        guard simd_length(p - cameraPosition) <= Float(v.tour_distance_max_m) * 1.5 else {
            message = "Objet trop loin : approchez-vous à moins de \(Int(v.tour_distance_max_m)) m."
            return
        }
        tourObject = TourObject(name: store.nextObjectName(), center: p, frame: store.arFrame,
                                sectors: max(8, v.tour_secteurs))
        lastShotTransform = nil
        message = "\(tourObject!.name) : faites-en le tour en le gardant au centre. Un tour à sa hauteur, puis un tour plus haut en regardant vers le bas."
        refreshTourNodes()
    }

    func nextTourObject() {
        tourObject = nil
        refreshTourNodes()
        message = "Touchez l'objet suivant."
    }

    /// Secteur (tour × angle) où se trouve la caméra par rapport au centre de l'objet.
    private func tourSectorIndex(_ o: TourObject, cameraAt c: SIMD3<Float>) -> Int {
        let v = c - o.center
        let az = atan2(v.z, v.x)
        var k = Int(((az + .pi) / (2 * .pi)) * Float(o.sectors))
        k = min(max(k, 0), o.sectors - 1)
        let elev = atan2(v.y, max(0.01, simd_length(SIMD2(v.x, v.z)))) * 180 / .pi
        let tier = elev >= Float(settings.volumes.tour_elevation_seuil_deg) ? 1 : 0
        return tier * o.sectors + k
    }

    private func updateVolumeAim(_ t: simd_float4x4) {
        let c = SIMD3(t.columns.3.x, t.columns.3.y, t.columns.3.z)
        if pass == .tour, let o = tourObject, o.frame == store.arFrame {
            let v = settings.volumes
            let fwd = -SIMD3(t.columns.2.x, t.columns.2.y, t.columns.2.z)
            let to = o.center - c
            let d = simd_length(to)
            let ang = acos(max(-1, min(1, simd_dot(simd_normalize(to), fwd)))) * 180 / .pi
            let k = tourSectorIndex(o, cameraAt: c)
            let aimOK = ang <= Float(v.tour_visee_max_deg)
                && d >= Float(v.tour_distance_min_m) && d <= Float(v.tour_distance_max_m)
            if k != tourSector || aimOK != tourAimOK {
                tourSector = k
                tourAimOK = aimOK
                refreshTourNodes()
            }
        } else if tourSector != nil {
            tourSector = nil
            tourAimOK = false
        }
        if pass == .marche {
            walkPosition = SIMD2(c.x, c.z)
            walkHeading = atan2(-t.columns.2.x, -t.columns.2.z)
        }
    }

    /// Met à jour secteurs, carrés parcourus et vues plafond / sol après une photo.
    private func registerVolumeShot(_ t: simd_float4x4, pass: CapturePass) {
        let c = SIMD3(t.columns.3.x, t.columns.3.y, t.columns.3.z)
        let pitch = asin(max(-1, min(1, -t.columns.2.y))) * 180 / .pi
        if pass == .tour, var o = tourObject, o.frame == store.arFrame {
            o.filled.insert(tourSectorIndex(o, cameraAt: c))
            tourObject = o
            refreshTourNodes()
            if o.filled.count >= o.total {
                message = "\(o.name) : tour complet. Touchez l'objet suivant."
            }
        }
        if pass == .marche || pass == .liaison || pass == .tour {
            let cell = Float(max(0.2, settings.volumes.marche_cellule_m))
            walkCells.insert(SIMD2(Int32(floor(c.x / cell)), Int32(floor(c.z / cell))))
            if pitch >= Float(settings.volumes.marche_plafond_deg) { ceilingShots += 1 }
            if pitch <= Float(settings.volumes.marche_sol_deg) { floorShots += 1 }
        }
    }

    /// Recalcule l'état des passes de relief à partir des photos du repère courant (reprise, annulation).
    private func rebuildVolumeState() {
        walkCells = []
        ceilingShots = 0
        floorShots = 0
        if var o = tourObject { o.filled = []; tourObject = o }
        for r in store.photos(inFrame: store.arFrame) {
            guard let pass = CapturePass(rawValue: r.pass), r.ar_transform.count == 4 else { continue }
            let m = r.ar_transform
            var t = matrix_identity_float4x4
            for row in 0..<4 { for col in 0..<4 { t[col][row] = Float(m[row][col]) } }
            if pass == .tour, r.object != tourObject?.name {
                registerVolumeShot(t, pass: .liaison)
                continue
            }
            registerVolumeShot(t, pass: pass)
        }
        refreshTourNodes()
    }

    /// Anneaux de secteurs autour de l'objet : vert = photographié, orange = à faire, blanc = ici.
    private func refreshTourNodes() {
        tourRoot.childNodes.forEach { $0.removeFromParentNode() }
        guard pass == .tour, let o = tourObject, o.frame == store.arFrame else { return }
        let radius: Float = 0.35
        for tier in 0..<2 {
            for k in 0..<o.sectors {
                let idx = tier * o.sectors + k
                let az = (Float(k) + 0.5) / Float(o.sectors) * 2 * .pi - .pi
                let seg = SCNBox(width: CGFloat(2 * .pi * radius / Float(o.sectors) * 0.8),
                                 height: 0.03, length: 0.03, chamferRadius: 0)
                let color: UIColor = idx == tourSector ? (tourAimOK ? .white : .lightGray)
                    : o.filled.contains(idx) ? .systemGreen : .systemOrange
                seg.firstMaterial?.diffuse.contents = color.withAlphaComponent(0.9)
                seg.firstMaterial?.lightingModel = .constant
                let n = SCNNode(geometry: seg)
                n.simdPosition = o.center + SIMD3(cos(az) * radius, Float(tier) * 0.08, sin(az) * radius)
                n.simdOrientation = simd_quatf(angle: -az - .pi / 2, axis: SIMD3(0, 1, 0))
                tourRoot.addChildNode(n)
            }
        }
        let dot = SCNSphere(radius: 0.03)
        dot.firstMaterial?.diffuse.contents = UIColor.systemYellow
        dot.firstMaterial?.lightingModel = .constant
        let n = SCNNode(geometry: dot)
        n.simdPosition = o.center
        tourRoot.addChildNode(n)
    }

    // MARK: Points d'accroche et IPN

    /// Rayon passant par la croix centrale, dans le repère AR, pour la photo prise.
    private func centerRay(_ frame: ARFrame) -> (SIMD3<Float>, SIMD3<Float>) {
        let cam = frame.camera
        let vp = sceneView.bounds.size
        var n = CGPoint(x: 0.5, y: 0.5)
        if vp.width > 0, vp.height > 0 {
            n = n.applying(frame.displayTransform(for: .portrait, viewportSize: vp).inverted())
        }
        let res = cam.imageResolution
        let k = cam.intrinsics
        let u = Float(n.x) * Float(res.width), v = Float(n.y) * Float(res.height)
        let dc = SIMD3<Float>((u - k[2][0]) / k[0][0], -(v - k[2][1]) / k[1][1], -1)
        let t = cam.transform
        let r = simd_float3x3(SIMD3(t.columns.0.x, t.columns.0.y, t.columns.0.z),
                              SIMD3(t.columns.1.x, t.columns.1.y, t.columns.1.z),
                              SIMD3(t.columns.2.x, t.columns.2.y, t.columns.2.z))
        return (SIMD3(t.columns.3.x, t.columns.3.y, t.columns.3.z), simd_normalize(r * dc))
    }

    /// Point visé par la croix, si l'AR trouve une surface assez proche.
    private func centerHit() -> SIMD3<Float>? {
        let center = CGPoint(x: sceneView.bounds.midX, y: sceneView.bounds.midY)
        guard let q = sceneView.raycastQuery(from: center, allowing: .estimatedPlane, alignment: .any),
              let h = sceneView.session.raycast(q).first else { return nil }
        let p = SIMD3(h.worldTransform.columns.3.x, h.worldTransform.columns.3.y, h.worldTransform.columns.3.z)
        return simd_length(p - cameraPosition) <= Float(settings.accroches.portee_impact_max_m) ? p : nil
    }

    func startRig() {
        let kind = rigKind
        let p = RigPoint(id: UUID().uuidString, name: store.nextPointName(kind), kind: kind, zone: store.zone,
                         ends: Array(repeating: RigEnd(), count: kind == .point ? 1 : 2))
        rigDraft = p
        rigEnd = 0
        store.upsert(p)
        refreshRigNodes()
    }

    private func addSighting(origin: SIMD3<Float>, dir: SIMD3<Float>, hit: SIMD3<Float>?, photo: String) {
        if rigDraft == nil { startRig() }
        guard var p = rigDraft, rigEnd < p.ends.count else { return }
        let s = Sighting(ar_frame: store.arFrame, origin: [origin.x, origin.y, origin.z].map { Double($0) },
                         dir: [dir.x, dir.y, dir.z].map { Double($0) },
                         hit: hit.map { [$0.x, $0.y, $0.z].map { Double($0) } }, photo: photo)
        p.ends[rigEnd].sightings.append(s)
        updateEstimate(&p.ends[rigEnd])
        rigDraft = p
        store.upsert(p)
        refreshRigNodes()
        if let t = rigTriangulation(rigEnd) {
            message = rigQualityOK(t) ? "Visée bonne. Validez, ou ajoutez une visée d'un autre endroit."
                : rigAdvice(t)
        } else {
            message = "Déplacez-vous d'au moins \(String(format: "%.0f", max(1, settings.accroches.base_min_m))) m sur le côté et visez le même point."
        }
    }

    private func updateEstimate(_ e: inout RigEnd) {
        guard let t = RigMath.triangulate(e.sightings, frame: store.arFrame) else { return }
        e.ar_point = [t.point.x, t.point.y, t.point.z].map { Double($0) }
        e.ar_frame = store.arFrame
        e.miss_m = Double(t.miss)
        e.angle_deg = Double(t.angleDeg)
    }

    func rigTriangulation(_ end: Int) -> Triangulation? {
        guard let p = rigDraft, end < p.ends.count else { return nil }
        return RigMath.triangulate(p.ends[end].sightings, frame: store.arFrame)
    }

    func rigQualityOK(_ t: Triangulation) -> Bool {
        let a = settings.accroches
        if t.fromHitOnly { return true }
        return t.angleDeg >= Float(a.angle_min_deg) && t.baseline >= Float(a.base_min_m) && t.miss <= Float(a.ecart_max_m)
    }

    func rigAdvice(_ t: Triangulation) -> String {
        let a = settings.accroches
        if t.baseline < Float(a.base_min_m) || t.angleDeg < Float(a.angle_min_deg) {
            return "Visées trop proches : éloignez-vous davantage sur le côté et visez à nouveau."
        }
        if t.miss > Float(a.ecart_max_m) {
            return String(format: "Les visées s'écartent de %.0f cm : visez exactement le même point.", t.miss * 100)
        }
        return "Visée à refaire"
    }

    func nextRigEnd() {
        guard let p = rigDraft, rigEnd + 1 < p.ends.count else { return }
        rigEnd += 1
        message = "Visez maintenant l'autre extrémité de \(p.name)."
    }

    func renameRig(_ name: String) {
        guard var p = rigDraft else { return }
        p.name = name
        rigDraft = p
        store.upsert(p)
    }

    func finishRig() {
        guard let p = rigDraft else { return }
        let ok = p.ends.allSatisfy { $0.ar_point != nil }
        message = ok ? "\(p.name) enregistré." : "\(p.name) enregistré, mais incomplet : ledcap tentera de le situer."
        rigDraft = nil
        rigEnd = 0
        refreshRigNodes()
    }

    func cancelRig() {
        if let p = rigDraft { store.removePoint(p.id) }
        rigDraft = nil
        rigEnd = 0
        refreshRigNodes()
    }

    func deleteRig(_ id: String) {
        store.removePoint(id)
        if rigDraft?.id == id { rigDraft = nil; rigEnd = 0 }
        refreshRigNodes()
    }

    /// Repères 3D des points du repère AR courant : sphère par extrémité, barre pour les IPN.
    func refreshRigNodes() {
        rigRoot.childNodes.forEach { $0.removeFromParentNode() }
        for p in store.points {
            let pts: [SIMD3<Float>?] = p.ends.map { e in
                guard e.ar_frame == store.arFrame, let a = e.ar_point, a.count == 3 else { return nil }
                return SIMD3(Float(a[0]), Float(a[1]), Float(a[2]))
            }
            let draft = p.id == rigDraft?.id
            let color: UIColor = draft ? .systemYellow : .systemTeal
            for q in pts.compactMap({ $0 }) {
                let dist = max(1, simd_length(q - cameraPosition))
                let sphere = SCNSphere(radius: CGFloat(0.02 * dist))
                sphere.firstMaterial?.diffuse.contents = color
                sphere.firstMaterial?.lightingModel = .constant
                let n = SCNNode(geometry: sphere)
                n.simdPosition = q
                rigRoot.addChildNode(n)
            }
            if pts.count == 2, let a = pts[0], let b = pts[1] {
                let len = simd_length(b - a)
                guard len > 0.01 else { continue }
                let cyl = SCNCylinder(radius: 0.02, height: CGFloat(len))
                cyl.firstMaterial?.diffuse.contents = color.withAlphaComponent(0.8)
                cyl.firstMaterial?.lightingModel = .constant
                let n = SCNNode(geometry: cyl)
                n.simdPosition = (a + b) / 2
                n.simdOrientation = simd_quatf(from: SIMD3<Float>(0, 1, 0), to: simd_normalize(b - a))
                rigRoot.addChildNode(n)
            }
        }
    }

    // MARK: Carte de couverture

    private func refreshOverlays() {
        var bandOk: [SurfaceKey: Int] = [:], bandTotal: [SurfaceKey: Int] = [:]
        var venueOk = 0, venueTotal = 0, masked = 0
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
                    if st == .masque { masked += 1 }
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
        let allTot = bandTotal.values.reduce(0, +)
        detailProgress = allTot > 0 ? Double(bandOk.values.reduce(0, +)) / Double(allTot) : 0
        venueProgress = venueTotal > 0 ? Double(venueOk) / Double(venueTotal) : 0
        let cs = settings.couverture.taille_cellule_m
        maskedArea = Double(masked) * cs * cs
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
        case .masque: return (170, 60, 230, UInt8(min(255, Int(a) + 40)))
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

    /// Carte de profondeur LiDAR d'une image, copiée pour le calcul des zones masquées.
    static func depthView(_ frame: ARFrame?) -> DepthView? {
        guard let frame = frame, let buf = frame.sceneDepth?.depthMap else { return nil }
        CVPixelBufferLockBaseAddress(buf, .readOnly)
        defer { CVPixelBufferUnlockBaseAddress(buf, .readOnly) }
        guard let base = CVPixelBufferGetBaseAddress(buf) else { return nil }
        let w = CVPixelBufferGetWidth(buf), h = CVPixelBufferGetHeight(buf)
        let bpr = CVPixelBufferGetBytesPerRow(buf)
        var values = [Float](repeating: 0, count: w * h)
        for y in 0..<h {
            let row = base.advanced(by: y * bpr).assumingMemoryBound(to: Float32.self)
            for x in 0..<w { values[y * w + x] = row[x] }
        }
        let cam = frame.camera
        let sx = Float(w) / Float(cam.imageResolution.width), sy = Float(h) / Float(cam.imageResolution.height)
        let k = cam.intrinsics
        return DepthView(transform: cam.transform, fx: k[0][0] * sx, fy: k[1][1] * sy,
                         cx: k[2][0] * sx, cy: k[2][1] * sy, width: w, height: h, values: values)
    }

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

/// Objet de la passe « Tour d'objet ».
struct TourObject {
    let name: String
    let center: SIMD3<Float>
    let frame: Int
    let sectors: Int
    var filled: Set<Int> = []
    var total: Int { 2 * sectors }
    /// Part des secteurs remplis pour le tour bas (0) ou haut (1).
    func progress(_ tier: Int) -> Double {
        Double(filled.filter { $0 / sectors == tier }.count) / Double(sectors)
    }
}
