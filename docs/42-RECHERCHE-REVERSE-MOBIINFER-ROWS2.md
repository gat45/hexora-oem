# Recherche docs / reverse / git MobiInfer — éclairage rows=2 et HX45/HX47

Date : 2026-12-27. Sources locales lues : `E:\temp\opencode\rvs-snap\reverse`
(clone `gat45/rvs-snap`), rapport
`Hexora_HX40_FNV_UFS_Adreno_2026-12-27.md` sections 24–33, fork
`I:\hexora\Mobiinfer-Fix`, archives HX39/HX45/HX47/HX45_HX47_rows2.

## 1. Ce que le reverse confirme sur le chemin de routage

- **`route=5` = `EXEC_PATH_SLOT_MAP`** : dans `llama-moe-route.h` de
  MobiInfer v0.5.12, ce code est le routage normal par slots ; il ne désigne
  ni le GPU ni une erreur. Le filtre `rows` est propre au prototype HX45/HX47.
- **Trois `HX45 attached=1` au warmup** : `llama_context` réserve des graphes de
  tailles différentes (notamment une ligne pour le test Flash Attention) et
  le cache de graphes réutilise un graphe compatible. Le nombre d’attachements
  ne compte donc pas des appels d’inférence ; il faut corréler avec les
  soumissions (`HX45 submit`) et le nom réel des nœuds.
- **Silence du callback** : dans le reverse/source, `moe_log` écrit sur stderr
  **et** vers `LLAMA_LOG_INFO` ; le callback historique journalise seulement
  après le contrôle d’environnement. Il faut examiner les deux canaux et le bon
  PID. Avec `HX45 named=0`, inspecter les noms de nœuds du graphe soumis ; avec
  `named>0` mais aucun callback, vérifier le statut de calcul, la présence du
  marqueur dans la lib installée et le mode au moment de l’exécution avant de
  toucher au cache.
- **DFlash2** : modèle draft séparé à 5 couches Q4_0 (`block_size=8`, fenêtre
  2048, `n_max=6`, `n_min=3`) ; les deux lignes du graphe de génération sont
  compatibles avec la **vérification groupée** (proposition + jeton accepté ou
  deux lignes de vérification). Pour attribuer chaque ligne à une proposition
  ou à un jeton accepté, il faut les traces du worker (pas seulement le
  graphe). Garder le draft actif pour ces essais.

## 2. Reverse des opérations et du routeur

- `MOBIINFER_OPS_VERIFY.md` (Frida, 2617 opbatchs) : MobiInfer regroupe
  **23–31 ops par couche dans un seul opbatch DSP** ; le routeur et **TOP_K
  (opcode 37, 1318 occurrences)** sont dans le même paquet que GDN/SSM,
  attention, GLU et experts (`MUL_MAT_ID_SLAB` 84/85, ~2481 chacun). Les
  opbatchs de 2 ops `[84,85]` sont les matmuls experts isolés.
- Le routeur fusionné produit **deux sorties** (indices et poids, `htp-fusion.cpp`
  lignes ~7542–7556) ; il ne faut pas confondre :
  - logits F32 du routeur,
  - scores prédits,
  - IDs **prévus** (advice, `-1` autorisé) du prédicteur,
  - IDs **exacts** top-8 (0..255, `-1` interdit),
  - poids de combinaison.
- `LOOKAHEAD_RESIDUAL.md` : `predict_topk` (0x3dced8) applique un résidu par
  couche/slot/seq (`alpha`), remplit les slots non couverts à `-1` ; c’est une
  aide à la prélecture, jamais la source des IDs exacts. Le buffer de
  prédiction ne doit pas être branché sur le consommateur exact au reload
  (HX51/HX52).
- Le reverse (`MOBIINFER_FULL_MAP.md`) documente aussi :
  `llama_moe::moe_plan_memory`, chunk-paging, `moe_resize_window`,
  `prewarm_moe_experts`, `moe_get_io_telemetry`, planning DFlash2 ;
  couverture partielle (~40–60 % des fonctions host non nommées, tables
  `htp_op_desc`/`kernel_params` non entièrement reverse).

## 3. Conséquence pour le hunk `llama-moe-slot.cpp` (rows2)

Le patch `rows_after_HX47_cache32_trace.patch` adapte **tout le trajet** à
`n = 1 ou 2` lignes, pas seulement le filtre `n_tokens` :

- `hx45_rows.hpp` fournit `rows_ok(r,x,l,p)`, `row_id(t,row,rank)`,
  `activation(x,row)`, `reference(r,row)` :
  - `r->ne[2] == n` (1 ou 2), `x->ne[2] == n`, `r->ne[1] == 8`, `x->ne[1]==1` ;
  - IDs/slots : `type=I32`, `ne[0]=8`, `ne[1]=n`, `ne[2]=ne[3]=1`,
    `nb[0]=4`, `nb[1]>=32` si `n>1` (strides distincts possibles) ;
  - offset ligne d’IDs : `row * t->nb[1] + rank * t->nb[0]` ;
  - offset activation : `x->data + row * x->nb[2]` ;
  - référence : `r->data + row * r->nb[2] + 7 * r->nb[1]` (rang 7 de chaque
    ligne).
- Dans `llama_moe_slot_runtime::hx45_shadow` :
  - remplacer le contrôle de géométrie par `hx45::rows_ok(ref,input,logical,physical)` ;
  - logger `HX45 callback layer=0 rows=<r->ne[2]>` puis
    `HX45 skip=runtime_layout` si `rows_ok(r,dst->src[1],dst->src[2],dst->src[3])`
    échoue ;
  - boucler sur les lignes (0, puis 1 si `n==2`) pour valider IDs/slots,
    résidence et périmètre, puis copier/comparer chaque ligne ;
  - le nœud HX47 (`hx47_launch`/`hx47_collect`) accepte 1 ou 2 lignes, la vue
    6×1 par ligne, deux entrées `joined` par époque (row=0 puis row=1) et
    `htp_dispatch ids=6` pour Gate/Up et Down.
- Conflit local actuel : notre `llama-moe-slot.cpp` contient déjà les logs de
  trace `HX45 reject`/`HX45 callback` ; le hunk rows2 les remplace. Il faut
  donc l’adapter manuellement en conservant les logs (`rows=`), ou repartir
  d’une base sans trace puis appliquer le patch rows fourni.

## 4. État local et suite

- Fork : `cache32_after_HX47.patch` appliqué ; `rows_after_HX47_cache32_trace.patch`
  appliqué sauf `src/llama-moe-slot.cpp` ; pas de build valide tant que ce hunk
  n’est pas adapté.
- Appareil : propre, app prête, `debug_env.properties` absent,
  `HEXORA_ALLOC_FNV=off`.
- Sondes : `probe45`/`rpc45` PASS (KHR DMA-BUF=1, RPCMEM→OpenCL 4/4).
- Prochaine étape : adapter le hunk rows2 dans `llama-moe-slot.cpp` d’après
  `hx45_rows.hpp`, rebuild `llama`+`ggml-hexagon`+`mobiinfer` avec
  `-DHEXORA_HX47=ON -DHX47_CACHE_SLOTS=32`, puis campagne `control` →
  `shadow` → `serial62` → `mix62` et analyse `replay.py`/`overlap.py`.
