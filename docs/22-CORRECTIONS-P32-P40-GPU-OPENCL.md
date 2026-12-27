# Corrections P32–P40, barrière vision native et test OpenCL Adreno 840

## 1. P32–P39 corrigés dans `QwenEngineHost.kt`

- **P32/P26 (barrière vision)** : le chargement réel du projecteur passe désormais par la tâche
  native sérialisée `POST /v1/internal/vision/prewarm` (jeton interne, file du serveur llama),
  après enregistrement du chemin mmproj **avant `prepare()`** (mode différé MoE, pas de chargement
  des 467 Mo au démarrage). Test réel après redémarrage : deux appels `POST /qwen/vision/ensure`
  concurrents → `vision chargee en 868 ms (rc=0)` pour les deux (single-flight Kotlin + tâche
  serveur), `vision_loaded=true` dans `/qwen/telemetry`, Qwen4 reste prêt.
- **P33** : `waitLocalApiIdle` exige explicitement `state == "idle"` ; un champ absent/vide n'est
  plus accepté comme moteur disponible.
- **P34/P35** : un timeout/interruption d'un appelant ne met plus `abandoned=true` sur la tâche
  partagée ; la tâche peut finir et déclarer `visionLoadedGeneration` si le moteur est toujours
  propriétaire, sinon l'état reste cohérent.
- **P36/P37** : la clé API locale est écrite dans un fichier temporaire puis renommée
  atomiquement ; un échec d'écriture lève une exception et empêche le démarrage de l'API sans clé
  valide (plus de simple log ignoré).
- **P38** : le chemin rapide « vision déjà chargée » vérifie `stopRequested`, `poisoned`,
  l'instance moteur et la génération.
- **P39** : les délais `waitLocalApiIdle` et les durées vision utilisent `System.nanoTime()`
  (horloge monotone) ; les timestamps de fichier/log restent en temps mural.
- **P40** : `tools/__pycache__/` supprimé du dépôt local et de `hexora-oem` (fichiers `.pyc`
  suivis retirés).
- Non-régression : authentification locale 8080 (401 sans clé, 200 avec clé), `/api/engines`
  Qwen4 `ok=true`, `/qwen/complete` ok, `p_min=0.90` par défaut.

## 2. OpenCL Adreno 840 : test réel à partir de `E:\hexora`

Le dépôt local `E:\hexora` est sur la branche `feat/gpu-opencl-device-matrix` (commit `f53990b`),
avec un build Android arm64 existant : `engine/build-opencl/bin/` (`libggml-opencl.so`,
`libggml-base.so`, `libggml-cpu.so`, `libggml.so`, `test-backend-ops`, `llama-bench`).

Test sur CPH2747 (binaires poussés dans `/data/local/tmp/hexora-gpu-test`, sans modifier l'APK) :

```
ggml_opencl: selected platform: 'QUALCOMM Snapdragon(TM)'
ggml_opencl: device: 'QUALCOMM Adreno(TM) 840 (OpenCL 3.0 Adreno(TM) 840)'
ggml_opencl: OpenCL driver: OpenCL 3.0 QUALCOMM build: 0842.41 Compiler E031.50.19.27
ggml_opencl: using kernels optimized for Adreno (GGML_OPENCL_USE_ADRENO_KERNELS)
ggml_opencl: Adreno xmem F16xF32 GEMM enabled
found device names: GPUOpenCL, CPU
```

Le backend OpenCL **s'initialise et charge ses kernels sur l'Adreno 840 du téléphone**.
Le test `test-backend-ops test -b OPENCL ...` a d'abord été lancé avec le mauvais nom de device
(`OPENCL` au lieu de `GPUOpenCL`) ; relancé avec `GPUOpenCL` sur `ADD,MUL_MAT`, la compilation
des kernels a dépassé la fenêtre de commande de 120 s (aucun résultat d'op encore obtenu).
**Reste à faire** : `test-backend-ops test -b GPUOpenCL -o ADD` avec temps suffisant (cache
kernels `/data/local/tmp/llama.cpp/cl-cache`), puis `MUL_MAT` Q4_0/Q8_0, `MUL_MAT_ID` MoE, et
`llama-bench` sur un petit modèle pour mesurer. L'intégration dans l'APK (ajouter
`libggml-opencl.so`, bibliothèques associées, sélection backend) n'est pas encore faite ; le
harnais ne doit pas annoncer GPU opérationnel tant que les ops et la précision ne sont pas
validées.

## 3. Ancien bug allocateur GGML / gouverneur thermique

Trouvé dans `E:\hexora\deps\htp-npu-runtime\UNIFIED_HTP_V81_GGML_GPU_MTP_REPORT_2026-08-30.md`
sections 36–41 : test adverse `graph A réservation → graph B allocation` (même nombre de nœuds,
feuilles, tailles de tenseurs, topologies/durées de vie différentes) donnant
`m0.data == m1.data` ; empreinte FNV-1a, compteur de mismatch et tests de déterminisme
(~450 graphes) décrits. C'est une piste directe pour HX40 (plan d'allocation périmé) ; le code
des tests n'est pas présent comme fichiers exécutables dans `htp-npu-runtime`, seulement décrit
dans le rapport. À reprendre : réimplémenter ces tests sur le allocator GGML du fork MobiInfer
et vérifier la réutilisation d'un plan après changement de topologie/backend.

## 4. État / limites

- HX40 : toujours non corrigé (2/3 reloads same-process, échecs → `POISONED`).
- GPU : OpenCL détecté et kernels en chargement sur Adreno 840 ; aucune op de calcul validée
  ni intégrée dans l'APK pour l'instant. Vulkan non testé côté calcul.
- Thermique toujours critique (status 4) ; campagne à froid non refaite.
- APK de cette passe : SHA-256
  `09940F7B31143F804C9BEC0CDE49F60ADE2EA3EE03C1D34D1C61D0D3E65E62E3`
  (86 991 973 octets ; avant test OpenCL).
