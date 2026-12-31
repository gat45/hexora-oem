# Analyse des bugs HX40 / HX41 avec preuves

## Bug HX41 — Lecture de float32 comme indices d'experts I32

### Preuve matérielle (CPH2747, session réelle)

Dump HX40 BITS au point READ_A / INVALID :

```
HX40 READ_A epoch=1 layer=0 i=0 row=0 rank=0 id=-1067909120 limit=256 width=8
HX40 BITS point=READ_A epoch=1 layer=0 row=0 rank=0 i32=-1067909120 hex=c0590000 f32=-3.390625
HX40 BITS point=READ_A ... rank=1 hex=c01c2000 f32=-2.43945312
... (8 valeurs toutes des flottants négatifs plausibles de routeur)
HX40 TENSOR point=READ_A epoch=1 layer=0 name=CPU#ffn_moe_topk-0#0 type=26
  ne=8,24,1,1 nb=4,32,768,768 data=0x74b3877c00 buffer=0xb400006bf5822b00
HX40 INVALID epoch=1 layer=0 i=0 row=0 rank=0 id=-1067909120 limit=256 width=8
```

- `type=26` = `GGML_TYPE_I32` (déclaré correct).
- Les 8 valeurs sont des scores float32 cohérents (`-3.39` à `-2.12`), pas des indices d'experts.
- `READ_A` et `INVALID` lisent exactement les mêmes octets → le bug est **en amont** de `read_i32_ids` (mauvais binding / tampon réutilisé / écriture débordante du producteur de logits).

Source : `docs/18-NOUVEAU-DOCUMENT8-HX41-POISON.md`.

### Impact

- Rejet immédiat des slots MoE → échec de warmup / HX40.
- État `POISONED` du moteur après reload same-process.

### Pistes de correctif

1. Identifier le producteur exact du tenseur `ffn_moe_topk` (graphe HTP vs CPU).
2. Ajouter une validation de plage + type avant lecture (rejeter si valeurs hors [0, n_experts) ou pattern float).
3. Isolation processus `:qwen` déjà en place comme contournement (kill + rebind).

## Bug HX40 — Échec d'allocation / corruption de buffer après realloc FNV

### Preuve

Avec allocateur FNV (branches `fix/hx40-allocation-lifetime`) :

- Mismatch dès le nœud 0 (`model.input_embed`) → realloc forcé.
- Immédiatement après : `HX40 READ_A epoch=1 ... id=-1067909120` (même pattern HX41).
- Conclusion documentée : le realloc pendant la préparation du graphe HTP corrompt le buffer `CPU#ffn_moe_topk-0#0`.

Source : `docs/25-TEST-HX40-ALLOCATEUR-ECHEC-EPOCH1.md`.

### Correctif partiel déjà porté

- Empreinte FNV structurelle + `debug_mismatch_count` + realloc forcé sur mismatch (commit historique #28448 porté).
- Tests `test-alloc` adverses PASS (mismatch détecté, pas de chevauchement).
- **Mais** le realloc doit être accompagné d'invalidation des lots DSP compilés / cache de graphes / fences avant réutilisation.

## Autres bugs liés (issues ouvertes)

- Issue #14 : oracle de partition (`split.hpp`) accepte des IDs invalides / bits hors masque (contre-exemple reproduit).
- Issue #13 / #14 : parseur `eval_ms` qui capture `prompt_eval_ms` par sous-chaîne ; pertes massives de traces (79 % perdus) ; 503 d'admission.
- Gouverneur thermique : facteur 1000 en trop dans la conversion tps → us (corrigé dans `htp-npu-runtime`).

## Recommandations pour cette PR

- [ ] Ajouter validation défensive dans le chemin de lecture des expert_ids (plage + détection de pattern float).
- [ ] Documenter le contrat exact d'invalidation post-realloc pour le backend HTP.
- [ ] Renforcer l'oracle de partition (tests négatifs sur IDs invalides, bits, générations).
- [ ] Corriger le parseur de timings dans les scripts de banc.

Preuves originales conservées dans les docs 18, 23, 25 et les issues #13/#14.
