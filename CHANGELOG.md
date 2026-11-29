# Historique des versions

## 1.4.0
- **Nouvelle interface**, inspirée des applis de simracing : fond quasi noir avec lueurs d'ambiance et particules scintillantes, **halo lumineux qui suit le curseur**, cartes translucides dont le liseré s'illumine au survol avec un halo sous la souris, pastilles d'icônes, titres en couleur, survols colorés sur les boutons, la navigation et les cases.
- **Tableau de bord** en haut de « Tout l'éclairage » : matériel, effet en cours, état de l'écran LCD.
- **Carte graphique** : une seule couleur pour toute la carte (OpenRGB n'applique qu'une couleur sur la RTX 5090 Master ICE), au lieu de cinq zones dont une seule fonctionnait.
- Icônes dans la navigation.
- Nouvelle option : halo du curseur (Réglages).
- Performances : le halo ne redessine que la zone autour du curseur et ne tourne que fenêtre active ; le fond animé reste en pause fenêtre réduite ou cachée.

## 1.3.3
- **Couleurs par zone** (GPU, carte mère) : appliquées en direct, quel que soit le mode actif. « Couleur rapide » met aussi les zones à jour.
- **Effets animés sans scintillement** : respiration, arc-en-ciel, vague… utilisent les modes intégrés du matériel quand ils existent. L'animation image par image n'est plus utilisée que pour les appareils qui n'ont pas l'effet, et elle est ralentie sur les gros contrôleurs (plus de 60 LEDs).
- **Dernier éclairage mémorisé** automatiquement et restauré au lancement, même sans profil de démarrage.
- **Profils** : une couleur unie se restaure correctement même si le nombre de LEDs a changé.
- **Arrêt de Windows** : toutes les LEDs sont éteintes, puis plus aucune écriture n'est envoyée.
- **Écran LCD** : « Masquer », « Réafficher » et les animations sont utilisables sans vérification préalable (chaque action vérifie l'écran elle-même).

## 1.3.2
- Correction du clignotement des LEDs introduit en 1.3.1 : la surveillance du matériel ne réapplique plus le profil à chaque variation signalée par OpenRGB. Seul un appareil réellement nouveau reçoit son réglage, une seule fois.
- Fenêtre cachée, la surveillance s'arrête après les 3 premières minutes.
- Le profil de démarrage n'est jamais réappliqué deux fois en moins d'une minute.
- Le journal détaille chaque changement signalé par OpenRGB.

## 1.3.1
- **Démarrage fiable** : Luminescent attend le service OpenRGB aussi longtemps que nécessaire (au lieu d'abandonner après 25 s), puis attend que la détection du matériel soit terminée avant d'appliquer le profil de démarrage. Un appareil détecté plus tard reçoit aussi le profil.
- **Écran LCD au démarrage** : nouvel essai toutes les 10 s si le pilote NVIDIA n'est pas encore prêt.
- **LEDs éteintes à l'arrêt du PC et en veille**, puis remises en place au réveil (option dans les Réglages).
- **Journal** des démarrages et des erreurs (Réglages, « Ouvrir le journal »).

## 1.3.0
- **Statistiques du GPU sur l'écran LCD** : température, fréquences, utilisation, ventilateurs, mémoire, TGP, en défilement, avec couleur et position réglables. Valeurs lues via NVML et envoyées une fois par seconde, en arrière-plan.
- Les statistiques sont remises automatiquement après chaque envoi de média.
- Au lancement, l'écran peut réafficher le dernier média et les statistiques (l'écran revient sinon à son animation d'origine après une coupure).
- L'envoi d'un média et le flux de statistiques ne se croisent jamais sur le bus.

## 1.2.0
- **Écran LCD** : placement libre du média (glisser sur l'aperçu, molette pour la taille, couleur de fond), texte (uni, dégradé ou dégradé animé), optimisation automatique sous une taille sûre, animations Gigabyte (Faith 1 à 3, horloge Chibi).
- **Couleurs** : nouveau sélecteur intégré (teinte, luminosité, code HEX, nuancier, couleurs récentes) ; sur chaque appareil, pastilles de mode et « Couleur rapide » appliquée en direct.
- **Interface** : verre plus transparent par défaut, fond « aurore » animé, liseré lumineux, boutons, champs et cases redessinés.
- **Performances** : animations suspendues quand la fenêtre est réduite, cachée ou inactive ; matériel sondé toutes les 15 s au lieu de 5 ; fermeture dans la zone de notification ; lancement automatique réduit avec Windows.
- Le diagnostic de l'écran inclut le code des fonctions de statistiques, pour la prochaine version.

## 1.1.1
- La barre d'état est intégrée au verre, avec une poignée pour redimensionner.
- Noms d'appareils raccourcis dans la navigation, sans barre de défilement horizontale.
- Nouveau réglage « Opacité du fond », avec aperçu en direct.
- Correction du raccourci créé sur le Bureau.

## 1.1.0
- Lumière devient **Luminescent** : nouveau logo, nouvelle icône.
- Interface en verre sombre translucide (flou Windows), barre de titre intégrée, couleurs turquoise, pervenche et lavande.
- Réglages et profils de Lumière repris automatiquement.

## 1.0.0
- Éclairage : effets synchronisés, modes matériels par appareil, zones ARGB avec assistant de détection, profils.
- Écran LCD Aorus : envoi natif des images fixes et des GIF (effacements de 4 Ko).
- Mises à jour depuis GitHub en un clic.
