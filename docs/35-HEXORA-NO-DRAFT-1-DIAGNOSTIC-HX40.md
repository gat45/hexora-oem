# `HEXORA_NO_DRAFT=1` : diagnostic logs (CPH2747, 2026-12-27)

Mode stable `HEXORA_ALLOC_FNV=off`, Qwen4, `debug_env.properties` =
`HEXORA_NO_DRAFT=1`, redémarrage propre.

## Logs clés
```
[android-cfg] ... cache=148 prefetch=12 ubatch=1024 draft_n_max=0 guarded_envs=56
HexoraQwen: prepare OK en 2572 ms
HX40 READ_A epoch=1 layer=0 i=0 row=0 rank=0 id=-1067909120 limit=256 width=8
HX40 TENSOR point=READ_A ... CPU#ffn_moe_topk-0#0 type=26 ne=8,24,1,1
MoE runtime: worker failed: Inference stopped; reload the model. MoE expert id is out of range
```

## Constat
- `HEXORA_NO_DRAFT=1` désactive bien le draft (`draft_n_max=0`) et le modèle
  charge/prépare normalement (`prepare OK`), mais **la première inférence
  produit immédiatement le HX40 historique** (`-1067909120`, `0xC0590000`),
  puis le worker échoue (`MoE expert id is out of range`) → warmup
  `SocketTimeoutException`.
- Le HX40 n’est donc pas spécifique au reload : il apparaît aussi au premier
  décodage quand le draft est désactivé. Le chemin « sans draft » ne donne pas
  une référence saine en l’état ; il faudra comparer avec un build où le
  producteur top-k / lot DSP est instrumenté (HX43) plutôt que seulement
  désactiver le draft.
- Nettoyage effectué : `debug_env.properties` supprimé, `force-stop` 5 s,
  redémarrage → `prêt (port 8080, génération de contrôle OK)`.
