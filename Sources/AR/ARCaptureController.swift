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
    // Lieu entier (couverture 3D) et passe « Compléter »
    @Published var venueSummary = VenueCoverage.Summary()
    @Published var venueMap: [SIMD2<Int32>: CellState] = [:]
    @Published var cameraXZ: SIMD2<Float>?
    @Published var targetXZ: SIMD2<Float>?
    /// Cap de la zone à compléter par rapport à la visée (degrés, positif à droite), distance, hauteur.
    @Published var targetBearingDeg: Float?
    @Published var targetDistance: Float?
    @Published var targetHeightDelta: Float?
    @Published var aimGain = 0
    @Published var photosLeftEstimate: Int?
    @Published var floorShots = 0
    // Lieu complexe (arène, Zénith), app ≥ 0.8.0
    var venueKind: VenueKind { store.venueKind }
    /// Avancement par zone : terrain, blocs × niveaux, charpente.
    @Published var zoneStats: [VenueZoneStat] = []
    /// Zone choisie par l'opérateur : la flèche ne vise qu'elle (nil : la plus intéressante).
    @Published var focusZone: VenueZoneKey?
    /// Lignes d'avancement des passes Terrain, Escaliers, Coursives, Charpente.
    @Published var ringRows: [RingRow] = []
    /// Plan courant (centre, blocs, niveaux), pour la carte.
    @Published var layout: VenueLayout?
    /// Photos des passes du protocole « lieu complexe » dans le repère courant.
    private var complexShots: [ComplexShot] = []
    private var lastReclassify: TimeInterval = 0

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
    private let cloudRoot = SCNNode()
    let venue: VenueCoverage
    private var lastPointsTime: TimeInterval = 0
    private var lastGainTime: TimeInterval = 0
    private var lastVenueTime: TimeInterval = 0
    private var venueWallsDirty = true
    /// Sauts du suivi AR détectés dans ce repère, et dernier saut.
    @Published var trackingJumps = 0
    private var lastJumpTime: TimeInterval = -100
    private var vertSpeed: Float = 0
    private var lastStairsHint: TimeInterval = -100
    /// Zones de la reprise importée (0 = pas de reprise).
    @Published var repriseZones = 0
    /// Détail des photos du repère courant (par fichier), pour recalculer la couverture.
    private var detailByFile: [String: DetailGrid] = [:]
    /// Apport des dernières photos (points de couverture gagnés), pour estimer ce qu'il reste.
    private var recentGains: [Double] = []
    // Points de vigilance (app ≥ 0.9.0)
    /// Mires ChArUco reconnues par l'iPhone : position, photos, dérive du suivi.
    let mires: MireTracker
    @Published var vigilanceItems: [VigilanceItem] = []
    /// Point de vigilance choisi : la flèche y conduit (nil : choix automatique).
    @Published var focusItemID: String?
    @Published var flickerDetected = false
    @Published var weakLinks: [ZoneLink] = []
    @Published var isolatedZones: [VenueZoneKey] = []
    @Published var miresFound: [Int] = []
    /// Aperçu en direct sur un ordinateur (app ≥ 0.11.0), nil s'il n'est pas activé.
    let live: LiveLink?
    /// Endroit caché visé par la flèche (app ≥ 0.17.0), et celui où se trouve l'opérateur.
    @Published var targetObstacle: ObstacleZone?
    @Published var currentObstacle: ObstacleZone?
    private let obstacleRules: ObstacleRules
    private var obstacleBusy = false
    private var obstaclePhotos = -1
    private var lastObstacleTime: TimeInterval = -100
    private var flickerPrev: (profile: [Float], time: TimeInterval)?
    private var lastFlickerTime: TimeInterval = 0
    private var flickerHistory: [Bool] = []
    private var flickerMaxPct: Float = 0
    /// Distance marchée dans le repère courant (m), pour juger la dérive entre deux passages.
    private var pathLength: Float = 0
    private var started = false
    private var mireConfigPending = false
    private var lastVigilanceTime: TimeInterval = 0

    init(store: CaptureStore) {
        self.store = store
        self.settings = store.settings
        self.rules = CoverageRules(store.settings)
        self.obstacleRules = ObstacleRules(store.settings.obstacles)
        self.autoCapture = store.settings.declenchement.auto_par_defaut
        self.venue = VenueCoverage(rules: VenueRules(store.settings))
        self.mires = MireTracker(settings: store.settings)
        self.live = LiveLink.make(settings: store.settings, captureName: store.venue)
        super.init()
        mires.prepare { [weak self] in self?.miresReady() }
        if venueKind == .complexe { venue.complexRules = store.settings.lieu_complexe }
        store.room = room
        sceneView.session.delegate = self
        sceneView.automaticallyUpdatesLighting = false
        sceneView.rendersCameraGrain = false
        sceneView.scene.rootNode.addChildNode(rigRoot)
        sceneView.scene.rootNode.addChildNode(tourRoot)
        sceneView.scene.rootNode.addChildNode(cloudRoot)
        if let r = store.savedRoom, store.roomFrame == store.arFrame {
            room.restore(point: r.point, normal: r.normal, floorY: r.floorY, anchor: r.anchor)
        }
        if store.resumed { pass = room.isDefined ? .liaison : .preparation }
        venue.lidarRecorded = store.lidar && lidarSupported
        applyReprise()
    }

    /// Zones à reprendre importées (reprise.json du traitement), dans le repère AR courant.
    private func applyReprise() {
        guard let r = store.loadReprise() else { return }
        repriseZones = r.total
        if r.points.isEmpty {
            if r.total > 0 {
                message = "Reprise : les zones à reprendre sont dans un autre repère AR que celui-ci. Reprenez la capture qui les contient."
            }
            return
        }
        venue.setRedo(r.points, radius: Float(max(0.25, settings.modele.reprise_rayon_m)), fromPhoto: r.fromPhoto)
        message = "Reprise : \(r.points.count) zones à reprendre (en rouge). Une fois recalé, passe « Compléter le lieu » : la flèche y conduit."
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
        started = true
        UIApplication.shared.isIdleTimerDisabled = true
        refreshRigNodes()
    }

    /// Images des mires validées par ARKit : la session les cherche désormais (sans redémarrer le suivi).
    private func miresReady() {
        guard !mires.referenceImages.isEmpty else { return }
        if !started { return }   // start() les prendra
        if relocalizing { mireConfigPending = true; return }
        sceneView.session.run(makeConfig())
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
        // mires ChArUco reconnues comme images (app ≥ 0.9.0) : position, dérive du suivi
        if !mires.referenceImages.isEmpty {
            config.detectionImages = mires.referenceImages
            config.maximumNumberOfTrackedImages = 0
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
        writeVenueVoxels()
    }

    /// Couverture 3D du repère courant, pour le contrôle du traitement (couverture_lieu.json).
    func writeVenueVoxels() {
        guard settings.modele.exporter_voxels, !store.photos.isEmpty else { return }
        store.writeVenueVoxels(venue.exportRows(), voxel: venue.rules.voxel, frame: store.arFrame)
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
        venue.reset()
        live?.resetVoxels()
        layout = nil
        venue.layout = nil
        zoneStats = []
        focusZone = nil
        trackingJumps = 0
        detailByFile = [:]
        repriseZones = 0
        recentGains = []
        mires.resetFrame()
        miresFound = []
        weakLinks = []
        isolatedZones = []
        focusItemID = nil
        targetObstacle = nil
        currentObstacle = nil
        obstaclePhotos = -1
        pathLength = 0
        rebuildVolumeState()
        sceneView.session.run(makeConfig(), options: [.resetTracking, .removeExistingAnchors])
        refreshRigNodes()
        message = room.isDefined ? nil
            : "Nouveau repère. Les photos de cette zone seront reliées aux autres par les mires et les photos de liaison."
    }

    /// Change de zone (fosse, gradins, grill…). restart : le suivi est redémarré.
    func setZone(_ id: Int, restart: Bool) {
        let from = store.zone
        if !restart, from != id { notePassage(from: from, to: id) }
        store.zone = id
        if restart { restartTracking() }
        refreshPassages()
        store.writeJSON()
    }

    /// Bilan des passages entre pièces (portes, escaliers), ≥ 0.11.0.
    @Published var passageStatus: [PassageStatus] = []

    /// Passage d'une pièce à une autre en marchant (suivi continu) : l'app note l'endroit et le
    /// sens de marche ; il faudra des photos de près dans les deux sens pour relier les pièces.
    private func notePassage(from: Int, to: Int) {
        let zs = store.zones
        let kf = zs.first { $0.id == from }?.type ?? .zone
        let kt = zs.first { $0.id == to }?.type ?? .zone
        guard kf != .zone || kt != .zone, let cam = latestCamera else { return }
        let r = settings.pieces
        let pos = cameraPosition
        // sens de marche : derniers mètres parcourus, sinon la visée
        var d = SIMD3<Float>(0, 0, 0)
        if let last = store.photos.last(where: { ($0.zone ?? 0) == from && ($0.ar_frame ?? 0) == store.arFrame }),
           let c = PhotoCamera(record: last) {
            d = SIMD3(pos.x - c.position.x, 0, pos.z - c.position.z)
        }
        if simd_length(d) < 0.5 {
            let t = cam.transform
            d = -SIMD3(t.columns.2.x, 0, t.columns.2.z)
        }
        guard simd_length(d) > 1e-3 else { return }
        d = simd_normalize(d)
        if store.passages.contains(where: { Set([$0.de, $0.vers]) == Set([from, to]) && $0.ar_frame == store.arFrame
                                           && simd_distance($0.p, pos) <= Float(r.passage_fusion_m) }) { return }
        let p = Passage(id: (store.passages.map(\.id).max() ?? -1) + 1, de: from, vers: to,
                        type: (kf == .cage || kt == .cage) ? "escalier" : "porte", ar_frame: store.arFrame,
                        position: [Double(pos.x), Double(pos.y), Double(pos.z)],
                        direction: [Double(d.x), 0, Double(d.z)])
        store.passages.append(p)
        let n = r.passage_photos_sens_min
        message = p.type == "escalier"
            ? "Escalier noté : photographiez-le de près, \(n) photos en montant et \(n) en redescendant, puis chaque palier."
            : "Porte notée : \(n) photos de près à travers la porte, puis \(n) en vous retournant vers la pièce d'où vous venez."
    }

    func refreshPassages() {
        let r = settings.pieces
        passageStatus = store.passages.map { Pieces.status($0, photos: store.photos, rules: r) }
    }

    func zoneLabel(_ id: Int) -> String { store.zones.first { $0.id == id }?.name ?? "Zone \(id)" }

    /// Recalcule la carte de couverture à partir des photos du repère courant.
    private func rebuildCoverage() {
        refreshPassages()
        frameCameras = store.photos(inFrame: store.arFrame).compactMap { PhotoCamera(record: $0) }
        let occ = Array(coverages.values)
        for c in coverages.values {
            c.resetCells()
            for cam in frameCameras { c.integrate(cam, rules: rules, occluders: occ) }
        }
        venue.resetViews()
        for (i, rec) in store.photos.enumerated() where (rec.ar_frame ?? 0) == store.arFrame {
            guard let cam = PhotoCamera(record: rec) else { continue }
            let detail = detailByFile[rec.file] ?? store.loadDetail(file: rec.file)
            if let d = detail { detailByFile[rec.file] = d }
            venue.integrate(cam, photo: i, detail: detail)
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
            store.arPlanes["\(store.arFrame):\(a.identifier.uuidString)"] = nil   // fusionné dans un autre
            overlays[a.identifier]?.removeFromParentNode()
            overlays[a.identifier] = nil
        }
        surfacesFound = coverages.count
        venueWallsDirty = true
    }

    private func updateAnchors(_ anchors: [ARAnchor]) {
        guard !relocalizing else { return }
        for case let img as ARImageAnchor in anchors { handleMire(img) }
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
            if plane.alignment == .horizontal, cov.facingDown == nil {
                cov.facingDown = cov.classification == .plafond
                    || cov.centerWorld.y > cameraY + Float(settings.niveaux.plafond_au_dessus_m)
                venueWallsDirty = true
            }
            cov.dirty = true
            coverages[plane.identifier] = cov
            recordPlane(plane, classification: cov.classification, facingDown: cov.facingDown)
            // surface apparue après des photos : elle hérite de leur couverture
            if isNew {
                let occ = Array(coverages.values)
                for cam in frameCameras { cov.integrate(cam, rules: rules, occluders: occ) }
            }
            if plane.alignment == .horizontal, cov.facingDown != true {
                let y = cov.centerWorld.y
                if y < cameraY - 0.8, room.floorY.map({ y < $0 }) ?? true { room.floorY = y }
            }
        }
        surfacesFound = coverages.count
    }

    /// Plan ARKit gardé pour le traitement : pose (lignes de la matrice 4 × 4, repère AR courant),
    /// contour dans le plan (x, z locaux), orientation, classement.
    private func recordPlane(_ plane: ARPlaneAnchor, classification: SurfaceKey?, facingDown: Bool?) {
        let t = plane.transform
        let rows: [[Double]] = (0..<4).map { r in (0..<4).map { c in Double(t[c][r]) } }
        let contour = plane.geometry.boundaryVertices.map { [Double($0.x), Double($0.z)] }
        var d: [String: Any] = [
            "ar_frame": store.arFrame, "id": plane.identifier.uuidString, "transform": rows,
            "alignement": plane.alignment == .vertical ? "vertical" : "horizontal",
            "contour": contour,
            "etendue": [Double(plane.planeExtent.width), Double(plane.planeExtent.height)],
        ]
        if let c = classification { d["classe"] = c.rawValue }
        if let f = facingDown { d["vers_le_bas"] = f }
        store.arPlanes["\(store.arFrame):\(plane.identifier.uuidString)"] = d
    }

    /// Touche sur l'écran : en préparation, désigne le mur LED.
    func handleTap(at point: CGPoint) {
        if pass.isOrbit { selectTourObject(at: point); return }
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
            checkTrackingJump(from: pp, dt: dt, now: frame.timestamp)
            let step = simd_length(cameraPosition - pp)
            if step < Float(settings.niveaux.saut_suivi_m), !relocalizing { pathLength += step }
            vertSpeed = 0.9 * vertSpeed + 0.1 * abs(cameraPosition.y - pp.y) / dt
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
            stairsAdvice(now: now)
            if shouldAutoCapture(now: now, camera: cam) { capture(auto: true) }
        }
        if now - lastRenderTime > 0.3 {
            lastRenderTime = now
            refreshOverlays()
        }
        if !relocalizing, trackingOK, now - lastPointsTime > settings.modele.points_toutes_les_s {
            lastPointsTime = now
            collectVenuePoints(frame)
        }
        if pass == .completer, !relocalizing, now - lastGainTime > 0.5 {
            lastGainTime = now
            aimGain = venue.gain(Self.videoCamera(cam))
        }
        if now - lastVenueTime > 1.0 {
            lastVenueTime = now
            refreshVenue()
            live?.voxels(venue, now: now, photosTotal: store.photos.count)
        }
        checkFlicker(frame, now: now)
        if let l = live, !relocalizing {
            l.frame(frame, pass: pass, arFrame: store.arFrame, zone: store.zone, trackingOK: trackingOK)
        }
    }

    /// Éclairage qui scintille : deux images successives, téléphone immobile (app ≥ 0.9.0).
    private func checkFlicker(_ frame: ARFrame, now: TimeInterval) {
        let vg = settings.vigilance
        guard vg.actif else { return }
        if let prev = flickerPrev {
            flickerPrev = nil
            guard now - prev.time < 0.1, stable, let cur = Flicker.rowProfile(frame.capturedImage) else { return }
            let r = Flicker.compare(prev.profile, cur)
            let hit = r.periodic && r.pct >= Float(vg.scintillement_pct)
            if hit { flickerMaxPct = max(flickerMaxPct, r.pct) }
            flickerHistory.append(hit)
            if flickerHistory.count > 10 { flickerHistory.removeFirst() }
            let was = flickerDetected
            flickerDetected = flickerHistory.filter { $0 }.count >= 3
            if flickerDetected && !was {
                message = "Éclairage qui scintille (bandes qui défilent dans l'image) : les photos auront des bandes de luminosité. Voir « Points de vigilance »."
            }
            return
        }
        guard stable, now - lastFlickerTime > vg.scintillement_intervalle_s else { return }
        lastFlickerTime = now
        if let p = Flicker.rowProfile(frame.capturedImage) { flickerPrev = (p, now) }
    }

    /// Mire reconnue par ARKit : premier passage, ou nouveau passage qui mesure la dérive du suivi.
    private func handleMire(_ a: ARImageAnchor) {
        guard let num = MireTracker.number(a.referenceImage.name) else { return }
        let p = SIMD3(a.transform.columns.3.x, a.transform.columns.3.y, a.transform.columns.3.z)
        let ev = mires.observe(num, at: p, path: pathLength, frame: store.arFrame, photos: store.photos.count,
                               now: prevTime)
        // l'ancre est retirée : ARKit pourra reconnaître la mire au prochain passage
        sceneView.session.remove(anchor: a)
        switch ev {
        case .none:
            return
        case .first(let n):
            miresFound = mires.first.keys.sorted()
            message = "Mire n° \(n) repérée. Photographiez-la de près (passe Échelle) et repassez devant à la fin de chaque tour : l'app mesure ainsi la dérive du suivi."
        case .loop(let n, let d, let walked):
            if d > Float(settings.vigilance.derive_alerte_m) {
                message = String(format: "Dérive du suivi : la mire n° %ld est vue %.0f cm plus loin qu'au premier passage (après %.0f m de marche). Le traitement recale tout sur les mires, mais la carte de couverture est décalée d'autant : faites des tours plus courts, refermés sur une mire.", n, d * 100, walked)
            } else {
                message = String(format: "Tour refermé sur la mire n° %ld : dérive %.0f cm après %.0f m, très bien.", n, d * 100, walked)
            }
        }
        store.miresInfo = mires.export()
    }

    /// Saut du suivi AR (app ≥ 0.6.0) : déplacement impossible à pied entre deux images.
    /// Arrive après une perte de suivi (escalier, mur uni, geste brusque) quand ARKit se
    /// recale. Les photos d'avant et d'après ne sont plus dans le même repère exact : la
    /// carte de couverture peut être décalée. On suspend le déclenchement et on prévient.
    private func checkTrackingJump(from pp: SIMD3<Float>, dt: Float, now: TimeInterval) {
        guard dt > 0, dt < 0.25, !relocalizing else { return }
        let jump = simd_length(cameraPosition - pp)
        guard jump >= Float(settings.niveaux.saut_suivi_m) else { return }
        trackingJumps += 1
        lastJumpTime = now
        message = String(format: "Le suivi a sauté de %.0f cm : restez immobile, filmez une zone déjà photographiée bien éclairée, puis reprenez. Si les zones vertes ne sont plus en face des vraies surfaces, choisissez « Redémarrer le suivi ».", jump * 100)
    }

    /// Conseils dans les escaliers et les gradins.
    private func stairsAdvice(now: TimeInterval) {
        guard pass.takesPhotos, vertSpeed > 0.12, now - lastStairsHint > 30 else { return }
        lastStairsHint = now
        message = "Escalier ou gradins : arrêtez-vous à chaque palier ou rangée, l'app photographie tous les \(Int(settings.niveaux.raccord_vertical_m * 100)) cm de hauteur pour relier les niveaux. Ne regardez pas l'écran en marchant."
    }

    private func updateTracking(_ s: ARCamera.TrackingState) {
        if case .normal = s { trackingOK = true } else { trackingOK = false }
        trackingText = CaptureStore.trackingName(s)
        if relocalizing, trackingOK {
            relocalizing = false
            rebuildCoverage()
            refreshRigNodes()
            message = "Recalé : la couverture de la capture précédente est restaurée."
            if mireConfigPending {
                mireConfigPending = false
                sceneView.session.run(makeConfig())
            }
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
        // après un saut du suivi, attendre qu'il se stabilise
        guard now - lastJumpTime > settings.niveaux.pause_apres_saut_s else { return false }
        // raccord entre niveaux : une photo à chaque changement de hauteur (escalier, gradins)
        if [.liaison, .marche, .completer].contains(pass) || pass.isComplexWalk, let last = lastShotTransform,
           abs(camera.transform.columns.3.y - last.columns.3.y) >= Float(settings.niveaux.raccord_vertical_m) {
            return true
        }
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
        if pass.isOrbit {
            guard tourAimOK, let o = tourObject, let k = tourSector, !o.filled.contains(k) else { return false }
            return true
        }
        if pass == .completer {
            let m = settings.modele
            guard aimGain >= m.gain_min_voxels || linkShotReady(camera) || obstacleShotReady(camera) else { return false }
            guard let last = lastShotTransform else { return true }
            return Self.distance(last, camera.transform) >= Float(m.pas_min_m)
                || Self.angleDeg(last, camera.transform) >= Float(m.angle_min_deg)
        }
        guard let last = lastShotTransform else { return true }
        if pass == .marche || pass.isComplexWalk {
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
        if pass.isOrbit && tourObject == nil {
            message = pass == .siege ? "Touchez d'abord le siège modèle (son assise)."
                : "Touchez d'abord l'objet dont vous allez faire le tour."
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
        let detail = DetailGrid.measure(frame.capturedImage)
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
        let object = pass.isOrbit ? tourObject.map { ($0.name, $0.center) } : nil
        store.save(frame: frame, pass: pass, surface: surface, quality: quality,
                   depthFrame: lastDepthFrame, aim: aimDistance ?? hit.map { simd_length($0 - self.cameraPosition) },
                   peopleMask: peopleMask, object: object) { [weak self] rec in
            guard let self = self else { return }
            self.registerVolumeShot(shotTransform, pass: pass)
            self.live?.photo(frame, file: rec.file, pass: pass, arFrame: self.store.arFrame, zone: self.store.zone)
            self.frameCameras.append(cam)
            let occ = Array(self.coverages.values)
            for c in self.coverages.values { c.integrate(cam, rules: self.rules, occluders: occ, depth: depthView) }
            let before = self.venueScore()
            if let d = detail {
                self.detailByFile[rec.file] = d
                self.store.saveDetail(d, file: rec.file)
            }
            self.venue.integrate(cam, lidar: depthView, lidarTolerance: self.rules.occlusionTolerance,
                                 photo: self.store.photos.count - 1, detail: detail)
            self.mires.countPhoto(cam)
            if !self.store.passages.isEmpty { self.refreshPassages() }
            self.recentGains.append(Double(self.venueScore() - before))
            if self.recentGains.count > 15 { self.recentGains.removeFirst() }
            self.aimGain = 0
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
        if let gone = store.removeLast() { live?.photoRemoved(gone.file) }
        rebuildCoverage()
        if let d = rigDraft { rigDraft = store.points.first { $0.id == d.id } }
        refreshRigNodes()
        message = "Dernière photo supprimée"
    }

    private func passChanged() {
        if let o = tourObject, (o.tiers == 3) != (pass == .siege) {
            tourObject = nil
            tourSector = nil
        }
        if pass != .preparation, store.kindAuto, !store.kindLocked {
            store.kindLocked = true
            store.writeJSON()
        }
        lastShotTransform = nil
        message = nil
        refreshTourNodes()
        for c in coverages.values { c.dirty = true }
        venue.dirty = true
        refreshVenue()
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
        if pass == .siege { selectSeat(p); return }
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

    /// Passe « Siège modèle » : le siège touché devient le centre de trois tours de près, et un
    /// point « siège modèle » est noté (capture.json) : vcap y densifie le scan et y découpe le siège.
    private func selectSeat(_ p: SIMD3<Float>) {
        let v = settings.volumes
        guard simd_length(p - cameraPosition) <= Float(v.siege_distance_max_m) * 2 else {
            message = String(format: "Siège trop loin : approchez-vous à moins de %.1f m.", v.siege_distance_max_m)
            return
        }
        let name = store.nextPointName(.siege_modele)
        let dir = simd_normalize(p - cameraPosition)
        let s = Sighting(ar_frame: store.arFrame, origin: [cameraPosition.x, cameraPosition.y, cameraPosition.z].map { Double($0) },
                         dir: [dir.x, dir.y, dir.z].map { Double($0) }, hit: [p.x, p.y, p.z].map { Double($0) }, photo: nil)
        let end = RigEnd(sightings: [s], ar_point: [p.x, p.y, p.z].map { Double($0) }, ar_frame: store.arFrame)
        store.upsert(RigPoint(id: UUID().uuidString, name: name, kind: .siege_modele, zone: store.zone, ends: [end]))
        tourObject = TourObject(name: name, center: p, frame: store.arFrame, sectors: max(8, v.siege_secteurs),
                                tiers: 3, needed: max(1, min(v.siege_secteurs, v.siege_secteurs_min)))
        lastShotTransform = nil
        message = "\(name) : trois tours à moins de \(String(format: "%.1f", v.siege_distance_max_m)) m, siège au centre : accroupi, debout, puis en vue plongeante."
        refreshTourNodes()
        refreshRigNodes()
    }

    func nextTourObject() {
        tourObject = nil
        refreshTourNodes()
        message = pass == .siege ? "Touchez le siège modèle suivant (autre type de siège)." : "Touchez l'objet suivant."
    }

    /// Secteur (tour × angle) où se trouve la caméra par rapport au centre de l'objet.
    private func tourSectorIndex(_ o: TourObject, cameraAt c: SIMD3<Float>) -> Int {
        let v = c - o.center
        let az = atan2(v.z, v.x)
        var k = Int(((az + .pi) / (2 * .pi)) * Float(o.sectors))
        k = min(max(k, 0), o.sectors - 1)
        let elev = atan2(v.y, max(0.01, simd_length(SIMD2(v.x, v.z)))) * 180 / .pi
        let vs = settings.volumes
        let tier = o.tiers == 3
            ? (elev < Float(vs.siege_elevation_bas_deg) ? 0 : elev < Float(vs.siege_elevation_haut_deg) ? 1 : 2)
            : (elev >= Float(vs.tour_elevation_seuil_deg) ? 1 : 0)
        return tier * o.sectors + k
    }

    private func updateVolumeAim(_ t: simd_float4x4) {
        let c = SIMD3(t.columns.3.x, t.columns.3.y, t.columns.3.z)
        if pass.isOrbit, let o = tourObject, o.frame == store.arFrame {
            let v = settings.volumes
            let seat = pass == .siege
            let fwd = -SIMD3(t.columns.2.x, t.columns.2.y, t.columns.2.z)
            let to = o.center - c
            let d = simd_length(to)
            let ang = acos(max(-1, min(1, simd_dot(simd_normalize(to), fwd)))) * 180 / .pi
            let k = tourSectorIndex(o, cameraAt: c)
            let aimOK = seat
                ? ang <= Float(v.siege_visee_max_deg) && d >= Float(v.siege_distance_min_m) && d <= Float(v.siege_distance_max_m)
                : ang <= Float(v.tour_visee_max_deg) && d >= Float(v.tour_distance_min_m) && d <= Float(v.tour_distance_max_m)
            if k != tourSector || aimOK != tourAimOK {
                tourSector = k
                tourAimOK = aimOK
                refreshTourNodes()
            }
        } else if tourSector != nil {
            tourSector = nil
            tourAimOK = false
        }
        if pass == .marche || pass.isComplexWalk {
            walkPosition = SIMD2(c.x, c.z)
            walkHeading = atan2(-t.columns.2.x, -t.columns.2.z)
        }
    }

    /// Met à jour secteurs, carrés parcourus et vues plafond / sol après une photo.
    private func registerVolumeShot(_ t: simd_float4x4, pass: CapturePass) {
        let c = SIMD3(t.columns.3.x, t.columns.3.y, t.columns.3.z)
        let pitch = asin(max(-1, min(1, -t.columns.2.y))) * 180 / .pi
        if pass.isOrbit, var o = tourObject, o.frame == store.arFrame {
            let was = o.complete
            o.filled.insert(tourSectorIndex(o, cameraAt: c))
            tourObject = o
            refreshTourNodes()
            if o.complete && !was {
                message = pass == .siege
                    ? "\(o.name) : les trois tours sont faits. Complétez les secteurs orange si vous le pouvez, puis prenez la cote « Entraxe »."
                    : "\(o.name) : tour complet. Touchez l'objet suivant."
            }
        }
        if pass.isComplexWalk {
            let fwd = -SIMD3(t.columns.2.x, t.columns.2.y, t.columns.2.z)
            complexShots.append(ComplexShot(pass: pass, position: c, forward: fwd, pitchDeg: pitch))
        }
        if pass == .marche || pass == .liaison || pass == .tour || pass.isComplexWalk {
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
        complexShots = []
        if var o = tourObject { o.filled = []; tourObject = o }
        for r in store.photos(inFrame: store.arFrame) {
            guard let pass = CapturePass(rawValue: r.pass), r.ar_transform.count == 4 else { continue }
            let m = r.ar_transform
            var t = matrix_identity_float4x4
            for row in 0..<4 { for col in 0..<4 { t[col][row] = Float(m[row][col]) } }
            if pass.isOrbit, r.object != tourObject?.name {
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
        guard pass.isOrbit, let o = tourObject, o.frame == store.arFrame else { return }
        let radius: Float = o.tiers == 3 ? 0.3 : 0.35
        for tier in 0..<o.tiers {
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
        var name = store.nextPointName(kind)
        // lieu complexe : la cote porte le bloc visé (« Bloc 3 · niveau bas · G1 »)
        if kind.isCote, let l = layout {
            let p = centerHit() ?? cameraPosition
            let z = l.zone(of: p, part: venue.classify(p))
            name = "\(l.name(z)) · \(name)"
        }
        let p = RigPoint(id: UUID().uuidString, name: name, kind: kind, zone: store.zone,
                         ends: Array(repeating: RigEnd(), count: kind.endsCount))
        rigDraft = p
        rigEnd = 0
        store.upsert(p)
        refreshRigNodes()
        if kind.isCote { message = kind.aide }
    }

    /// Valeur lue au télémètre pour la cote en cours (m).
    func setRigValue(_ v: Double?) {
        guard var p = rigDraft else { return }
        p.valeur_m = v
        rigDraft = p
        store.upsert(p)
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
        if p.kind.isCote && p.valeur_m == nil {
            message = "Tapez la valeur lue au télémètre avant de valider \(p.name)."
            return
        }
        let ok = p.ends.allSatisfy { $0.ar_point != nil }
        message = ok ? "\(p.name) enregistré." : "\(p.name) enregistré, mais incomplet : le traitement tentera de le situer."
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
            let color: UIColor = draft ? .systemYellow : (p.kind.isCote ? .systemPink : .systemTeal)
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

    // MARK: Lieu entier (couverture 3D)

    /// Caméra du flux vidéo (pour prévoir l'apport d'une photo avant de la prendre).
    static func videoCamera(_ c: ARCamera) -> PhotoCamera {
        PhotoCamera(transform: c.transform, fx: c.intrinsics[0][0], fy: c.intrinsics[1][1],
                    cx: c.intrinsics[2][0], cy: c.intrinsics[2][1],
                    width: Float(c.imageResolution.width), height: Float(c.imageResolution.height))
    }

    /// Points de matière : points suivis par ARKit, et profondeur LiDAR si elle est disponible.
    private func collectVenuePoints(_ frame: ARFrame) {
        let feats: [SIMD3<Float>] = frame.rawFeaturePoints?.points ?? []
        if !feats.isEmpty { venue.addPoints(feats) }
        var pts: [SIMD3<Float>] = []
        if let d = Self.depthView(frame) {
            let step = max(2, settings.modele.lidar_pas_px)
            let maxD = Float(settings.modele.distance_max_m)
            var v = step / 2
            while v < d.height {
                var u = step / 2
                while u < d.width {
                    let z = d.values[v * d.width + u]
                    if z.isFinite, z > 0.2, z < min(maxD, 5) {
                        let pc = SIMD4<Float>((Float(u) - d.cx) / d.fx * z, -(Float(v) - d.cy) / d.fy * z, -z, 1)
                        let w = d.transform * pc
                        pts.append(SIMD3(w.x, w.y, w.z))
                    }
                    u += step
                }
                v += step
            }
        }
        if !pts.isEmpty { venue.addPoints(pts, lidar: true) }
    }

    /// Points de couverture : 2 par voxel modélisé, 1 par voxel à compléter.
    private func venueScore() -> Int {
        let s = venue.summary()
        return 2 * s.ok + s.faible
    }

    /// Résumé, carte vue de dessus, zone à compléter, estimation, nuage de points.
    private func refreshVenue() {
        if venueWallsDirty {
            venueWallsDirty = false
            // sol principal : le plus grand plan horizontal vu d'au-dessus (pas une marche,
            // pas le fond d'une fosse plus petite) ; plafond : plans vus d'en dessous seulement
            let up = coverages.values.filter { !$0.isVertical && $0.facingDown != true }
            venue.floorY = up.max { $0.extentW * $0.extentH < $1.extentW * $1.extentH }
                .flatMap { $0.extentW * $0.extentH >= 4 ? $0.centerWorld.y : nil } ?? room.floorY
            venue.ceilingY = coverages.values.filter { !$0.isVertical && $0.facingDown == true }
                .map { $0.centerWorld.y }.max()
            venue.walls = coverages.values.filter { $0.isVertical && $0.extentW * $0.extentH > 2 }
                .map { ($0.centerWorld, $0.normalWorld) }
            detectVenueKind()
            updateLayout()
            venue.reclassify()
            lastReclassify = lastVenueTime
        } else if lastVenueTime - lastReclassify > 5 {
            // pourtour et niveaux bougent au fil de la découverte du lieu ; relief et éléments fins
            // se précisent avec les points (points de vigilance)
            if venueKind == .complexe { updateLayout() }
            venue.reclassify()
            lastReclassify = lastVenueTime
            if venueKind == .complexe {
                let links = venue.zoneLinks(present: venue.zoneStats().filter { $0.total >= 30 }.map { $0.key })
                weakLinks = links.weak
                isolatedZones = links.isolated
            }
        }
        let s = venue.summary()
        venueSummary = s
        let m = settings.modele
        venueMap = venue.topMap(cell: Float(max(0.25, m.carte_cellule_m)))
        cameraXZ = SIMD2(cameraPosition.x, cameraPosition.z)
        if venueKind == .complexe {
            zoneStats = venue.zoneStats()
            if let f = focusZone, !zoneStats.contains(where: { $0.key == f }) { focusZone = nil }
            ringRows = computeRingRows()
        }
        refreshObstacles()
        if lastVenueTime - lastVigilanceTime > 3 || vigilanceItems.isEmpty {
            lastVigilanceTime = lastVenueTime
            vigilanceItems = computeVigilance(summary: s)
            if let f = focusItemID, !vigilanceItems.contains(where: { $0.id == f && $0.target != nil }) { focusItemID = nil }
        }
        let focusTarget = focusItemID.flatMap { f in vigilanceItems.first { $0.id == f }?.target }
        // endroit caché derrière un obstacle : la passe Compléter y conduit d'elle-même
        targetObstacle = pickObstacle(focused: focusTarget != nil, redoLeft: s.redoOk < s.redoTotal)
        let obstacleTarget = targetObstacle?.target.map { $0 + SIMD3(0, obstacleRules.eyeHeight, 0) }
        if let p = focusTarget ?? obstacleTarget ?? venue.nextTarget(from: cameraPosition, cell: Float(max(0.5, m.cible_cellule_m)),
                                                   zone: focusZone).map({ $0.0 }),
           let cam = latestCamera {
            targetXZ = SIMD2(p.x, p.z)
            let t = cam.transform
            var fwd = -SIMD3(t.columns.2.x, 0, t.columns.2.z)
            let to = SIMD3(p.x - cameraPosition.x, 0, p.z - cameraPosition.z)
            targetDistance = simd_length(p - cameraPosition)
            targetHeightDelta = p.y - cameraPosition.y
            if simd_length(fwd) > 1e-3, simd_length(to) > 0.3 {
                fwd = simd_normalize(fwd)
                let dir = simd_normalize(to)
                let cross = fwd.z * dir.x - fwd.x * dir.z
                targetBearingDeg = atan2(-cross, simd_dot(fwd, dir)) * 180 / .pi
            } else {
                targetBearingDeg = 0
            }
        } else {
            targetXZ = nil; targetBearingDeg = nil; targetDistance = nil; targetHeightDelta = nil
        }
        let remaining = Double(2 * s.total - (2 * s.ok + s.faible))
        let recent = recentGains.suffix(10)
        if recent.count >= 5 {
            let avg = max(1, recent.reduce(0, +) / Double(recent.count))
            photosLeftEstimate = Int((remaining / avg).rounded(.up))
        } else {
            photosLeftEstimate = nil
        }
        var parts: [String: Double] = [:]
        for p in VenuePart.allCases { if let v = s.part(p) { parts[p.rawValue] = (v * 1000).rounded() / 10 } }
        store.venueCoverage = [
            "voxel_m": Double(venue.rules.voxel),
            "voxels": s.total,
            "modelises": s.ok,
            "a_completer": s.faible,
            "masques": s.masque,
            "non_couverts": s.sombre,
            "pct": (s.progress * 1000).rounded() / 10,
            "par_partie": parts,
            "surfaces_unies": s.lisse,
            "sauts_de_suivi": trackingJumps,
            "precision_attendue_mediane_mm": s.sigmaMedianMm.map { Double(($0 * 10).rounded() / 10) } ?? -1,
            "precision_atteinte_pct": (s.precisionOkPct * 1000).rounded() / 10,
            "precision_cible_mm": settings.modele.precision_cible_mm,
            "reprise": ["zones": repriseZones, "cubes": s.redoTotal, "cubes_faits": s.redoOk],
            "lieu_type": venueKind.rawValue,
            "par_zone": zoneStats.map { z -> [String: Any] in
                ["nom": z.name, "cubes": z.total, "pct": (z.progress * 1000).rounded() / 10]
            },
            "vigilance": vigilanceExport(s),
        ]
        store.miresInfo = mires.export()
        refreshCloud()
    }

    /// Ce qu'il reste à faire, en clair.
    var venueAdvice: String {
        let s = venueSummary
        let goal = settings.modele.objectif_pct / 100
        if pass == .completer, let o = currentObstacle {
            return Self.obstacleAdvice(o)
        }
        if let o = targetObstacle {
            return String(format: "Aucune photo n'a bien vu un endroit de %.0f m², caché par un objet. Suivez la flèche et passez derrière : c'est ce qui complète le mieux le modèle.", o.surface_m2)
        }
        if venueKind == .complexe, s.total >= 200, s.redoOk >= s.redoTotal, s.progress < goal,
           let a = complexAdvice(goal: goal) {
            return a
        }
        if s.total < 200 {
            return "Balayez lentement le lieu entier (sol, murs, plafond, gradins) pour que l'app découvre la matière."
        }
        if s.redoTotal > 0, s.redoOk < s.redoTotal {
            return "Reprise : \(s.redoTotal - s.redoOk) cubes à refaire (rouge) sur \(s.redoTotal). Suivez la flèche et photographiez-les de deux endroits écartés."
        }
        if s.lissePct * 100 > settings.modele.lisse_alerte_pct {
            return store.lidar
                ? "Zones bleues : surface unie ou sombre. Approchez-vous à moins de 5 m pour que le LiDAR la mesure."
                : "Zones bleues : surface unie ou trop sombre, la photo seule ne la mesurera pas. Approchez-vous, éclairez, posez une mire ou repassez en mode LiDAR."
        }
        if s.progress >= goal {
            return "Objectif atteint. Complétez encore les zones orange ou violettes si vous le souhaitez."
        }
        if s.total > 0, Double(s.faible) / Double(s.total) > 0.15, let m = s.sigmaMedianMm,
           m > Float(settings.modele.precision_cible_mm) {
            return String(format: "Précision attendue %.0f cm, il faut %.0f cm : rapprochez-vous ou écartez davantage vos photos (un grand pas de côté entre deux vues).",
                          Double(m) / 10, settings.modele.precision_cible_mm / 10)
        }
        if s.total > 0, Double(s.masque) / Double(s.total) > 0.1 {
            return "Beaucoup de zones violettes : faites le tour des objets qui les cachent (passe Tour d'objet ou en marchant autour)."
        }
        let weakest = VenuePart.allCases.compactMap { p in s.part(p).map { (p, $0) } }
            .filter { $0.1 < goal }.min { $0.1 < $1.1 }
        switch weakest?.0 {
        case .plafond?: return "Le plafond est en retard : visez-le en marchant en crabe dessous (ponts, IPN, enceintes)."
        case .sol?: return "Le sol est en retard : visez vers le bas en longeant les allées et la fosse."
        case .murs?: return "Les murs sont en retard : longez-les de côté, à 2 à 4 m, en les gardant de face."
        case .volumes?: return "Gradins, scène et objets en retard : passez entre les rangées, faites le tour des objets orange."
        case nil: return "Suivez la flèche vers la zone à compléter la plus proche."
        }
    }

    /// Nuage de points coloré : l'état de chaque voxel, dans l'image.
    private func refreshCloud() {
        let m = settings.modele
        let shown: [CapturePass] = [.liaison, .entree, .marche, .tour, .completer, .tours, .escaliers, .charpente]
        let show = m.afficher_nuage && shown.contains(pass)
        guard show else {
            cloudRoot.childNodes.forEach { $0.removeFromParentNode() }
            return
        }
        guard venue.dirty else { return }
        venue.dirty = false
        var pos: [SCNVector3] = []
        var col: [SIMD4<Float>] = []
        let maxD = Float(m.distance_max_m) * 1.5
        for (k, v) in venue.voxels where venue.isValid(v) {
            let p = venue.center(k)
            guard simd_length(p - cameraPosition) < maxD else { continue }
            let c: SIMD4<Float>
            let st = venue.state(v)
            switch st {
            case .ok: c = SIMD4(0.16, 0.78, 0.35, 0.55)
            case .faible where venue.isVigilance(v): c = SIMD4(1.0, 0.93, 0.1, 1.0)
            case .faible: c = SIMD4(1.0, 0.67, 0.0, 0.95)
            case .masque: c = SIMD4(0.67, 0.24, 0.9, 0.95)
            case .lisse: c = SIMD4(0.15, 0.5, 1.0, 0.95)
            default: c = SIMD4(0.85, 0.1, 0.15, 0.9)
            }
            pos.append(SCNVector3(p.x, p.y, p.z))
            col.append(c)
        }
        cloudRoot.childNodes.forEach { $0.removeFromParentNode() }
        guard !pos.isEmpty else { return }
        let vs = SCNGeometrySource(vertices: pos)
        let data = col.withUnsafeBufferPointer { Data(buffer: $0) }
        let cs = SCNGeometrySource(data: data, semantic: .color, vectorCount: col.count, usesFloatComponents: true,
                                   componentsPerVector: 4, bytesPerComponent: MemoryLayout<Float>.size,
                                   dataOffset: 0, dataStride: MemoryLayout<SIMD4<Float>>.stride)
        let idx = (0..<UInt32(pos.count)).map { $0 }
        let el = SCNGeometryElement(indices: idx, primitiveType: .point)
        el.pointSize = CGFloat(m.taille_point_px)
        el.minimumPointScreenSpaceRadius = 2
        el.maximumPointScreenSpaceRadius = CGFloat(m.taille_point_px)
        let g = SCNGeometry(sources: [vs, cs], elements: [el])
        let mat = SCNMaterial()
        mat.lightingModel = .constant
        mat.diffuse.contents = UIColor.white
        mat.writesToDepthBuffer = false
        mat.readsFromDepthBuffer = false
        g.materials = [mat]
        let node = SCNNode(geometry: g)
        node.renderingOrder = 20
        cloudRoot.addChildNode(node)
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
        case .lisse: return (40, 130, 255, a)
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
    /// Nombre de tours (hauteurs) : 2 pour un objet, 3 pour le siège modèle.
    var tiers: Int = 2
    /// Secteurs à remplir pour qu'un tour soit fait (siège : les voisins cachent les côtés).
    var needed: Int? = nil
    var filled: Set<Int> = []
    var total: Int { tiers * sectors }
    /// Part faite du tour bas (0), moyen ou haut.
    func progress(_ tier: Int) -> Double {
        min(1, Double(filled.filter { $0 / sectors == tier }.count) / Double(needed ?? sectors))
    }
    var complete: Bool { (0..<tiers).allSatisfy { progress($0) >= 1 } }
}

/// Photo d'une passe du protocole « lieu complexe » (repère AR courant).
struct ComplexShot {
    let pass: CapturePass
    let position: SIMD3<Float>
    let forward: SIMD3<Float>
    let pitchDeg: Float
}

/// Ligne d'avancement d'une passe du lieu complexe : une case par bloc.
struct RingRow: Identifiable {
    let id: String
    let label: String
    /// Bloc fait, pour chaque secteur.
    let done: [Bool]
    /// Secteur où il y a des tribunes (les autres sont grisés).
    let active: [Bool]
    /// Remarque affichée au-dessus de la ligne (nombre de tours conseillés).
    var hint: String? = nil
    var doneCount: Int { zip(done, active).filter { $0.0 && $0.1 }.count }
    var activeCount: Int { active.filter { $0 }.count }
}

// MARK: Lieu complexe (arène, Zénith), app ≥ 0.8.0

extension ARCaptureController {
    /// Choix automatique du type de lieu, pendant la préparation (VenueKindDetector).
    fileprivate func detectVenueKind() {
        guard store.kindAuto, !store.kindLocked else { return }
        let planes = coverages.values.map {
            VenueKindDetector.Plane(center: $0.centerWorld, normal: $0.normalWorld, width: $0.extentW,
                                    height: $0.extentH, vertical: $0.isVertical, facingDown: $0.facingDown)
        }
        switch VenueKindDetector(rules: settings.lieu_complexe).judge(planes) {
        case .complexe(let why):
            store.kindLocked = true
            store.kindReason = why
            if venueKind != .complexe {
                setVenueKind(.complexe)
                message = "Lieu complexe reconnu (\(why)) : protocole par bloc et par niveau."
            }
        case .salle(let why):
            store.kindReason = why
            if venueKind != .salle {
                setVenueKind(.salle)
                message = "Salle reconnue (\(why)) : protocole salle. Il bascule seul en lieu complexe si des gradins ou une coursive apparaissent pendant la préparation."
            }
        case .incertain:
            break
        }
    }

    /// Change le type de lieu (choix automatique, ou bouton « Changer » en préparation).
    func setVenueKind(_ k: VenueKind, manual: Bool = false) {
        if manual {
            store.kindAuto = false
            store.kindLocked = true
            store.kindReason = nil
        }
        guard store.venueKind != k else { return }
        store.venueKind = k
        if k == .complexe {
            venue.complexRules = settings.lieu_complexe
            updateLayout()
        } else {
            venue.complexRules = nil
            venue.layout = nil
            layout = nil
            zoneStats = []
            ringRows = []
            focusZone = nil
        }
        venue.reclassify()
        store.writeJSON()
    }

    /// Centre, blocs et niveaux du lieu, d'après ce que l'AR a vu et les photos des passes.
    fileprivate func updateLayout() {
        guard venueKind == .complexe else { return }
        let lc = settings.lieu_complexe
        var l = layout ?? VenueLayout(center: SIMD2(0, 0), sectors: max(3, lc.secteurs))
        l.sectors = max(3, lc.secteurs)
        l.names = lc.noms_secteurs
        l.floorY = venue.floorY
        l.ceilingY = venue.ceilingY
        l.charpenteDepth = Float(lc.charpente_epaisseur_m)
        l.charpenteAboveWalkway = Float(lc.charpente_au_dessus_coursive_m)
        if let c = store.layoutCenter, c.frame == store.arFrame, c.manual {
            l.center = c.center
            l.originAz = c.originAz
            l.manualCenter = true
        } else {
            // centre du terrain : milieu du sol principal vu par l'AR, sinon le plus grand plan
            // horizontal, sinon le milieu des prises de vue
            l.manualCenter = false
            if let c = venue.floorCenter(minVoxels: 40) {
                l.center = c
            } else if let f = coverages.values.filter({ !$0.isVertical && $0.facingDown != true })
                        .max(by: { $0.extentW * $0.extentH < $1.extentW * $1.extentH }), f.extentW * f.extentH >= 4 {
                l.center = SIMD2(f.centerWorld.x, f.centerWorld.z)
            } else if !frameCameras.isEmpty {
                let sum = frameCameras.reduce(SIMD2<Float>(0, 0)) { $0 + SIMD2($1.position.x, $1.position.z) }
                l.center = sum / Float(frameCameras.count)
            } else {
                return
            }
            store.layoutCenter = (l.center, l.originAz, store.arFrame, false)
        }
        // coursives : grands plans horizontaux larges (pas une marche de gradin) au-dessus du sol,
        // et hauteur du sol sous les photos de la passe Coursives
        if let fy = venue.floorY {
            let hMin = fy + Float(lc.coursive_hauteur_min_m)
            var ys: [Float] = []
            for c in coverages.values where !c.isVertical && c.facingDown != true {
                guard c.extentW * c.extentH >= Float(lc.coursive_surface_min_m2),
                      min(c.extentW, c.extentH) >= Float(lc.coursive_largeur_min_m),
                      c.centerWorld.y > hMin else { continue }
                ys.append(c.centerWorld.y)
            }
            let eye = Float(settings.passes.hauteur_oeil_m)
            for sh in complexShots where sh.pass == .tours && sh.position.y - eye > hMin {
                ys.append(sh.position.y - eye)
            }
            l.walkwaysY = VenueLayout.clusterHeights(ys, tolerance: Float(lc.niveaux_regroupement_m))
        }
        layout = l
        venue.layout = l
        store.layoutInfo = [
            "secteurs": l.sectors,
            "noms_secteurs": l.names,
            "coursives_y_ar": l.walkwaysY.map { Double($0) },
            "sol_y_ar": l.floorY.map { Double($0) as Any } ?? NSNull(),
            "zones": zoneStats.map { z -> [String: Any] in
                let c = z.centroid
                return ["nom": z.name, "cubes": z.total, "modelises": z.ok,
                        "centre_ar": [Double(c.x), Double(c.y), Double(c.z)]]
            },
        ]
    }

    /// « Centre ici » : le centre du terrain est sous le téléphone, le bloc 1 droit devant.
    func setCenterHere() {
        guard let t = latestCamera?.transform else { return }
        let fwd = -SIMD3(t.columns.2.x, 0, t.columns.2.z)
        let az: Float = simd_length(fwd) > 1e-3 ? atan2(fwd.x, -fwd.z) : 0
        store.layoutCenter = (SIMD2(cameraPosition.x, cameraPosition.z), az, store.arFrame, true)
        updateLayout()
        venue.reclassify()
        refreshVenue()
        store.writeJSON()
        message = "Centre posé. Bloc 1 : droit devant vous ; les numéros tournent vers la droite, vu de dessus."
    }

    /// Avancement de la passe en cours (Terrain, Escaliers, Coursives, Charpente), bloc par bloc.
    fileprivate func computeRingRows() -> [RingRow] {
        guard pass.isComplexWalk, let l = layout else { return [] }
        let lc = settings.lieu_complexe
        let n = l.sectors
        let blocs = Set(zoneStats.filter { $0.key.kind == .bloc }.map { $0.key.sector })
        let active = (0..<n).map { blocs.isEmpty || blocs.contains($0) }
        let shots = complexShots.filter { $0.pass == pass }
        func horiz(_ v: SIMD3<Float>) -> SIMD2<Float>? {
            let h = SIMD2(v.x, v.z)
            return simd_length(h) > 1e-3 ? simd_normalize(h) : nil
        }
        func row(_ id: String, _ label: String, _ pick: (ComplexShot) -> Bool) -> RingRow {
            var done = Array(repeating: false, count: n)
            for s in shots where pick(s) { done[l.sector(s.position)] = true }
            return RingRow(id: id, label: label, done: done, active: active)
        }
        let faceCos = Float(lc.face_cos_min)
        switch pass {
        case .tours:
            // un tour par niveau : bas des gradins, chaque coursive, et des tours conseillés en plus
            // quand les tribunes montent plus haut que tours_ecart_max_m au-dessus du dernier tour
            let eye = Float(settings.passes.hauteur_oeil_m)
            let tol = Float(lc.tours_tolerance_m)
            let fy = l.floorY ?? (shots.map { $0.position.y }.min() ?? eye) - eye
            let hMin = Float(lc.coursive_hauteur_min_m)
            let found = VenueLayout.clusterHeights(
                shots.map { $0.position.y - eye - fy } + l.walkwaysY.map { $0 - fy },
                tolerance: Float(lc.niveaux_regroupement_m)).filter { $0 > hMin }.sorted()
            let ecart = max(2, Float(lc.tours_ecart_max_m))
            var levels: [(h: Float, conseil: Bool)] = [(0, false)]
            for h in found {
                let last = levels.last!.h
                let k = Int((h - last) / ecart)  // tours intermédiaires si l'écart est trop grand
                if k >= 1 && (h - last) > ecart {
                    for j in 1...k { levels.append((last + (h - last) * Float(j) / Float(k + 1), true)) }
                }
                levels.append((h, false))
            }
            let top = venue.tribuneTopY(layout: l).map { $0 - fy }
            if let top = top {
                while top - levels.last!.h > ecart { levels.append((levels.last!.h + ecart, true)) }
            }
            let outward: (ComplexShot) -> Bool = { s in
                guard let r = l.radial(s.position), let f = horiz(s.forward) else { return false }
                return simd_dot(r, f) >= faceCos
            }
            // au sol : tour sur le terrain (à plus de tours_terrain_recul_m du pied des tribunes)
            // puis tour au bas des gradins (au pied des tribunes)
            let inner = venue.tribuneInnerRadius(layout: l)
            let recul = Float(lc.tours_terrain_recul_m)
            func onCourt(_ s: ComplexShot) -> Bool? {
                guard let r0 = inner[l.sector(s.position)] else { return nil }
                return l.radialDistance(s.position) <= r0 - recul
            }
            let ground: (ComplexShot) -> Bool = { abs($0.position.y - eye - fy) <= tol && outward($0) }
            var rows = [
                row("terrain", "Tour 1, sur le terrain (à \(Int(recul)) m ou plus des tribunes)") {
                    ground($0) && onCourt($0) == true
                },
                row("t0", "Tour 2, bas des gradins") { ground($0) && onCourt($0) != true },
            ]
            for (i, lv) in levels.enumerated() where i > 0 {
                let label = lv.conseil
                    ? String(format: "Tour %d conseillé, vers +%.0f m (rang ou palier)", i + 2, lv.h)
                    : String(format: "Tour %d, coursive à +%.1f m", i + 2, lv.h)
                rows.append(row("t\(i)", label) { abs($0.position.y - eye - fy - lv.h) <= tol })
            }
            if found.isEmpty && levels.count == 1 && top == nil {
                rows.append(RingRow(id: "monter", label: "Puis un tour depuis chaque coursive, s'il y en a",
                                    done: Array(repeating: false, count: n), active: active))
            }
            if let top = top, !rows.isEmpty {
                rows[0].hint = String(format: "%d tours conseillés (tribunes jusqu'à ≈ %.0f m)", levels.count + 1, top)
            }
            return rows
        case .escaliers:
            var lo = Array(repeating: Float.infinity, count: n), hi = Array(repeating: -Float.infinity, count: n)
            for s in shots {
                let k = l.sector(s.position)
                lo[k] = min(lo[k], s.position.y)
                hi[k] = max(hi[k], s.position.y)
            }
            let climb = (0..<n).map { hi[$0] - lo[$0] >= Float(lc.escalier_denivele_min_m) }
            let along = row("rangs", "Visées le long des rangs") { s in
                guard let r = l.radial(s.position), let f = horiz(s.forward) else { return false }
                return abs(simd_dot(r, f)) <= Float(lc.long_des_rangs_cos_max) && abs(s.pitchDeg) < 35
            }
            return [RingRow(id: "montee", label: "Escalier monté (≥ \(String(format: "%.0f", lc.escalier_denivele_min_m)) m)",
                            done: climb, active: active), along]
        case .charpente:
            return [row("charpente", "Charpente vue d'en dessous") { $0.pitchDeg >= Float(lc.charpente_visee_min_deg) }]
        default:
            return []
        }
    }

    /// Conseil par zone : la zone la plus en retard, et comment la compléter.
    fileprivate func complexAdvice(goal: Double) -> String? {
        let late = zoneStats.filter { $0.progress < goal && $0.total >= 30 }
        let z = focusZone.flatMap { f in zoneStats.first { $0.key == f } } ?? late.min { $0.progress < $1.progress }
        guard let z = z else { return nil }
        let pct = "\(z.name) : \(Int(z.progress * 100)) %."
        switch z.key.kind {
        case .terrain:
            return "\(pct) Faites le tour sur le terrain en visant aussi le sol, ou des allers-retours sur le terrain téléphone à 45° vers le sol (passe Tours)."
        case .charpente:
            return "\(pct) Depuis la coursive la plus haute, visez vers le haut en faisant un pas de côté entre deux photos (passe Charpente)."
        case .bloc:
            if z.key.level == 0 {
                return "\(pct) Faites face à ce bloc depuis le terrain puis le bas des gradins (tours 1 et 2), puis montez son escalier en visant le long des rangs. Touchez une zone pour que la flèche la vise."
            }
            return "\(pct) Refaites le tour de ce niveau (coursive) face au bloc, puis montez son escalier en visant le long des rangs. Touchez une zone pour que la flèche la vise."
        }
    }
}

// MARK: Points de vigilance (app ≥ 0.9.0)

extension ARCaptureController {
    /// Photo de raccord : la caméra voit à la fois les deux zones du raccord choisi.
    fileprivate func linkShotReady(_ camera: ARCamera) -> Bool {
        guard let f = focusItemID, f.hasPrefix("raccord:"),
              let item = vigilanceItems.first(where: { $0.id == f }), item.target != nil else { return false }
        let cam = Self.videoCamera(camera)
        let centers = linkCenters(f)
        guard centers.count == 2 else { return false }
        let maxD = Float(settings.modele.distance_max_m) * 1.5
        for c in centers {
            guard let p = cam.project(c, margin: 0.05), p.2 <= maxD else { return false }
        }
        guard let last = lastShotTransform else { return true }
        let m = settings.modele
        return Self.distance(last, camera.transform) >= Float(m.pas_min_m)
            || Self.angleDeg(last, camera.transform) >= Float(m.angle_min_deg)
    }

    /// Centres des deux zones d'un raccord (identifiant « raccord:a|b »).
    fileprivate func linkCenters(_ id: String) -> [SIMD3<Float>] {
        guard let link = weakLinks.first(where: { linkID($0) == id }) else { return [] }
        return [link.a, link.b].compactMap { k in zoneStats.first { $0.key == k }?.centroid }
    }

    fileprivate func linkID(_ l: ZoneLink) -> String {
        func k(_ z: VenueZoneKey) -> String { "\(z.kind.rawValue).\(z.sector).\(z.level)" }
        return "raccord:\(k(l.a))|\(k(l.b))"
    }

    /// Liste des points de vigilance, du plus grave au simple conseil.
    fileprivate func computeVigilance(summary s: VenueCoverage.Summary) -> [VigilanceItem] {
        let vg = settings.vigilance
        guard vg.actif else { return [] }
        var out: [VigilanceItem] = []
        if flickerDetected {
            out.append(VigilanceItem(id: "scintillement", level: .bloquant, title: "Éclairage qui scintille",
                detail: String(format: "Des bandes de luminosité défilent dans l'image (jusqu'à %.0f %%) : lampes ou écrans LED pilotés en PWM, tubes fluorescents. Les photos auront des bandes, la texture et l'appariement en souffrent. Allumez un éclairage continu (lumière de service), éteignez les écrans, ou verrouillez l'exposition face à une zone éclairée par ces lampes.", flickerMaxPct)))
        }
        // zones isolées et raccords faibles (lieu complexe)
        let names = Dictionary(uniqueKeysWithValues: zoneStats.map { ($0.key, $0) })
        for z in isolatedZones {
            guard let st = names[z] else { continue }
            out.append(VigilanceItem(id: "isole:\(z.kind.rawValue).\(z.sector).\(z.level)", level: .bloquant,
                title: "\(st.name) n'est reliée à rien",
                detail: "Aucune série de photos ne la montre avec une zone voisine : le traitement risque d'en faire un morceau à part, mal placé ou absent. Prenez des photos larges qui la montrent avec le terrain ou le bloc d'à côté.",
                target: st.centroid))
        }
        for l in weakLinks.prefix(4) {
            guard let a = names[l.a], let b = names[l.b] else { continue }
            out.append(VigilanceItem(id: linkID(l), level: .important,
                title: "Raccord faible : \(a.name) ↔ \(b.name) (\(l.photos) / \(vg.raccord_photos_min) photos)",
                detail: "Placez-vous face à la limite entre les deux zones, assez loin pour cadrer les deux à la fois, et faites quelques pas de côté. Touchez ce point : la flèche y conduit et l'app déclenche dès que les deux zones sont dans le cadre (passe Compléter).",
                target: (a.centroid + b.centroid) / 2))
        }
        // endroits cachés derrière un obstacle (≥ 0.17.0)
        for o in openObstacles.prefix(4) {
            out.append(VigilanceItem(id: "obstacle:\(o.id)", level: .important,
                title: String(format: "Endroit caché de %.0f m² (%ld / %ld photos)", o.surface_m2, o.photos, o.photos_voulues),
                detail: "Un objet (écran, scène, gradin) le cachait sur les photos déjà prises : le modèle y aura un trou. Touchez « Y aller » : la flèche y conduit. Sur place, photographiez le dos de l'objet, puis retournez-vous vers ce qu'il cachait, avec un pas de côté entre deux photos. Si on ne peut pas y passer, touchez « Accès impossible ».",
                target: o.target.map { $0 + SIMD3(0, obstacleRules.eyeHeight, 0) }))
        }
        // passages entre pièces (≥ 0.11.0)
        for st in passageStatus where !st.ok {
            let p = st.passage
            let nom = "\(zoneLabel(p.de)) ↔ \(zoneLabel(p.vers))"
            out.append(VigilanceItem(id: "passage:\(p.id)", level: .important,
                title: "\(p.type == "escalier" ? "Escalier" : "Porte") à relier : \(nom) (aller \(st.aller)/\(st.need), retour \(st.retour)/\(st.need))",
                detail: p.type == "escalier"
                    ? "Sans photos de l'escalier dans les deux sens, le traitement ne sait pas où placer l'autre niveau. Montez et descendez lentement en photographiant les marches et le palier devant vous, puis derrière vous. Une mire sur chaque palier aide beaucoup."
                    : "Sans photos qui voient à travers la porte dans les deux sens, le traitement ne sait pas placer une pièce par rapport à l'autre. Tenez-vous à 1-2 m de la porte : photos vers la pièce suivante, puis retournez-vous. Une mire de chaque côté de la porte aide beaucoup.",
                target: p.p))
        }
        let pieces = store.zones.filter { $0.type != .zone }
        for z in pieces where !store.passages.contains(where: { $0.de == z.id || $0.vers == z.id }) {
            guard store.photos.contains(where: { ($0.zone ?? 0) == z.id }) else { continue }
            out.append(VigilanceItem(id: "piece-seule:\(z.id)", level: .important,
                title: "\(z.name) : aucun passage noté",
                detail: "Cette pièce a été commencée après un redémarrage du suivi : rien ne la relie au reste. Photographiez depuis chaque côté une mire ou un détail commun visible des deux pièces (porte ouverte), ou refaites le chemin en marchant, sans redémarrer, en changeant de pièce au passage de la porte."))
        }
        for z in store.zones where z.type == .cage {
            let n = Pieces.paliers(zone: z.id, photos: store.photos, rules: settings.pieces).count
            if store.photos.contains(where: { ($0.zone ?? 0) == z.id }) && n < 2 {
                out.append(VigilanceItem(id: "cage:\(z.id)", level: .conseil,
                    title: "\(z.name) : \(n) palier photographié",
                    detail: "Dans une cage d'escalier, photographiez chaque palier (sol, murs, départ des deux volées), en montant puis en descendant : c'est ce qui fixe la hauteur de chaque niveau."))
            }
        }
        // mires
        if mires.enabled {
            if let why = mires.unavailable {
                out.append(VigilanceItem(id: "mires-off", level: .conseil, title: "Mires non reconnues par l'iPhone",
                    detail: "Reconnaissance des mires indisponible (\(why)). Les mires restent utilisées par le traitement : photographiez chacune de près dans la passe Échelle."))
            } else if mires.ready {
                if miresFound.isEmpty, store.photos.count >= 20 {
                    out.append(VigilanceItem(id: "mires-aucune", level: .important, title: "Aucune mire repérée",
                        detail: "L'iPhone n'a encore reconnu aucune mire. Passez à 1 ou 2 m de chacune, bien éclairée, pendant la passe Échelle : c'est elle qui donne l'échelle et permet de vérifier la dérive."))
                }
                let need = settings.mires.photos_min_par_mire
                let short = miresFound.filter { (mires.photosPerMire[$0] ?? 0) < need }
                if !short.isEmpty {
                    out.append(VigilanceItem(id: "mires-photos", level: .important,
                        title: "Mires peu photographiées : " + short.map { "n° \($0) (\(mires.photosPerMire[$0] ?? 0)/\(need))" }.joined(separator: ", "),
                        detail: "Chaque mire doit être vue de près par \(need) photos au moins (une de face, deux penchées, trois en tournant autour).",
                        target: short.first.flatMap { mires.first[$0]?.position }))
                }
                if let l = layout, venueKind == .complexe, !miresFound.isEmpty {
                    let levels = Set(zoneStats.filter { $0.key.kind == .bloc && $0.total >= 30 }.map { $0.key.level })
                    let mireLevels = Set(miresFound.compactMap { mires.first[$0]?.position.y }.map { y -> Int in
                        if let f = l.floorY, y < f + 1.0 { return 0 }
                        return l.level(y)
                    })
                    let missing = levels.subtracting(mireLevels).filter { $0 > 0 }.sorted()
                    if !missing.isEmpty {
                        out.append(VigilanceItem(id: "mires-niveaux", level: .important,
                            title: "Sans mire : " + missing.map { l.levelName($0) }.joined(separator: ", "),
                            detail: "Posez une mire A4 (n° 7 ou 8) sur la coursive de chaque niveau et photographiez-la à moins de 2 m : elle relie ce niveau au reste et vérifie l'échelle là-haut."))
                    }
                }
                if let d = mires.maxDrift, d.meters > Float(vg.derive_alerte_m) {
                    out.append(VigilanceItem(id: "derive", level: .important,
                        title: String(format: "Dérive du suivi : %.0f cm (mire n° %ld, après %.0f m)", d.meters * 100, d.number, d.path),
                        detail: "Le suivi de l'iPhone glisse sur les grands tours. Le traitement recale tout sur les mires, mais la carte de couverture est décalée : faites des tours plus courts (un demi-tour par côté), refermés devant une mire."))
                }
            }
        }
        // risques par cube : ce qu'il reste à faire
        let cell = Float(max(0.5, settings.modele.cible_cellule_m))
        for f in RiskFlags.all {
            let total = s.riskTotal[f.index], ok = s.riskOk[f.index]
            guard total - ok >= vg.alerte_cubes_min else { continue }
            let pct = total > 0 ? Int(Double(ok) / Double(total) * 100) : 0
            out.append(VigilanceItem(id: "risque:\(f.key)", level: .conseil,
                title: "\(f.label) : \(total - ok) cubes à compléter (\(pct) % faits)",
                detail: f.advice,
                target: venue.nextTarget(from: cameraPosition, cell: cell, risk: f)?.0))
        }
        // portée : charpente plus haute que ce que l'app juge mesurable
        if let fy = venue.floorY, let cy = venue.ceilingY, cy - fy > Float(settings.modele.distance_max_m) {
            out.append(VigilanceItem(id: "portee", level: .conseil,
                title: String(format: "Plafond à %.0f m du sol", cy - fy),
                detail: String(format: "Au-delà de %.0f m, les photos prises du sol ne mesurent pas la charpente : photographiez-la depuis la coursive la plus haute (passe Charpente), en contre-plongée, avec un pas de côté d'1 m.", settings.modele.distance_max_m)))
        }
        if trackingJumps >= 3 {
            out.append(VigilanceItem(id: "sauts", level: .conseil, title: "\(trackingJumps) sauts du suivi",
                detail: "Le suivi se recale souvent : avancez plus lentement dans les escaliers, gardez dans le champ une zone texturée et éclairée, évitez de filmer un mur uni de près."))
        }
        return out.sorted { $0.level < $1.level }
    }

    /// Points de vigilance pour capture.json.
    fileprivate func vigilanceExport(_ s: VenueCoverage.Summary) -> [String: Any] {
        var risques: [String: Any] = [:]
        for f in RiskFlags.all {
            risques[f.key] = ["cubes": s.riskTotal[f.index], "modelises": s.riskOk[f.index]]
        }
        let names = Dictionary(uniqueKeysWithValues: zoneStats.map { ($0.key, $0.name) })
        return [
            "risques": risques,
            "cubes_a_risque_restants": s.vigilanceLeft,
            "scintillement": flickerDetected,
            "scintillement_max_pct": Double((flickerMaxPct * 10).rounded() / 10),
            "raccords_faibles": weakLinks.map { l -> [String: Any] in
                ["zones": [names[l.a] ?? "?", names[l.b] ?? "?"], "photos": l.photos]
            },
            "zones_isolees": isolatedZones.compactMap { names[$0] },
            "points": vigilanceItems.map { $0.title },
        ]
    }
}

// MARK: Endroits cachés derrière un obstacle (app ≥ 0.17.0)

extension ARCaptureController {
    /// Endroits à photographier dans le repère courant, du plus grand au plus petit.
    var openObstacles: [ObstacleZone] {
        store.obstacles.filter { $0.open && $0.ar_frame == store.arFrame }.sorted { $0.surface_m2 > $1.surface_m2 }
    }

    /// Recherche des endroits cachés après de nouvelles photos. Le calcul (0,3 s mesuré sur un
    /// ordinateur pour l'arène d'essai) se fait hors du fil principal, pour ne pas figer l'image.
    fileprivate func refreshObstacles() {
        let o = settings.obstacles
        let zones = store.obstacles.filter { $0.open && $0.ar_frame == store.arFrame }
        currentObstacle = zones.first { $0.contains(cameraPosition, reach: 2 * obstacleRules.cell) }
        guard o.actif, !obstacleBusy, !relocalizing, let floor = venue.floorY,
              frameCameras.count >= obstacleRules.startPhotos, frameCameras.count != obstaclePhotos,
              lastVenueTime - lastObstacleTime > 3 else { return }
        obstacleBusy = true
        obstaclePhotos = frameCameras.count
        lastObstacleTime = lastVenueTime
        let centers = venue.voxels.filter { venue.isValid($0.value) }.map { venue.center($0.key) }
        let cams = frameCameras, ceiling = venue.ceilingY, voxel = venue.rules.voxel
        let frame = store.arFrame, r = obstacleRules
        let charpente = Float(settings.lieu_complexe.charpente_epaisseur_m)
        DispatchQueue.global(qos: .utility).async { [weak self] in
            let found = Obstacles.hidden(centers: centers, cams: cams, floorY: floor, ceilingY: ceiling,
                                         voxel: voxel, charpente: charpente, rules: r)
            DispatchQueue.main.async {
                guard let self = self else { return }
                self.obstacleBusy = false
                guard self.store.arFrame == frame else { return }
                let before = Set(self.openObstacles.map(\.id))
                self.store.obstacles = Obstacles.update(self.store.obstacles, found: found, cams: self.frameCameras,
                                                        arFrame: frame, rules: r)
                if let done = self.store.obstacles.first(where: { before.contains($0.id) && $0.etat == "fait" }) {
                    self.message = String(format: "Endroit caché de %.0f m² photographié. Continuez avec la flèche.", done.surface_m2)
                }
            }
        }
    }

    /// Endroit vers lequel conduire : le plus proche, en passe Compléter, sauf si l'opérateur a
    /// choisi autre chose, si une reprise est en cours ou s'il est déjà dans un de ces endroits.
    fileprivate func pickObstacle(focused: Bool, redoLeft: Bool) -> ObstacleZone? {
        if let f = focusItemID, f.hasPrefix("obstacle:") {
            return openObstacles.first { "obstacle:\($0.id)" == f }
        }
        guard pass == .completer, !focused, !redoLeft, focusZone == nil, currentObstacle == nil else { return nil }
        let c = cameraPosition
        return openObstacles.min { a, b in
            guard let p = a.target, let q = b.target else { return a.target != nil }
            return simd_length(p - c) < simd_length(q - c)
        }
    }

    /// Dans un endroit caché, on photographie à chaque pas : l'app n'en connaît encore rien, elle
    /// ne peut pas compter ce que la photo apporte.
    fileprivate func obstacleShotReady(_ camera: ARCamera) -> Bool {
        guard currentObstacle != nil else { return false }
        guard let last = lastShotTransform else { return true }
        return Self.distance(last, camera.transform) >= obstacleRules.shotStep
            || Self.angleDeg(last, camera.transform) >= obstacleRules.shotAngleDeg
    }

    /// L'opérateur dit qu'on ne peut pas passer (ou revient sur ce choix).
    func setObstacle(_ id: Int, inaccessible: Bool) {
        guard let i = store.obstacles.firstIndex(where: { $0.id == id }) else { return }
        store.obstacles[i].etat = inaccessible ? "inaccessible" : "a_faire"
        if focusItemID == "obstacle:\(id)" { focusItemID = nil }
        targetObstacle = nil
        currentObstacle = nil
        vigilanceItems.removeAll { $0.id == "obstacle:\(id)" }
        obstaclePhotos = -1
        store.writeJSON()
        if inaccessible {
            message = "Noté : accès impossible. Cet endroit restera deviné dans le modèle ; « Points de vigilance » permet d'y revenir."
        }
    }

    static func obstacleAdvice(_ o: ObstacleZone) -> String {
        "Vous êtes dans l'endroit caché (\(o.photos) / \(o.photos_voulues) photos). Photographiez le dos de l'objet, puis retournez-vous vers ce qu'il cachait, avec un pas de côté entre deux photos."
    }
}
