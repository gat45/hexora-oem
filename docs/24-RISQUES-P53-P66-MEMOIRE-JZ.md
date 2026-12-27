# Risques P53–P66, mécanismes mémoire JZ/Qualcomm et oracle

Date : 2026-12-27. Cible : CPH2747 (SM8850, Hexagon v81), Qwen4 35B-A3B.

## 1. Références historiques conservées (non modifiées)

- `htp-npu-runtime` commit `aee98ca` :
  - `UNIFIED_HTP_V81_GGML_GPU_MTP_REPORT_2026-08-30.md` sections 36–41
    (bug allocateur `m0.data == m1.data`, empreinte FNV-1a, tests 40.x).
  - `device/thermal_governor*.sh`, `governor/op15.py`, `governor/engine.py`.
  - `RAPPORT_ARCHIVE_RUNTIME_16TPS_20260902.md`,
    `reports/RAPPORT_CONTROLE_MOE_MARCO_HTP_20260902.md`,
    `reports/RAPPORT_16TPS_SOUTENU_100_300_TOKENS_20260902.md`.
- `E:\oneplus\ab-wt` (fork `zhouwg/ggml-hexagon` self-build-jz) :
  - commits `5618c3058` (empreinte/plan) et `fdfedd6fb` (realloc forcé #28448) ;
  - `tests/test-alloc.cpp`, `tests/test-pass45-determinism.cpp` ;
  - binômes historique/gardés : `ggml-alloc.c`, `ggml-backend.cpp`.
- Porté dans `I:\hexora\Mobiinfer-Fix` branche `fix/hx40-allocation-lifetime`
  (commits `1081a61e` allocateur + `d54424c6` test adapté) ; patch publiable :
  `hexora-oem/native/hexora-mobiinfer-hx40-hx41-perf.patch`.
- L’isolation `:qwen` est un contournement de robustesse, pas une correction HX40.
- Les 6 reloads à froid ne démontrent pas la correction de HX40 ; les 450 graphes
  valident le déterminisme du pass 4.5, pas la justesse numérique du modèle ; deux
  sorties greedy identiques valident la reproductibilité, pas la justesse.

## 2. Registre P53–P66 (risques à vérifier, pas bugs démontrés)

| ID | Risque | État / preuve | Action restante |
|----|--------|----------------|-----------------|
| P53 | Collision ou couverture insuffisante de l’empreinte FNV | Empreinte actuelle : op, `ne[4]`, racine de vue, `buffer_id`, sources. Ne couvre **pas** génération session/allocation, `scratch_experts`, lots DSP compilés, fences DMA, cache de graphes. | Étendre la clé (session_gen, alloc_gen, graph_epoch, tensor_uid, buffer mapping epoch) ; test collision/couverture. |
| P54 | Réallocation pendant un lot DSP actif | Non vérifié. `ggml-alloc` ne consulte pas les fences DSP. | Bail DSP/fence avant `ggml_vbuffer_free` ; test avec lot en vol. |
| P55 | Cache compilé conservant d’anciens offsets | Expériences `GGML_HEXAGON_COMPILED_BATCH_CACHE=0`, `GRAPH_CACHE_ENTRIES=1` n’ont pas supprimé HX40. | Comparer offsets batch compilé vs plan après reload ; invalider par génération. |
| P56 | Réponse IPC d’une ancienne génération | Chaque requête a un `reqId` unique (`AtomicInteger`) et `pending` est retiré au timeout ; une réponse tardive d’un id retiré est ignorée. Pas de numéro de génération processus dans la réponse. | Ajouter `serviceGeneration` dans la réponse + test réponse tardive. |
| P57 | Double démarrage concurrent de `:qwen` | `QwenEngineHost.ensureStarted` est idempotent sous verrou (`started`) ; `QwenProcessClient.ensureBound` sous verrou (`bound`). `onCreate` du service et `BridgeService.onCreate` appellent tous deux `ensureStarted`. | Test de rafale de `/qwen/start` concurrents + compteur de créations. |
| P58 | Rejeu de requête après mort du processus | Le client ne rejoue pas automatiquement une requête ; il renvoie `erreur: service :qwen indisponible/delai`. | Vérifier qu’aucun retry caché n’existe ; test requête pendant kill. |
| P59 | Fuite de mappings FastRPC après `kill -9` | `kill -9 :qwen` testé : processus recréé prêt ; mappings FastRPC non mesurés. | Lire `/proc/<pid>/maps` avant/après 30 kills, compter les mappings libcdsprpc/ion. |
| P60 | Gouverneur corrigé non connecté à l’ordonnanceur | `tools/thermal_governor.py` est autonome (JSONL, `--stop-command`) ; aucun lien avec l’ordonnanceur d’inférence. | Exposer la politique au superviseur `:qwen` (threads/draft/backend/arrêt). |
| P61 | Deux écarts numériques OpenCL F16 | ADD GPUOpenCL : 115/117 ; 2 échecs `ERR 1.25e-7` et `1.29e-7` > `1e-7`. | Analyse ULP/abs/rel vs oracle, kernel f16 concerné ; ne pas élargir la tolérance. |
| P62 | Greedy déterministe mais potentiellement incorrect | API locale `temperature=0` : 2 runs identiques `'1, 2, 3, 4, '` (12 tokens), ~1,2 s après chauffe. Aucune comparaison oracle. | Oracle CPU indépendant 40 couches, 16 tokens minimum. |
| P63 | Reload validé uniquement à froid | 6/6 cycles stop/start à froid (statut thermique 0), même `:qwen`. | 30 cycles à froid puis 30 après inférence à température normale, sous gouverneur. |
| P64 | Coût des transferts OpenCL/HTP | Non mesuré (aucun débit GPU ni transfert DMA). | Chronométrer setup/kernel/DMA/attente, matrice CPU/GPU/NPU. |
| P65 | Fragmentation IOVA après réallocation | Non mesuré. | Compter mappings/IOVA après réallocations et reloads. |
| P66 | Incompatibilité ABI entre nouvelles bibliothèques | Build natif avec allocateur en cours ; vérifier ELF arm64, `NEEDED`, SHA-256 avant installation. | Contrôle `llvm-readelf` + test sur appareil après strip. |

## 3. Mécanismes mémoire récupérés à croiser (sans réimplémentation aveugle)

### llama.cpp / Hexagon (référence à importer ou comparer)
- Mapping dynamique / sliding window FastRPC :
  `FASTRPC_MAP_FD_DELAYED`, `FASTRPC_MAP_FD_DELAYED_EXTENDED`, `prep_op_bufs()`,
  `htp_iface_munmap()`, buffers épinglés (KV/scratch), garde DDR 4 Ko,
  garde VTCM 128 octets.
- Correctifs/limites signalés : #27979 (stride DMA/queue), #29197 (DMA 64 bits),
  #30720 (corruption grands mappings HTP, v73), #19909 (mapping dynamique).
- PR #32144 (`9daa0aa2`) : fusion buffer FENCE, regroupement `alloc_tensor_n`,
  tri des buffers par taille, retry mmap transitoire, fallback
  `MAP_FD_EXTENDED` ; tests de fragmentation IOVA/alignement >1 Gio.
- Stub Hexagon v81 (`GGML_HEXAGON_STUB=ON`) pour tests structurels PC.
- PR #26501 (asynchrone), #28589 (row-split), #29974 (MatMul/Flash Attention),
  #30341 (CPY/CONCAT) : à importer/Comparer après le socle mémoire.

### JZ (`zhouwg/ggml-hexagon` self-build-jz) vs Qualcomm DSPQueue
- `GGML_HEXAGON_USE_MEMPOOL=ON` (JZ FastRPC mempool par offsets) vs `OFF`
  (DSPQueue officiel) ; mêmes noms de bibliothèques → vérifier SHA-256.
- Fichiers à lire : `ggml-hexagon-fastrpc.cpp`, `htp/entry.c`, `htp/dsp-ctx.h`,
  `htp/ggml_htp.idl`, `htp/main.c`, `htp/CMakeLists.txt`.
- Enseignement PR #27642 : mempool JZ n’est pas une solution universelle pour
  grands modèles (ex. Qwen3.5 9B -14,3 % décodage) ; ne pas l’appliquer sans
  oracle. Régressions à comparer avec HX40 : `998199e21` (UAF types de buffers),
  #26049 (sorties corrompues après maintenance caches DSP).
- Ancien état de référence local : `git_state_jz_fork.txt`,
  `device/full_jz_bench.sh`, `device/run_mtp_jz_tel.sh`,
  `profiler-v3/REPRODUCIBILITY.md` ; config historique `MBUF=3200`,
  `USE_MEMPOOL=ON`, `NDEV=1`.

### Mémoire multi-session / >4 Gio
- Campagnes historiques : Qwen3.5-9B D2-A-MTP 5,08 Gio ~16 tok/s,
  Marco-Nano 8B 4,36 Gio 26,72 tok/s (PMU 15,81), Qwen3.5-9B 7,30 Gio.
- Distinguer taille du modèle, RAM physique, RSS/PSS, VMEM, adressabilité
  cumulée multi-sessions/multi-mappings. `#3 ggml-hexagon-op15` (offsets tronqués
  2/4 Gio) et `1b5384d` à recroiser avec HX40.

## 4. Décisions et priorités

1. Terminer le build natif, contrôler SHA-256/ABI/`NEEDED`, sauvegarder les
   anciennes `.so`, installer et comparer HX40 avec/sans allocateur.
2. Désactiver le redémarrage automatique de `:qwen` pour les tests HX40 via le
   marqueur `files/qwen_no_restart` (présent → `/qwen/start` refuse et signale
   l’empoisonnement ; absent → comportement de secours normal).
3. Ouvrir les protections complémentaires P53–P59/P65 avant de conclure sur
   l’allocateur.
4. Priorité OpenCL (intégré dans `:qwen`), Vulkan en phase 2 expérimentale ;
   pas de troisième processus moteur.
5. Construire l’oracle CPU vrai Qwen4 40 couches (16 tokens d’abord, puis 256).
