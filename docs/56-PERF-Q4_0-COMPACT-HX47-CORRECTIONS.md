# 56 - Performances Q4_0 / HX47 : corrections profil et limites

Date : 2026-12-30.

## Corrections appliquées au fork Mobiinfer-Fix
- **Profil Q4_0 découplé du Q2_K** :
  - `moe_config.h` : `compact_profile()` n'inclut plus `is_q4_0_layer`
    (`return is_q2k_layer;`) ; le profil de fenêtres Q2_K n'est plus réutilisé
    pour Q4_0 (`if (false && is_q4_0)`).
  - `moe_memory.h` : `is_compact_qwen4_layer = is_q2k_layer` (plus d'héritage
    Q4_0 du plan mémoire Q2_K).
  - `moe_runtime.cpp` : `qwen4_q2k_16g` et `is_compact_qwen4_layer` limités à
    `is_q2k_layer`.
  - Conséquence : pour Q4_0 par défaut, `draft_n_max=3`, `p_min=0.30`
    (cache <= 140), `hc_group_norm=2`, profil adaptatif/`p_min_ext=0.25`
    restaurés (hors surcharge `config.json`/`HEXORA_DRAFT_P_MIN`).
- **HX45/HX47 : restrictions réduites** :
  - `hx45_serial` n'inclut plus le mode `control` (le témoin retrouve les
    optimisations mémoire MobiInfer).
  - `cfg_prefill_prefetch=0` et `cfg_prefill_split=0` retirés du bloc HX45 :
    ces options ne concernent que le prefill et ne sont pas requises par
    l'exclusivité decode du HX45/HX47.
  - Restent désactivés pour `shadow`/`serial62`/`mix62` les verrous
    d'exclusivité nécessaires à HX45/HX47 (lookahead, prefetch, pool global,
    partage de slots, dec split overlap, etc.).

## Limites restantes (non résolues)
- **HX47 = 2 experts GPU / 320 sélections = 0,625 %** : le partage 6+2 reste
  limité à la couche 0 ; les restrictions d'exclusivité s'appliquent encore
  aux modes HX47 pour garantir le cache/plan de slots.
- **Recouvrement hôte faible** (18,2 ms cumulés sur 128 étapes) : pas de
  preuve de recouvrement matériel Adreno/Hexagon.
- **hc_group_norm=2** restauré par défaut mais l'effet des 80 fusions HTP
  (`DSV4_HC_POST/RMS_NORM/MUL`) n'a pas été remesuré sur CPH2747.
- **Paramètres DFlash2** : `draft_n_max=3/p_min=0.30` par défaut après
  correction, mais une surcharge `config.json`/`HEXORA_DRAFT_P_MIN` peut
  encore imposer 0.90 ; à vérifier sur le pack.
- **Mesures réelles impossibles** : le CPH2747 est en `RUNNING_LOCKED` après
  redémarrage ; aucune nouvelle campagne de débit/RSS n'a pu être lancée.
