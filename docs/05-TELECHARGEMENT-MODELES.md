# Téléchargement des modèles MobiInfer dans Hexora Harness

## 1. Ce qui a été ajouté

- **Catalogue** `backend/src/model-catalog.mjs` : 13 modèles MobiInfer (dépôts publics ModelScope
  `fengerhu1/...`, manifeste `SHA256SUMS` avec SHA-256 par fichier) :
  - Qwen4-35B-A3B : Q4_0 (33,2 Go), Q3_K Compact (28,9 Go), Q2_K (25,5 Go), Max IQ GSQ-RCO Q3_K (29,0 Go)
  - Qwen3.5-35B-A3B : Q2_K (14,9 Go), Q3_K_M (20,2 Go), Q4_K_M (24,9 Go)
  - MiniCPM5-15B-A2.5B : Q3_K Compact (7,1 Go), Q4_0 (8,9 Go)
  - MiniCPM-V-4.7 : Q2_K full (12,1 Go), Q3 (19,3 Go)
  - Sage-A1.5 (24,9 Go), Qwen3-30B-A3B (20,3 Go)
- **Téléchargeur** `backend/src/model-download.mjs` :
  - récupère `SHA256SUMS` depuis ModelScope (miroir HuggingFace si `hfRepo` est renseigné) ;
  - destination `/sdcard/HexoraModels/<id>/` (surchargeable via `HEXORA_MODELS_DIR`) ;
  - vérification **SHA-256** de chaque fichier, état persistant `.hexora-state.json` pour
    réutiliser les fichiers déjà complets sans les re-hacher ;
  - reprise **HTTP Range** sur fichier partiel, retries avec backoff, timeout d'inactivité 60 s
    (pas de limite de durée totale), calcul vitesse / ETA ;
  - vérification de l'espace libre avant démarrage (marge 128 Mo) ;
  - un seul téléchargement actif, pause / reprise / annulation.
- **API** :
  - `GET /api/models/catalog` (modèles, tailles, installé/partiel/complet, espace libre, job)
  - `GET /api/models/download` (état du job courant)
  - `POST /api/models/download { id }` (démarrer / reprendre)
  - `POST /api/models/download/pause` et `/cancel`
- **Outils agent** : `models_catalog`, `model_download` (confirmation requise ; actions
  `start|status|pause|cancel`).
- **UI** (onglet Moteurs & IA → « Télécharger un modèle MobiInfer ») : cartes avec taille,
  état installé/partiel, confirmation avant lancement, barre de progression, vitesse, ETA,
  fichier courant, boutons Pause / Reprendre / Annuler / Réessayer.
- Les modèles téléchargés dans `/sdcard/HexoraModels/<id>/` sont automatiquement reconnus par
  `/api/shared-models` et l’outil `shared_models` (même disque, zéro copie).

## 2. Correctif TLS découvert pendant les tests

Le backend embarqué était lancé avec `SSL_CERT_FILE=/system/etc/security/cacerts` et
`SSL_CERT_DIR=/system/etc/security/cacerts` (un dossier de certificats hachés, pas un bundle PEM) :
Node échouait sur `UNABLE_TO_GET_ISSUER_CERT_LOCALLY` vers ModelScope. Ces deux variables ont été
retirées du lancement dans `BridgeService.ensureBackend()` ; Node utilise son bundle CA intégré et
`fetch()` vers ModelScope fonctionne (HTTP 200, `SHA256SUMS` de Qwen4 = 4 510 octets, 46 entrées).

## 3. Vérifié en réel sur CPH2747 (APK embarqué, sans PC)

- `GET /api/models/catalog` : racine `/sdcard/HexoraModels`, **13 modèles**, espace libre ~11,9 Go.
- Téléchargement refusé proprement si espace insuffisant :
  Qwen4 Q4_0 → `Espace insuffisant sur /sdcard/HexoraModels : 31.0 Go requis, 11.8 Go libres` (HTTP 409).
- Test réel partiel avec `minicpm5-15b-a2.5b-q3k-compact` (7,1 Go, 30 fichiers) :
  - `POST /api/models/download` → `preparing` puis `downloading` ;
  - manifeste ModelScope récupéré, téléchargement de `experts-htp-tiled/layer_001.bin` en cours ;
  - pause → `paused` (inchangé après polling), cancel → `cancelled` ;
  - fichier partiel conservé (8,1 Mo puis 9,2 Mo) et **reprise** au relancement depuis 8,1 Mo
    (hachage du préfixe + Range), sans repartir de zéro ;
  - nettoyage du dossier de test effectué ensuite (espace disque restauré, `/sdcard/HexoraModels` vide).
- `models_catalog` via `/mcp` : OK (liste des 13 modèles + espace libre + job).
- Frontend : section « Télécharger un modèle MobiInfer » dans l’onglet Moteurs & IA, bundle
  frontend synchronisé dans l’APK par Gradle.

## 4. Limites / remarques

- Les poids restent volumineux : sur ce téléphone (11,9 Go libres), seuls MiniCPM5 Q3_K (7,1 Go)
  et Q4_0 (8,9 Go) tiennent avec la marge ; les Qwen4 25–33 Go nécessitent de libérer du stockage.
- Le téléchargement s’exécute dans le backend Node (root/global) ; il continue app ouverte mais
  s’arrête si le processus backend est tué (Android peut tuer l’app en arrière-plan) — relancer
  reprend automatiquement grâce au Range et à `.hexora-state.json`.
- Le runtime d’inférence Qwen4 embarqué reste l’étape suivante (les tiers téléchargent déjà les
  mêmes fichiers que MobiInfer, partageables directement avec le moteur).
