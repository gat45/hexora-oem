# 54 - Qwen4 35B-A3B et LoRA R4 : croisement littérature / dépôts / tests

Date : 2026-12-29.

## 1. Architecture Qwen4 vérifiée en ligne
Sources : Hugging Face `Qwen/Qwen4-35B-A3B`, blog Qwen4, Sebastian Raschka, Unsloth, vLLM.
- 40 couches = 10 blocs de (3 × Gated DeltaNet + 1 × Qwen Sparse Attention), chacune suivie du MoE.
- 256 experts routés, **top-8 + 1 shared**, expert intermédiaire 512, hidden 2048, vocab 248320.
- PLE n-gram ~20B, MTP/DFlash ~2B, contexte 1 048 576.
=> Concordant avec le reverse local (`MOBIINFER_FULL_MAP.md`) et le fork MobiInfer.

## 2. Branches LoRA R4 vérifiées
- `gat45/hexora` branche `feat/qwen4-lora-r4-capture-20261229` @ `1c031d7` :
  `runtime/qwen4_lora/{probe.cpp,q4.py,campaign.py,unit.cpp,test_oracle.py,test.sh,README.md}` présents.
- `gat45/hexora-oem` branche `feat/android-qwen4-lora-r4-20261229` @ `f11afb0` (base main `60e1a8c`) :
  `R4Session.kt`, `QwenEngineHost.kt`, `r4.patch`, `profile.py`, `test_r4.py`, `README.md`.
- `r4.patch` s'applique proprement (`git apply --check` OK) sur `I:\hexora\Mobiinfer-Fix`.
  Il ajoute le reçu `HEXORA_R4_ACK/CONTEXT` dans `moe_runtime.cpp` et `common/common.cpp`.

## 3. Problèmes constatés
- `test_r4.py` échoue sous Windows/MinGW : le C++ embarqué utilise `setenv/unsetenv`
  sans `#include <cstdlib>` (8 erreurs). Correction de portabilité à apporter à la branche.
- Campagne réelle `probe.cpp` non exécutable sur le fork actuel : le probe attend
  `ffn_out-0..39` et `result_norm`; le fork n'émet pas ces noms, et `result_norm` n'y figure
  qu'en commentaire/assertion. Le callback `cb_eval` du fork déclenche de plus le split
  HX40 déjà identifié (`READ_A/ffn_moe_topk-0`).
- `!has_loras` dans `llama-graph.cpp:1985,1989,2056,2377` désactive HX45/HX47 dès qu'un
  LoRA est actif ; il faudra vérifier projection par projection avant de relâcher.
- `R4Session.configure` recalcule SHA-256 du tronc 13,4 Go + 40 experts (31,5 Go) au
  démarrage : allongement du démarrage à mesurer sur CPH2747.
- L'intégration Android est gated/off par défaut ; l'APK de production installé ne charge
  pas `R4Session.kt`/`HEXORA_R4_*`. Mesures réelles (40 couches, débit, RSS, non-régression)
  restent à faire.

## 4. État appareil
CPH2747 disponible, ADB et poids présents. APK stable `hexora-final.apk`, `debug_env.properties`
absent, état `prêt (port 8080, génération de contrôle OK)`.
