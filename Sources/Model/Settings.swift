import Foundation

/// Tous les réglages de l'app. Valeurs par défaut : Resources/capture_defaults.json.
/// Surcharge : Documents/capture_settings.json (visible dans l'app Fichiers),
/// seules les clés présentes y sont remplacées.
struct CaptureSettings: Codable {
    struct Mires: Codable {
        var dictionnaire: String
        var carres: [Int]
        var carre_m: Double
        var marqueur_m: Double
        var mires: [Int]
        var photos_min_par_mire: Int
        var distance_min_mur_led_m: Double
    }

    struct Couverture: Codable {
        var taille_cellule_m: Double
        var bande_m: Double
        var bande_mm_par_px_max: Double
        var bande_angle_max_deg: Double
        var bande_vues_min: Int
        var lieu_mm_par_px_max: Double
        var lieu_angle_max_deg: Double
        var lieu_vues_min: Int
        var marge_image: Double
        var opacite: Double
        var occultation_profondeur: Bool
        var occultation_tolerance_m: Double
        /// Écart angulaire minimal entre les vues d'une cellule (lieu entier) : sans parallaxe,
        /// le relief n'est pas mesurable par les photos.
        var lieu_parallaxe_min_deg: Double
    }

    struct Declenchement: Codable {
        var auto_par_defaut: Bool
        var pas_liaison_m: Double
        var angle_liaison_deg: Double
        var recouvrement_bandes: Double
        var vitesse_max_m_s: Double
        var rotation_max_deg_s: Double
        var intervalle_min_s: Double
    }

    struct Qualite: Codable {
        var rejeter_floues: Bool
        var nettete_min_relative: Double
        var ecretage_max_pct: Double
        var niveau_max_deg: Double
        var inclinaison_max_deg: Double
        /// Qualité JPEG des photos (0 à 1).
        var qualite_jpeg: Double
    }

    struct Passes: Codable {
        var hauteur_oeil_m: Double
        var photos_maitresse_min: Int
        var photos_liaison_min: Int
        var mur_entree_obligatoire: Bool
    }

    struct Lidar: Codable {
        var disponible_par_defaut: Bool
        var enregistrer_profondeur: Bool
    }

    struct Personnes: Codable {
        var masquer: Bool
        var alerte_pct: Double
        var bloquer_auto_pct: Double
    }

    struct Reprise: Codable {
        var carte_ar_toutes_les_n_photos: Int
    }

    struct Zones: Codable {
        var modeles: [String]
        var modeles_pieces: [String]
        var modeles_cages: [String]
    }

    struct Accroches: Codable {
        var angle_min_deg: Double
        var base_min_m: Double
        var ecart_max_m: Double
        var portee_impact_max_m: Double
    }

    struct Volumes: Codable {
        var marche_pas_m: Double
        var marche_deplacement_lateral: Bool
        var marche_angle_deg: Double
        var marche_cellule_m: Double
        var marche_plafond_deg: Double
        var marche_sol_deg: Double
        var marche_vues_plafond_min: Int
        var tour_secteurs: Int
        var tour_elevation_seuil_deg: Double
        var tour_visee_max_deg: Double
        var tour_distance_min_m: Double
        var tour_distance_max_m: Double
        // passe « Siège modèle » (≥ 0.10.0) : trois tours de près autour d'un siège
        var siege_secteurs: Int
        var siege_secteurs_min: Int
        var siege_elevation_bas_deg: Double
        var siege_elevation_haut_deg: Double
        var siege_visee_max_deg: Double
        var siege_distance_min_m: Double
        var siege_distance_max_m: Double
    }

    /// Couverture 3D du lieu entier et passe « Compléter le lieu ».
    struct Modele: Codable {
        var voxel_m: Double
        var points_min: Int
        var distance_max_m: Double
        var profondeur_largeur_px: Int
        var points_toutes_les_s: Double
        var lidar_pas_px: Int
        var objectif_pct: Double
        var gain_min_voxels: Int
        var pas_min_m: Double
        var angle_min_deg: Double
        var afficher_nuage: Bool
        var taille_point_px: Double
        var carte_cellule_m: Double
        var cible_cellule_m: Double
        // confiance (app ≥ 0.6.0)
        var precision_cible_mm: Double
        var precision_px: Double
        var stereo_largeur_px: Double
        var detail_min: Double
        var luminance_min: Double
        var lidar_precision_mm: Double
        var lidar_portee_m: Double
        var lisse_alerte_pct: Double
        var reprise_rayon_m: Double
        var exporter_voxels: Bool
    }

    var mires: Mires
    var couverture: Couverture
    var declenchement: Declenchement
    var qualite: Qualite
    var passes: Passes
    var lidar: Lidar
    var reprise: Reprise
    var zones: Zones
    var accroches: Accroches
    var personnes: Personnes
    var volumes: Volumes
    var modele: Modele
    var niveaux: Niveaux
    var lieu_complexe: LieuComplexe
    var vigilance: Vigilance
    var pieces: Pieces
    var obstacles: Obstacles
    var apercu_direct: ApercuDirect

    /// Aperçu en direct sur un ordinateur (app ≥ 0.12.0), facultatif et désactivé par défaut.
    /// La capture complète reste sur l'iPhone ; seul un aperçu allégé part sur le réseau.
    /// Appairage et clé : QR code de l'application bureau (LivePairing). adresse : facultative,
    /// essayée avant celles du QR code (l'adresse saisie sur l'écran d'accueil passe en premier).
    struct ApercuDirect: Codable {
        var actif: Bool
        var adresse: String
        var port_defaut: Int
        var images_par_s: Double
        var largeur_image_px: Int
        var largeur_photo_px: Int
        var qualite_jpeg: Double
        var points_ar_max: Int
        var points_lidar_max: Int
        var voxels_toutes_les_s: Double
        var delai_max_s: Double
        var photos_en_attente_max: Int
    }

    /// Points de vigilance (app ≥ 0.9.0) : pièges de la photogrammétrie repérés pendant la capture,
    /// exigences renforcées, raccords entre zones, mires repérées, éclairage qui scintille.
    struct Vigilance: Codable {
        var actif: Bool
        var relief_vues_min: Int
        var relief_parallaxe_deg: Double
        var relief_precision_mm: Double
        var fin_voisins_max: Int
        var fin_linearite_max: Double
        var fin_points_min: Int
        var fin_vues_min: Int
        var fin_parallaxe_deg: Double
        var fin_mm_par_px_max: Double
        var repetition_seuil: Double
        var repetition_part_vues: Double
        var repetition_vues_min: Int
        var repetition_parallaxe_deg: Double
        var reflet_rapport: Double
        var reflet_luminance_rel_min: Double
        var reflet_vues_min: Int
        var reflet_parallaxe_deg: Double
        var poids_cible: Double
        var alerte_cubes_min: Int
        var raccord_photos_min: Int
        var raccord_cubes_min: Int
        var raccord_echantillon: Int
        var scintillement_pct: Double
        var scintillement_intervalle_s: Double
        var mires_detection: Bool
        var mires_formats_carre_m: [Double]
        var mires_distance_photo_par_carre: Double
        var mires_redetection_s: Double
        var derive_parcours_min_m: Double
        var derive_alerte_m: Double
    }

    /// Endroits cachés derrière un obstacle (app ≥ 0.17.0) : où passer pour les photographier.
    struct Obstacles: Codable {
        var actif: Bool
        var a_partir_de_photos: Int
        var carre_m: Double
        var hauteur_m: Double
        var vues_min: Int
        var cache_photos_min: Int
        var vue_distance_max_m: Double
        var cache_distance_max_m: Double
        var surface_min_m2: Double
        var zones_max: Int
        var comblement_m: Double
        var hauteur_oeil_m: Double
        var passage_rayon_m: Double
        var gradins_part_max: Double
        var photos_par_m2: Double
        var photos_min: Int
        var photos_max: Int
        var ecart_visee_min_deg: Double
        var pas_m: Double
        var angle_deg: Double
    }

    /// Pièces et passages (app ≥ 0.11.0) : portes et escaliers entre pièces, paliers des cages.
    struct Pieces: Codable {
        var passage_rayon_m: Double
        var passage_hauteur_max_m: Double
        var passage_angle_max_deg: Double
        var passage_photos_sens_min: Int
        var passage_fusion_m: Double
        var cage_palier_ecart_m: Double
        var cage_photos_palier_min: Int
    }

    /// Lieu complexe (arène, Zénith) : couverture par bloc et par niveau, passes du protocole (app ≥ 0.8.0).
    struct LieuComplexe: Codable {
        var secteurs: Int
        var noms_secteurs: [String]
        var zone_cubes_min: Int
        var coursive_hauteur_min_m: Double
        var coursive_surface_min_m2: Double
        var coursive_largeur_min_m: Double
        var niveaux_regroupement_m: Double
        var charpente_epaisseur_m: Double
        var charpente_au_dessus_coursive_m: Double
        var enveloppe_marge_m: Double
        var enveloppe_secteur_deg: Double
        var normales_points_min: Int
        var normales_planeite_max: Double
        var tours_ecart_max_m: Double
        var tours_tolerance_m: Double
        var tours_terrain_recul_m: Double
        var auto_gradins_hauteur_m: Double
        var auto_murs_tolerance_deg: Double
        var auto_portee_salle_max_m: Double
        var auto_hauteur_salle_max_m: Double
        var face_cos_min: Double
        var escalier_denivele_min_m: Double
        var long_des_rangs_cos_max: Double
        var charpente_visee_min_deg: Double
    }

    /// Lieux sur plusieurs hauteurs : escaliers, gradins, fosse, balcons (app ≥ 0.6.0).
    struct Niveaux: Codable {
        var saut_suivi_m: Double
        var pause_apres_saut_s: Double
        var raccord_vertical_m: Double
        var plafond_au_dessus_m: Double
    }

    static let overrideFileName = "capture_settings.json"

    /// Charge les réglages ; renvoie aussi la liste des sources utilisées.
    static func load() -> (CaptureSettings, [String]) {
        var sources: [String] = []
        var dict: [String: Any] = [:]
        if let url = Bundle.main.url(forResource: "capture_defaults", withExtension: "json"),
           let data = try? Data(contentsOf: url),
           let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
            dict = obj
            sources.append("capture_defaults.json")
        }
        let overrideURL = CaptureLibrary.documentsURL.appendingPathComponent(overrideFileName)
        if let data = try? Data(contentsOf: overrideURL),
           let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
            dict = deepMerge(dict, obj)
            sources.append(overrideFileName)
        }
        dict = stripComments(dict)
        do {
            let data = try JSONSerialization.data(withJSONObject: dict)
            return (try JSONDecoder().decode(CaptureSettings.self, from: data), sources)
        } catch {
            // Un fichier de surcharge invalide ne doit jamais bloquer le terrain.
            if let url = Bundle.main.url(forResource: "capture_defaults", withExtension: "json"),
               let data = try? Data(contentsOf: url),
               let s = try? JSONDecoder().decode(CaptureSettings.self, from: data) {
                return (s, ["capture_defaults.json", "\(overrideFileName) ignoré : \(error.localizedDescription)"])
            }
            fatalError("capture_defaults.json manquant ou invalide : \(error)")
        }
    }

    /// Écrit dans Documents un modèle de surcharge, s'il n'existe pas encore.
    static func writeOverrideTemplateIfMissing() {
        let url = CaptureLibrary.documentsURL.appendingPathComponent("capture_settings_exemple.json")
        guard !FileManager.default.fileExists(atPath: url.path) else { return }
        let sample = """
        {
          "_lisez_moi": "Renommer ce fichier en capture_settings.json pour l'activer. Seules les clés présentes remplacent les valeurs par défaut.",
          "couverture": { "bande_m": 1.5, "bande_mm_par_px_max": 2.0 },
          "mires": { "carre_m": 0.050 }
        }
        """
        try? sample.data(using: .utf8)?.write(to: url)
    }

    func asDictionary() -> [String: Any] {
        guard let data = try? JSONEncoder().encode(self),
              let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return [:] }
        return obj
    }
}

func deepMerge(_ base: [String: Any], _ over: [String: Any]) -> [String: Any] {
    var out = base
    for (k, v) in over {
        if let vd = v as? [String: Any], let bd = out[k] as? [String: Any] {
            out[k] = deepMerge(bd, vd)
        } else {
            out[k] = v
        }
    }
    return out
}

/// Retire les clés de commentaire (« _aide », « _lisez_moi »), à tous les niveaux.
func stripComments(_ d: [String: Any]) -> [String: Any] {
    var out: [String: Any] = [:]
    for (k, v) in d where !k.hasPrefix("_") {
        out[k] = (v as? [String: Any]).map(stripComments) ?? v
    }
    return out
}
