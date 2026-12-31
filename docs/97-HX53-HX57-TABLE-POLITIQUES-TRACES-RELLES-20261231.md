# HX53/HX57 — table de politiques depuis traces réelles et axe résiduel PR #13

Date : 2026-12-31. Branche : `codex/hx57-real-policy-20261231` (commit `f6531e4`).
Fichiers : `tools/hx57/trace_policy.py`, `tools/hx57/residual_trace_eval.py`.
Sorties hors Git : `I:\hexora\hexora-hx57\.tmp\hx57_policy_traces\`
(`policy_traces.jsonl`, `summary.json`, `residual_trace_eval.json`).

## 1. Table de politiques issue des captures réelles

### Sources

| Capture | Contenu | États extraits |
|---|---|---:|
| `hx54-full-961f.../r1-T5` | P4, decode `VERIFY` fenêtre 1, époques 3+ | 240 |
| `hx54-full-961f.../r1-T4` | idem | 240 |
| `hx54-full-961f.../r1-T3` | idem | 240 |
| `hx52-p4-20261231/p4-guard` | idem | 240 |

Chaque état = un couple (époque de decode, couche 0–39) : 960 états, 40 couches
couvertes, 0 erreur d'assignation `Scheduler`.

### Ce qui vient réellement des traces

- couche, phase (`VERIFY`), top-8 route (`RT2`), résidence **avant** lookup
  (`L`, masque `res`, 114–135 experts résidents/layer) et hits/misses (`L`) ;
- snapshots physiques `S` : chunks `backed`, slots, experts résidents après
  chargement (les `S` incluent les experts manqués, donc la résidence pré-lookup
  vient de `L` et non de `S`) ;
- pression mémoire `sensors.json`, temps HTP/fenêtre et collecte `hx52.trace` ;
- taille d'expert déduite des `P ... bytes` du pager (`p4.pagerlog`).

### Ce qui reste modélisé (jamais présenté comme mesuré)

- fréquences CPU/GPU/HTP : valeurs de profil par défaut, **non tracées** ;
- facteurs de calcul GPU/CPU = 1,5×/2,5× HTP ; latence UFS 1,0 ms ;
- bande passante UFS 1,8 Go/s et DDR 32 Go/s ;
- les slots sont déduits du tri des bits résidents, pas des identifiants
  matériels de slot.

### Résultat agrégé

960 états, **14 partitions** distinctes (sur 8 rangs), appareils assignés :
HTP 5 523, GPU 1 430, CPU 727.

| Partition (rangs 0–7) | États | ms moy. estimés | io ms moy. | misses moy. |
|---|---:|---:|---:|---:|
| `HHHHHHHG` | 216 | 3,433 | 3,296 | 3,338 |
| `HHHHHHHH` | 176 | 2,841 | 2,704 | 2,710 |
| `GGGGCCCC` | 154 | 0,559 | 0,000 | 1,403 |
| `HHHHHHGG` | 117 | 0,442 | 0,000 | 1,470 |
| `HHHHHHGH` | 115 | 3,209 | 3,121 | 2,861 |
| `HHHHHGHH` | 63 | 2,450 | 2,361 | 2,619 |
| `HHHHGHHH` | 30 | 3,462 | 3,371 | 3,333 |
| `HGGGCCCC` | 26 | 0,530 | 0,000 | 1,308 |
| `HHHGHHHH` | 21 | 2,353 | 2,266 | 1,714 |
| `HHGHHHHH` | 15 | 2,074 | 1,983 | 3,000 |
| `HGHHHHHH` | 12 | 2,566 | 2,479 | 2,500 |
| `HHHHHGGC` | 7 | 0,442 | 0,000 | 2,286 |
| `GHHHHHHH` | 6 | 2,067 | 1,983 | 2,500 |
| `HHHGGGGG` | 2 | 2,078 | 1,983 | 3,000 |

866/960 états ont au moins un expert froid. Les états sans miss (io = 0)
restent sur HTP/HTP+GPU/CPU selon le coût de calcul modélisé. Toute activation
matérielle reste `REVISE` : ces ms sont une estimation du modèle, pas une
mesure CPH2747.

## 2. Axe résiduel PR #13 (transitions inter-couches)

Prédicteur hint-only : table de co-occurrence des top-8 experts entre couche
`l` et `l+1`, apprise sur 18 séquences (3 captures), testée sur 6 séquences
(capture `p4-guard`), plafond 2 hints non résidents par couche, **sans jamais
modifier les routes**. 39 transitions × 6 séquences = 234 couches testées.

| Métrique | Valeur |
|---|---:|
| Couches testées | 234 (40 couches, 39 transitions) |
| Experts froids réels (`cold_actual`) | 234 |
| Hints émis (≤2/couche) | 406 (1,74/couche) |
| Hints utiles | 195 |
| Hints gaspillés | 211 (0,90/couche) |
| Précision des hints | 48,03 % |
| Rappel sur experts froids | 83,33 % |
| Recouvrement top-8 entre couches adjacentes | moyenne 0,171 ; 84,2 % des paires = 0 |

Lecture : le prédicteur de transition retrouve 83 % des experts froids mais
avec ~0,9 hint gaspillé par couche, soit 211 lectures/prélectures inutiles
potentielles sur 234 transitions. Sans gate de latence réelle, le coût de ces
gaspillages (I/O dupliquée, bande passante) peut annuler le bénéfice : c'est
exactement la limite déjà identifiée pour PR #7/#13. La porte « prélecture
utile » n'est donc pas franchie.

### Gates

| Gate | État |
|---|---|
| Routes inchangées (offline) | ✅ prédicteur absent du moteur, traces intactes (SHA256 des `p4.txt` consignés) |
| Gate logits | ⏳ **PENDING_HARDWARE** — aucun logit calculé, prédicteur absent de l'APK courant |
| Gate intervalles réels | ⏳ **PENDING_FRESH_CAPTURE** — les traces n'ont pas d'horodatage par expert (arrivée/lecture) |

Aucun déploiement n'a été fait sur le téléphone (gouvernance : aucun
déploiement sans autorisation). Les gates matériels restent donc ouverts et
aucun gain de latence n'est revendiqué.

## 3. Limites honnêtes

- Les séquences d'entraînement et de test viennent du **même prompt P4** (variantes
  T3/T4/T5 et p4-guard) : le rappel 83 % ne généralise pas à un prompt neuf.
- Les facteurs GPU/CPU et les fréquences n'ont pas été mesurés dans ces traces ;
  la table est utile pour le replay et le choix de partitions, pas comme preuve
  de gain.
- Le prédicteur testé ici est la co-occurrence inter-couches (piste PR #13).
  La projection routeur F32 + biais résiduel 0,5 et `POSIX_FADV_WILLNEED`
  (PR #7) n'est pas implémentée dans ce prototype.
- `trace_policy.py` et `residual_trace_eval.py` sont hors moteur et n'activent
  rien dans l'APK.

## 4. Reproduction

```
cd I:\hexora\hexora-hx57
python -B -X utf8 tools\hx57\trace_policy.py
python -B -X utf8 tools\hx57\residual_trace_eval.py
python -B -X utf8 -m unittest discover -s tools\hx57   # 34/34 OK
```

## 5. Correction de la clé native HX57 (suite revue Red Team)

Le prototype `1d582f5` tronquait les temps en ms (`int()`), fixait la couche à
0 et omettait fréquences/files/historique. Corrigé sur la branche
`codex/hx57-real-policy-20261231` :

- clé en virgule fixe : ms → ns (`1e6`), MHz → kHz (`1e3`), GB/s → `1e6`,
  ratios (`busy`, hystérésis) → `1e9` ;
- clé complète : couche, phase, disponibilité, fréquences et références
  CPU/GPU/HTP, files et synchronisations (3 appareils), UFS, DDR, mémoire,
  géométrie de cache, état précédent (`prev[8]`, dwell, force) et hystérésis ;
- hystérésis Python reproduite dans le repli natif (table indexée par l'état
  incluant l'historique) ;
- contre-exemple permanent : file GPU 0,01 vs 0,99 ms → clés distinctes,
  partitions **4/4** vs **8/0** ; hystérésis : dwell 0 conserve 8/0, dwell 2
  et force basculent en 4/4 ;
- vecteurs avec `busy` non nuls, temps fractionnaires, couches variées ;
  exceptions du générateur comptées (`skipped=6`), pas ignorées ;
- microbenchmark du repli valide même avec `hits=0` (`bench_ops` compté) ;
- lanceur de tests avec compilateur local (`g++`/`clang++`/`CXX`), plus de
  dépendance WSL.

Résultat local : **64/64 hits, 0 miss, 0 échec** avec table, **64/64 exacts**
en repli ; microbenchmark synthétique **~4,4 µs** par opération avec table et
**~39,9 µs** par repli complet (`bench_ops=128000` / `1280`). Limite : le
prototype reste sans état interne et refuse les états `MoeReplay` ; aucun gain
bout en bout revendiqué.

## 6. Généralisation sur un autre prompt et PR #7 : état honnête

- **Autre prompt** : les 243 fichiers `p4.json` présents sous `I:\hexora`
  correspondent tous au même prompt (« Compare en détail une étoile et une
  planète. »). Les deux signatures de routes observées ne sont que des
  variantes d'époque/capture du même prompt. Aucune capture réelle d'un prompt
  différent n'existe aujourd'hui : le rappel 83,3 % reste une mesure
  intra-prompt et ne peut pas être extrapolé. Il faut une capture fraîche sur
  un prompt neuf pour généraliser.
- **Projection routeur PR #7** : elle projette le routeur F32 de la couche
  suivante sur l'entrée MoE courante puis applique `0.5*(réel-prédit)`. Les
  traces `p4.txt` ne contiennent ni états cachés, ni poids de routeur, ni
  scores bruts par couche : seuls les top-8 sont consignés. La projection
  fidèle est donc impossible hors ligne ; la co-occurrence inter-couches
  testée est un proxy de transitions (PR #13), pas PR #7. Une comparaison
  PR #7 précise exige une capture des entrées routeur/logits par couche, gate
  matériel (`PENDING_HARDWARE`) et un build autorisé sur CPH2747.

## 7. Généralisation réelle sur 10 prompts (captures `routes_pager_persistent`)

Les captures réelles `hexora-cold-c6/artifacts/cache_oracle_20261230/
routes_pager_persistent` contiennent `p0..p9` (10 prompts, RT2 + L + S) avec
`routes_persistent` en complément. Les scripts ont été étendus pour lire
`p0..p9`.

### Table de politiques

- **3 360 états** (960 P4 + 2 400 multi-prompts), **40 couches**, **10 prompts**
  (`p0`..`p9`), **0 erreur**, **14 partitions**.
- Appareils agrégés : HTP 21 411, GPU 4 742, CPU 727.
- Les captures multi-prompts sont séquentielles et persistantes (cache partagé
  entre prompts), pas dix caches froids indépendants ; fréquences et facteurs
  GPU/CPU restent les valeurs modélisées (non tracées).

### Prédicteur transitions PR #13 : échec en généralisation

| Évaluation | Couches | Froids réels | Hints | Utiles | Gaspillés | Précision | Rappel froid |
|---|---:|---:|---:|---:|---:|---:|---:|
| Même prompt (P4, dernière capture tenue à l'écart) | 234 | 214 | 376 | 175 | 201 | **46,54 %** | **81,78 %** |
| Inter-prompts : entraîné sur P4, testé sur `p0..p3,p5..p9` | 2 106 | 2 336 | 3 301 | 148 | 3 153 | **4,48 %** | **6,34 %** |

Par prompt inter-prompts (précision / rappel froid) : `p0` 1,9 %/5,5 % ;
`p1` 9,7 %/16,3 % ; `p2` 3,7 %/5,9 % ; `p3` 4,4 %/5,3 % ; `p5` 5,0 %/1,8 % ;
`p6` 4,4 %/5,6 % ; `p7` 1,8 %/2,2 % ; `p8` 4,5 %/6,2 % ; `p9` 5,0 %/8,0 %.

Test leave-one-prompt-out (entraînement sur les 9 autres prompts) :
`p4` 9,19 %/20,09 % ; `p0` 2,35 %/7,59 % ; `p1` 10,04 %/17,80 %
(rappel = rappel sur experts froids).

**Conclusion** : le prédicteur de transitions (co-occurrence top-8 entre
couches) ne généralise pas hors du prompt appris : ~1,5 hint gaspillé par
couche en inter-prompts, précision 4,5 %. Il est rejeté comme mécanisme
général ; la piste PR #7 (projection routeur) reste non testable hors ligne
faute d'états cachés/poids routeur, et les gates logits/intervalles restent
matériels.

## 8. Suite

1. Rejouer la table sur un prompt différent (ex. Blood/hx54 autre échantillon)
   avant toute conclusion de généralisation.
2. Ajouter la projection routeur (PR #7) à côté des transitions pour comparer
   précision/rappel et coût CPU.
3. Capturer des intervalles réels par expert (patienter une autorisation de
   nouveau build/appareil) pour fermer le gate d'intervalle ; gate logits à
   faire dans le même build.
4. Ne raccorder le scheduler natif au moteur qu'après ces gates.
