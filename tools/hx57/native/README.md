# HX57 — ordonnanceur natif prototype (table de politiques)

Prototype C++17 hors moteur : `native_main.cpp`, génération/oracle
`gen_vectors.py`, test `test_native.py`. Aucun ADB, aucune intégration native,
aucune mesure matérielle.

## Principe

1. L'oracle Python `Scheduler(expected_ranks=8).assign()` calcule la partition
   optimale et la durée pour des états synthétiques (couche, thermique,
   disponibilité/occupation HTP/GPU, cœurs Prime/Performance, débits DDR,
   latence/readiness UFS, files/synchronisations, réduction, coûts par expert,
   résidence/copies/transferts, octets DDR).
2. `gen_vectors.py` calcule une clé FNV-1a 64 bits de l'état complet et exporte
   une **table de politiques** `clé → partition (8 rangs)` + les vecteurs
   attendus (partition + ms).
3. `native_main.cpp` :
   - reconstruit la clé d'état (identique Python/C++) ;
   - recherche la partition précalculée (recherche binaire O(log P)) ;
   - valide/prépare les jobs et évalue la timeline native (files HTP/GPU,
     cœurs Prime, dépendances UFS, borne DDR suffixed, sync, réduction) ;
   - en cas de clé absente, repli sur l'énumération exacte (oracle de secours).
4. Le succès exige : clé identique, partition identique, `estimated_ms` à
   `1e-6` près, 0 échec ; testé avec table (hits) et sans table (fallback).

## Commande

```powershell
cd I:\hexora\hexora-hx57
python -B -u -X utf8 tools\hx57\native\test_native.py
# utilise .tmp\hx57_native (dans le projet) pour vectors.inc et binaires
```

Résultat local (2026-12-31, 64 scénarios synthétiques, seed 57) :
- table : **64/64 hits, 0 miss, 0 échec**, clés et durées identiques à l'oracle ;
- repli sans table : **64/64 exacts** ;
- microbenchmark synthétique : ~**2,8 µs** par lookup+validation native contre
  ~**2 008 µs** par `Scheduler.assign()` Python (≈700×, hors compilation et
  hors génération de table).

## Limites

- La clé couvre tout l'état (coûts/résidence/transferts inclus) : la table est
  une mémoïsation de politiques précalculées par état ; en production il
  faudra la générer depuis les traces/faits de couche et prévoir un fallback
  léger si l'état est inconnu.
- Vecteurs synthétiques uniquement ; pas de validation GPU/HTP/DMA/UFS réelle,
  pas de DVFS, pas de prédiction inter-couches (PR #7/#13), pas de lectures
  spéculatives inutiles.
- Ne pas présenter les 2,8 µs/700× comme un gain de bout en bout : c'est
  seulement le coût de sélection/évaluation de l'ordonnanceur.
