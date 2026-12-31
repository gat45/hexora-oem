# 90 — HX57 : exécution hétérogène coopérative HTP + Adreno + CPU + DMA

Date : 2026-12-31 — Statut : **REVISE / planifié, parqué derrière HX54**.
HX57 n'est pas un nouveau système isolé : c'est la **convergence des acquis
historiques** (memoirMd : Runtime Governor, STAIR, ORX, Tandem, profils
Snapdragon, Jarvis HTP v81, etc.) avec HX53 (UFS/prefetch) et Hexora
(HTP + oracle + DFlash2). Aucune implémentation avant clôture HX54.

## 0. Réutilisation des acquis historiques — memoirMd

Source : <https://github.com/gat45/memoirMd> (`README.md` et index). Corpus
recensé : ~5 246 rapports complets, 1 750 Geniex Harness/Governor/STAIR,
480 benchmarks Hexagon/NPU, 271 Jarvis HTP v81, 248 KanTV/ggml Hexagon,
235 Tandem/cache, 179 assistant hybride OP15, 95 profilage Snapdragon,
63 Adaptive XDNA Runtime, 58 reverse NPU, 46 Oracle Skill Lab, 43 Runtime v2,
38 SoC Pathfinder.

| Corpus memoirMd | Apport à réutiliser dans HX57 |
|---|---|
| `rapports/geniex_harness/` | Governor adaptatif, STAIR, modèle de coût EMA, état matériel |
| `rapports/snapdragon_profiling/` | Fréquences, occupation, contraintes CPU/GPU/DDR/HVX/HMX |
| `rapports/tandem-scratch/` | Coopération des moteurs, cache/partage |
| `rapports/jarvis_v81_port/` | Runtime HTP v81, erreurs connues, intégration Hexagon |
| `rapports/adaptive-xdna-runtime/` | Ordonnancement adaptatif de runtime |
| `rapports/soc-pathfinder/` | Exploration des chemins matériels |
| `rapports/oracle-skill-lab/` | Validation numérique / oracles |
| `rapports/reports-op15-hexagon/` | Historique des performances NPU |
| `rapports/reverse_npu/` | Fonctionnement Hexagon/HTP |

Rapports historiques prioritaires à relire avant toute ligne de code :
- `PLAN_RUNTIME_GOVERNOR_20260825.md` — sélection dynamique des runtimes ;
- `PROFILE_Q5_K_M_SM8850_COMPLETE.md` — performances par backend ;
- `PROFILING_Q4_VS_Q5_2026-08-23.md` — quantification/précision/débit ;
- `SYNTHESE_PROFILAGE_V81_QAIRT_248.md` — runtime HTP v81 et erreurs connues ;
- `plan_geniex_ameliore.md` — architecture GenieX.

### Détails concrets extraits (valeurs historiques à recalibrer sur CPH2747)
- **`governor/cost_model.py`** : modèle à deux termes —
  `tps = 1 / (bytes_total_gb / bw_eff_gbs + n_ops * c_par_op_s)`.
  Prefill/1er passage : termes bande passante (poids lus DDR) ; décodage :
  poids résidents → KV/activations + **coût fixe par opération/RPC**
  (`n_ops` ≈ 730 RPC/token, `c_par_op` ≈ 204 µs/op historique 9B D2 Q8 ;
  `bw_eff` ≈ 32,4 GB/s) ; calibration EMA **par backend** (reset si driver ou
  thermique change ; seuil de recalibration 20 %). Ne pas reprendre ces
  constantes telles quelles : recalibrer Qwen4/HTP v81/OpenCL/cpus.
- **`governor/state.py`** : snapshot reproductible — `trace_id`, modèle,
  version harnais, backend, `device_map`, précision, `ngl`, seed,
  `context_len`, `previous_decision`, `thermal_state` (`hot` > 70 °C,
  `warm` > 55 °C, sinon `cool`), `hardware_summary` (soc, root, selinux,
  `governor_crit`). À mapper sur l'état matériel HX57 (fréquences, files,
  résidence, bande passante, thermal).
- **Runtime Governor APK** : phases P1 métriques (`HardwareGovernor.kt` JSON
  `/governor/state`), P2 modèles (quantize + alignement `ne[0] % 32`),
  P3 sélecteur GGML-JZ / QAIRT-GenieX / MNN avec provenance md5 binaire +
  skel + version, P4 boucle PC (orx A–L, `causal.json`, cost_model EMA).
  Risques notés : SELinux enforcing, conflits sessions HTP
  (`NpuHardwareLock.mutex`), ubatch > 31 historiquement risqué (v79),
  thermique > 70 °C = run invalide.
- **`orx_bridge.py`** : chaque variante devient un nœud d'expérience orx
  (titre/description/parent, statut, runs, littérature) — modèle de traçabilité
  pour HX57 (`causal.json` bloc attribution des gains).
- **STAIR** (`stair_index.py`, `stair_query.py`, `stair_agent.py`) : index
  hiérarchique des rapports (titres/breadcrumbs/lignes, ~1088 docs/10 139
  sections), dossiers de preuves avec statuts confirmé/réfuté/hypothèse/
  inconnu et dates/versions ; utile pour retrouver les acquis memoirMd sans
  réinventer une mémoire documentaire.
- **Profils Q4_0 vs Q5_K_M et synthèse v81 QAIRT** : Q4_0 retenu comme
  meilleur compromis avec HTP 1024 Mio (Q5_K_M : 1,6 tok/s prefill / 0,44
  décode), Qwen3-8B ≈ 17,2 tok/s via QAIRT ; erreurs historiques documentées
  (`0x80000406` skel/ADSP_LIBRARY_PATH, patchs binaires SSM, SELinux,
  `rpcmem`/DMA-BUF, deadlock dspqueue) — **limitations liées aux versions de
  l'époque**, à re-vérifier avant toute conclusion v81 actuelle.
- **Attention bugs/erreurs** : ces scripts et rapports contiennent des
  hypothèses, valeurs d'un autre modèle/backend et des cas non résolus ;
  réutiliser le schéma/la méthode, pas les constantes sans recalibration ni
  tests (cf. `cost_model` isolation backend, TODO ToRc/Inkling).

### Briques Runtime Governor déjà identifiées
| Brique | Fonction | Réutilisation HX57 |
|---|---|---|
| `Diagnostics.kt` | Diagnostics matériels | Télémétrie |
| `HardwareMonitor` | Surveillance thermique CPU/GPU/DDR/HVX/HMX | Arbitrage thermique |
| `AppDiagnostics` | État applicatif | Supervision |
| `LlamaJni` / `SnapNPU` | Interface moteur Hexagon | Pilotage HTP |
| `NpuHardwareLock` | Coordination des sessions HTP | Synchronisation (conflits de sessions HTP déjà connus) |
| `HardwareGovernor.kt` | Métriques/état | Base du Resource Arbiter |
| `governor/state.py` | Schéma d'état matériel | État unifié HX57 |
| `governor/cost_model` | Modèle de coût EMA | Affectation dynamique par phase |
| `causal.json` | Attribution des gains | Analyse des performances |
| `ORX A–L` | Matrice expérimentale | Validation des politiques |

### Mécanismes historiques déjà jugés inutiles (à ne pas refaire sans preuve)
- Pool SMMU : aucun gain de décodage rapporté.
- NOP guard sans kernels correspondants.
- Benchmarks sans identification des binaires exécutés.
- Conflits entre sessions HTP (à traiter via coordination, pas en les ignorant).
- Corruption historique avec certains grands ubatch sous v79 — **limitation
  historique liée à v79**, pas une règle automatique pour v81.

### Autres sources historiques à réutiliser (avec prudence bugs/erreurs)
- **ToRc-Android** (`E:\ToRc-Android`) : `docs/predictive-moe-governor.md`
  (clé de profil complète, timelines par couche, prédiction + correction en
  ligne, hystérésis/dwell/backpressure, anti ping-pong, validation ABBA et
  critères énergie/latence), `docs/shared-buffer-sync.md` (pipeline 2 slots,
  propriété/completion explicites, fences externes, ne jamais retirer les
  barrières de correction), `docs/shared-buffer-validation.md` (DMA-BUF
  CPU/GPU/HTP, versions firmware/drivers, baseline copie explicite),
  `TODO_SM8850.md` (parité bit-à-bit, pièges MTP/swap/mémoire/PLE/KLAY,
  résultats MTP et campagnes 25/12), `AGENTS.md`/`SPEC.md` (déterminisme logits
  à tout nombre de threads/block size). À auditer : le TODO contient des
  essais échoués, des hypothèses non validées et des bugs historiques.
- **Inkling-2-mini** (`I:\hexora\inkling-2-mini-master`) : `README.md`,
  `PLAN_INKLING_20261206.md`, `PLAN_ORDONNE_20261206.md`, `reports/*2026-12-06*`
  (ETAT, RAPPORT, QUANTIFICATIONS, M5/FORKS, SOC_PROFILER, VALIDATION_MEMOIRMD,
  BENCH_MMID), `XS_V2_20261206.md` : enseignements de quantification/blocs
  (ne0=1152 : seuls Q4_0/IQ4_NL/Q8_0/MXFP4/Q2_0/Q1_0 valides ; K-quants
  interdits sur down), boucle ×3 → MUL_MAT_ID ×3, anomalie M=1 vs M=3,
  working set non résident (`majflt/token`), empreinte NVFP4 18,18 GiB,
  réconciliation profiler-v3 (13 variantes divergentes) et validation
  MEMOIRMD. Code/tests sont des indices à re-vérifier sur CPH2747.
- **`E:\memoirMd-main` (corpus complet)** : index `rapports/INDEX_RAPPORTS_COMPLET.md`,
  `INDEX_RAPPORTS.md`, `fiche.json`, `MANIFESTE_PUBLICATION.json` ; dossiers
  `geniex_harness/` (docs `FONCTIONNEMENT_RUNTIMES_20260826`,
  `LEVIERS_OPTIMISATION_MTP_GRAPHE_20260829`, `GUIDE_REPRODUCTION_NPU_HTP_20260829`,
  `CHECKLIST_NPU_QUALCOMM_20260830`, `INCIDENT_BINAIRE_JZ_20260825`),
  `reports-op15-hexagon/`, `jarvis_v81_port/`, `kan-ggml-hexagon/`,
  `tandem-scratch/`, `snapdragon_profiling/`, `soc-pathfinder/`,
  `reverse_npu/`, `oracle-skill-lab/`, `archive_16tps_20260902/` ; préférer
  l'index/STAIR pour cibler, vérifier versions/hash, ne pas reprendre les
  binaires ou secrets non publiés.
- **`E:\coloros` (ColorOS/OOS + audits REA CPH2747)** : dossier device/OEM —
  dumps EU/CN, `REA_CPH2747_INTERCONNECTION_AUDIT_20261101_202350` (identité
  OOS16/Android16/sdk36, kernel, SELinux, Binder/HAL/packages, nodes),
  `REA_EFFECTS_20261101_202620` (snapshots idle/workload/post read-only),
  `REA_LIVE_AUDIT_20261101_202820` (audit runtime read-only),
  `policy_cph2747.bin`, scripts `rea_cph2747_*.py`. Règles : lecture seule,
  pas de flash/modif partition, pas de conclusion d'exploitabilité depuis une
  simple présence de service/node, observations liées au firmware booté, ne
  pas mélanger EU/CN/OOS16, ne jamais appeler `IKeymintExt` provisioning/lock,
  ne pas partager d'identifiants. Utile pour le contexte OEM/thermique/
  interfaces device (ex. `/dev/kgsl-3d0`, FastRPC/HAL) mais aucune valeur
  mesurée ne remplace une mesure CPH2747 actuelle.
- **Outils d'observation à remettre à jour (Blood/profilers/oracles)** :
  - Blood (`tools/blood_oracle`, Blood 0.0.28, oracle secondaire HX50) :
    étendu le 2026-12-31 aux types 6–9 (HX54 : copies `a == b`,
    propositions/vérifications, restaurations appairées, agrégats) et au
    type 10 (HX57 : bornes de split, thermique, GPU/cœurs CPU) ;
    `hx54_replay.py` vérifie `hx54.trace` + `p4.json` sans import du parseur
    de production (36/36 essais complets de la campagne 3 acceptés). Reste à
    écrire l'adaptateur HX57 (décisions réelles de split, somme déterministe
    des partiels, marge/arrêts thermiques) et à raccorder les profilers.
  - Profilers : réconcilier `profiler-v3` (`E:\memoirMd-main\rapports\profiler-v3-repo`,
    `profiler_v3_complet_2026-09-19`, Inkling `RAPPORT_SOC_PROFILER`) avec les
    traces HX54/HX53 ; garder une version auditée et non perturbante.
  - Oracles : `d2_live_oracle.py`/`npu_full_monitor.py` et `cache_oracle.py`
    à adapter au CPH2747 v81 (2 Prime + 6 Performance, DVFS/thermique,
    UFS/LPDDR, sessions HTP) ; ne jamais lancer deux profilers/oracles pendant
    une mesure P4.
- **Règle générale** : tout code ou rapport historique **peut contenir des
  erreurs et des bugs** (exemples : builds cassés, variantes divergentes,
  benchmarks non reproductibles, buffers/src mal bornés, résultats d'un autre
  SoC). Avant réutilisation : lire le code source, identifier la version et la
  licence, reproduire les tests, comparer aux mesures réelles, corriger sur
  branche dédiée avec test de non-régression ; ne jamais copier un chiffre ou
  un correctif sans vérification.

### Expériences redondantes à éviter
| Connaissance acquise | Décision HX57 |
|---|---|
| Contention LPDDR | Intégrer directement au modèle de coût |
| Coût UFS dominant | Prioriser HX53 (prélecture/recouvrement) |
| 34 tok/s sur P0 chaud | Référence spécifique P0 chaud uniquement |
| GPU Q8 non bit-exact | Ne pas activer sans validation numérique |
| Pool SMMU sans gain historique | Ne pas réintroduire sans justification nouvelle |
| Coût d'initialisation OpenCL | Garder des ressources/contextes persistants si rentable |
| Draft DFlash2 minoritaire | HX56 (draft GPU seul) reste secondaire |
| Conflits de sessions HTP | Réutiliser `NpuHardwareLock`/coordination |

## 1. Principe d'exécution coopérative

La sortie MoE est une somme d'experts indépendants :

`y = Σ_{r=0..7} w_r · down_r(SiLU(gate_r·x) ⊙ (up_r·x))`

Répartir les 8 rangs en **ensembles disjoints** entre HTP, GPU Adreno et CPU :
- **ne plus recalculer les 8 experts sur HTP** comme HX52 guard ;
- **distinguer** une lecture UFS unique (un expert chargé une fois) des accès
  LPDDR multiples (chaque moteur relit ses poids depuis son cache/SRAM) ;
- recomposer les partiels dans un **ordre fixe et déterministe** ;
- HTP garde l'**autorité numérique** sur le graphe complet et les tokens
  définitifs ;
- garde de marge : si la marge top-1/top-2 est sous le bruit inter-moteurs,
  **recalculer la référence** (HTP/graphe complet) au lieu de modifier
  arbitrairement le token.

### Affectation dynamique (pas de split fixe)
`6/2` ou `4/2/2` ne sont que des points de départ. Pour chaque expert et chaque
couche, l'ordonnanceur évalue :

`T_expert = T_attente + T_lecture + T_transfert + T_calcul + T_sync`

Le modèle de coût doit intégrer : fréquences réelles, latence de réveil DVFS,
files d'attente, résidence des poids (HTP/GPU/CPU/page cache), transferts
DMA-BUF, bande passante disponible, dépendances entre opérations et budget
thermique partagé (non strictement constant). Les experts froids ne vont sur
GPU/CPU que si le coût réel de disponibilité + transfert est inférieur au coût
d'attente HTP.

## 2. Snapdragon 8 Elite Gen 5 : 2 Prime + 6 Performance

Le SoC a **2 cœurs Prime et 6 cœurs Performance (Oryon)** — pas de cœurs
d'efficacité « LITTLE » classiques. L'affectation ci-dessous est une
**hypothèse initiale à tester**, pas une configuration validée :

| Phase | Prime | Performance | GPU | HTP |
|---|---|---|---|---|
| Prefill | 1 | 1–2 | selon charge | prioritaire |
| Lecture experts UFS | 0–1 | 1–3 | selon disponibilité | calcul courant |
| MoE chaud | 1–2 | 0–2 | experts complémentaires | experts résidents |
| MoE froid | 1 | 2–3 | selon contention | experts disponibles |
| DFlash2 | 1–2 | 0–2 | candidat | selon dépendances |
| Checkpoint | 1–2 | 0–1 | repos | attente |
| Rollback | 1–2 | 0–1 | repos | synchronisation |
| SSE | 0 | 1 | disponible | calcul suivant |

Règles :
- threads experts CPU sur **Prime** (+ Performance seulement si nécessaire) ;
  threads I/O/prefetch sur Performance ou nice bas ;
- `KMP_BLOCKTIME=0`, `OMP_WAIT_POLICY=PASSIVE`, `KMP_AFFINITY=disabled` déjà en
  place pour éviter le spin pendant HTP/GPU ;
- `PerformanceHintManager` (ADPF) pour les phases CPU critiques ;
- changements de fréquence/cœurs avec **hystérésis** et prise en compte de la
  latence DVFS ; grouper les lots GPU pour amortir montée en fréquence/OpenCL ;
- thermique : budget partagé modélisé ; `thermal_status ≥ 2` → réduire le
  split CPU, suspendre GPU/HX56 ; `≥ 3` → arrêt ;
- root (diagnostic seulement, à restaurer) : `cpufreq`/`kgsl`/DDR ; sans root
  ne piloter que threads/affinité/ADPF et mesurer les fréquences réelles ;
- HTP : priorité FastRPC, autorité numérique, ne pas le concurrencer avec du
  spin CPU ; réutiliser `NpuHardwareLock` pour les sessions.

## 3. Matrice H0–H5 et gates

| Étape | Configuration | But |
|---|---|---|
| H0 | HTP seul | référence tokens/débit |
| H1 | HTP + CPU, split initial 6/2 | valider le split sans GPU |
| H2 | HTP + GPU, split initial 6/2 | intégrer Adreno |
| H3 | HTP + CPU + GPU, split initial 4/2/2 dynamique | utiliser tout le matériel |
| H4 | H3 + prefetch UFS HX53 | attaquer les défauts froids |
| H5 | H3/H4 + draft GPU | seulement si le draft reste un goulot |

Gates :
- **G0** : HX54 clos (déterminisme du plan + garde de marge, référence greedy
  P4 stable) et `docs/87` publié.
- **G1/G2** : P4 ×4 est un **test éliminatoire** (pas une preuve de stabilité
  générale) ; 100 % tokens identiques, zéro divergence, zéro erreur CRC ;
  ensuite 10 prompts ×4 avant toute conclusion.
- **G3** : gain marginal positif par moteur ajouté, **supérieur à la
  variabilité naturelle des mesures** (pas un seuil de 3 % arbitraire sans
  intervalle/dispersion) ; sinon retirer le moteur.
- **G4** : vérifier UFS/lu une seule fois par expert, recouvrement réel par
  intervalles horodatés (pas `before_demand_ns`), sans double comptage.
- **G5** : aucun réglage de fréquence non reproductible/non restauré.

## 4. Métriques

Tokens validés, identité vs H0, premier index de divergence, marge top-1/top-2
minimale ; temps par phase (HTP, GPU soumission→fin, CPU, I/O, attente,
recouvrement réel) ; débit validé, ms/token, TTFT, acceptation DFlash2,
rollback ; fréquences réelles CPU par cluster/GPU/HTP/DDR si exposée,
température, puissance/énergie, `MemAvailable`, défauts/octets lus ; matrice
rang d'expert → moteur et gain marginal.

## 5. Risques Red Team

- LPDDR partagée et thermique zero-sum : mesurer le gain marginal, arrêter un
  moteur s'il dégrade le pas ; ne pas confondre occupation et gain.
- Précision inter-moteurs : Q8/Q4_0 GPU non bit-exact ; garde de marge et
  recalcul de référence HTP obligatoires.
- Doublons de lecture UFS/LPDDR ; synchronisation/DMA-BUF ; conflits sessions
  HTP (`NpuHardwareLock`).
- Changement de politique interdit au milieu d'un token/verify.
- Ne jamais publier 34 tok/s (P0 chaud) ni le débit HX54 instrumenté comme
  débit général.

## 5bis. Prototype hors appareil — état au commit `249bcc6`

Branche `codex/hx57-cooperative-20261231`, commit **`249bcc6`** (après
`1d0d25b` / `1ddad28`), worktree local `I:\hexora\hexora-hx57`.
Tests rejoués localement : **26/26 OK** (`python -B -m unittest discover -s tools/hx57`).

### Six problèmes corrigés (commit 249bcc6)
| Problème | Correction |
|---|---|
| Expert chaud bloqué derrière une lecture UFS | priorité aux experts disponibles (`dispatch_order`, rangs prêts d'abord) |
| DDR supposée disponible avant la fin des lectures | dépendances temporelles (borne DDR après disponibilité UFS) |
| Calibration GPU réutilisée sur un autre profil | isolation modèle/driver/thermique/profil |
| Mélange bande passante effective et indépendante | séparation des calibrations (bw effective vs bw indépendante) |
| Transfert inter-moteurs supposé gratuit | coût explicite obligatoire `transfer_ms` pour moteur non mappé |
| Métadonnées de résidence incomplètes | validation identités/rangs/slots physiques, budget/slots |

### Gain démontré (simulation seulement)
- Scénario synthétique 2 experts, dont 1 lecture UFS 10 ms :
  - ancien scheduler **20 ms** → nouveau **11 ms** → **−45 %**.
- **Uniquement ce scénario synthétique** ; aucune mesure appareil HTP/GPU/UFS
  ni intégration native. Ne pas présenter comme gain CPH2747.
- Le contrat de rejeu exige : 8 rangs exacts, `expected_ranks` pour petits cas
  synthétiques, recalcul de référence si marge absente/non finie/≤ seuil,
  snapshot immuable par frontière de couche, profil distinct par modèle/binaire/
  largeur de lot/session, résidence issue des mappings/slots physiques validés
  par le pager (jamais de la fenêtre logique 160), une lecture froide par
  expert en ordre de rang sur file UFS commune, `read_bytes` = demande logique
  seulement, files/barrières mesurées depuis traces (pas de conversion
  d'occupation en délai fictif), pas de prédiction DVFS implicite.

### Limites structurelles restantes (Red Team)
| Priorité | Limitation |
|---|---|
| P0 | 6 561 partitions trop coûteuses pour intégration native directe |
| P0 | pas de validation matérielle des synchronisations DMA |
| P0 | pas de mesure réelle du recouvrement HTP/GPU/UFS |
| P1 | bande passante LPDDR encore modélisée par une borne optimiste |
| P1 | latence de changement de fréquence DVFS non prédite |
| P1 | générations des buffers vérifiées par le producteur attendu, pas par le scheduler |
| P1 | pas de prédiction inter-couches intégrée |
| P1 | pas de gestion des lectures spéculatives inutiles |

### Prochaine optimisation recommandée
- Construire un **ordonnanceur natif rapide** prenant le prototype Python
  comme **oracle de référence** : sélection d'une répartition précalculée
  selon couche, experts résidents, fréquences, files d'attente et pression
  mémoire (éviter l'énumération 3^8 en boucle native).
- **Prototype natif fait (2026-12-31)** : branche `codex/hx57-native-20261231`
  (`I:\hexora\hexora-hx57\tools\hx57\native`), 64/64 partitions identiques à
  l'oracle Python via table précalculée, fallback 64/64 exact, ~2,8 µs vs
  ~2 008 µs ; détail `docs/96`. Reste : table issue de traces réelles,
  prédiction inter-couches PR #7/#13, validation matérielle.
- Compléter HX53 avec les mécanismes de **prédiction résiduelle** des
  PR [#7](https://github.com/gat45/hexora-npu-gpu/pull/7) (`router-residual.md`,
  projection du routeur suivant + correction, routes exactes conservées,
  évaluer coût CPU/gaspillage) et
  [#13](https://github.com/gat45/hexora-npu-gpu/pull/13)
  (`async-prefill-review.md`, `lookahead.rs` consomme le résidu par couche,
  lecture hôte bornée, fragmentation/prefill causal, résultats CPU variables ;
  isoler les axes et vérifier le token suivant).
- Avant activation : comparer H0 vs H0+HX53, vérifier logits/routes/tokens
  après rollback et intervalles réels 40 couches, puis mesurer sans
  instrumentation à température/résidence comparables.

## 6. Gouvernance et prochaine action

**REVISE** : HX57 converge Governor + STAIR + ORX + Tandem + HX53 + Hexora.
Le prototype Python est validé (26/26) comme oracle hors ligne, avec 6
correctifs et un gain synthétique 20→11 ms (-45 %) qui ne préjuge pas du
CPH2747. Prochaine action : ordonnanceur natif rapide (répartition
précalculée) + prédiction résiduelle PR #7/#13 pour HX53, puis clôture HX54,
mesures H0/H1 avec garde numérique et recouvrement matériel mesuré.
