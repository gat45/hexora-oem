# 59 - Comparaison branche corrigée HXNS (`1068a60`) vs état local

Branche `hexora-oem:feat/hxns-htp-weights-20261230` (dernier `1068a60`, base
`47cf0f5`) comparée à `feat/android-qwen4-lora-r4-20261229` (`47cf0f5`) et au fork local.

## Nouveautés de la branche corrigée
- Oracle poids du routeur HTP sans split : `htp_overlay.py`, `hxns-htp.h`,
  `htp_weights.py`, `test_htp_weights.py` (capture des 8 poids FP32 par couche,
  corrélation avec les epochs/slots, rejet des erreurs/stale/overflow).
- `profile.py --htp-weights` : compare bit à bit les vecteurs de poids entre
  bras et largeurs ; rejette les dérives d'un bit.
- `q40_defaults.py` : priorité du seuil Q4_0 à 64 slots (`0.20`) avant 140 (`0.30`),
  surcharges explicites conservées, champs `HXQ40` de télémétrie.
- `routes.py` : validation géométrique (`width in (1,2)`, `1<=total<=4096`,
  mode valide) et regex HX45 avec délimiteur strict.
- `test_q40_defaults.py`, `test_htp_weights.py` ajoutés.
- Correctifs R4 Android : `verifiedTicket`, `lora_r4_confirmed` vérifié à chaque
  télémétrie, `process_instance`, `lora_r4_setup_ms`, `inheritedPMin` restauré,
  neutralisation `HEXORA_TRACE_TOP8`.

## Tests exécutés sur la branche corrigée
- `test_q40_defaults.py` : PASS
- `test_routes.py` : PASS
- `test_profile.py` : PASS (3 modes × 2 largeurs × 3 bras + poids HTP)
- `test_htp_weights.py` : PASS (wire 40×1/2, MUL + 2 fusions, stale, etc.)
- `test_r4.py` : PASS

## État local
- `q40_defaults.py` appliqué au fork local (`moe_config.h`/`moe_runtime.cpp`),
  build `mobiinfer` OK ; le patch natif main est régénéré.
- Les scripts/app Android de la branche HXNS ne sont pas fusionnés dans `main`
  (branche séparée); `main` reste stable sans oracle HTP poids.
- Les 16 problèmes de l'audit sont couverts par la branche corrigée, sauf la
  validation matérielle HTP (nécessite build hôte+DSP appareil) et les mesures
  réelles avec `--htp-weights`.
- Mesures réelles déjà acquises sur CPH2747 (document 58) : control 11.19,
  shadow 11.19, serial62 11.38, mix62 10.60 tok/s.
