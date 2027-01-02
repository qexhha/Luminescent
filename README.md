<p align="center"><picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/orbit-logo-dark.svg">
  <img src="assets/orbit-logo-light.svg" width="360" alt="Orbit">
</picture></p>

Orbit réunit les apps du PC et du rig. Dedans : **Luminescent**, pour l'éclairage RGB du PC et l'écran LCD de la carte graphique Aorus, et **SpaceRace**, pour le simracing (rubans du rig, lumières de course, lanceur de session, dictée VoiceRace, RaceControl, synchro de rushs RushSync, télémétrie RaceTrace).

## Installation (une seule fois)

1. Installe **Python 3.11 ou plus récent** depuis python.org, en cochant « Add python.exe to PATH ».
2. Installe **OpenRGB** (version récente, pour la prise en charge de l'Aorus 5090).
3. Double-clique sur `installer.bat`.

## Écran LCD : nouveautés 1.2

- **Placement libre** : choisis le cadrage « Libre », puis glisse l'image sur l'aperçu et utilise la molette pour la taille. « Recentrer » remet tout au centre.
- **Texte** : écris un message (`|` pour aller à la ligne), choisis la police et le style, puis « Créer depuis le texte ».
- **Optimiser automatiquement** : réduit images et couleurs jusqu'à passer sous 600 Ko.
- **Animations Gigabyte** : Faith 1 à 3 et l'horloge Chibi, sans rien envoyer.
- **Statistiques du GPU** (1.3) : coche les valeurs, choisis l'intervalle de défilement, la couleur et la position, puis « Afficher les statistiques ». Orbit doit rester ouvert ou réduit près de l'horloge pour que les valeurs bougent. Les FPS ne sont pas disponibles : le pilote NVIDIA ne les fournit pas.

## Télécommande depuis le téléphone (1.5)

1. Bouton **Téléphone**, coche **Activer la télécommande**, puis **Autoriser dans le pare-feu Windows**.
2. Scanne le QR code avec le téléphone (même Wi-Fi que le PC), puis dans Chrome : menu, **Ajouter à l'écran d'accueil**.
3. Pour **rallumer** le PC : BIOS avec **ErP sur Disabled**, bouton **Préparer Windows pour le Wake-on-LAN**, puis une appli Wake-on-LAN sur le téléphone avec l'adresse MAC affichée.

### Onglet Son (1.6)
- **Musique** : titre, pochette, lecture/pause, précédent, suivant, barre de progression et coupure du son de la musique. Pour le titre et la pochette, relance `installer.bat` une fois (modules `winrt`).
- **Enceintes** : volume de la sortie Voicemeeter des Altec (trouvée automatiquement, sinon A1 ; modifiable dans l'onglet Téléphone). Voicemeeter doit être lancé.
- **Recherche** (loupe du lecteur) : un style en un appui (Jazz, Lo-fi, Chill…) ou une recherche libre de titre, d'artiste ou de playlist sur YouTube Music ; le résultat se lance dans le navigateur du PC, après mise en pause du titre en cours.
- **FR / EN** : sélecteur de langue en haut de la page.

### Onglet Écran (2.2)
À activer dans l'onglet **Téléphone** de l'appli : **Écran et contrôle à distance** (désactivé par défaut).
- **Aperçu** : pincer pour zoomer, glisser pour se déplacer, toucher pour cliquer, appui long pour un clic droit. « tout » montre l'écran entier.
- **Pavé tactile** : un doigt déplace la souris, deux doigts font défiler ; l'aperçu suit le curseur.
- **Clavier** : bouton Clavier, puis tape normalement ; barre de touches pour Ctrl, Alt, Win, flèches…
- **Plein écran** : bouton ⛶, téléphone à l'horizontale ; le bouton souris bascule l'aperçu en pavé tactile.

### Depuis l'extérieur (2.0)
La télécommande ne répond qu'au réseau local. Pour l'utiliser dehors, installe **Tailscale** (gratuit) sur le PC et sur le téléphone, avec le même compte : ouvre alors la télécommande avec l'adresse Tailscale du PC (100.x.y.z). Rien n'est ouvert sur la box. N'ouvre jamais le port de la télécommande sur la box.

## Mises à jour

**Depuis la 1.6.1, il suffit de télécharger le zip** (`orbit_vx.y.z.zip`, ou l'ancien nom `luminescent-x.y.z.zip`) envoyé par Claude. Orbit repère le fichier dans tes Téléchargements et te propose de l'installer. Après un clic sur **Oui**, il :
1. sauvegarde la version actuelle dans `.backup/<version>` ;
2. installe les nouveaux fichiers et, si `requirements.txt` a changé, les modules Python ;
3. fait le commit et le push sur GitHub (avec Git, ou celui de GitHub Desktop) ;
4. redémarre.

Si le push échoue (identifiants Git), le commit est prêt : un clic sur **Push** dans GitHub Desktop suffit. Le bouton **Mettre à jour** relance la recherche du zip ; avec un dépôt GitHub indiqué dans Réglages, il vérifie aussi le dépôt.

Pour revenir à une version précédente : copie les fichiers depuis `.backup/<version>`, ou restaure-les depuis l'historique GitHub.

## Lancement

Double-clique sur `lancer.bat`, ou lance `creer_raccourci.bat` une fois pour avoir un raccourci sur le Bureau, avec l'icône. L'appli démarre OpenRGB en arrière-plan avec son serveur, puis s'y connecte. Si OpenRGB n'est pas dans `C:\Program Files\OpenRGB\`, indique son emplacement dans **Réglages**.

Si la connexion échoue : ouvre OpenRGB, onglet **SDK Server**, clique sur **Start Server**, puis sur **Réessayer la connexion**.

## Trois onglets

- **Orbit** (Ctrl+0) : le hub. Ton nom au centre d'un ciel étoilé, tes apps qui gravitent autour. Un clic ouvre une app ; **+ Ajouter une app** (nom + programme, raccourci ou lien) en ajoute une, clic droit la retire. La phrase sous le nom (« Your apps, in orbit ») se change d'un clic dessus. Un clic sur Luminescent ou SpaceRace fait arriver sur sa planète, un clic sur Orbit fait reculer jusqu'à la vue d'ensemble, et le ciel d'Orbit reste en fond de ces deux apps (anneaux, petites apps en orbite, étoile filante). L'état de la connexion OpenRGB est dans Réglages.
- **Luminescent** (ouvert par défaut, thème nuit, Ctrl+1) : l'éclairage du PC et l'écran LCD de la carte graphique, rien d'autre. Jusqu'à la 2.15.0, c'était le nom de toute l'appli : le fichier `luminescent.py` et le dossier de données `%APPDATA%\Luminescent` le gardent, pour que tes réglages, tes séances et tes raccourcis continuent de marcher.
- **SpaceRace** (thème noir et violet, Ctrl+2) : tout le simracing.
  - **Session** : « Tout lancer » démarre dans l'ordre le casque sans fil (Virtual Desktop Streamer), VNM SimCenter (pour le retour de force), GoFast, VoiceRace, puis Le Mans Ultimate par Steam. Chaque logiciel se coche, se déplace, se règle (⚙) ; OpenKneeboard, Voicemeeter, OBS et SimHub sont proposés, et tu peux ajouter un programme de ton choix. Les logiciels sont trouvés tout seuls ; sinon, ⚙ puis **Parcourir…**. Pour le mode VR / OpenXR, règle les options de lancement du jeu dans Steam : elles sont reprises telles quelles. Ce sont de simples lancements : rien n'est lu ni modifié dans le jeu.
  - **Rubans du rig** et **Lumières de course** : comme avant.
  - **VoiceRace** : dictée vocale FR/EN vers un texte anglais, copié dans le presse-papiers (tu colles toi-même dans le chat). Installation et outils depuis la page ; l'installeur est dans `assets/voicerace/`. Option (désactivée par défaut) : « Outils » puis 7 fait taper le texte dans le chat du jeu à ta place, tu valides avec Entrée ; ce sont des touches simulées, à tester hors ligne et à éviter en course en ligne tant que Studio 397 ne l'a pas confirmé. Commence ta phrase par « ok ingé » pour la poser à l'ingénieur de RaceTrace (voix naturelle à installer depuis le bouton « L'ingé » de RaceTrace : Pocket TTS de Kyutai, modèle CC BY 4.0, ou Supertonic 3 de Supertone, modèle OpenRAIL-M ; dans `%LOCALAPPDATA%\OrbitVoix`, à supprimer pour la retirer) : il répond à voix haute, rien ne va dans le chat (`"engineer": false` dans `config.json` pour couper).
  - **RaceControl** : le site officiel dans l'appli (zoom, adresse, plein espace, fenêtre séparée).
  - **RushSync** : dépose les rushs d'une même séance (casque, téléphone, webcam…), clique **Analyser** (compare les premières secondes de leur son pour trouver un repère commun, un clap par exemple), choisis un dossier de sortie puis **Exporter synchronisé** : une copie de chaque rush est écrite, recoupée en tête pour que le repère tombe au même instant partout, prête à être montée. Les fichiers d'origine ne sont jamais touchés. Demande ffmpeg (détecté tout seul, ou `winget install Gyan.FFmpeg` une fois si besoin, bouton pour copier la commande).
  - **RaceTrace** : télémétrie et analyse de conduite pour Le Mans Ultimate. Laisse Orbit ouvert (même réduit), roule quelques tours, puis ouvre la page : où tu perds du temps, tes fautes et leur cause, tes lignes, tes progrès, et les chronos des autres pilotes. Clique sur le nom du circuit, en haut à gauche, pour changer de séance, importer des fichiers et régler les options. Demande « Enable Plugins » dans Settings > Gameplay du jeu. Lecture seule : rien n'est écrit dans le jeu. L'onglet **Réglages** reconnaît le setup de chaque tour (lu dans `UserData\player` du jeu) et propose un changement à la fois. « Effets animés », dans ces réglages, coupe toutes les animations. Les séances sont dans `%APPDATA%\Luminescent\racetrace` ; supprimer ce dossier efface tout l'historique.
- Le nom de l'onglet SpaceRace se change dans `config.json` (clé `sim_tab_name`). Les apps ajoutées à Orbit sont dans la clé `orbit_apps`, la phrase d'accroche dans `orbit_tagline`.
- F5 et Ctrl+P (redétecter, profils) ne fonctionnent que sur l'onglet Luminescent.

## Ce que fait l'appli

- **Tout l'éclairage** : un effet synchronisé (couleur fixe, respiration, arc-en-ciel, vague, fondu, comète) sur les appareils cochés, avec un aperçu en direct.
- **Une page par appareil** : tous les modes matériels proposés par l'appareil, avec vitesse, luminosité, sens et couleurs selon ce que le mode accepte, plus l'enregistrement dans l'appareil.
- **Zones et prises** : nombre de LEDs de chaque prise ARGB, avec un assistant **Détecter…** qui fait clignoter la prise et aide à compter les LEDs. Les tailles sont mémorisées et réappliquées à chaque lancement.
- **Surveillance du matériel** : la liste se met à jour toute seule si un contrôleur apparaît ou disparaît.
- **Profils** : enregistrer l'état complet et l'appliquer au lancement.
- **Copier le code couleur** : pour reporter la même couleur dans le Web Driver du clavier Attack Shark (qmk.top) et dans le menu de l'écran LG, que Luminescent ne peut pas piloter.

## Onglet « Écran LCD »

Luminescent pilote l'écran de la carte graphique **directement**, sans AorusLcd ni GCC.

1. **Choisir une image** : l'aperçu s'affiche au format exact de l'écran (320 × 170). Règle le cadrage, la position et la rotation.
2. **Vérifier l'écran** : une simple requête d'état, sans rien écrire. L'envoi n'est possible qu'après une vérification réussie.
3. **Envoyer sur l'écran** : environ 30 à 50 secondes. Ne ferme pas l'appli pendant l'envoi. Coche « Mémoriser dans l'écran » pour garder l'image après un redémarrage.
4. **Réafficher mon image** : au démarrage du PC, l'écran peut alterner ton image et l'horloge d'origine. Ce bouton repasse sur l'image seule, sans la renvoyer.
5. **Animation d'origine** : revient à l'animation Gigabyte.

Les **GIF animés** sont envoyés avec la fonction GIF du module de protocole. L'écran impose un délai unique entre images, plafonné à 255 ms : un GIF très lent sera joué plus vite. Les GIF de plus de 2 Mo compressés sont refusés, car un GIF trop lourd peut figer l'écran. Commence par un petit GIF.

Ce qui est envoyé à l'écran vient du module de protocole open source de c-drew (licence MIT), dans la version testée par d'autres utilisateurs, avec les effacements de 4 Ko qui évitent le blocage sur « Loading ». La séquence d'envoi reprend celle testée sur une RTX 5080 Master ICE. Luminescent n'écrit qu'à l'adresse de l'écran (0x61) et jamais au contrôleur RGB.

En cas de souci, clique sur **Copier le diagnostic** et envoie le résultat.

## À savoir

- Une prise ARGB ne signale pas électriquement ce qui y est branché : seul l'assistant visuel permet de le savoir.
- Les **effets animés** ne tournent que tant que l'appli est ouverte. Pour un éclairage qui reste sans logiciel, applique un **mode matériel** et clique sur **Enregistrer dans l'appareil**.
- **GPU et écran LCD** : ils partagent le même bus interne. Le GPU est exclu des effets animés par défaut, et Luminescent met tout en pause pendant chaque envoi vers l'écran.
- La prise en charge de la version Master **ICE** dans OpenRGB n'a pas été testée par ses développeurs : certaines zones LED du GPU peuvent manquer.
