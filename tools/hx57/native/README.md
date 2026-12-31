# HX57 — ordonnanceur natif prototype (table de politiques)

Prototype C++17 hors moteur : `native_main.cpp`, génération/oracle
`gen_vectors.py`, test `test_native.py`. Aucun ADB, aucune intégration native,
aucune mesure matérielle.

## Principe

1. L'oracle Python `Scheduler(expected_ranks=8).assign()` calcule la partition
   optimale et la durée pour des états synthétiques (couche, thermique,
   disponibilité/occupation HTP/GPU, fréquences et références CPU/GPU/HTP,
   cœurs Prime/Performance, débits DDR, latence/readiness UFS, files et
   synchronisations, réduction, coûts par expert, résidence/copies/transferts,
   octets DDR, géométrie de cache, historique/précédent + dwell + hystérésis).
2. `gen_vectors.py` encode la clé FNV-1a 64 bits en virgule fixe :
   - millisecondes → nanosecondes (`1e6`) ;
   - MHz → kHz (`1e3`) ;
   - GB/s → unités `1e6` ;
   - ratios (`busy`, hystérésis) → `1e9`.
   La clé inclut la couche, les fréquences, les files/synchronisations,
   la géométrie de cache (`slots_per_chunk`, `chunk_budget`, `chunks_by_layer`),
   l'état précédent (partition, dwell, force) et la géométrie des experts.
   Les états `MoeReplay` sont refusés explicitement (`key_of` lève une erreur).
3. `native_main.cpp` reconstruit la clé, cherche la partition précalculée,
   valide/évalue la timeline (files HTP/GPU, cœurs Prime, dépendances UFS,
   borne DDR suffixe, sync, réduction) et applique l'hystérésis Python
   (`dwell < min_dwell` ou gain < 4 %) en repli.
4. Succès exigé : clé identique, partition identique, `estimated_ms` à `1e-6`
   près, 0 échec ; avec table (hits) et sans table (fallback).

## Commande

```powershell
cd I:\hexora\hexora-hx57
python -B -u -X utf8 tools\hx57\native\test_native.py
# utilise un compilateur local (g++/clang++/CXX), pas WSL
# sorties dans .tmp\hx57_native (dans le projet)
```

Résultat local (2026-12-31, 64 scénarios, seed 57) :
- table : **64/64 hits, 0 miss, 0 échec**, clés et durées identiques à l'oracle ;
- repli sans table : **64/64 exacts** ;
- microbenchmark synthétique : ~**4,4 µs** par lookup+validation avec table
  (`bench_ops=128000`) et ~**39,9 µs** par repli complet (`bench_ops=1280`) ;
  ce n'est que le coût de sélection/évaluation de l'ordonnanceur.
- contre-exemple permanent : file GPU 0,01 vs 0,99 ms → clés distinctes,
  partitions 4/4 vs 8/0 ; hystérésis testée (dwell 0 conserve 8/0, dwell 2 et
  force basculent en 4/4).
- 6 états aléatoires invalides écartés et comptés (`skipped=6`), pas ignorés
  silencieusement.

## Limites

- La clé couvre tout l'état ; la table est une mémorisation de politiques
  précalculées par état, pas une prédiction. Les vecteurs restent synthétiques ;
  aucun état `MoeReplay`/DSP n'est modélisé par ce prototype.
- L'hystérésis est reproduite dans la fonction de repli et l'état
  précédent/dwell est dans la clé ; le prototype est sans état interne, le
  futur appelant devra fournir cet historique à chaque décision.
- Aucune validation GPU/HTP/DMA/UFS réelle, pas de DVFS, pas de mesure
  d'intervalle, pas de prédiction inter-couches (PR #7/#13).
- Ne pas présenter les microsecondes comme un gain de bout en bout.
