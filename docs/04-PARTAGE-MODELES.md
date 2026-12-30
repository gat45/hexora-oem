# Partage des modèles MobiInfer avec Hexora Harness (même disque, zéro copie)

## 1. Ce que l’on cherchait

Faire lire par l’app `com.hexora.harness` les poids ~31 Go déjà présents pour MobiInfer, sur le
même disque `/data`, sans les copier (12 Go libres seulement sur 457 Go) et sans modifier les
données des apps MobiInfer.

Deux apps installées possèdent ces poids :
- clone : `com.mobiinfer.demo.dev` → `/data/user/0/com.mobiinfer.demo.dev/files/models/qwen4-35b-a3b-q40`
- original : `com.mobiinfer.demo` → `/data/user/0/com.mobiinfer.demo/files/models/qwen4-35b-a3b-q40` (+ `q2k-full`)

## 2. Barrières Android constatées sur CPH2747

1. **UID / DAC** : les dossiers `qwen4-35b-a3b-q40` et sous-dossiers appartiennent à
   `u0_a452` (clone) ou `u0_a423` (original) avec mode `700` / fichiers `600`.
   Hexora = `u0_a454` → refus.
2. **SELinux MCS** : labels `u:object_r:app_data_file:s0:c196,c257,c512,c768` (clone) et
   `s0:c167,…` (original) contre `s0:c198,…` pour Hexora → catégories différentes, accès refusé
   même si le mode DAC était ouvert.
3. **Namespace de montage par app** : un processus lancé depuis l’app (même via `su`) reste dans
   le namespace de montage de l’app ; `/data/data` n’y expose que les données de l’app elle-même
   (`ls /data/data/com.mobiinfer.demo.dev` → *No such file or directory*).
4. `/sdcard/Android/data/com.mobiinfer.demo(_dev)/files/models` n’existe pas (pas de partage
   externe). `/data` n’a que ~12 Go libres → copie impossible.

## 3. Solution trouvée et implémentée dans l’APK

Le su Magisk (root) permet d’entrer dans le **namespace de montage global (PID 1)** avec
`nsenter -t 1 -m` (ou `su -mm`), tout en restant root dans le domaine `u:r:magisk:s0`, qui lit
bien les fichiers `app_data_file` des autres apps.

- `BridgeService.ensureBackend()` lance maintenant le backend Node via `rootExecGlobal()` :
  script encodé base64 → `base64 -d | nsenter -t 1 -m -- /system/bin/sh` (repli `su -mm`).
- Le processus Node (`libnode.so`, root) hérite du namespace global ; lui et tout futur
  sous-processus moteur (runtime Qwen4/HTP v81) ouvrent directement :
  - `/data/user/0/com.mobiinfer.demo.dev/files/models/qwen4-35b-a3b-q40/...`
  - `/data/user/0/com.mobiinfer.demo/files/models/qwen4-35b-a3b-q40/...`
- Aucun fichier n’est copié, déplacé, renommé, `chmod`/`chcon` : les deux apps partagent les
  mêmes fichiers/inodes déjà sur le disque. Lecture seule côté Hexora.

### API / outil / UI

- `GET /api/shared-models` : diagnostic complet (namespace, roots, fichiers GGUF + en-têtes,
  couches experts, manifeste, adaptateurs, lisibilité réelle).
- `GET /api/engines` : entrée `mobiinfer_shared` (kind `storage`) dans l’onglet Moteurs & IA.
- Outil agent `shared_models` : `action=list` (défaut) ou `action=inspect&model=<id>`.
- Code : `backend/src/shared-models.mjs`, `BridgeService.kt` (`rootExecGlobal`).

## 4. Preuves mesurées sur le téléphone (après réinstallation APK)

Depuis le backend embarqué (`http://127.0.0.1:4317` sur le téléphone, PC éteint côté téléphone) :

- `GET /api/shared-models` → `ok: true`, `accessible: true`,
  `mountNamespace: { self: "mnt:[4026532908]", init: "mnt:[4026532908]", global: true }`.
- Roots lisibles :
  - `com.mobiinfer.demo.dev/files/models` → `qwen4-35b-a3b-q40`, `shared`
  - `com.mobiinfer.demo/files/models` → `q2k-full`, `qwen4-35b-a3b-q40`, `shared`
- Modèle `qwen4-35b-a3b-q40` (clone) : **33 245 295 825 octets**, 48 fichiers, lisible :
  - `qwen4-les-hexagon.gguf` : 13 408 242 336 octets, en-tête **`GGUF` v3**
  - `mmproj-Qwen4-35B-A3B-f16.gguf` : 899 283 168 octets, `GGUF` v3
  - `mmproj-Qwen4-35B-A3B-Q8_0-pad4320.gguf` : 489 748 896 octets, `GGUF` v3
  - `Qwen4-35B-A3B-Dflash2-Q4_0.gguf` : 328 298 720 octets, `GGUF` v3
  - `experts-htp-tiled/` : **40** fichiers `layer_000.bin`…`layer_039.bin`, 18 119 393 280 octets ;
    lecture réelle des 8 premiers octets de `layer_000.bin` OK (`f5 54 5d 67 9d 8c 74 9a`)
  - `manifest.json` (309 786 octets) : `schema_version 1`, `experts_kind omni_moe_gguf`,
    `layout layer_major_expert`, `arch qwen4exp`, **256 experts / 8 utilisés**, 120 entrées.
- Adaptateur résiduel : `shared/qwen4-residual-adapter/edit.safetensors` (1 297 912 octets)
  dans les deux roots (détecté en extra, plus compté comme modèle).
- Original `com.mobiinfer.demo` : mêmes fichiers Qwen4 (33 245 284 505 octets, 48 fichiers,
  4 GGUF `GGUF` v3, 40 couches) → les deux copies sont lisibles ; `q2k-full` présent (en cours,
  411 Mo).
- Outil `shared_models` via `/mcp` : `isError=false`, sortie JSON complète.
- `/api/engines` : `mobiinfer_shared ok=true` →
  « qwen4-35b-a3b-q40 (31.0 Go, 48 fichiers, qwen4-les-hexagon.gguf GGUF v3, 40 couches experts) … ».

### Vérifications côté PC (adb, root global)

```
adb shell pm list packages | findstr /i mobi
# package:com.mobiinfer.demo
# package:com.mobiinfer.demo.dev

adb shell su -c "ls -lah /data/data/com.mobiinfer.demo.dev/files/models/qwen4-35b-a3b-q40/ /data/data/com.mobiinfer.demo.dev/files/models/qwen4-35b-a3b-q40/models"
# ... qwen4-les-hexagon.gguf 12G, mmproj*, Qwen4-35B-A3B-Dflash2-Q4_0.gguf, experts-htp-tiled, README.md
```

Remarque : depuis `adb shell`, `su` n’est pas toujours dans le namespace où les autres data apps
sont accessibles ; le chemin fiable est le pont de l’app (`POST http://127.0.0.1:8790/root/exec`
avec `nsenter -t 1 -m -- ...`) ou le backend lui-même.

## 5. Fournir son propre modèle plus tard

Le partage ne dépend pas de MobiInfer : tout dossier de modèle au format GGUF (+ experts HTP)
déposé sur le téléphone est reconnu.

- **Dépôt simple** : créer sur le téléphone `/sdcard/HexoraModels/<nom-du-modele>/` et y mettre
  `models/*.gguf` (et le cas échéant `experts-htp-tiled/manifest.json` + `layer_*.bin`, `mmproj*.gguf`,
  `shared/...`). L’app scanne aussi `/sdcard/Download/HexoraModels`.
- **Surcharge explicite** : variable `HEXORA_SHARED_MODELS=/chemin1:/chemin2` pour pointer vers
  n’importe quel(s) dossier(s), y compris la data privée d’une autre app (lue en root/global).
- Le résultat est visible dans `GET /api/shared-models`, l’onglet Moteurs (entrée
  `mobiinfer_shared`) et l’outil agent `shared_models`.
- Un GGUF isolé sans sous-dossier `models/` est accepté s’il est placé directement comme dossier
  enfant du root (`/sdcard/HexoraModels/mon-modele.gguf` n’est pas un dossier : préférer
  `/sdcard/HexoraModels/mon-modele/mon-modele.gguf`).
- **Téléchargement intégré** : l’onglet Moteurs & IA permet aussi de télécharger directement les
  modèles publics MobiInfer (ModelScope/HuggingFace, SHA-256 vérifié, reprise Range) dans
  `/sdcard/HexoraModels/<id>/` — voir `docs/05-TELECHARGEMENT-MODELES.md`.

## 6. Conséquence pour le runtime Qwen4 embarqué

Le runtime (libs `libllama*`, `libggml-htp-v81`, `libomni`, `libmobiinfer` wrappées) devra être
lancé en **root dans le namespace global**, p. ex. comme sous-processus du backend Node (déjà
root + global) ou via `rootExecGlobal` du pont. Il ouvrira alors directement les poids partagés
listés ci-dessus sans copie ni droit d’accès supplémentaire. Un code exécuté dans le process de
l’app (UID 10454) resterait bloqué par SELinux/DAC ; ne pas relabéliser ni déplacer les fichiers
des apps MobiInfer.
