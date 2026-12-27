# Validation de l'allocateur historique en inférence réelle (Qwen4, CPH2747)

Date : 2026-12-27. Configuration : même APK de base (processus `:qwen`), même
Qwen4 Q40, même prompt de contrôle, bibliothèques seules remplacées
(`libggml-base.so`), SHA contrôle avant/après.

## Résumé

L'allocateur FNV de `ab-wt` (commits `5618c3058`/`fdfedd6fb`) est **PASSÉ en
test unitaire** (`test-alloc`, `test-pass45-determinism` 450 graphes) mais
**ÉCHOUE en inférence réelle** : tout mismatch d'empreinte déclenche un realloc
forcé pendant la préparation du graphe HTP, ce qui corrompt immédiatement le
buffer `CPU#ffn_moe_topk-0#0` et produit HX40 dès `epoch=1`
(`id=-1067909120`, `0xc0590000`), avec échec de la génération de contrôle
(`SocketTimeoutException`). Sans allocateur FNV (bibliothèques d'origine,
`libggml-base.so` SHA `2037B0C2…`), le même démarrage est prêt.

## Itérations d'empreinte (toutes avec le même résultat HX40)

| Version | Empreinte | Premier mismatch | Détail |
|---|---|---|---|
| v1 | op, type, ne, nb, pointeur racine de vue, buffer_id | node 0 `model.input_embed` | faux positif : pointeur de vue différent entre graphe réserve et calcul |
| v2 | sans pointeur brut (structure de vues/ne/nb/type) | node 0 `model.input_embed` | faux positif : `inp_tokens` ne `[256,1]` (réserve) vs `[24,1]` (calcul) |
| v3 | sans dimensions ni pointeur (op/type/vues par op/type/buffer) | node 29 `linear_attn_qkv_mixed-0 (view)` | faux positif : `view_offs` 8290304 → 688128 (batch 256 → 24) |
| v4 | diagnostic complet des champs (ajout `debug_op/type/vdepth/voffs/buf`) | node 29 | confirme `voffs` 8290304 → 688128 comme seule différence |
| v5 | sans `view_offs` (op/type/profondeur de vue/buffer) | node 5268 `ffn_moe_gate-39` | mismatch restant (champs directs identiques, `s1` vue/`s2` op 87) → realloc forcé → HX40 epoch=1 |

Logs v5 (extraits) :
```
mismatch fields node 5268 (ffn_moe_gate-39): op 30->30 type 0->0 vdepth 0->0 voffs 0->0 buf 0->0 | srcs ops
 s0(op=0,type=2,vd=0) s1(op=36,type=0,vd=1) s2(op=87,type=26,vd=0)
plan/identity mismatch at node 5268 ... forcing realloc
HX40 READ_A epoch=1 layer=0 i=0 row=0 rank=0 id=-1067909120
```

## Interprétation (P53/P54/P55)

1. Une empreinte FNV naïve des tenseurs n'est pas stable entre le graphe de
   réserve et le graphe de calcul : dimensions de batch (`input_embed`),
   `view_offs` (`linear_attn_qkv_mixed-0`) et chaîne de sources varient pour un
   graphe Qwen4 légitime.
2. Même quand le mismatch correspond à une vraie différence, **le realloc forcé
   seul est dangereux** : il invalide les offsets du plan mais pas les lots DSP
   compilés / le cache de graphes / les références de session FastRPC déjà
   actifs (P54/P55). Le résultat est la corruption `ffn_moe_topk-0` à l'epoch 1.
3. Pour rendre l'allocateur historique utilisable en inférence réelle, il faut
   une identité de plan stable (tensor_uid/topologie logique, sans
   dimensions/offsets dépendants du batch) **et** coupler tout realloc à
   l'invalidation/synchronisation des caches HTP et des fences DMA.
4. État appareil : bibliothèque d'origine restaurée
   (`libggml-base.so` SHA `2037B0C2…` dans l'app), Qwen4 prêt
   (`port 8080, génération de contrôle OK`). Commit fork de diagnostic :
   `c9db45dd` (branche `fix/hx40-allocation-lifetime`).
