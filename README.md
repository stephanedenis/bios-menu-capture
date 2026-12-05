# bios-menu-capture

**Capture automatique et sans doublon des écrans d'un BIOS** (ou de tout menu texte) via un
convertisseur **VGA-USB**, avec OCR et noms de fichiers **hashés**. Conçu pour reconstituer des
menus complets — y compris les parties cachées par le défilement — sans être limité par la
résolution de l'écran.

## Pourquoi

Les BIOS/UEFI n'exposent leurs réglages que page par page, avec des listes **scrollables** :
une capture d'écran classique ne montre qu'une fenêtre. En naviguant librement au clavier pendant
que l'outil capture chaque écran stable, on obtient l'**ensemble** des vues, puis on reconstitue
l'arbre complet des menus hors ligne.

## Principe

1. **Capture V4L2** en YUYV (résolution choisie, 800×600 par défaut), avec **trames de chauffe**
   (les premières trames d'un convertisseur sont du bruit).
2. **Empreinte perceptuelle** (image réduite 80×60, seuil) : elle est stable malgré le bruit
   analogique et change dès qu'un écran, une sélection ou une aide change.
3. **Stabilisation** (`--settle`) : on attend que l'empreinte soit stable avant d'OCRiser, pour
   ne pas capturer les transitions.
4. **OCR** (RapidOCR, ONNX, local) sur l'image nettoyée ; les blocs (boîtes + texte + score)
   sont conservés.
5. **Archivage par hash** : `captures/<hash>.png`, `.txt`, `.json` + `manifest.json`.
   Le même écran ne peut pas être enregistré deux fois (le hash le déduplique).

## Installation

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
```

`requirements.txt` : `rapidocr-onnxruntime`, `pillow`, `numpy`.

## Utilisation

```bash
# lister les périphériques vidéo et les formats
./bios_capture.py --device /dev/video5 --out captures

# sans OCR (capture seule, plus rapide)
./bios_capture.py --device /dev/video5 --out captures --no-ocr

# options utiles
--width 800 --height 600   # mode vidéo (doit être supporté par le convertisseur)
--settle 0.7               # secondes de stabilité avant capture
--hash-size 80x60          # finesse de l'empreinte
--threshold 300            # seuil « texte sombre » (somme RGB), avec --mono
--mono                     # noir sur gris 2 niveaux (sinon : palette VGA 16, couleurs d'origine)
```

Naviguez ensuite **librement** au clavier : chaque nouvel écran est archivé automatiquement.
`Ctrl-C` pour arrêter ; le manifeste et les fichiers restent.

## Sortie

```
captures/
├── manifest.json          # hash -> date, nb de blocs, texte (index cumulatif)
├── 3f2a…c1.png            # image nettoyée (palette réduite, noir sur gris)
├── 3f2a…c1.txt            # texte trié par position (ligne, colonne, texte)
└── 3f2a…c1.json           # blocs OCR complets (boîtes, textes, scores)
```


## Visionneuse web (sans écran sur la machine source)

Si la machine qui porte le convertisseur n'a **pas d'écran**, `bios_view.py` sert l'image live
et l'OCR en HTTP — on l'ouvre depuis n'importe quel navigateur :

```bash
python bios_view.py --device /dev/video5 --port 8080
# puis : http://<machine>:8080/
```

- `/` page HTML (image rafraîchie ~1,4 Hz + texte OCR)
- `/frame.jpg` dernière image JPEG
- `/text` texte OCR courant
- `--mono` pour le noir sur gris ; les écrans stables sont archivés dans `--out`.

C'est la solution quand la sortie VGA va au convertisseur et qu'aucun moniteur n'est branché
sur la machine source : pas de X11, pas de DISPLAY, juste un navigateur.

## Reconstruction des menus

Le `.json` de chaque écran contient les **coordonnées** des blocs, ce qui permet de retrouver
la grille de caractères, les régions (en-tête, onglets, contenu, aide, pied), la position de la
barre de défilement et de **fusionner** les vues d'une même page prises à des défilements
différents. Le script d'analyse (`analyze.py`, à venir) reconstruit l'arbre complet des menus.

## Notes

- Le convertisseur VGA-USB est vu comme une webcam UVC (`/dev/videoN`).
- Les couleurs d'un BIOS sont une **palette limitée**. Par défaut, l'image est ramenée à la
  **palette VGA/EGA 16 couleurs** (couleurs d'origine : gris, bleu, blanc…) via une LUT ;
  l'option `--mono` produit une version **noir sur gris** à 2 niveaux.
- Un convertisseur bon marché **décale** parfois le noir vers le bleu : le seuil de nettoyage
  s'appuie sur la **somme RGB** et non sur un canal.
- Testé sur un Aptio Setup Utility (AMI) en 800×600, convertisseur « USB3.0 capture ».

## Licence

MIT — voir [`LICENSE`](LICENSE).

## Voir aussi

Outil générique ; l'usage concret (BIOS Aptio du banc, captures archivées, réglages PCIe) est
documenté dans [`equipment-rig`](https://github.com/stephanedenis/equipment-rig) :
`docs/bios/README.md` (méthode et index) et `docs/bios-rig.md` (réglages).
