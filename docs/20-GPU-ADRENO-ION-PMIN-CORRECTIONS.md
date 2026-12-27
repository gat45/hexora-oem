# GPU Adreno 840, ION/mémoire, sweep `draft_p_min` et corrections 9.md

## 1. Audit GPU Adreno 840 (état réel local)

Inspection en lecture seule des dépôts locaux (aucun nouveau backend GPU ajouté) :

| Projet local | Constat |
|---|---|
| `I:\hexora\nexus-hexora-main` (`cdb6309`) | `DeviceBench.kt` sonde Vulkan/GLES, fréquence `kgsl-3d0` et `/dev/kgsl-3d0` ; ce sont des **diagnostics**, pas un calcul GPU. Aucun kernel OpenCL/Vulkan d'inférence. |
| `I:\hexora\moteur` | README : backend CPU dense / Qwen4 CPU (mmap + déquant) ; pas de backend Hexagon/GPU branché. Le reverse MobiInfer note `libggml-vulkan` surtout pour vision/imagegen, pas pour le MoE LLM. |
| `I:\hexora\inkling-2-mini-master` | En-têtes upstream `ggml-vulkan.h`/`ggml-cuda.h` présents dans `runtime/b12977`, documentation de co-exécution GPU/NPU ; pas de portage Snapdragon Adreno démontré. |
| `MobiInfer 0.5.12` | Chemin HTP/NPU observé ; contribution GPU non mesurée ; le chemin GPU n'est pas utilisé par notre harnais. |
| `hexora-harness` | Fournisseur `hexora` (qwen4_serve 8081) présent, pas d'arbitrage CPU/GPU/NPU ni de placement dynamique. |

Conclusion honnête : **Adreno 840 n'est pas intégré comme backend de calcul dans le harnais**.
La branche externe `gat45/hexora` `feat/gpu-opencl-device-matrix` n'est pas un backend
opérationnel branché ici. Un outil `gpu_probe` (lecture seule via adb) expose désormais les
capacités (modèle/fréquence Adreno, présence `libOpenCL.so`/`libvulkan.so`, GLES/Vulkan) sans
revendiquer d'intégration. La matrice CPU/GPU/NPU et les mesures d'énergie/précision restent à
faire ; le GPU et le NPU partagent la DDR, aucune accélération n'est promise sans mesure.

## 2. Mémoire / ION / thermique

- `dumpsys meminfo` global peut afficher `IonTotalCache` (ex. ~7,67 Gio) : ce cache est
  largement récupérable et recoupe d'autres compteurs ; ce n'est pas une fuite démontrée.
- `com.mobiinfer.demo` n'est pas le processus actif de notre harnais : le moteur tourne dans
  `com.hexora.harness` (uid `u0_a454`), le backend Node dans son processus séparé même uid.
- Script `tools/qwen_mem_probe.py` ajouté : échantillonne pendant une génération 256 jetons
  `MemAvailable`, `dumpsys meminfo com.hexora.harness` (PSS/RSS), `dumpsys meminfo` global
  (ION/GPU/CMA), swaps, fréquences CPU, thermique et zones.
- Mesures réelles de cette passe : voir §4.

## 3. Corrections issues de `9.md` (cycle de vie, auth locale, vérificateur)

- **BUG-01 (P0)** : `POISONED` revalidé sous verrou au moment effectif du démarrage dans
  l'exécuteur (`ensureStarted`) et au début de `load()` ; un start déjà en file ne contourne plus
  l'état empoisonné.
- **BUG-02 (P0)** : un nettoyage incomplet (`stopLocalApi`/`unload` en erreur) passe le moteur en
  `POISONED`.
- **BUG-03 (P1)** : une annulation volontaire (stop/remplacement de génération) pendant un
  chargement n'empoisonne plus le moteur si le nettoyage réussit.
- **BUG-04 (P1)** : `hasSuccessfulLoad` distinct de `cachedInitDone` ; seul un chargement complet
  avec génération de contrôle OK rend un reload ultérieur « chaud ».
- **BUG-05 (P1)** : `STOP` ne masque plus `POISONED` (état et détail conservés).
- **BUG-06 (P1)** : chaque `stop` a son propre `StopResult(latch, report)` ; `stopAndWait` lit son
  rapport et non un champ partagé.
- **BUG-07 (P1)** : l'API locale Qwen 8080 démarre avec une clé aléatoire par processus écrite
  dans `files/backend/qwen_api.key` (privée) ; `localApiReady`, `warmupGeneration`, `/qwen/complete`
  et le backend (`HEXORA_QWEN_KEY_FILE`) l'utilisent en `Authorization: Bearer`. Une requête sans
  clé sur `/v1/models` ou `/v1/status` est rejetée 401.
- **BUG-08/09/10** : `tools/check_hx40_capture.py` détecte `HX40 INVALID` (code 2), filtre par PID
  optionnel (mélange cold/reload), et détecte les doublons de top-8.
- **BUG-12** : l'échec de chargement vision (`loadMmproj`) remonte l'erreur avant l'envoi d'une
  requête image via `/qwen/vision/ensure` (le fournisseur échoue explicitement).

## 4. Sweep `draft_p_min` — 3 répétitions par valeur (27 essais)

Script `tools/qwen_pmin_sweep.py`, résultats bruts `E:\temp\opencode\pmin_sweep_results.json`.
Prompts fixes 48 puis 64 jetons, redémarrage processus neuf à chaque essai.
**Les échecs de démarrage comptent dans le dénominateur ; les médianes ne portent que sur les
démarrages réussis (biais de sélection signalé).**

| p_min | 1er prompt médian tok/s | 2e prompt médian tok/s | Gain 2e vs 0.00 | Acceptation 2e | Démarrages réussis |
|---:|---:|---:|---:|---:|---:|
| 0,00 | 9,95 | 12,66 | référence | 23,53 % | 3/3 |
| 0,55 | 10,35 | 14,85 | +17,30 % | 56,14 % | 1/3 |
| 0,65 | 11,145 | 15,825 | +25,00 % | 59,26 % | 2/3 |
| 0,75 | 10,58 | 15,30 | +20,85 % | 68,09 % | 3/3 |
| 0,80 | 9,965 | 15,21 | +20,14 % | 68,89 % | 2/3 |
| 0,85 | 9,23 | 15,05 | +18,88 % | 68,89 % | 3/3 |
| **0,90** | **11,36** | **15,87** | **+25,36 %** | **70,45 %** | **3/3** |
| 0,95 | 10,12 | 14,24 | +12,48 % | 65,12 % | 1/3 |
| 0,98 | 10,41 | 13,49 | +6,56 % | 61,54 % | 3/3 |

- **Choix retenu : `p_min=0.90`** (meilleur compromis observé : meilleure médiane 1er et 2e
  prompt, 3/3 démarrages, acceptation 70,45 %). Défaut applicatif `HEXORA_DRAFT_P_MIN=0.90`,
  surchargeable par env. Ce choix reste **provisoire** : 3 répétitions, pas d'ablation isolée,
  et le script initial n'a pas extrait `p_min_effective` (corrigé pour les campagnes futures).
- Entre 0,65 et 0,75, l'acceptation monte (59,3 → 68,1 %) mais le débit 2e baisse
  (15,825 → 15,30 tok/s) : une meilleure acceptation ne garantit pas un meilleur débit.
- Taux d'échec de démarrage global : **6/27** (0,55 : 2 ; 0,65 : 1 ; 0,80 : 1 ; 0,95 : 2), avec
  génération de contrôle qui expire malgré le timeout 30 s. Les causes (thermique, pression
  mémoire, warmup) ne sont pas isolées ; ne pas masquer ces échecs dans les médianes.

## 4.1 Vérification finale `p_min=0.90` (APK avec auth + POISONED)

- `runtime.log` confirme `common_speculative_impl_draft_dflash: - n_max=6, n_min=0, p_min=0.90`.
- Test réel : 1er prompt 48 j = 9,35 tok/s (acceptation 53,1 %) ; 2e prompt 64 j = **15,93 tok/s**
  (acceptation 70,45 %, `total_ms` 5696). Un autre essai antérieur à 0,90 donne 11,36 / 15,93.
- `POST /qwen/status` : prêt. La variance du 1er prompt reste liée au contenu/acceptation.

## 4.2 Mémoire / ION / thermique mesurés

- Sonde `tools/qwen_mem_probe.py` pendant une génération de 128 jetons :
  - `MemAvailable` 1 209 700 kB avant → 1 344 792 kB après ;
  - PSS app ~492 074 kB, RSS ~329 736 kB, Native Heap ~60 982 kB, Graphics ~49 840 kB ;
  - `SwapTotal` 12 582 908 kB, `SwapFree` ~9,55 Go (swap logique utilisé ~2,9 Go) ;
  - `moe_stats` après : `width=132`, `moe_window_slots_cur=97 / max=132`, `pressure_tier=3`
    → le shrink mémoire reste actif malgré le mmproj différé (seuil grow 1550 Mo non atteint).
  - `dumpsys meminfo` global sur ce build ne trouve pas `IonTotalCache` (ligne absente) ;
    les valeurs ION collées (~7,67 Gio) ne sont donc pas reproduites par cette commande ;
    `mm_stat` zram reste refusé par SELinux, `/proc/swaps` accessible via `su -mm`.
  - Thermique : `Thermal Status: 4` (critique) après la campagne ; CPU0–7 ~55–61 °C,
    GPU0/1 ~46–48 °C. Les mesures de débit ci-dessus sont donc faites à chaud ; une campagne
    à froid (3 × 256 jetons, cooldown) reste nécessaire.

## 4.3 Auth locale et vision (vérifié sur appareil)

- `GET http://127.0.0.1:8080/v1/models` sans clé → **401** ; avec `Authorization: Bearer
  <qwen_api.key>` → **200**.
- `/api/engines` backend : `qwen4 ok=true status=200` (clé lue depuis
  `files/backend/qwen_api.key`).
- `POST /qwen/vision/ensure` concurrent (2 appels) sur processus neuf : un appel
  `vision chargee en 1 ms (rc=0)`, l'autre `vision deja chargee` (single-flight) ;
  télémétrie `vision_loaded=true` ; process neuf suivant `vision_loaded=false` (lazy).
- `/qwen/complete` après auth : ok, texte `2 + 2`, `finish_reason=length` (limite 4 jetons).
- Sonde GPU réelle (lecture seule) : `ro.board.platform=canoe`, `ro.hardware.vulkan=adreno`,
  `Adreno840v2`, `/system/lib64/libvulkan.so` et `/vendor/lib64/libOpenCL.so` présents ;
  aucun backend de calcul GPU branché dans le moteur Qwen4.
- Cycle de vie après corrections : **2/3 cycles stop/start same-process réussis** (2,2 s/jeton
  de contrôle puis `OK`), le 3e échoue avec génération de contrôle expirée et passe bien en
  `empoisonne` (`reload same-process echoue ... - relancer l'application`) ; `/qwen/start` est
  ensuite refusé tant que le processus n'est pas redémarré. Après `force-stop` + relance :
  prêt en 13 s, backend `ok`. La correction HX40 native reste donc toujours nécessaire, mais
  le mmproj différé et l'état POISONNED améliorent la robustesse observée.

## 5. Limites

- La cause racine HX40 (tenseur I32 contenant des float32 après reload) reste non corrigée.
- L'intégration GPU Adreno/OpenCL/Vulkan et l'arbitrage multi-moteurs ne sont pas faits.
- Les chiffres officiels 15,1 tok/s restent une référence ; le débit dépend du taux
  d'acceptation DFlash2, de la fenêtre experts effective et de la pression mémoire.
- Les mesures ont été faites à chaud (`Thermal Status: 4`), avec 6/27 échecs de démarrage sur le
  sweep ; les médianes excluent ces échecs et ne sont donc pas une estimation de bout en bout.
- Aucune ablation isolée n'a séparé le gain dû à `p_min` de celui dû au retrait des logs ou au
  mmproj différé.

## 6. Artefacts

- APK final (auth locale + POISONED + vision concurrence + `p_min=0.90`) :
  SHA-256 `6ACDCBD5BDDCC2F55D9879A7B7B271503DF1FC678AD86C987B00C0691740BBE1`
  (86 991 973 octets). Backend et patchs natifs sont publiés dans `hexora-oem`
  (`backend/`, `native/`) pour vérification ; les binaires restent locaux.
- `libmobiinfer.so` : 3 821 912 o, SHA-256
  `730206B368CB6964C996FA3A2F5ADC9AD3007573069B7CAED0DCC98F955B2219`.
- `libllama.so` : 5 286 680 o, SHA-256 `A6B674C7…`.
- `libggml-hexagon.so` : 1 574 584 o, SHA-256 `CF135FE9…`.
- Backend : 28/28 tests. Worktree MobiInfer : `23ca50b9`. Docs 19 (hash antérieur) est
  superseded par ce document pour l'APK final.
