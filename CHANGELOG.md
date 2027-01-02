# Historique des versions

## 2.18.1
- Le bouton « L'ingé » est aussi là avant ta première séance : il manquait sur la page de départ de RaceTrace, donc impossible d'installer ou de choisir la voix.
- Les voix sont présentées en liste, avec « Choisir et écouter » sur chacune.

## 2.18.0
- **Une vraie voix pour l'ingé.** Dans RaceTrace, bouton « L'ingé » puis « Installer » : une voix française naturelle remplace celle de Windows (environ 1 Go, une seule fois, sans compte).
  - **Estelle**, de Kyutai, un laboratoire parisien : la voix française la plus naturelle du catalogue. **Homme 1 à 5**, d'un autre moteur, à écouter et à choisir dans la liste. « Écouter » pour comparer. La voix de Windows reste disponible.
  - Tout est calculé sur ton PC, par le processeur : la carte graphique reste au jeu, et rien ne part sur Internet.
  - La voix se charge quand le jeu s'ouvre, pour que la première réponse n'attende pas, et rend la mémoire 10 minutes après. Elle tourne dans son propre programme, limité à une partie des cœurs.
  - En cas de panne, la réponse est dite par la voix de Windows.
  - Sert aussi au résumé après chaque tour, si tu l'as activé.
- Les temps et les nombres sont dits en toutes lettres (« une minute cinquante virgule quatre »), plus naturels avec toutes les voix.
- **Vérifié** : 121 tests automatiques, avec le vrai programme de voix mais de faux moteurs. **Pas encore** : le son réel, le délai de réponse pendant une course, l'installation sous Windows.

## 2.17.0
- **Entrer dans une app, c'est arriver sur sa planète.** Un clic sur Luminescent ou SpaceRace : on fonce vers la planète entre les étoiles, son disque grandit et la page apparaît à sa surface jusqu'à remplir l'écran (environ 1 s, avec un long freinage).
- **Revenir à Orbit, c'est l'inverse** : la page redevient la planète, on recule, et elle reprend sa place exacte parmi les autres.
- L'effet marche maintenant **partout** : onglets du haut, planètes, Ctrl+0, Ctrl+1 et Ctrl+2, et même quand SpaceRace s'ouvre sur RaceTrace ou RaceControl. Avant, le zoom n'existait que sur les planètes ; les onglets n'avaient qu'un fondu très court, et rien du tout devant une page web.
- Un clic pendant le mouvement le termine tout de suite. Réglages > Apparence > « Transition douce entre les apps » le coupe.
- Les pages sont photographiées avant le départ et l'horloge ne démarre qu'à la première image : un PC occupé retarde l'effet, il ne l'avale plus.
- Après l'ouverture d'une page web intégrée, le flou du fond et la détection du verrouillage de Windows sont redemandés (Qt refait la fenêtre à ce moment-là).
- L'ancien zoom est retiré.
- **Vérifié** : 104 tests automatiques, et chaque image de l'effet dessinée par le vrai code puis regardée dans un navigateur. **Pas encore** : la fluidité sous Windows.

## 2.16.0
- **L'appli s'appelle Orbit**, avec son propre logo : le « O » du lettrage, traversé par une orbite et son satellite. Fenêtre, barre des tâches, icône près de l'horloge, messages, télécommande du téléphone, raccourcis.
- **Luminescent devient l'app des LEDs**, à l'intérieur d'Orbit : elle garde son nom et son « L ».
- Tes raccourcis « Luminescent » (Bureau, menu Démarrer, démarrage avec Windows) deviennent « Orbit » tout seuls au premier lancement, seulement s'ils lancent cette appli.
- Rien à refaire : réglages, profils, séances et règle du pare-feu restent en place. Le dossier `%APPDATA%\Luminescent` et le fichier `luminescent.py` gardent leur nom pour ça.
- Les mises à jour sont reconnues sous les deux noms (`orbit-….zip` et `luminescent-….zip`).
- **Corrigé : RaceTrace s'affichait deux fois**, l'une sous l'autre, à la première ouverture. RaceControl pouvait avoir le même défaut.
- Corrigé : les appareils de type « Lumière » s'appelaient « Luminescent » dans la liste, reste d'un ancien changement de nom.
- **Vérifié** : 86 tests automatiques, dont un qui reproduit la double page sur la 2.15.0. **Pas encore** : Windows, donc le renommage des raccourcis et l'icône dans la barre des tâches.

## 2.15.0
- **L'ingé : pose tes questions à voix haute.** Même bouton que la dictée : si ta phrase commence par « ok ingé », elle part à RaceTrace au lieu du chat, et la réponse est dite à voix haute.
  - Exemples : « débrief », « je perds où ? », « virage 8 », « mon dernier tour », « je change quoi ? », « mes pneus », « il me reste combien de tours ? », « je suis combien ? », « j'ai des dégâts ? », « stop », « répète ».
  - En piste les réponses sont plus courtes. Une question à l'ingé n'est jamais copiée ni tapée dans le chat. Si la demande n'est pas comprise, il répète ce qu'il a entendu.
  - Tout se passe sur ton PC, sans IA en ligne. Bouton « L'ingé » dans RaceTrace pour écrire la question ; réglage « L'ingé répond à voix haute ».
- **RaceTrace reconnaît ton réglage (setup)** à la fin de chaque tour, par son nom, avec ce que tu as changé depuis le fichier enregistré. Nouvel onglet **Réglages** :
  - **Prochain essai** : un seul changement à la fois, d'un cran, à partir de ta valeur actuelle, avec la mesure qui le justifie. Si le défaut disparaît dans tes tours rapides, il te dit de ne pas toucher à la voiture.
  - **Tes réglages au chrono** : tous tes tours sur ce circuit avec cette voiture, rangés par réglage.
  - **Ce que tes changements ont donné** : mieux, pareil ou moins bien, avec la marge d'erreur. Un changement qui t'a ralenti n'est plus proposé en premier.
  - Remplace la carte « Pistes de réglage » de la page Voiture.
- **VoiceRace 1.3.0**, mis à jour tout seul par Orbit (un seul fichier remplacé, l'ancien gardé en `dictee.py.bak`, tes réglages ne bougent pas). S'il tournait déjà, un bouton propose de le redémarrer. La dictée du chat fait le même travail qu'avant.
- Les fichiers du jeu sont seulement lus. L'analyse de conduite donne exactement les mêmes résultats qu'en 2.14.0.
- **Vérifié** : 79 tests automatiques, et la page dans un navigateur. **Pas encore** : LMU réel, ta voix avec le vrai modèle, la voix de Windows et la fenêtre d'Orbit, absents de l'environnement de développement.

## 2.14.0
- **RaceTrace change de visage.** L'analyse et les chiffres sont les mêmes ; tout l'affichage est refait, animé et éclairé par tes données.
  - **Bilan** : le circuit en relief, de nuit. Plus la lumière est haute dans un virage, plus tu y perds de temps. Ton meilleur tour et ta référence s'y courent après, avec l'écart en direct. Survole une priorité : la caméra va voir le virage.
  - **Virages** : la caméra vole d'un virage à l'autre et tes deux lignes se dessinent.
  - **Comparer** : les courbes se tracent comme un tour qui défile, le zoom est fluide. « Rejouer » suit les deux voitures, avec un tableau de bord (diodes de régime, pédales, volant, rapport, écart).
  - **Glisses et fautes** : chaque faute se rejoue au ralenti, vue de dessus : angle de la voiture, traces de pneus, fumée, pédales, et ta référence en transparence.
  - **Voiture** : pneus et freins colorés par leur température sur la voiture, curseur sous-virage/survirage, et ton meilleur tour rejoué dans le cercle d'adhérence.
  - **Style** : profil en étoile. **Pilotes** : barres d'écart.
- **Toujours léger** : pendant que tu roules, quand la page est cachée ou quand une animation sort de l'écran, plus rien n'est calculé. Réglage « Effets animés » pour tout couper (volet des séances) ; il suit au départ le réglage d'animations de Windows.
- Si la 3D n'est pas disponible, le Bilan revient tout seul à la carte 2D.
- Corrigé : le bouton « Tout voir » cachait le nom du virage 1 sur les cartes ; « −0,00 s » s'affiche « ±0,00 s ».
- L'enregistreur, l'analyse et les autres pages d'Orbit sont identiques à la 2.13.0, octet pour octet. Vérifié en simulation dans un navigateur ; pas encore sur ton PC ni dans la fenêtre d'Orbit.

## 2.13.0
- **Nouvelle page SpaceRace « RaceTrace » : télémétrie et analyse de conduite pour Le Mans Ultimate.** Orbit enregistre tout seul pendant que tu roules, même réduit dans la barre des tâches ; l'analyse est prête dès le deuxième tour.
  - **Bilan** : tes pertes de temps classées par virage, avec ce que tu fais différemment de tes propres meilleurs passages et quoi essayer. Tour théorique, objectif de chrono (et les virages qui suffisent pour l'atteindre), régularité.
  - **Virages** : ligne, repères de freinage, corde, remise des gaz, une vingtaine de mesures, temps perdu phase par phase.
  - **Comparer** : deux tours superposés (vitesse, frein, gaz, volant, position sur la piste, glisse…), carte, lecture animée des deux voitures.
  - **Glisses et fautes** : tête-à-queue, pertes de contrôle, glisses de l'arrière, sous-virage, blocages, patinage, sorties, contacts, chacun avec sa cause probable et son coût en temps.
  - **Voiture** : équilibre par vitesse et par phase, pneus, freins, carburant, énergie, et des pistes de réglage (sans valeurs à recopier).
  - **Style**, **Progression** d'une séance à l'autre, **Pilotes** : chronos des autres (résultats du jeu et séances enregistrées), et comparaison de leur vitesse et de leur ligne avec les tiennes.
  - Import facultatif des fichiers de télémétrie du jeu (`.duckdb`), les tiens ou celui d'un autre pilote. Le lecteur (`duckdb`) s'installe au premier import seulement.
  - Phrase vocale après chaque tour : **coupée par défaut**, et réservée aux séances hors ligne sauf si tu coches l'option en ligne.
- **Léger** : lecture seule de la mémoire partagée du jeu, 60 mesures par seconde en piste, endormi quand le jeu est fermé. Mesuré en développement : environ 0,1 % d'un cœur, 0,15 Mo par tour de 2 min. La page web est libérée 90 secondes après l'avoir quittée.
- **Tout reste sur ton PC** (dossier `racetrace` à côté de la configuration). Rien n'est écrit dans le jeu ni dans ses fichiers, et aucune commande n'est envoyée à la voiture.
- Dans le jeu : Settings > Gameplay > **Enable Plugins** doit être activé (c'est déjà le cas si les lumières de course marchent).
- **Ce qui a été vérifié** : 98 tests automatiques, et des séances simulées remplies de fautes connues, passées dans la vraie structure mémoire du jeu. **Ce qui ne l'a pas été** : LMU réel, Windows, l'affichage dans la fenêtre d'Orbit et les vrais fichiers du jeu, absents de l'environnement de développement. Première fois : roule 3 ou 4 tours hors ligne et regarde si le bilan colle à ton ressenti.
- Le reste d'Orbit ne change pas : les autres modules sont identiques à la 2.12.1.

## 2.12.1
- **RushSync : fenêtre d'analyse réglable** (10 à 600 s, 60 s par défaut, réglage conservé). Si le son commun (clap, klaxon…) arrive plus tard dans un des rushs — par exemple si les enregistrements n'ont pas tous démarré en même temps — augmenter cette valeur permet de l'attraper quand même.
- Le résultat du premier fichier (le repère de comparaison) n'affiche plus une « confiance 100 % » qui ne voulait rien dire ; il est maintenant marqué comme repère de référence.

## 2.12.0
- **Nouvelle page SpaceRace « RushSync ».** Dépose les rushs d'une même séance (casque VR, téléphone, webcam…) : à partir d'un son commun à toutes les caméras (un clap au début suffit), RushSync calcule le décalage de chacune et écrit des copies recoupées en tête, prêtes à être montées ensemble sans réglage manuel. Les fichiers d'origine ne sont jamais modifiés ni supprimés ; les copies vont dans le dossier de sortie choisi, avec le suffixe `_sync`.
- Fonctionne avec ffmpeg (détecté automatiquement, ou à installer une fois avec `winget install Gyan.FFmpeg` — un bouton copie la commande si besoin) ; l'export ré-encode en NVENC (GPU) quand c'est possible, avec repli automatique sur le CPU si le GPU est occupé ou indisponible à cet instant.
- La mesure du décalage (corrélation audio) est vérifiée par un test automatique livré avec le code (`rushsync_core.py --selftest`), et par un passage complet sur des vidéos synthétiques (probe, analyse, export, re-vérification de l'alignement) avant la livraison de cette version. La page elle-même (interface PySide6) n'a pas pu être lancée dans l'environnement de développement (pas de PySide6 ni d'écran) : teste-la d'abord hors ligne, avec de courts extraits, avant de t'en servir sur une vraie séance.
- Ajoute `numpy` aux dépendances (pose automatique par l'installeur).

## 2.11.0
- **Orbit beaucoup plus fluide.** La page redessinait toute la fenêtre à chaque image (dégradés plein écran, étoiles, halo du curseur). Maintenant le verre, les lueurs, les anneaux, les étoiles fixes et le lettrage ORBIT sont dessinés **une seule fois** puis réutilisés ; seuls les petits carrés qui bougent (les apps, les deux lumières sur les anneaux, l'étoile filante) sont redessinés. Le halo du curseur est coupé sur Orbit, les étoiles scintillent à 4 images/s et les petites apps du fond tournent à 8 images/s.
- **Entrer dans une app = un zoom.** Au clic sur Luminescent ou SpaceRace, la scène d'Orbit grossit autour de l'app cliquée et s'efface pendant que l'espace file vers l'avant avec un éclat de sa couleur, puis la page de l'app arrive en grossissant (environ 0,6 s en tout). Un clic sur un onglet de la barre du haut interrompt l'effet. Coupé par **Réglages > Apparence > « Transition douce entre les apps »** ou « Fond animé » (l'app s'ouvre alors directement).
- **Le fond d'Orbit derrière tes apps.** Sur Luminescent et SpaceRace, on retrouve le ciel d'Orbit : anneaux d'orbite très discrets, une petite lumière par app qui tourne dessus (celle de l'app ouverte est plus grosse), étoiles qui scintillent et étoile filante rare. Il prend la teinte de l'app et suit « Fond animé ».
- **Effet lumineux sur Luminescent** (planète d'Orbit) : une impulsion de lumière parcourt le « L » de haut en bas puis allume le point, toutes les 6 secondes environ ; le point respire et le halo glisse lentement entre azur, turquoise et violet doux.
- Le monogramme SR et les polices d'Orbit sont mis en cache, ce qui allège aussi chaque image.

## 2.10.0
- **Orbit** : nouvel onglet en premier (Ctrl+0) qui remplace le fond quadrillé par un ciel étoilé. **ORBIT** au centre dans un lettrage tracé aux coupes à 45°, et tes apps qui gravitent autour. Clic sur une app = l'ouvrir ; **+ Ajouter une app** (nom + programme, raccourci ou lien) en ajoute une de plus, qui prend sa place sur les anneaux (clic droit pour la retirer). Au survol, une phrase décrit l'app.
- **Phrase d'accroche** sous ORBIT, en anglais (« Your apps, in orbit ») : un clic dessus ouvre un champ pour la changer (Entrée valide, Échap annule, vide = phrase d'origine).
- **App sélectionnée** : la dernière app ouverte a un halo qui respire, un anneau en pointillés qui tourne et une petite lune. Dans la barre du haut, l'onglet choisi a lui aussi un halo et un liseré lumineux, dans la couleur de son app.
- **Logo SpaceRace** : monogramme SR violet (celui de la base du volant), coupes à 45°, penché de 10°, avec une **voiture GT3** vue de dessus qui fait le tour des lettres dans le rond d'Orbit.
- **Fond cosmos** partout : étoiles fixes, quelques-unes qui scintillent doucement (4 images/s, fenêtre active seulement), étoile filante rare sur Orbit. Il suit l'option « Fond animé ».
- **Luminescent passe en « nuit »** (bleu très sombre, azur et turquoise) pour partager le même ciel que SpaceRace. L'ancien thème clair est conservé dans le code (`LUM_THEME`).
- **Changement d'app plus simple** : plus d'image de l'ancienne app qui s'efface par-dessus. La nouvelle app apparaît en fondu et le fond change de teinte ; **Réglages > Apparence > « Transition douce entre les apps »** le coupe.
- **L'état d'OpenRGB quitte la barre de titre** : il est maintenant en haut de Réglages > OpenRGB (« État de la connexion »).
- La fenêtre s'appelle **Orbit** ; le nom des fichiers, la configuration et le dossier de sauvegarde ne changent pas.

## 2.9.0
- **Refonte visuelle.** Plus de logo, de nom ni de version en haut à gauche : les deux apps, **Luminescent** et **SpaceRace**, y tiennent la place. La version reste en bas du menu (« Mettre à jour »).
- **Fond translucide, plus sombre pour Luminescent**, avec la **même opacité** sur les deux apps (88 % par défaut, réglable dans Réglages > Apparence). Changer d'app se fait en **fondu** (le fond change de teinte, l'ancien écran s'efface) ; coupé avec « Fond animé » désactivé. Le fond de Luminescent est moins clair et ses textes secondaires un peu plus sombres pour rester lisibles.
- **Boutons sans contour** partout (Arrêter, Tout éteindre, Live, effets, préréglages, FR/EN, onglets, champs de saisie, interrupteurs) : fonds doux qui s'éclairent au survol, une teinte pleine pour la sélection. Les cartes ont un liseré plus discret.
- **Cases vides corrigées** (Session et RaceControl) : les petits boutons ▲ ▼ ⚙, − +, ◀ ▶ ⟳ ⌂ ↗ ⧉ ⤢ s'affichaient vides parce que leurs marges laissaient 2 px à l'icône. Ils ont maintenant des **icônes dessinées** (flèches, engrenage, recharger/arrêter, maison, zoom, fenêtre séparée, plein espace), avec info-bulle, qui ne dépendent plus d'aucune police.
- **Réglages refaits** : rubriques en cartes (OpenRGB, Apparence, Comportement, Performances, Mises à jour), un interrupteur par option avec son explication, champs sans contour, fenêtre défilante, boutons Annuler et Enregistrer en bas. Les options et leurs clés de configuration sont inchangées.
- Au premier lancement de cette version, l'opacité du fond passe à 88 % (une seule fois) ; tu peux la changer dans Réglages > Apparence.

## 2.8.1
- **VoiceRace 1.2.0 : écriture dans le chat de LMU.** Quand Ctrl+V ne colle pas en piste, « Outils » puis **7** détecte la touche qui ouvre le chat dans LMU (tu appuies dessus une fois) et active l'écriture : après la dictée, VoiceRace appuie sur cette touche, tape le texte, et **tu valides avec Entrée**. Le texte reste aussi dans le presse-papiers. « Outils » puis **8** désactive. Réglages dans `config.json` : `auto_type`, `chat_key`, `auto_send` (faux par défaut : n'appuie jamais sur Entrée), `type_method` (`scancode` par défaut, valable avec les claviers AZERTY, ou `unicode`), `chat_open_delay`.
- Sécurités : sans touche du chat définie, rien n'est tapé (les lettres iraient aux commandes du jeu) ; la fenêtre active doit être Le Mans Ultimate ; échec ou refus = le texte est quand même copié.
- ⚠ Ce sont des touches simulées. Teste d'abord hors ligne ; pas en course en ligne tant que Studio 397 n'a pas confirmé que c'est accepté. Désactivée par défaut. Pour l'installer : page VoiceRace > « Installer / mettre à jour », puis « Outils » > 7.
- La page VoiceRace affiche un avertissement adapté quand l'écriture dans le chat est activée.

## 2.8.0
- **Deux onglets** en haut de la fenêtre (Ctrl+1 / Ctrl+2) : **Luminescent**, ouvert par défaut, ne garde que l'éclairage du PC et l'écran LCD de la carte graphique ; **SpaceRace** regroupe tout le simracing.
- **Deux ambiances** : Luminescent passe en clair (perle bleutée, accent azur et turquoise) ; SpaceRace garde exactement l'ambiance noire et violette d'avant. Le fond, la barre de titre et les boîtes de dialogue suivent l'onglet affiché.
- **SpaceRace > Session** : lanceur en un clic (« Tout lancer »). Dans l'ordre : Virtual Desktop Streamer, VNM SimCenter (réduit, pour avoir le retour de force), GoFast, VoiceRace, puis Le Mans Ultimate par Steam. OpenKneeboard, Voicemeeter, OBS et SimHub sont proposés (décochés) et tu peux ajouter n'importe quel programme. Les logiciels sont trouvés tout seuls (emplacements habituels, menu Démarrer) ou choisis à la main ; ceux déjà ouverts ne sont pas relancés ; ordre, attente entre deux lancements, arguments et lancement réduit sont réglables. Le runtime OpenXR actif est affiché. Le jeu est lancé comme un double-clic dans Steam (options de lancement Steam réutilisées, ou écrites dans la fenêtre de réglage). Rien n'est lu ni modifié dans le jeu.
- **SpaceRace > VoiceRace** : la dictée vocale (FR ou EN vers un texte anglais, à coller dans le chat) se démarre, s'arrête et se surveille ici ; adresse de la page d'affichage pour GoFast, outils (micro, bouton du volant) et installeur intégrés. Elle tourne à part, comme avant : rien n'est envoyé tout seul.
- **Rubans du rig, Lumières de course et RaceControl** déménagent dans SpaceRace (même contenu, mêmes réglages).
- **RaceControl refait** : la vue web prend toute la place (plus de grand en-tête ni de largeur maximale), adresse modifiable, zoom (boutons − et +, Ctrl+= / Ctrl+− / Ctrl+0), F5 recharge la page, Alt+←/→, Ctrl+L, barre de progression, message si la page ne charge pas ou si le moteur web s'arrête (rechargement automatique), mode « plein espace » (Échap pour revenir) et « fenêtre séparée » opaque et grande, même session. F5 et Ctrl+P ne déclenchent plus « Redétecter » et « Profils » depuis SpaceRace.

## 2.7.3
- Rubans : l'état (allumé, couleur) est renvoyé 1,5 s après la connexion puis toutes les 20 s. Corrige un ruban indiqué « connecté » mais resté éteint (ordre ignoré juste après la connexion, ou ruban éteint par sa télécommande ou une autre appli).

## 2.7.2
- Téléphone, onglet Écran : un écran ultra-large est recadré en 16:9 (centré par défaut) au lieu d'être envoyé en entier. Les clics et le curseur suivent cette zone. Réglable dans l'onglet Téléphone du PC : centré, à gauche, à droite ou écran entier.

## 2.7.1
- Fenêtre du PC : fond plein comme sur le téléphone (opacité à 100 % au premier lancement ; le curseur d'opacité des Réglages reste disponible).
- Arrêt du PC : Luminescent attend maintenant la confirmation que chaque ruban connecté a reçu l'ordre d'extinction (jusqu'à 2,5 s) avant de laisser Windows s'éteindre, au lieu d'une pause fixe de 0,5 s.

## 2.7.0
- Téléphone, onglet Écran refait : la vue occupe toute la hauteur libre, boutons plus grands, un seul bouton de mode (toucher : navigation et clic là où tu touches ; souris : l'écran entier sert de pavé tactile), le pavé séparé disparaît.
- Tourner le téléphone en paysage ouvre le plein écran tout seul ; le redresser revient à la page.
- Le zoom par défaut est recalculé une fois la vue stabilisée.

## 2.6.6
- Lumières de course : la page distingue « LMU non détecté » de « LMU détecté, en attente d'une session » (zone mémoire ouverte mais menus, chargement ou pause), et la détection de session tient compte du temps de course en plus du compteur de scoring.

## 2.6.5
- Anglais : les pages Rubans du rig, Lumières de course et RaceControl, ainsi que plusieurs textes de l'écran LCD et de la télécommande, sont maintenant traduits quand l'appli est en anglais.

## 2.6.4
- Page Course : le bouton « Tester » reste utilisable même quand le fait de course est désactivé.

## 2.6.3
- Page « Lumières de course » refaite : une carte par fait de course, avec liseré et halo de sa couleur, regroupées en « tant que ça dure » et « éclats ». Pastilles d'effet plus compactes, durée lisible, bouton ▶ Tester. Un fait désactivé s'éteint et ses réglages se grisent.

## 2.6.2
- Page RaceControl : fond plus opaque (le bureau ne transparaît plus), site centré avec une largeur maximale sur les écrans très larges, adresse raccourcie dans la barre.

## 2.6.1
- Livrées téléchargées sur RaceControl : installation directe dans le jeu (voir 2.6.0 ci-dessous).

## 2.6.0
- **Page RaceControl** (05) : racecontrol.gg dans Luminescent, avec navigateur intégré. Événements, inscriptions, stats et livrées du site officiel ; tu te connectes une fois et la session est conservée.
  - Précédent, suivant, recharger, accueil, ouverture dans ton navigateur, et « Fenêtre séparée » (même session) si l'affichage intégré posait problème.
  - **Les livrées téléchargées sont installées directement dans le jeu** (`UserData\Liveries`, dossier de Le Mans Ultimate trouvé via Steam, ou demandé une fois). Un .zip est extrait (fichiers .tga), un fichier existant n'est jamais écrasé (sous-dossier au nom de l'archive en cas de doublon). Dans le jeu : showroom puis RELOAD. Autres fichiers : Téléchargements.
  - Aucun appel automatique : le site est utilisé comme dans un navigateur, avec ta propre connexion.
  - Utilise le module QtWebEngine de PySide6, déjà fourni par `pip install PySide6`.

## 2.5.1
- Boutons, champs et page « Lumières de course » retravaillés dans le style de l'artefact : effets en pastilles, durée compacte, bouton principal lilas.

## 2.5.0
- **Lumières de course (Le Mans Ultimate)** : nouvelle page « Lumières de course ». Luminescent lit la mémoire partagée du jeu (lecture seule) et change la lumière des rubans, et en option du PC (couleur fixe), selon les faits de course :
  - drapeau jaune, drapeau bleu, neutralisation (FCY) et drapeau rouge, tant qu'ils durent ;
  - éclats pour le vert (départ ou reprise), un contact, une pénalité, un meilleur tour personnel, et l'arrivée (désactivée par défaut) ;
  - chaque fait : activer, couleur, effet (fixe, pulsé, clignotant), durée de l'éclat ; bouton « Tester » ; sensibilité au contact réglable ;
  - sans fait de course : ta couleur, ou une respiration de ta couleur.
  - Un ruban éteint reste éteint, et le réglage habituel revient tout seul après chaque scène.
- **Thème lilas et magenta** sur l'appli et sur la page du téléphone : onglets numérotés, pastille « rubans connectés » sur l'onglet LEDs, cartes de chiffres en grand, lueur au survol.
- **Boutons façon artefact** : boutons de l'appli (contour fin, texte mono, bouton principal lilas) et de la page téléphone (pastilles, modes en magenta, éclat au toucher).
- Nouveaux fichiers `raceevents.py`, `lmu_shm.py` et `liveries.py`.

## 2.4.0
- **Onglet « LEDs » sur le téléphone**, en trois niveaux : Tout (PC + rig), PC (tout ou composant par composant) et Rig (tout ou ruban par ruban). Pour chaque cible : allumer / éteindre, couleur, luminosité ; pour le rig, en plus, modes, vitesse et effets. Le bouton « LEDs » quitte l'onglet PC, réservé à l'alimentation et à la gestion du PC.
- **Étalonnage des teintes** (page « Rubans du rig » sur le PC) : couleurs de test affichées en même temps sur le PC et sur les rubans, correction du rouge, du vert et du bleu des rubans pour que les teintes correspondent.
- Chaque ruban peut maintenant avoir son propre réglage ; régler le groupe remet tous les rubans d'accord.

## 2.3.1
- **Onglet « Rig » sur le téléphone** : état de chaque ruban, allumer / éteindre, modes (Fixe, Respiration, Arc-en-ciel, Effets ruban), couleurs rapides + sélecteur, luminosité, vitesse, numéro d'effet, bouton « Reconnecter ». Les réglages du téléphone et ceux du PC restent synchronisés.

## 2.3.0
- **Rubans du rig** (Lotus Lantern / BLEDOM, Bluetooth) : nouvelle page « Rubans du rig » pour piloter les deux rubans comme un groupe :
  - allumer / éteindre, couleur, luminosité, vitesse ;
  - modes Fixe, Respiration, Arc-en-ciel (calculés par l'appli, donc luminosité réglable) et Effets du ruban (les 22 effets du contrôleur) ;
  - recherche Bluetooth pour ajouter un ruban, activer / retirer chaque ruban ;
  - reconnexion automatique ; un ruban n'accepte qu'une connexion à la fois : ferme Lotus Lantern sur le téléphone.
  - « Tout éteindre », l'arrêt ou la veille de Windows éteignent aussi les rubans, le réveil les rallume.
- Nouveau fichier `rubans.py` et dépendance `bleak` (installée par la mise à jour).

## 2.2.1
- **Écran du téléphone enfin lisible** : l'aperçu est maintenant une fenêtre zoomable sur l'écran du PC.
  - pincer pour zoomer (jusqu'à 250 % de la taille réelle), glisser un doigt pour se déplacer ; boutons − / + et « tout » pour voir l'écran entier puis revenir au zoom précédent ;
  - à l'ouverture, zoom lisible (environ 70 %) centré sur le curseur ; le zoom choisi est retenu, séparément en portrait et en plein écran ;
  - le PC n'envoie que la zone visible, à pleine résolution : le texte reste net même zoomé ;
  - avec le pavé tactile, l'aperçu suit le curseur quand il approche du bord ;
  - aperçu plus grand en portrait (plus de la moitié de l'écran du téléphone), pavé tactile un peu plus bas ;
  - en plein écran, le bouton souris transforme l'aperçu en pavé tactile (déplacer, défiler à deux doigts) ; sinon toucher = clic, appui long = clic droit, glisser = se déplacer.

## 2.2.0
- **Onglet Écran sur le téléphone** (à activer dans l'onglet Téléphone de l'appli : « Écran et contrôle à distance », désactivé par défaut) :
  - aperçu en direct de l'écran du PC (environ 8 à 12 images/s sur le Wi-Fi, image plus légère quand le réseau ralentit), avec la position du curseur ;
  - toucher l'aperçu : le curseur va à cet endroit et clique ; appui long : clic droit ;
  - pavé tactile : un doigt déplace la souris (avec accélération), toucher = clic, deux doigts = défilement, toucher à deux doigts = clic droit, appui long puis glisser = glisser-déposer ;
  - clavier du téléphone : les lettres partent au fil de la frappe, l'autocorrection est suivie ; barre de touches (Ctrl, Alt, Win, Échap, Tab, flèches, Effacer, Entrée) ; Ctrl ou Alt puis une lettre pour un raccourci ;
  - plein écran en paysage : l'image remplit le téléphone et sert de pavé tactile.
- Limites de Windows : pas de contrôle des fenêtres lancées en administrateur (sauf si Luminescent l'est aussi) ni de l'écran de verrouillage ; les vidéos protégées et certains jeux en plein écran exclusif apparaissent en noir.

## 2.1.0
- **Plus besoin d'« Appliquer »** : sur « Tout l'éclairage », chaque réglage s'applique tout seul (effet, couleurs, vitesse, luminosité, préréglage), 300 ms après le dernier geste. Un témoin LIVE remplace le bouton ; « Arrêter » met en pause.
- **Interrupteurs d'appareils immédiats** : allumé, l'appareil rejoint l'effet ; éteint, il s'éteint.
- **Préréglages** : Phantum, Noël, Minuit, Aurore boréale, Coucher de soleil, Océan, Braise, Cyberpunk, Sakura, Forêt, Halloween. Ton fondu actuel est enregistré automatiquement comme « Mon ambiance ». « + Enregistrer » garde le réglage en cours ; clic droit sur un préréglage perso pour le supprimer.
- **Assistant d'ambiance** (« ✦ Décrire une ambiance ») : tu écris ce que tu veux (« Noël », « fondu lent bleu nuit et violet », « plus sombre »…) et l'éclairage change tout de suite. Sans rien configurer, un interprète local comprend couleurs, ambiances, effets, vitesse et luminosité. Avec une clé API Anthropic (bouton « Clé IA… », payante à l'usage), c'est Claude qui répond aux demandes libres.
- **Animations discrètes** : reflet qui glisse sur le filet des panneaux et sous la barre de titre, repère de navigation qui respire, chiffres qui défilent, fondu au changement de page. Coupées avec l'option « Animations » des Réglages, et à l'arrêt quand la fenêtre n'est pas active.

## 2.0.0
- **Nouvelle interface « Signal »** (validée sur maquette) :
  - fond noir avec grille fine et deux lueurs (turquoise, lavande), panneaux à filet fin, une seule couleur d'accent ;
  - polices Space Grotesk (titres) et JetBrains Mono (libellés), téléchargées une fois depuis Google Fonts (licence libre OFL) ; en attendant, Bahnschrift et Cascadia Mono ;
  - barre de titre : nom, version, fil d'Ariane, état de la connexion avec voyant qui pulse (« OPENRGB · 143 LEDS »), sélecteur FR/EN ;
  - barre latérale : rubriques « // vue » et « // appareils », numéros, détails en mono, repère turquoise ; actions en lignes compactes (Profils Ctrl+P, Téléphone, Redétecter F5, Réglages, Mettre à jour, Tout éteindre) ;
  - page « Tout l'éclairage » : en-tête numéroté, bandeau de chiffres, aperçu des LEDs, **effets en pastilles** (bordure dégradée qui tourne, voyant qui pulse), **pastilles de couleur** avec leur code (« + » pour en ajouter, clic droit pour en retirer), **curseurs fins** gradués, **interrupteurs** ON/OFF animés pour les appareils, Ctrl+Entrée pour appliquer.
- **Français / anglais** : sélecteur dans la barre de titre (l'appli redémarre pour changer). Traduits : navigation, page « Tout l'éclairage », en-têtes des pages, états. Les fenêtres de réglages et le détail des pages Écran et Appareil suivront.
- **Téléphone, même style Signal** : repères numérotés, chiffres en grand, interrupteurs, pastilles de recherche.
  - Sourdine des enceintes instantanée (l'interrupteur bascule tout de suite, Voicemeeter suit).
  - Coût du GPU en fonction cachée : plus d'indication, touche le TGP pour l'afficher.
  - Adresse MAC floutée, touche-la pour l'afficher.
  - Adresse plus propre : après le premier scan, le code d'accès passe dans un cookie et disparaît de l'adresse. Option « Adresse courte » (port 80) dans l'onglet Téléphone pour retirer aussi « :8765 ».
  - Accepté aussi depuis un réseau privé Tailscale (100.64.0.0/10), pour piloter le PC de l'extérieur sans rien ouvrir sur la box.

## 1.6.2
- **Une seule instance** : relancer Luminescent ramène sa fenêtre au premier plan au lieu d'en ouvrir une deuxième (qui se disputait OpenRGB et l'écran LCD).
- **Pilotage depuis le terminal** : `q l` (ou `luminescent.py --quit`) ferme Luminescent proprement, comme « Quitter » dans le menu de l'icône ; `l` le lance ou ramène sa fenêtre.

## 1.6.1
- **Mise à jour en un clic** : télécharge le zip, Luminescent le repère dans tes Téléchargements et propose de l'installer. Il sauvegarde la version actuelle, installe les modules si besoin, fait le commit et le push sur GitHub, puis redémarre. Plus besoin d'extraire le zip, de lancer installer.bat ni de passer par GitHub Desktop (sauf si le push est refusé).
- **Recherche musicale** sur le téléphone : la loupe du lecteur ouvre une recherche YouTube Music. Un appui sur un style (Jazz, Lo-fi, Chill, Rock, Électro…) lance directement une playlist ; la recherche libre liste playlists et titres. Le titre en cours est mis en pause avant. Les 5 dernières recherches restent en raccourci.
- **Pochette de secours** : si le lecteur ne fournit pas sa pochette, Luminescent la retrouve sur YouTube Music d'après le titre et l'artiste.
- Le bouton de sourdine du lecteur est retiré : celui des enceintes (Voicemeeter) suffit.

## 1.6.0
- **Onglet Son sur le téléphone**, en plus de l'onglet PC :
  - **Musique** : le titre en cours (Brave, Spotify…) avec sa pochette, lecture/pause, titre précédent et suivant, barre de progression qu'on peut faire glisser, et coupure du son de la musique seule. Même source que le mini-lecteur de Brave : les contrôles multimédias de Windows.
  - **Enceintes (Voicemeeter)** : volume de la sortie Altec en dB, avec curseur, boutons −2/+2 dB et coupure. La sortie est trouvée toute seule (l'appareil nommé « Altec », sinon A1) ; elle peut être choisie dans l'onglet Téléphone de l'appli.
- **Français / anglais** sur la page du téléphone : un sélecteur FR/EN en haut, retenu par le téléphone.
- **Molette** : elle fait défiler la page au lieu de modifier le curseur, la liste ou le champ numérique survolé. Pour régler à la molette, clique d'abord sur le réglage.
- Nouveaux modules (titre et pochette de la musique) : relance `installer.bat` une fois (inutile depuis la 1.6.1, qui les installe toute seule). Sans eux, les boutons de la musique marchent quand même.

## 1.5.2
- **Redémarrer vers le BIOS** depuis le téléphone (double appui). À activer une fois dans l'onglet Téléphone : une tâche Windows est créée, avec une seule invite administrateur.
- « Forcer la fermeture des applis » coché par défaut.
- **Verrouillage** : la page indique si le PC est verrouillé. Le déverrouillage reste sur le PC (Windows l'interdit à distance).
- **Veille** : la page indique « PC en veille » et rappelle de le réveiller avec le raccourci Wake-on-LAN.
- Le coût du GPU est masqué par défaut : touche le TGP pour l'afficher, touche à nouveau pour le masquer.
- Le bouton LEDs indique si l'éclairage est allumé ou éteint.

## 1.5.1
- **Coût du GPU** sur la page du téléphone : énergie consommée par la carte graphique depuis l'allumage (compteur du pilote NVIDIA), convertie en centimes ou en euros, avec la puissance moyenne.
- Prix de l'électricité réglable dans l'onglet Téléphone (par défaut : tarif réglementé EDF Base ≤ 6 kVA, 0,2001 €/kWh depuis le 1er août 2026).
- Si le pilote ne fournit pas son compteur, Luminescent additionne lui-même la puissance mesurée (une lecture toutes les 5 s), depuis son lancement.

## 1.5.0
- **Télécommande depuis le téléphone** (bouton « Téléphone ») : une page à ouvrir sur le téléphone, sur le même réseau, pour éteindre (avec option « forcer »), redémarrer, mettre en veille, verrouiller le PC et allumer ou éteindre les LEDs. Affiche aussi la température et le TGP du GPU. QR code pour l'ouvrir, ajout à l'écran d'accueil comme une appli.
- Sécurité : code d'accès propre à ton PC, adresses du réseau local uniquement, règle de pare-feu limitée au sous-réseau.
- Avant chaque arrêt, redémarrage ou veille demandés depuis le téléphone, les LEDs sont éteintes ; elles reviennent au réveil.
- **Wake-on-LAN** : adresse MAC affichée et bouton « Préparer Windows » (réveil par paquet magique, démarrage rapide désactivé), pour rallumer le PC depuis une appli Wake-on-LAN.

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
