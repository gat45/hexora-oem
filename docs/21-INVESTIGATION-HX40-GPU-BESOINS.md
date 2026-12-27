# HX40 : expériences d'isolation, GPU et besoins pour continuer

## 1. HX40 / reload — expériences faites après HX41

Sonde `HEXORA_DEBUG_ENV` ajoutée : `QwenEngineHost` lit `files/debug_env.properties` (préfixes
`GGML_HEXAGON_`, `LLAMA_MOE_`, `HEXORA_`, supprimé après essais) avant `eng.init/load`.
Deux cycles stop/start same-process testés par configuration, sans annulation :

| Config | Résultat | Observation |
|---|---|---|
| Défaut | 2/3 cycles OK (précédent) | 3e échec → `empoisonne` |
| `GGML_HEXAGON_COMPILED_BATCH_CACHE=0` | **0/2** | même `HX40 READ_A/INVALID id=-1067909120` couche 0 |
| `GGML_HEXAGON_FUSE_ROUTER=0` | **0/2** | échec plus tôt `llama_decode=-3` (HTTP 500), pas de HX40 INVALID |
| `GGML_HEXAGON_GRAPH_CACHE_ENTRIES=1` | **0/2** | même `HX40 READ_A/INVALID id=-1067909120` couche 0 |

Conclusion : désactiver le cache de lots compilés ou réduire le cache de graphes ne corrige pas ;
désactiver la fusion routeur change le mode d'échec (le défaut n'est pas uniquement la fusion).
Le tenseur fautif reste `CPU#ffn_moe_topk-0#0` (type 26 I32, `ne=8,24`, `nb=4,32`) dont la ligne 0
contient 8 float32 négatifs cohérents (`-3.390625 … -2.12`). La prochaine étape est HX43 :
instrumenter `ggml_backend_tensor_copy`/`ggml_backend_sched` pour comparer l'entrée/sortie du
producteur top-k (HTP) et de la copie CPU, avec génération/pointeur/source, puis HX46 (séparer
sessions/mappings) et HX48 (processus moteur isolé).

## 2. GPU / mémoire — état vérifié

- Aucun backend OpenCL/Vulkan de calcul dans les dépôts locaux (`hexora` OpenCL n'est pas cloné
  ici) ; `gpu_probe` ne confirme que la présence matérielle (`Adreno840v2`, `libvulkan.so`,
  `libOpenCL.so`, `ro.hardware.vulkan=adreno`).
- Mesures mémoire réelles : `MemAvailable` ~1,2–1,34 Go, PSS app ~492 Mo, `moe_window_slots_cur=97/132`
  (`pressure_tier=3`) → shrink encore actif ; thermique `Thermal Status: 4` (critique).
- `IonTotalCache` non retrouvé dans `dumpsys meminfo` de ce build ; `mm_stat` zram toujours
  inaccessible SELinux.

## 3. Ce qu'il faut pour continuer (besoins concrets)

1. **Dépôt GPU** : cloner/localiser `gat45/hexora` branche `feat/gpu-opencl-device-matrix` (ou
   fournir le chemin) + décider la cible : OpenCL d'abord (déjà amorcé) ou Vulkan ; confirmer si
   on adapte `hexora`/`moteur` ou si on isole un service GPU séparé. Sans source OpenCL local,
   impossible d'intégrer un vrai backend GPU dans le harnais.
2. **Arbitrage CPU/GPU/NPU** : contrat de décision et priorités (latence vs mémoire vs énergie),
   et autorisation de mener des essais de charge GPU/NPU simultanés sur le téléphone.
3. **HX40 natif** : instrumentation HX43/HX46 à compiler dans le fork MobiInfer (logs de copie
   scheduler + producteur top-k) et décision sur le repli **processus moteur dédié `:qwen`**
   (recommandé pour arrêter de bloquer sur le hot reload). Accord pour modifier le fork local /
   éventuellement pousser une branche sur un dépôt OEM.
4. **Campagne à froid + oracle** : téléphone au repos/refroidi (Thermal Status ≤ 2), 3 générations
   de 256 jetons, autres apps arrêtées, mesures CPU/temp/PSS/ION/acceptation ; et décision sur
   l'oracle : température 0 bloque le worker local → soit patch natif greedy, soit oracle CPU de
   référence (40 couches, actuellement ~4,5 s/token, prévoir un sous-ensemble de couches ou
   parallélisation), soit comparaison logits/top-k avec une tolérance documentée.
5. **Accès** : confirmer l'autorisation de redémarrer/relancer l'app et d'utiliser `su -mm` pour
   les relevés (déjà utilisés) ; aucun secret requis pour les essais locaux.

## 4. Artefacts de cette passe

- APK : SHA-256 `EE46F5F3BCF8CB6F5DB43022EC548C1B8E4FE91FD37366D5B0AA943534942056`.
- Fichier `debug_env.properties` supprimé de l'appareil ; processus relancé propre, Qwen4 prêt,
  backend `ok`.
