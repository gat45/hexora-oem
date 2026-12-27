# Test HX40 avec l'allocateur FNV (échec dès l'epoch 1) et retour baseline

Date : 2026-12-27. CPH2747, Qwen4 35B-A3B, même configuration de démarrage.

## 1. Construction et contrôle des bibliothèques

Build natif `I:\hexora\Mobiinfer-Fix` (branche `fix/hx40-allocation-lifetime`,
commits `1081a61e`, `d54424c6`, puis `1d8cf398`) : `ninja llama ggml-hexagon
mobiinfer` terminé (288 étapes). Bibliothèques strippées avec `llvm-strip
--strip-unneeded`, contrôle `llvm-readelf` :

| Bibliothèque | Taille | Machine | SHA-256 |
|---|---:|---|---|
| libggml-base.so (allocateur v1) | 1 222 936 | AArch64 | `C9D8AEA539FD106B…` |
| libggml-base.so (v2 sans pointeur) | 1 224 536 | AArch64 | `00B5F47BF1D4A7FC…` |
| libllama.so (rebuild) | 5 286 680 | AArch64 | `C11A724403DD8A35…` |
| libmobiinfer.so (rebuild) | 3 821 912 | AArch64 | `955631AA6FEFF76E…` |
| libggml-hexagon.so (inchangé) | 1 574 584 | AArch64 | `CF135FE9B5BB05A0…` |

`NEEDED` inchangés (pas de nouvelle dépendance) ; sauvegarde des anciennes
bibliothèques dans `E:\temp\opencode\old_mobi_libs_before_alloc_fix`.

## 2. Résultat avec allocateur FNV (v1 puis v2) : échec immédiat epoch=1

- v1 (pointeur de vue hashé) : au démarrage à froid, l’allocation du graphe
  déclenche `ggml_gallocr_needs_realloc: plan/identity mismatch at node 0
  (model.input_embed)` → realloc forcé → **immédiatement** `HX40 READ_A
  epoch=1 layer=0 i=0 id=-1067909120` puis `HX40 INVALID`, warmup
  `SocketTimeoutException: timeout`.
- v2 (empreinte sans pointeur brut, structure de vues/ne/nb/type) : même
  log `plan/identity mismatch at node 0 (model.input_embed)` (signatures
  `b2b8bf3805cf5014` vs `dcb72980b21aec7c`) → realloc forcé → **même HX40 dès
  epoch=1** (`-1067909120`, `0xc0590000`).
- Conclusion : le mismatch de `model.input_embed` existe même sans pointeur
  (champ structurel différent entre graphe de réserve et de calcul) ; surtout,
  **un realloc forcé pendant la préparation du graphe HTP corrompt immédiatement
  le buffer `CPU#ffn_moe_topk-0#0`**. C’est une preuve directe du risque P54/P55 :
  le plan mémoire n’est pas la seule structure à invalider ; il faut invalider
  les lots DSP compilés / le cache de graphes / les références de session et
  attendre les fences avant tout realloc (ou ne pas réutiliser ce plan).
- Le test unitaire `test-alloc` du fork reste PASSED avec v2 (mismatch détecté
  et realloc forcé sans chevauchement) ; `test-pass45-determinism` reste PASS.

## 3. Retour baseline (sans allocateur FNV)

- Bibliothèques d’origine restaurées dans `jniLibs` et APK baseline installé :
  SHA-256 `730DADD651F7826E2FA6FBF0BB65E41030BCFEF2218CC5203007511A80BF573A`
  (85 455 738 octets).
- Après un `force-stop`, un délai de **3 s** avant `am start` est nécessaire
  pour retrouver un démarrage propre (`prêt (port 8080, génération de contrôle
  OK)`). Avec seulement 500 ms, le warmup échoue encore (`SocketTimeoutException`)
  — à rapprocher de P59 (libération FastRPC/DSP différée) ; à reproduire et
  mesurer.
- Les tests HX40 « avec/sans » sont donc interrompus après cette preuve
  d’échec immédiat ; le marqueur `files/qwen_no_restart` est en place pour les
  prochains tests sans redémarrage automatique de `:qwen`.

## 4. État de l’oracle CPU

Source indépendante repérée : `gat45/hexora-npu-gpu` (cloné dans
`E:\temp\opencode\hexora-npu-gpu`), `bin/qwen4_run.rs` + `qwen4_model.rs`
(`temperature <= 0` → argmax greedy), mais le dépôt ne contient ni `Cargo.toml`
ni binaire précompilé. L’oracle 40 couches n’est pas encore construit.
