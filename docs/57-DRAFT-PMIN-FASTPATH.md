# 57 - Compléments performance : p_min natif et DSP slot fastpath

- Harnais Android : suppression de la surcharge implicite `HEXORA_DRAFT_P_MIN=0.90`.
  Le défaut natif MobiInfer s'applique (Q4_0 : 0.30 si cache <= 140, 0.20 si <= 64,
  profil adaptatif). Une valeur explicite via `HEXORA_DRAFT_P_MIN` reste prioritaire.
- Fork : `LLAMA_MOE_DSP_SLOT_FASTPATH` n'est plus forcé à 0 dans le bloc d'exclusivité
  HX45/HX47; il reprend le défaut MobiInfer (`true`). Les autres verrous nécessaires
  HX45/HX47 restent en place.
- Compilation native `mobiinfer` : OK.
- Limites non testables appareil verrouillé (`RUNNING_LOCKED`) : débit réel,
  taux d'acceptation DFlash2, effet des fusions HC/HTP, poids du routeur dans l'oracle.
