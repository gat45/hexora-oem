# 58 - Mesures réelles CPH2747 : 4 configurations après corrections perf (2026-12-30)

Appareil déverrouillé (`RUNNING_UNLOCKED`), APK debug avec bibliothèques fork
après corrections Q4_0 / HX47 / p_min natif. Prompt identique, 150 jetons
demandés, température 0.6, PID neuf par bras, `HEXORA_ALLOC_FNV=off`,
`HEXORA_OPENCL=1`, `HEXORA_HX45` = control/shadow/serial62/mix62.

| Bras | PID | Jetons | decode tok/s | prefill tok/s | TTFT ms | total ms | Arrêt |
|---|---:|---:|---:|---:|---:|---:|---|
| control | 9700 | 69 | 11.19 | 30.37 | 1317 | 7431 | stop |
| shadow | 10562 | 88 | 11.19 | 28.74 | 1392 | 9079 | stop |
| serial62 | 12332 | 150 | 11.38 | 26.40 | 1515 | 14618 | length |
| mix62 | 13953 | 81 | 10.60 | 27.38 | 1461 | 8915 | stop |

- Shadow vérifié après correction fenêtre exclusive (`shadow` seule conserve
  prefill_prefetch/split=0) : callbacks rows=2, `max_abs≈0.0008–0.0015`,
  `rel_l2≈0.0118–0.0125`, `weight_write_bytes=0`, processus vivant.
- Logs runtime : `draft_p_min=0.30` natif (cache_slots=108) confirmé
  (`auto draft_p_min=0.30`), `context=16384`, `budget=12600MB`.
- Replay/overlap :
  - serial62 : 131 paires, pread 290193408 = LRU32 simulé, 66 étapes,
    attente médiane 7.997 ms, recouvrement hôte 0.
  - mix62 : 74 paires, pread 153944064 = LRU32 simulé, 37 étapes,
    attente médiane 7.876 ms, recouvrement hôte 2.181 ms cumulés.
- Comparaison aux mesures précédentes (rapport 52) : control 8.06→11.19,
  serial62 6.61→11.38, mix62 5.25→10.60 tok/s. Amélioration nette mais
  campagnes non ABBA strictes (une passe par bras) et longueurs de sortie
  différentes ; à confirmer par une campagne alternée.
- Limites restantes : oracle 40 couches/poids routeur non livré, HX47 couche 0
  seulement, recouvrement matériel GPU/HTP non prouvé.
