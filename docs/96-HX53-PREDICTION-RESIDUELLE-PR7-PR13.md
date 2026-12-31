# 96 — HX53 : prédiction résiduelle PR #7 / PR #13 (hexora-npu-gpu) + ordonnanceur natif HX57

Date : 2026-12-31. Sources : `gat45/hexora-npu-gpu` PR #7
(`docs/router-residual.md`, commit `cdf44758`) et PR #13
(`docs/async-prefill-review.md`, commit `3ca3b49d`), lues via GitHub.
Aucun code Rust/C/DSP importé ; pistes à auditer avant reprise.

## 1. PR #7 — routeur suivant + correction résiduelle (advisory)

- Baseline PR #6 `fea64a61` ; désactivé par défaut.
- Projette le **routeur F32 suivant** sur l'entrée MoE courante ; avant ranking,
  ajoute `0.5 * (score brut réel - prédit)` de la position précédente pour
  chaque expert cible ; position 0 : aucune correction ; pas de prédiction au
  dernier layer pour le token suivant.
- Ne change **pas** poids, sampling, logits, ordre d'accumulation, mappings
  immuables ni ABI DSP.
- Au plus **2 candidats non résidents** reçoivent `POSIX_FADV_WILLNEED` (indice
  pas lecture terminée) ; pause supprime les hints mais pas la projection.
- Résultats host synthétiques (64x8 probe, 12 positions × 40 layers × 8
  routes, mock FastRPC, 7 runs alternés) :
  | Trace | PR6 matched/hints | Résiduel matched/hints | PR6 ms | Résiduel ms |
  |---|---|---|---|---|
  | Stable | 880/882 | 897/936 | 5,27 | 6,80 |
  | Rotating predictable | 0/242 | 897/936 | 9,21 | 10,05 |
  | Misleading | 0/242 | 0/312 | 8,06 | 9,28 |
- Limites : projection synthétique beaucoup plus petite qu'un routeur 256x2048
  réel ; le coût CPU hôte augmente (ex. stable +1,5 ms) ; sous trace
  « misleading » aucune prédiction correcte (ne pas supposer un gain).
- Gate appareil proposée : build client+runner par arbre, mêmes modèle/prompt/
  contexte/warmup/expert files, `HEXORA_NPU=1 HEXORA_BANK_MIB=433
  HEXORA_FEXP_SLOTS=0 HEXORA_BANK_PREFETCH=1 HEXORA_SENSITIVE_CPU=1
  --require-npu --chat --temperature 0 --max-new 128`, comparer
  `HEXORA_ROUTER_AHEAD=1` vs `HEXORA_BANK_AHEAD=1`, logs logits séparés,
  rejeter toute différence de logits ou baisse médiane de débit ; retester à
  >2051 positions de contexte.

## 2. PR #13 — prefill, streaming expert et revue cross-engine

- Variables opt-in : `HEXORA_PREFILL_BATCH=8` (micro-lots layer-major, clamp
  1..32 ; PLE force largeur 1), `HEXORA_PREFILL_DSP=1`,
  `HEXORA_MOE_FRAGMENT=3` (top-8 réservé une fois puis 3+3+2 ; dispatches
  supplémentaires peuvent coûter plus que sauver), `HEXORA_PREDICT=1`
  (projection gate layer suivant), `HEXORA_RESIDUAL_BETA=0.75` (lissage
  `actual - predicted`, consommé une fois), `HEXORA_TRANSITIONS=1`
  (transitions par layer destination + expert précédent, prioritaire sur
  PREDICT), `HEXORA_ASYNC=1` (reader privé ≤64 Mio, copie dans slots réels à
  la demande, fallback pread synchrone, limite additionnelle au bank budget,
  un slow reader peut dupliquer l'I/O).
- Le multi-row prefill désactive le lookahead spéculatif ; aucun prédicteur ne
  change le routage.
- Résultats : 45 tests Rust, 6 harnais Python (dont lifecycle mapping, largeurs
  2..32, stale-file, ordre 3+3+2, rejets oracle), profiler 81 chunks
  synthétiques ; parité bitwise largeurs 1/2/3/8/16/32 sur fixture SSM 2
  couches (pas attention/PLE/réel matériel).
- Perf CPU synthétique sur 3 runs alternés (64 tokens input) :
  3769,9→3459,9 tok/s (−8,22 %, contrôle decode −8,20 %),
  3956,1→4148,8 (+4,87 %, contrôle +6,75 %),
  4008,1→4377,1 (+9,21 %, contrôle −3,75 %) ; runs antérieurs +18,99 % et
  +11,96 %. **Aucun gain fiable établi**, pas de matériel Qualcomm/CPH2747.
- Limites : DSP QSA hors contexte dense, fusion full-layer, HMX GEMM natif et
  isolation concurrente restent ouverts.

## 3. Ce que ça apporte à HX53

- HX53 Shadow S0–S5 manque la **prédiction inter-couches** : PR #7 fournit un
  mécanisme simple (projection routeur suivant + biais résiduel 0.5, ≤2 hints
  `WILLNEED`) ; PR #13 fournit les variantes `PREDICT`, `RESIDUAL_BETA`,
  `TRANSITIONS`, `ASYNC` et les compteurs/protocoles de comparaison.
- À reprendre **un axe à la fois**, sans importer le code :
  1. reproduire la projection/les hints sur nos traces HX53/HX54 (40 couches,
     rangs exacts) et mesurer le coût CPU hôte avant tout gain ;
  2. capturer les routes réelles, vérifier logits/routes/tokens après rollback
     et intervalles UFS/HTP ; isoler `PREDICT`, `TRANSITIONS`, `RESIDUAL_BETA`,
     `ASYNC` et `FRAGMENT` (ne pas empiler) ;
  3. comparer l'approche projection (PR #7/#13) aux transitions causales ToRc
     et à l'historique Inkling (experts épinglés sur prompt de calibration
     disjoint, évaluation sur prompts inédits) ;
  4. gate Red Team : rejeter si logits diffèrent, si lectures dupliquées
     augmentent, si le coût CPU dépasse le gain I/O, ou si l'occupation DSP
     n'est pas mesurée par intervalles réels ; résultats CPU variables PR #13
     à ne pas confondre avec un gain device.

## 4. Ordonnanceur natif HX57 (prototype)

- Branche `codex/hx57-native-20261231` (worktree `I:\hexora\hexora-hx57`) :
  `tools/hx57/native/{gen_vectors.py,native_main.cpp,test_native.py,README.md}`.
- Python oracle `Scheduler.assign()` → table précalculée clé FNV-1a → partition
  8 rangs ; C++ valide/évalue timeline (files HTP/GPU, cœurs Prime, UFS,
  borne DDR suffixe, sync, réduction) ; fallback énumération exacte.
- Test local : **64/64 hits, 0 miss, 0 fail** (clés + partitions + ms à 1e-6),
  fallback **64/64 exacts** ; ~**2,8 µs** lookup+validation natif vs
  ~**2 008 µs** `Scheduler.assign()` Python (microbenchmark synthétique).
- Limites : clé = état complet → mémoïsation par état (pas prédiction),
  vecteurs synthétiques, aucune mesure matérielle/DVFS/DMA ; à relier aux
  traces réelles et à un fallback borné avant intégration.
