# Télémétrie MoE Q40 (hx31) intégrée et mesurée sur Qwen4

Date : 2026-12-27. `hx31.patch` appliqué à `I:\hexora\Mobiinfer-Fix`
(branche `feat/hx31-moe-telemetry`), `libmobiinfer.so` recompilé (SHA
`04CC354EA9B360AB…`, 3 823 424 o) et APK reconstruit (SHA
`9256B321DA532C6030BF5D0BF00A56BBEAE0AEB8B39FDAC273572A0A39BE76D1`).

Champs exposés dans `/qwen/telemetry` (`moe_stats`) et vérifiés réels :
`expert_io_available=true`, `expert_demand_miss`, `expert_pread_bytes`,
`expert_wait_ns`.

## Mesure pendant 48 tokens (température 0,6, prompt court)

- Génération : `ok=true`, 48 tokens, **10,96 tok/s**, TTFT 1424 ms, total 5715 ms.
- Avant → après :
  - `expert_demand_miss` : 2 120 → 6 745 (**+4 625**, 96,4/token)
  - `expert_pread_bytes` : 14 155 776 → 3 294 756 864 (**+3 280 601 088 o**,
    **68,35 Mo/token logique**)
  - `expert_wait_ns` : 1,626 s → 3,976 s (**+2,349 s**, **48,9 ms/token**)
  - `miss` : 8 → 1 862 (+1 854), `unique` 2 120 → 20 752
  - `moe_window_slots_cur` 99 → 98, `pressure_tier=3`

## Lecture

- **68,35 Mo/token** de preads logiques contre **125,6 Mo/token** `read_bytes`
  stockage mesurés précédemment (docs/30) : ~**1,84×** d’amplification
  (granularité/alignement/lectures hors poids utiles).
- **48,9 ms/token** passés en attente d’installation d’experts sur ~91 ms/token
  total → **~54 % du temps par token** est de l’attente I/O experts.
- Prochain levier : réduire `expert_wait_ns`/`expert_pread_bytes` (cache,
  prélecture, blocs) ; l’OpenCL seul ne supprimera pas cette attente.
