# 53 - Audit croisé code vs reverse (2026-12-29)

Périmètre : `hexora-harness` (Android, backend, frontend), fork `Mobiinfer-Fix`
(commit `3c6be50e`), docs reverse `rvs-snap/reverse` (MOBIINFER_FULL_MAP,
OPS_VERIFY, ARCHITECTURE_CROSSOVER, BLIND_SPOTS, HX49). Lecture ciblée sur les
chemins critiques, pas relecture exhaustive des 100k lignes.

> État au 2026-12-30, relu dans le code : les points `rawHttp`, pont F3 (`sendStatusAndClose`,
> annulation à l'échéance, budget `rootExecGlobal`) et `providers.mjs` ci-dessous sont corrigés.
> L'oracle 40 couches reste ouvert.

## 1. Problèmes / bugs confirmés dans le code au 2026-12-29

### P1 - Cache d'imports DMA-BUF HX45 : identité incomplète et lifetime HX47
`src/hx45.cpp:115-162`
- `g_imports` est indexé par `(st_dev, st_ino, st_size, s.bytes)` sans vérifier
  `st_ino != 0`, sans propriétaire/génération ni offset. Le kit HX49 a montré
  qu'un fd/backing peut être recyclé avec un autre propriétaire/offset ; ici une
  réutilisation d'inode (ou inode 0 partagé) peut réutiliser un `cl_mem` pointant
  sur un ancien backing/poids.
- Les `cl_mem` importés ne sont jamais libérés (contournement Adreno) : la
  mémoire DMA-BUF reste épinglée jusqu'à la fin du processus.
- `Device::~Device` (`hx45.cpp:254-260`) fait `job.reset()` puis `drop(ptr)` :
  le slab HX47 est dans `g_imports`, donc son `cl_mem` survit à `drop(ptr)` qui
  libère le backing. Recréation de Device -> `cl_mem` orphelin / risque d'UAF.
  Correctif attendu : cache par sous-système avec durée de vie alignée, ou
  vérification d'identité (owner/generation/offset) et libération contrôlée.

### P1 - `hx45::Job::give_back` tue le processus (`std::abort`)
`src/hx45.cpp:134-140`
- En cas d'échec `clEnqueueReleaseExternalMemObjectsKHR` / `clWaitForEvents` /
  `clFinish`, `give_back()` fait `std::abort()` (SIGABRT). Cela contredit
  `hx45::execute()` qui quarantine proprement l'échec (`disabled=true`, retour
  false, `hx45.cpp:220-222`). Une erreur driver transitoire tue `:qwen` au lieu
  de désactiver le shadow.

### P1 - HX47 : quarantaine définitive sur une seule erreur
`src/hx45.cpp:290` (`d.failed=true` avant le calcul)
- Toute exception GPU (CRC, layout, timeout) met `Device.failed=true` pour tout
  le processus ; aucune récupération possible sans redémarrer `:qwen`. À
  distinguer d'une vraie corruption de cache.

### P1 - Oracle 40 couches absent
- Seule la couche 0 rang 7 est couverte par `hx45_shadow` (`llama-graph.cpp`,
  `llama-moe-slot.cpp`). La tentative `HEXORA_HX45_ALL_LAYERS=1` a produit
  `HX40 INVALID … ffn_moe_topk-0 type=26` puis l'arrêt du worker ; code annulé.
- Aucune référence CPU 40 couches n'existe ; les logs/weights/IDs 40 couches ne
  sont pas collectés. Le reverse décrit Qwen4 40 couches, 256 experts top-8 +
  shared ; l'audit ne peut pas valider les sorties experts sur 40 couches.

### P1 - `rawHttp` : `first-data` n'est pas le premier octet du corps
`QwenEngineHost.kt:127-202`, appel `:251-252`
- `onFirstByte` est invoqué à la ligne 168, après lecture complète des en-têtes
  et avant `clEnqueue`/lecture du corps : un serveur qui bloque après les
  en-têtes (ou renvoie un corps vide) est marqué `first-data`.
- `readChunked` ignore le CRLF de fin de chunk (`rawReadLine(inp)` ligne 183
  sans vérifier) et ne consomme pas les trailers du chunk 0.
- Pas de borne de taille de réponse (`ByteArrayOutputStream` non plafonné) ;
  pas de timeout d'écriture (seul `soTimeout` de lecture) ; une écriture lente
  peut bloquer le thread `:qwen`.

### P2 - Pont F3 : fermeture socket ≠ annulation de l'opération
`BridgeService.kt:177-190`, `:328-335`, `:368-391`, `:672-710`
- Le timer ferme la socket cliente à l'échéance, mais `runOwned` continue
  `qwenComplete` jusqu'à la fin de l'appel HTTP moteur (et garde
  `generationLock`). Un client abandonné laisse donc le worker long et
  l'admission génération occupés jusqu'à la fin moteur.
- `sendStatusAndClose` (401/503/408) est appelé avant la création du timer dans
  `handle` (ligne 310) ; l'écriture n'est pas bornée et peut bloquer un worker
  court.
- `rootExecGlobal` (`BridgeService.kt:1594-1603`) rappelle `rootExec` avec le
  même `timeoutMs` après échec `nsenter` : le budget peut atteindre 2× le délai
  demandé (contrairement au budget absolu F3).

### P2 - `providers.mjs` : refus température 0 global et fin de SSE
`backend/src/providers.mjs:230-233`, `:283-334`
- Le refus `temp <= 0` s'applique à tous les fournisseurs (OP15, Hexora, etc.),
  pas seulement Qwen4, alors que le message cible Qwen4 ; régression possible
  pour un provider qui utilisait greedy.
- Après `[DONE]`, `break outer` ignore les lignes déjà découpées après `[DONE]`
  dans le même buffer ; seul `buffer` résiduel est contrôlé. Un flux avec
  données après `[DONE]` est accepté silencieusement.
- `decoder.decode()` final (flush TextDecoder) n'est pas appelé après `done` ;
  un caractère UTF-8 coupé en fin de flux peut être perdu.

### P2 - Limite des variables de debug Android
`QwenEngineHost.kt` `applyDebugEnvFile` n'autorise que
`^(GGML_HEXAGON_|LLAMA_MOE_|HEXORA_)[A-Z0-9_]+$`.
Le reverse mentionne `MOBIINFER_LOW_VMEM`, `MOBIINFER_HTP_SESSIONS` : ils ne
sont pas pilotables via `debug_env.properties` (limitation/différence, pas
forcément un bug de sécurité).

## 2. Différences structurantes vs reverse (pas forcément des bugs)

| Sujet | Reverse MobiInfer | Projet actuel |
|---|---|---|
| Opbatch DSP | 1 opbatch ~23-31 ops/layer, ~40 allers-retours/token | HX45/HX47 expérimentaux, couche 0 only, OpenCL Adreno séparé |
| Experts | 256 experts top-8 + 1 shared, MUL_MAT_ID_SLAB 84/85 dans opbatch | HX47 split 6 HTP + 2 GPU sur couche 0, cache 32 slots fixe |
| Oracle | Qwen4 40 couches | couche 0 rang 7 seulement |
| DFlash2 | reverse : `n_max=6, n_min=3, p_min=0.30` adaptatif (`win_p_min=0.30f`) | logs antérieurs APP : `n_max=6 p_min=0.90 dspark=1` ; à vérifier avant conclusion |
| Tuiles experts | Q4_0 576 o (512 nibbles + 32 scales f16 = 64 o) | `hx45_kernel.inc` lit 576 o, scales f16 à +512, layout 32×32 ; concordant |
| Top-8 | tenseur I32 `[8, rows]` | `hx45_rows.hpp` vérifie I32, `ne[0]=8`, `nb[0]=4` ; concordant |
| Modèle | Qwen4 40 couches, 2048d, PLE, head Q6_K | non modifié ; concordant |

## 3. Ce qui est cohérent avec le reverse
- Format tiled Q4_0 32×32 sur 576 o et déquantification swiglu (gate/up/down)
  dans `hx45_kernel.inc` correspondent à `MOBIINFER_FULL_MAP`.
- Séparation du backend OpenCL Adreno (`libhx39-opencl.so` chargé séparément,
  `routed=0`) cohérente avec la contrainte de ne pas contaminer le stack GGML.
- `HX45` rows=2, cache 32, `observed_pread == LRU32` (docs 50-52) cohérents
  avec les métriques de cache du kit HX47.

## 4. Priorités proposées
1. Corriger le lifetime/identité du cache `g_imports` (et le `drop(ptr)` HX47).
2. Remplacer `std::abort()` de `give_back()` par une quarantaine sans crash.
3. Rendre `rawHttp` strict (first-byte réel, taille bornée, trailer chunked).
4. Brancher l'oracle 40 couches par hook d'évaluation (sans custom ops/layer),
   pas par 40 custom ops.
5. Ajouter annulation/release de `generationLock` quand le client est fermé,
   borner `sendStatusAndClose`, et corriger le double budget `rootExecGlobal`.
6. Vérifier la configuration DFlash2 réelle (0.30 vs 0.90) et le refus temp 0
   par provider.
