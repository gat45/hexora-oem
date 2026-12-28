# Hexora Harness — backend + frontend Android

Harnais d'agent Android autonome : backend Node.js 24 sans dépendance externe, frontend web
mobile-first/PWA, application Android `com.hexora.harness` avec pont natif loopback et moteur
Qwen4 (MobiInfer, Hexagon HTP v81) embarqué dans le processus de l'app.

## Architecture actuelle

- **App Android** (`android-app/`) : WebView + `BridgeService` (pont `127.0.0.1:8790`, jeton
  `X-Hexora-Token`), `BridgeIO` (E/S bornées, protocole HTTP validé), `QwenEngineHost`
  (cycle de vie du moteur, validation GGUF/experts, génération de contrôle avant « prêt »),
  `LlamaEngine` JNI (`com.mobiinfer.demo`), overlay, traduction OEM ColorOS.
- **Backend embarqué** (`backend/src/server.mjs`) : démarré par l'app dans le namespace global,
  écoute `127.0.0.1:4317`, jeton `Authorization: Bearer` / `?token=`. Données persistantes dans
  `/data/local/tmp/hexora-runtime/data` (préservées aux redémarrages).
- **Moteur Qwen4** : `Qwen4-35B-A3B-Dflash2-Q4_0.gguf` + experts HTP tuilés (40 couches) dans
  `/data/user/0/com.hexora.harness/files/models/qwen4-35b-a3b-q40/`, API locale
  `127.0.0.1:8080/v1` (SSE ; température 0.6 ; `stream: true` car le non-streaming et
  température 0 bloquent le worker du fork).
- **Frontend** (`frontend/`) : chat streaming, outils, mémoire, automatisations, moteurs/IA,
  miroir écran, terminal, MCP.

## Routes natives principales (pont 8790, jeton requis)

- `GET /health` : AICore présent, binaire `su`, root autorisé réellement.
- `GET /qwen/status`, `POST /qwen/start|stop|cancel` (`stop` + `wait_ms` renvoie le bilan du
  nettoyage), `POST /qwen/complete` (≤128 jetons, `[DONE]` obligatoire, TTFT, jetons, débit
  prefill/décodage corrigé N−1, `finish_reason`, télémétrie native), `GET /qwen/telemetry`,
  `POST /qwen/telemetry/reset`, `POST/GET /qwen/route-trace` (trace MoE par couche/expert 0..39).
- `GET /diag/sample` : PSS/RSS, threads, fds, mémoire, thermique, batterie.
- `GET /ui/observe`, `POST /ui/act` (`tap`, `tap_text`, `tap_desc`, `tap_id`, `text`, `key`).
- `GET/POST /screen/frame`, `/ocr`, `/root/exec`, `/root/write` (atomique), `/aicore/*`,
  `/aiunit/*`, `/oem/*` (voix, notification, thermique, vibration, lancement, overlay,
  presse-papiers, boost, getprop).
- Toute action POST/PUT/PATCH exige un corps JSON non vide ; `enable` de boost/overlay est
  obligatoire ; erreurs de protocole/paramètres en 400/413/431.

## Lancer

```powershell
powershell -ExecutionPolicy Bypass -File I:\hexora\hexora-harness\start-backend.ps1
# ou
cd I:\hexora\hexora-harness\backend
node src/server.mjs
# http://127.0.0.1:4317
```

Sur l'appareil, l'APK embarque le backend et le moteur : lancer l'app, autoriser les
notifications, puis utiliser l'UI servie par le backend local.

## Fournisseurs par défaut

| Clé | Endpoint | Modèle | Notes |
|---|---|---|---|
| `qwen4` | `http://127.0.0.1:8080/v1` | `qwen4-les-hexagon.gguf` | API locale du moteur embarqué. `stream=true`, température `0.6`, `enable_thinking=false` ; protocole texte `TOOL_CALL`. |
| `op15` | `http://127.0.0.1:8899/v1` | `local` | `llama-server` (si présent). SSE + tools natifs. |
| `custom` | à configurer | — | serveur compatible OpenAI. |

## Tests

```powershell
cd I:\hexora\hexora-harness\backend
node --test
```

## Documentation

- `docs/06-AUDIT-COMPLET.md` — audit initial et correctifs.
- `docs/08-MOTEUR-QWEN4-EMBARQUE.md` — moteur Qwen4 embarqué (architecture, problèmes, tests).
- `docs/09-CORRECTIONS-AUDIT.md` — correctifs audit 39c2437.
- `docs/10-AUDIT-RESIDUEL.md` — audit résiduel Qwen4/cycle de vie.
- `docs/11-AUDIT-CROISE-7DD02B3.md` — audit croisé (identité GGUF, UI observe/act, contrôle génération).
- `docs/12-COMPLEMENTS-AUDIT.md` — notifications, écriture root atomique, diagnostic PSS/thermique, limites.
- `docs/13-CORRECTIONS-AUDIT-Q40.md` — validation GGUF/experts stricte, sérialisation start/stop/cancel, télémétrie native, corrections `/qwen/complete`, limites Q40.
- `docs/14-SESSION-544-Q40-ROOT-TRACE.md` — #544 reconstruit/testé, trace 0→39 réelle, backend non-root, essai qwen4_serve.
- `docs/15-AGENT-TEXTE-VERIFIEURS-PAPIERS.md` — journal de tâche/idempotence (doc 01, τ-bench), garde-fou texte renforcé (doc 04), pré/post-vérification `/ui/act` (V-Droid), limites LongMemEval.
- `docs/16-AUDITS-01-05-07-MEMOIRE-AGENT-TEXTE-DIAG.md` — mémoire structurée horodatée/supersession/abstention + preuves + couverture RAG (02/LongMemEval), agent troncature/refus/échéance, réparation texte par segment, AICore/AIUnit JSON et panneau traduction non compté, diagnostic PSS/Node/zram/capteurs (05), provider Hexora Q40 strict, sonde HX40 #544 (id invalide `-1067909120` couche 0 relu après reload, session saine `err=1=HTP_STATUS_OK`, TOP8 sans événement sur ce chemin).
- `docs/17-RAPPORT-UNIQUE-QWEN4-SNAPDRAGON-HEXORA.md` — lecture du rapport unique v2 (cadre des cibles non mesurées, cycle de vie/scratch/TOP8, checkpoints de mission, limites UFS/zero-copy et Security Scout).
- `docs/18-NOUVEAU-DOCUMENT8-HX41-POISON.md` — HX41 : `CPU#ffn_moe_topk-0#0` déclaré I32 (type 26) mais contenant 8 float32 négatifs (-3.39 à -2.12) après reload ; état `POISONED` du moteur (interdiction de recharger dans le même processus après échec) ; correction `HTP_STATUS_OK=1`.
- `docs/19-DEBIT-QWEN4-CORRECTIONS.md` — débit Qwen4 : spam HX40 RECOVER coupé, mmproj vision chargé à la demande, seuil draft `HEXORA_DRAFT_P_MIN=0.80`, timeout contrôle 30 s ; mesures 10–11,4 tok/s premier prompt court / 15,45 tok/s soutenu ; expériences sans draft rejetées.
- `docs/20-GPU-ADRENO-ION-PMIN-CORRECTIONS.md` — audit GPU Adreno (capacités seules), ION/thermique mesurés, sweep `p_min` 3 répétitions (0.90 retenu : 11,36 / 15,87 tok/s, 3/3), corrections 9.md (POISONED, auth API locale 8080, vision concurrente par génération, check HX40), sonde GPU et scripts bench/mémoire.
- `docs/21-INVESTIGATION-HX40-GPU-BESOINS.md` — expériences d'isolation HX40 (cbc=0, fuse_router=0, graph_cache=1), état GPU/mémoire, besoins concrets pour HX43/processus isolé, backend GPU OpenCL/Vulkan, campagne à froid et oracle.
- `docs/22-CORRECTIONS-P32-P40-GPU-OPENCL.md` — corrections P32–P40 (barrière vision native prewarm, état idle strict, single-flight sans abandon, clé atomique, horloge monotone, pycache), test OpenCL réel Adreno 840 (device GPUOpenCL détecté, kernels en cours de compilation), ancien bug allocateur FNV/plan périmé.
- `docs/23-GOUVERNEUR-THERMIQUE-PROCESSUS-QWEN-ALLOCATEUR.md` — gouverneur thermique récupéré/corrigé (unités µs, `read_gpu_temp` NA, politique 0..6, outil `tools/thermal_governor.py`), processus moteur isolé `:qwen` (IPC Messenger, kill/restart testés), allocateur GGML FNV-1a/realloc forcé porté depuis `htp-npu-runtime`/`ab-wt`, résultats OpenCL ADD/MUL_MAT.
- `docs/24-RISQUES-P53-P66-MEMOIRE-JZ.md` — registre P53–P66 (empreinte, fences DSP, cache compilé, IPC, mappings, IOVA, oracle), références JZ/Qualcomm/PR #32144 et campagnes mémoire multi-session ; marqueur `qwen_no_restart` pour les tests HX40.
- `docs/25-TEST-HX40-ALLOCATEUR-ECHEC-EPOCH1.md` — build natif, SHA-256/ABI, test HX40 avec allocateur FNV (mismatch `model.input_embed` → realloc forcé → HX40 dès epoch 1), retour baseline et délai de libération FastRPC/DSP.
- `docs/26-VALIDATION-ALLOCATEUR-INFERENCE-ECHEC.md` — validation inférence réelle de l'allocateur FNV : faux positifs batch (`input_embed`, `linear_attn_qkv_mixed-0`) puis mismatch `ffn_moe_gate-39` → realloc forcé → HX40 epoch 1 ; nécessité de stabiliser l'identité et d'invalider les caches HTP.
- `docs/27-ALLOCATEUR-TROIS-MODES-DIAGNOSTIC.md` — corrections FNV01–FNV06, modes `HEXORA_ALLOC_FNV=off|diagnostic|force`, sérialisation `batch_req_seq` (`seq_mtx`), tests réels : `off` prêt, `diagnostic` prêt malgré mismatchs layer 39, `force` → HX40 ; état persistant après échec.
- `docs/28-UFS-BENCHMARK-HISTORIQUE-REJOUE.md` — rejeu du benchmark UFS historique Hexora (`ufs_bench.c`, O_DIRECT) sur le GGUF Qwen4 réel : 2218–2480,6 MiB/s (4 threads, 4 MiB, 4 GiB lus), pas encore 3180 MiB/s.
- `docs/29-UFS-QWEN4-EXPERTS-4-8-16-LECTEURS.md` — lectures réelles des experts Qwen4 (`layer_000.bin`) à 4/8/16 lecteurs, blocs 4 MiB, O_DIRECT : médianes 2763,5 / 2481,1 / 2765,1 MiB/s, pics jusqu'à 3009,8 MiB/s ; 3,66 GiB/s non atteint.
- `docs/30-MESURE-IO-REEL-PAR-TOKEN-QWEN4.md` — mesure `/proc/<pid>/io` pendant 48 tokens réels : 116,3 Mo/token `rchar`, 125,6 Mo/token `read_bytes`, 156 lectures/token, 1 717 défauts experts (~2,0× les poids utiles).
- `docs/31-OPENCL-MUL_MAT_ID-Q4_0-ADREO-840.md` — OpenCL Adreno 840 : `MUL_MAT_ID` Q4_0/F32 **112/112** (n_mats=8, n_used=1/2/4, décalages d'IDs), test synthétique, pas encore d'inférence GPU.
- `docs/32-UFS-GRID-QWEN4-EXPERTS.md` — grille lecteurs 1..32 et blocs 64 Kio..4 Mio sur experts Qwen4 réels : pic 3307,8 MiB/s (2 lecteurs, 4 Mio), médiane stable 2859,4 (16 lecteurs), 64 Kio faible ; 3,66 GiB/s non atteint.
- `docs/33-HX28-UFS-QWEN4-EXPERTS-MESURES.md` — banc `hx28.c` fourni sur couche réelle Qwen4 (432 Mio, 256 experts) : 2124–2225 MiB/s (preadv, 4 workers, 1728 Kio), max 2901,4 MiB/s (4 Mio, 16 workers) ; 3,66 GiB/s non atteint.
- `docs/34-AB-SANS-DRAFT-ECHEC-WARMUP.md` — référence draft 10,57 tok/s (48 tokens) ; `HEXORA_NO_DRAFT=1` échoue au warmup (`SocketTimeoutException`) ; état propre restauré.
- `docs/35-HEXORA-NO-DRAFT-1-DIAGNOSTIC-HX40.md` — logs du mode sans draft : `draft_n_max=0`, `prepare OK`, puis HX40 immédiat epoch 1 (`-1067909120`) et `MoE expert id is out of range`.
- `docs/36-HX31-TELEMETRIE-MOE-QWEN4.md` — patch hx31 intégré : pendant 48 tokens, `expert_pread_bytes` 68,35 Mo/token logique, `expert_wait_ns` 48,9 ms/token (~54 % du temps), amplification ~1,84× vs stockage.
- `docs/37-AB-PREFETCH-EXPERT-WAIT.md` — A/B prélecture active vs coupée : lectures experts −36,9 % (69,34→43,72 Mo/token), attente installation −19,5 %, débit +5,7 % (10,87→11,49 tok/s) ; réserve méthodologique cache chaud.
- `docs/38-OPENCL-BUILD-FORK-ETAPE.md` — build du backend `libggml-opencl.so` du fork réussi (GGML_OPENCL=ON, correctif ABI get_alloc_size), module non encore chargé par `:qwen` ; tests d'inférence mixte à suivre.
- `docs/39-OPENCL-CHARGE-DANS-QWEN.md` — `libggml-opencl.so` exporte `ggml_backend_init` et est réellement chargé dans `:qwen` (Backend count 3, GPUOpenCL Adreno 840 7556 MiB) ; inférence encore HTP par défaut.
- `docs/40-HX44-OPENCL-Q40-TUILED-HOST-TESTS.md` — HX44 Q4_0 tuilé lu directement par OpenCL : tests hôte **2/2 PASS** (3072 tuiles, gate/up 512, down 2048 ; mock CL quarantaine) ; pas encore branché dans `:qwen`.
- `docs/41-HX39-SONDE-OPENCL-OPTIONNELLE-QWEN.md` — HX39 validé : `HEXORA_OPENCL=0` → opencl=off ; `=1` → Adreno 840 énuméré, `routed=0`, Backend count reste 2 (pas d'enregistrement global).
- `docs/42-RECHERCHE-REVERSE-MOBIINFER-ROWS2.md` — synthèse reverse rvs-snap (route=5, DFlash2 rows=2, top-k/lookahead résiduel, adaptation hunk llama-moe-slot rows2).
- `docs/44-RESULTATS-150-TOKENS-ET-CORRECTIONS-PONT.md` — 150 jetons : 13,29 tok/s (T=0) et 14,57 tok/s (T=0,6), TTFT 1509/1458 ms ; plafond pont 128→512 ; F1/F2 appliqués ; F3/F4/SSE/UI restants.

## Licence / clean-room

Aucun code des projets tiers n'est copié. Les principes et protocoles publics (OpenAI chat
completions, SSE, uiautomator XML, HTTP, MCP) sont implémentés indépendamment.
