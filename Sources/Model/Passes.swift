import Foundation

/// Surfaces, avec les mêmes clés que l'add-on Blender et ledcap-build.
enum SurfaceKey: String, Codable, CaseIterable {
    case sol, plafond, mur_gauche, mur_droit, mur_fond, mur_entree, autre

    var label: String {
        switch self {
        case .sol: return "Sol"
        case .plafond: return "Plafond"
        case .mur_gauche: return "Mur gauche"
        case .mur_droit: return "Mur droit"
        case .mur_fond: return "Mur LED"
        case .mur_entree: return "Mur d'entrée"
        case .autre: return "Autre"
        }
    }

    /// Surfaces dont une bande est prolongée par l'add-on.
    static let bandSurfaces: [SurfaceKey] = [.sol, .plafond, .mur_gauche, .mur_droit, .mur_fond]
}

/// Les passes du protocole, dans l'ordre.
enum CapturePass: String, Codable, CaseIterable, Identifiable {
    case preparation, echelle, maitresse, bandes, liaison, entree, marche, tour, completer, accroches

    var id: String { rawValue }

    var title: String {
        switch self {
        case .preparation: return "Préparation"
        case .echelle: return "Échelle"
        case .maitresse: return "Photo maîtresse"
        case .bandes: return "Bandes à prolonger"
        case .liaison: return "Liaison"
        case .entree: return "Mur d'entrée"
        case .marche: return "Marche dans la salle"
        case .tour: return "Tour d'objet"
        case .completer: return "Compléter le lieu"
        case .accroches: return "Accroches, IPN et cotes"
        }
    }

    var short: String {
        switch self {
        case .preparation: return "Prépa"
        case .echelle: return "Échelle"
        case .maitresse: return "Maîtresse"
        case .bandes: return "Bandes"
        case .liaison: return "Liaison"
        case .entree: return "Entrée"
        case .marche: return "Marche"
        case .tour: return "Tour"
        case .completer: return "Compléter"
        case .accroches: return "Accroches"
        }
    }

    var instruction: String {
        switch self {
        case .preparation:
            return "Balayez lentement le sol et les murs pour que l'app les détecte. Si vous savez déjà où ira le mur LED, touchez ce mur (facultatif : sinon il se choisit après coup). Posez les mires au sol, loin des murs candidats. Verrouillez l'exposition."
        case .echelle:
            return "Au-dessus de chaque mire, à environ 1,3 m : une photo de face, deux penchées, trois en tournant autour."
        case .maitresse:
            return "Au sweet spot, à hauteur d'œil, téléphone à l'horizontale, face au mur LED (ou à chaque mur candidat). Tout le mur et ses jonctions dans le cadre. Déclenchez quand le niveau est vert. Facultatif pour un scan destiné à Depence seul."
        case .bandes:
            return "Photographiez de face les zones sombres le long du mur LED : sol, plafond, murs latéraux, puis le mur LED. Le déclenchement est automatique quand l'angle et la distance sont bons."
        case .liaison:
            return "Marchez lentement du sweet spot vers le mur LED en regardant tout autour. L'app déclenche tous les 50 cm. Visez les zones sombres."
        case .entree:
            return "Retournez-vous au milieu de la salle et photographiez le mur opposé au LED."
        case .marche:
            return "Parcourez toute la salle lentement : allées, rangées de gradins, devant et sur la scène. Déplacez-vous de côté (en crabe), face à ce que vous photographiez : c'est ce déplacement latéral qui donne le relief. Alternez la visée : à hauteur d'yeux, vers le sol (marches, sièges) et vers le plafond (ponts, IPN, enceintes). L'app déclenche seule ; la carte du bas montre les endroits déjà parcourus."
        case .tour:
            return "Touchez l'objet à modéliser (poteau, régie, nez de scène, bout de gradin, pied de pont). Faites-en le tour en le gardant au centre : un tour à sa hauteur, un tour plus haut en regardant vers le bas. Chaque secteur se remplit en vert. Touchez un autre objet pour passer au suivant."
        case .completer:
            return "À faire en dernier, et à refaire autant de fois qu'il le faut. Les points colorés montrent ce qui est déjà modélisé : vert = modélisé, orange = à compléter (vu sous un seul angle ou de trop loin), violet = caché derrière un objet, sombre = jamais photographié. Suivez la flèche vers la zone à compléter, déplacez-vous de côté face à elle : l'app déclenche seule, seulement quand la photo apporte quelque chose. Continuez jusqu'à ce que « Lieu modélisé » atteigne l'objectif."
        case .accroches:
            return "Visez un point d'accroche (ou une extrémité d'IPN) avec la croix et déclenchez. Déplacez-vous d'au moins 1 m sur le côté, visez le même point et déclenchez encore. Validez quand l'écart est vert. Cotes au télémètre : choisissez Distance, Hauteur, Giron ou Contremarche, visez de la même façon ce que vous avez mesuré, et tapez la valeur lue ; le traitement la compare au modèle et l'impose aux gradins."
        }
    }

    /// Rôle écrit dans capture.json (vocabulaire de ledcap-build).
    var role: String {
        switch self {
        case .maitresse: return "hero"
        case .bandes: return "band"
        default: return "link"
        }
    }

    var allowsAuto: Bool { self == .bandes || self == .liaison || self == .entree || self == .marche || self == .tour || self == .completer }
    var takesPhotos: Bool { self != .preparation }
}
