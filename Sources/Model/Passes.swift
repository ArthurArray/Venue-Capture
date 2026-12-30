import Foundation

/// Surfaces, avec les mêmes clés que l'add-on Blender et vcap.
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
    // lieu complexe (arène, Zénith…), app ≥ 0.8.0
    case tours, escaliers, charpente
    /// Siège modèle (≥ 0.10.0) : un siège photographié de très près, dupliqué sur toutes les places.
    case siege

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
        case .tours: return "Tours par niveau"
        case .escaliers: return "Escaliers de dégagement"
        case .charpente: return "Charpente et accroches"
        case .siege: return "Siège modèle"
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
        case .tours: return "Tours"
        case .escaliers: return "Escaliers"
        case .charpente: return "Charpente"
        case .siege: return "Siège"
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
            return "À faire en dernier, et à refaire autant de fois qu'il le faut. Les points colorés montrent ce qui est déjà modélisé : vert = modélisé, orange = à compléter (vu sous un seul angle ou de trop loin), jaune = point difficile (relief, élément fin, motif répété, reflet) qui demande plus de vues, violet = caché derrière un objet, sombre = jamais photographié. Suivez la flèche vers la zone à compléter, déplacez-vous de côté face à elle : l'app déclenche seule, seulement quand la photo apporte quelque chose. La flèche conduit aussi derrière les objets qui cachaient un endroit (écran, scène, bout de gradin) ; si on ne peut pas y passer, touchez « Accès impossible ». Continuez jusqu'à ce que « Lieu modélisé » atteigne l'objectif."
        case .accroches:
            return "Visez un point d'accroche (ou une extrémité d'IPN) avec la croix et déclenchez. Déplacez-vous d'au moins 1 m sur le côté, visez le même point et déclenchez encore. Validez quand l'écart est vert. Cotes au télémètre : choisissez Distance, Hauteur, Giron ou Contremarche, visez de la même façon ce que vous avez mesuré, et tapez la valeur lue ; le traitement la compare au modèle et l'impose aux gradins."
        case .tours:
            return "Un tour complet du lieu par niveau, en crabe (pas de côté), téléphone tourné vers les tribunes. Tour 1 sur le terrain, à 4 m ou plus du pied des tribunes : on voit le terrain, les premiers rangs et le haut des tribunes. Tour 2 au bas des gradins (bord du terrain ou de la fosse) : premiers rangs, garde-corps, pied des tribunes. Puis un tour depuis chaque coursive plus haute : on voit les gradins d'en dessous, d'au-dessus et ceux d'en face. La liste indique combien de tours faire selon la hauteur des tribunes : s'il en propose un de plus, faites-le depuis un rang ou un palier à la hauteur indiquée. L'app déclenche seule ; chaque bloc se remplit en vert, tour par tour. Commencez et terminez chaque tour devant une mire : l'iPhone la reconnaît et mesure la dérive du suivi."
        case .escaliers:
            return "Montez chaque escalier de dégagement (entre deux blocs, vomitoire) lentement, en vous arrêtant tous les 2 ou 3 rangs : tournez-vous et visez le long des rangs, à gauche puis à droite. L'app photographie à chaque changement de hauteur de 30 cm. Redescendez par l'escalier suivant. Un bloc est fait quand on y est monté d'au moins 2 m."
        case .siege:
            return "Choisissez UN siège représentatif, en bout de rang si possible (on en fait le tour), dans sa position habituelle (abattant relevé s'il se relève seul), et touchez-le. Il sera dupliqué sur toutes les places : soignez-le. Trois tours de près (moins de 1,8 m), le siège au centre : accroupi à hauteur d'assise, debout, puis bras levé en vue plongeante (dessus du dossier, fond de l'assise). Du rang de devant et du rang de derrière, puis depuis l'allée. Chaque tour est fait quand la moitié des secteurs est verte. Ajoutez une cote « Entraxe » dans la passe Accroches et cotes (10 places ou plus)."
        case .charpente:
            return "Depuis la coursive la plus haute (pendant ou après son tour), visez la charpente, les poutres, les ponts et les accroches au-dessus de chaque bloc et du terrain. Un pas de côté d'1 m entre deux photos. Faites tout le tour. Visez aussi les points d'accroche dans la passe Accroches pour les avoir nommés."
        }
    }

    /// Consigne adaptée au type de lieu (lieu complexe : mires et cotes par bloc).
    func instruction(for kind: VenueKind) -> String {
        guard kind == .complexe else { return instruction }
        switch self {
        case .preparation:
            return "Balayez lentement le terrain et le bas des tribunes. Mires : 6 A3 sur le terrain (4 coins à 2 m des lignes, 2 au milieu des touches) et 2 A4 sur les coursives (une par niveau). Placez-vous au centre du terrain et touchez « Centre ici » : les blocs sont numérotés à partir de votre visée, dans le sens des aiguilles d'une montre. Verrouillez l'exposition."
        case .echelle:
            return "Au-dessus de chaque mire, à environ 1,3 m : une photo de face, deux penchées, trois en tournant autour. Les A4 des coursives se photographient à moins de 2 m."
        case .accroches:
            return "Visez un point d'accroche (ou une extrémité d'IPN) depuis deux endroits écartés d'au moins 1 m. Cotes au télémètre, par bloc : un giron, une contremarche, la hauteur du 1er rang, et la hauteur de la coursive ; sur le terrain, 2 grandes distances (longueur et largeur). Le nom de chaque cote reprend le bloc visé ; le traitement l'impose aux gradins de ce bloc."
        default:
            return instruction
        }
    }

    /// Rôle écrit dans capture.json (vocabulaire de vcap).
    var role: String {
        switch self {
        case .maitresse: return "hero"
        case .bandes: return "band"
        default: return "link"
        }
    }

    var allowsAuto: Bool {
        [.bandes, .liaison, .entree, .marche, .tour, .completer, .tours, .escaliers, .charpente, .siege].contains(self)
    }
    var takesPhotos: Bool { self != .preparation }
    /// Passes du protocole « lieu complexe » qui se déclenchent comme la marche (pas de côté).
    var isComplexWalk: Bool { [.tours, .escaliers, .charpente].contains(self) }
    /// Passes où l'on tourne autour d'un objet touché (secteurs par tour).
    var isOrbit: Bool { self == .tour || self == .siege }

    /// Passes proposées, dans l'ordre, selon le type de lieu.
    static func passes(for kind: VenueKind) -> [CapturePass] {
        switch kind {
        case .salle:
            return [.preparation, .echelle, .maitresse, .bandes, .liaison, .entree, .marche, .tour, .siege, .completer, .accroches]
        case .complexe:
            // mur LED facultatif : photo maîtresse et bandes restent disponibles, en fin de liste
            return [.preparation, .echelle, .tours, .escaliers, .charpente, .siege, .tour, .completer,
                    .accroches, .maitresse, .bandes]
        }
    }
}

/// Type de lieu, choisi à la création de la capture (app ≥ 0.8.0).
enum VenueKind: String, Codable, CaseIterable, Identifiable {
    /// Salle « boîte » : sol, plafond, 4 murs (salle de concert, studio, salle polyvalente).
    case salle
    /// Arène, Zénith, palais des sports : gradins, plusieurs niveaux, coursives, plus de 4 murs,
    /// murs en arc de cercle, gradin en éventail. La couverture se lit par bloc et par niveau.
    case complexe

    var id: String { rawValue }

    var label: String {
        switch self {
        case .salle: return "Salle (4 murs)"
        case .complexe: return "Arène, Zénith, lieu complexe"
        }
    }

    var detail: String {
        switch self {
        case .salle: return "Sol, plafond et 4 murs, éventuellement une scène et un petit gradin."
        case .complexe: return "Tribunes, plusieurs niveaux, coursives, charpente, murs multiples ou courbes. Protocole par bloc."
        }
    }
}
