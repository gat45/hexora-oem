# Allocateur FNV : trois modes testés en inférence réelle (off / diagnostic / force)

Date : 2026-12-27. CPH2747, Qwen4 35B-A3B, processus `:qwen`.

## 1. Corrections FNV01–FNV06 et modes

Dans `I:\hexora\Mobiinfer-Fix` (branche `fix/hx40-allocation-lifetime`, commit
`c80eef79`) :

- **FNV01** : constante FNV-1a 64 bits corrigée
  `14695981039346656037ULL` (l’ancienne `1469598103934665603ULL` avait un chiffre
  manquant).
- **FNV02** : `op` et `type` hachés sur tous leurs octets (`sizeof`) au lieu de 8 bits.
- **FNV03/FNV04** : identité topologique = op/type/nom stable + chaîne de vues
  (op/type/nom) + noms des sources (distinction de deux tenseurs de même forme) ;
  pas de dimensions, pas de `view_offs`, pas de pointeur.
- **FNV05** : `buffer_id` retiré de l’empreinte (l’ancien identifiant du plan
  rendait la comparaison circulaire) ; le placement reste contrôlé par les
  tailles/buffers du scheduler.
- **FNV06** : le message ne prétend plus « counts/sizes matched » avant le
  contrôle `ggml_gallocr_node_needs_realloc` ; il indique que les tailles sont
  contrôlées séparément.
- **Modes runtime** via `HEXORA_ALLOC_FNV` (fichier `files/debug_env.properties`
  accepté par le préfixe `HEXORA_`) :
  - `off` (défaut) : comportement original MobiInfer, aucun contrôle FNV ;
  - `diagnostic` : empreinte + logs + compteur, **aucune reallocation forcée** ;
  - `force` : reallocation forcée sur mismatch (comportement historique).
- **Lots DSP** : ajout de `std::recursive_mutex seq_mtx` autour de
  `flush_batch_slice()` et `flush_compiled_batch()` pour sérialiser la
  réservation/validation de `batch_req_seq` (empêche deux lots concurrents
  d’obtenir le même numéro de séquence ; remplace le `load()+1` non atomique).
- Test unitaire `test-alloc` (compilé NDK arm64, avec `HEXORA_ALLOC_FNV=force`
  positionné par le test) : **PASSED** ; le test adverse `x6` détecte le mismatch
  au nœud 1 (`s0/s1` noms différents) et force le realloc sans chevauchement.

## 2. Résultats réels des trois modes (même APK, même Qwen4)

| Mode | Comportement | Logs | Statut |
|---|---|---|---|
| `off` (défaut) | génération de contrôle OK | aucun FNV | **prêt** |
| `diagnostic` | génération de contrôle OK, **pas de realloc** | `FNV[diagnostic] mismatch` aux nœuds 5268 `ffn_moe_gate-39`, 5269 `ffn_moe_up-39`, 5271 `ffn_moe_down-39` | **prêt** |
| `force` | mismatch nœud 5268 → realloc forcé → **HX40 epoch=1** `-1067909120` 328 ms après le mismatch | `FNV[force] mismatch`, `HX40 READ_A` | échec |

Détail mismatch diagnostic (nœud 5268) :
```
FNV[diagnostic] mismatch node 5268 (ffn_moe_gate-39): op 30->30 type 0->0
 vdepth 0->0 voffs 0->0 buf 0->0
 s0(op=0,type=2,vd=0,name=blk.39.ffn_gate_exps.weight.dec)
 s1(op=36,type=0,vd=1,name=hc_mixed-39 (reshaped))
 s2(op=87,type=26,vd=0,name=ffn_moe_slots-39)
 plan 19001d0f3b6425a0 current f1ca0ab1217e0660 (tailles controlees separement)
```

Conclusion contrôlée : **la détection FNV seule ne casse pas l’inférence**
(mode diagnostic : prêt malgré les mismatches) ; c’est la **reallocation forcée
sans invalidation/synchronisation des caches HTP** qui déclenche HX40. Le
correctif historique est donc utilisable comme détecteur, pas comme realloc
immédiat.

## 3. Effet de bord après un échec « force »

Après le test `force` (HX40) et suppression de `debug_env.properties` +
`force-stop`, le premier redémarrage en mode `off` a **encore échoué en HX40
epoch=1** ; un second `force-stop` (attente 5 s) puis `am start` a redémarré
proprement (`prêt`). Cela renforce la piste P59/P54 : état FastRPC/DSP
persistant ou libération différée après corruption, à mesurer par les mappings.

## 4. État appareil et APK

- `debug_env.properties` supprimé ; mode par défaut `off`.
- App prête : `prêt (port 8080, génération de contrôle OK)`.
- APK de cette passe : SHA-256
  `5C0CFC10D4DDA6886E9049916E177C58EE20217C2FB26352A539A9079A724EF5`
  (85 455 738 octets).
- Nouvelles bibliothèques strippées :
  `libggml-base.so` 1 224 072 o `2C6E6DCA…` ;
  `libggml-hexagon.so` 1 575 192 o `98F69518…`.
