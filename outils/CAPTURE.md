# Capturer les commandes RGB de GCC

But : enregistrer ce que Gigabyte Control Center envoie au contrôleur des LEDs de la carte graphique quand tu règles les zones ou les LEDs une par une, pour que Luminescent puisse reproduire exactement ces commandes. L'outil **observe seulement** : il n'écrit rien sur le matériel.

## Préparation (une fois)

1. Réinstalle **GCC** temporairement, avec son module de réglage des LEDs de la carte graphique.
2. **Quitte Luminescent et arrête OpenRGB** (clic droit sur l'icône de Luminescent puis Quitter ; dans un terminal administrateur : `Get-Service *OpenRGB* | Stop-Service`). Comme ça, seul GCC parle à la carte pendant la capture.
3. Dans un **terminal administrateur** : `py -m pip install frida`

## Capture

1. Ouvre GCC sur la page de l'éclairage de la carte graphique.
2. Dans le terminal administrateur, va dans le dossier `outils` de Luminescent et lance : `py capture_gcc.py`
3. Avant **chaque** action dans GCC, écris une courte description dans le terminal, puis Entrée. Ensuite fais l'action et attends 2 secondes.

Fais cette séquence, dans cet ordre :

1. `toute la carte rouge` : mode statique, toute la carte en rouge (255, 0, 0).
2. `toute la carte verte`, puis `toute la carte bleue`.
3. `luminosite 50` : même couleur, luminosité à moitié.
4. Si GCC permet de régler les zones séparément : `zone X seule en rouge` pour chaque zone (ventilateur 1, ventilateur 2, ventilateur 3, tranche, logo du dessus…), les autres éteintes.
5. En mode personnalisé LED par LED : `ventilo 1 LED 1 rouge`, puis `ventilo 1 LED 2 rouge`, puis `ventilo 1 LED 3 rouge` (une seule LED allumée à chaque fois).
6. `respiration bleue` : un mode animé, pour comparer.

4. **Ctrl+C** pour terminer. Le fichier `capture_gcc_<date>.jsonl` est créé à côté du script : envoie-le-moi.

Ensuite tu peux désinstaller GCC, et rallumer OpenRGB (`Get-Service *OpenRGB* | Start-Service`).

## Si ça ne capture rien

- Le script affiche « Surveillance de … » pour chaque processus Gigabyte trouvé, puis « NVAPI surveillé ». Si aucune ligne n'apparaît quand tu changes une couleur, envoie-moi la liste des processus Gigabyte du Gestionnaire des tâches (onglet Détails).
- Ton antivirus peut signaler Frida : c'est un outil d'analyse open source reconnu, utilisé ici sur ton propre matériel.
