# Audit complet Hexora Harness — CPH2747 — 27/12/2026

Périmètre : code `backend/src`, `frontend`, `android-app` (Kotlin/manifeste), tests réels sur le
téléphone CPH2747 via l’APK embarqué (`com.hexora.harness`), + lecture des journaux Android
(logcat / lowmemorykiller), mesures mémoire et stockage.

APK audité après corrections : `I:\hexora\clone-compare\hexora-harness.apk`
SHA-256 `AEC8DC472410B17C7042FAB9D2220118DFCAED1AAC037255A85B577301E3CA95`.

---

## 1. Synthèse

- **Backend** : tests unitaires `node --test` = **17/17 OK**.
- **Fonctionnel réel** : ~50 contrôles API / pont natif / MCP / outils.
  - **OK** : 47 (dont vibration, presse-papiers, Android UI, OCR après corrections)
  - **Échec** : 2 (chat Qwen4 → tué par lowmemorykiller ; `text_process` via MCP sans contexte agent)
  - **Bloqué attendu** : 1 (OP15 Toolkit arrêté volontairement, port 8766 injoignable)
- **6 bugs corrigés pendant l’audit** (voir §5) : permission `VIBRATE` manquante, lecture arbre
  d’accessibilité cassée en mode pont, presse-papiers inutilisable sur Android 16, fuite du
  `TextRecognizer` ML Kit en cas d’erreur, `sseRun` sans `finally`, nettoyage WebView.
- **Pas de fuite mémoire continue démontrée** sur le backend Node après ~1 000 requêtes (RSS
  V8 oscille 42–148 Mo et redescend), mais plusieurs risques de ressources / lenteurs sont réels.
- **Angle mort critique sécurité** : les deux serveurs loopback (pont 8790 et backend 4317)
  n’ont **aucune authentification**. Toute app locale avec `INTERNET` peut appeler
  `/root/exec`, `/api/op15/terminal` (root), `/mcp` (avec `__confirmed=true`), lire l’écran, etc.
- **Stockage** : `/data` est à 98 % (12 Go libres). `/data/local/tmp` pèse à lui seul **255 Go**
  (anciens modèles/backups/images), deux copies complètes de MobiInfer Qwen4 = **~63 Go**,
  `/sdcard` = **32 Go**. Aucun fichier n’a été supprimé.

---

## 2. Ce qui fonctionne (testé en réel)

| Domaine | Tests | Résultat |
| --- | --- | --- |
| Backend HTTP | `/api/health`, `/api/engines`, `/api/providers`, `/api/tools`, journal, sessions CRUD, notes CRUD, mémoire CRUD, app-cards, automatisations CRUD, Gmail statut, MCP serveurs | OK |
| Modèles partagés | `/api/shared-models` : namespace global (`mnt:[4026532908]` = init), 2 roots (clone + original), 33,2 Go, GGUF v3, 40 couches, manifeste 256 experts | OK |
| Catalogue / téléchargement | `/api/models/catalog` 13 modèles, espace libre, refus 409 si espace insuffisant, démarrage réel, pause/reprise/cancel, reprise Range 8,1 → 9,2 Mo, SHA-256 | OK (partiel) |
| Capture / miroir | `/api/screen/frame` PNG 1,5 Mo (~1,17 s) | OK |
| OP15 | `/api/op15/status` (~4,45 s), `/api/op15/terminal` root (`uid=0`) | OK |
| OCR | `/api/ocr` + pont `/ocr` ML Kit : `OP15 PHOTO TEST` | OK |
| Pont natif | `/health`, `/aicore/status`, `/aicore/generate|summarize|proofread|rewrite`, `/root/status|exec`, `/oem/thermal|getprop|speak|vibrate|listen`, `/aiunit/status|translate`, `/ocr`, clipboard, overlay | OK |
| AICore / Gemini Nano | statut `AVAILABLE (3)`, génération « Paris » 0,20 s, résumé/correction/réécriture réels | OK |
| Root | `id` = `uid=0(root) context=u:r:magisk:s0`, terminal root, lecture/écriture/suppression `/data/local/tmp` | OK |
| TTS / STT | TTS `speak_text` OK (1,4 s) ; STT `listen_speech` timeout 1,5 s sans erreur (micro autorisé) | OK (voix non testée) |
| Vibration | **après ajout permission `VIBRATE`** : « Vibration 50 ms. » | OK (corrigé) |
| Presse-papiers | **après endpoints natifs** : set + get renvoient `Hexora clipboard test 123` | OK (corrigé) |
| Android UI | `android_foreground`, `android_apps`, `android_device_info`, `android_hardware`, `android_notifications`, `android_contacts`, `android_calendar_events`, `android_logcat`, `android_files`, `android_screenshot`, `android_ui` (2 nœuds pour notre WebView) | OK (limite WebView §4) |
| Outils web | `web_fetch` example.com, `web_search` OpenAI, `web_research` OpenAI | OK |
| Forensics / OEM | `oem_security_audit` (`green/1/0/Enforcing/2026-07-01/V16.1.0`), `forensics_probe` remoteproc, `oem_status`, `getprop_native`, `thermal_probe`, `vibrate`, `speak_text`, `listen_speech`, `oem_gameopt`/`oem_remotecontrol` statut, `open_app_native`, `send_notification`, `overlay_toggle` | OK |
| MCP entrant | `tools/list`, `tools/call` (`shared_models`, `models_catalog`, `aicore_status`, `oem_security_audit`, `forensics_probe`, `web_fetch`) | OK |
| Outils totaux | **75 déclarés / 71 disponibles** sans OP15 Toolkit | OK |

---

## 3. Ce qui ne fonctionne pas / est bloqué (et pourquoi)

| Élément | État | Cause précise / preuve |
| --- | --- | --- |
| **Chat Qwen4 (agent)** | ÉCHEC | Le test `/api/sessions/.../messages` a échoué en 2 s : `Erreur moteur (qwen4) : Moteur injoignable (http://127.0.0.1:8080/v1/chat/completions)`. Juste après, `logcat` : `lowmemorykiller: Kill 'com.mobiinfer.demo.dev' (6667) ... reason: critical pressure and device is low on memory` à 14:20:11. `GET /v1/models` (test provider) répondait en 3 ms car il ne charge pas le modèle ; la requête de génération déclenche l’allocation et le LMK tue le clone. MemAvailable était ~1,0–1,3 Go avant, ~8,6 Go après le kill. Le backend Hexora n’est pas en cause, mais son message d’erreur n’explique pas le kill. |
| **Vision multimodale réelle** | BLOQUÉ | Même cause RAM / pool MoE (`503 Shared MoE prefill pool could not allocate...`) quand le clone survit ; validée hors app avec 1,3 Go libres (réponse « Rouge. »). Non testable dans l’app tant que la RAM/le runtime ne sont pas réglés. |
| **`text_process` via MCP** | ÉCHEC | `ERREUR: Echec text_process : moteur LLM indisponible dans ce contexte`. L’outil exige `ctx.complete` fourni uniquement par la boucle agent ; via `/mcp` ou exécution directe il n’y a pas de moteur. Devrait soit utiliser le fournisseur courant, soit ne pas être exposé hors agent. |
| **Gmail search / send** | INDISPONIBLE | `gmail_status` : `configured=False, connected=False`. Nécessite Client ID/Secret Google Cloud + API Gmail + redirect URI à autoriser ; jamais testé en réel. |
| **AI Unit Binder générique** | NON IMPLÉMENTÉ | `aiunit_call` indisponible : seuls statut package (v17.0.31) et lancement traduction OEM existent. |
| **Traduction OEM** | PARTIEL | Ouvre bien le panneau ColorOS et affiche la traduction (vérifié précédemment), mais le pont renvoie un message immédiat, pas le texte traduit extrait. Il faudrait lire l’UI (uiautomator/OCR) ou utiliser une API Binder. |
| **OP15 Toolkit (63 outils `tk_*`)** | BLOQUÉ ATTENDU | App arrêtée volontairement (`force-stop com.op15.toolkit`) → port 8766 injoignable ; l’outil `op15_toolkit_status` le dit. Les 75 outils statiques restent disponibles. |
| **Bouton micro de l’UI chat** | FAUX POSITIF Probable | Le bouton utilise `webkitSpeechRecognition` (Web Speech API) dans une WebView Android : souvent non supporté → alerte « Reconnaissance vocale non supportee… ». Le STT natif (`SpeechRecognizer` via pont `/oem/listen`) fonctionne mais n’est branché que sur l’outil agent `listen_speech`, pas sur le bouton micro. |
| **Photo & retouche (picker/canvas)** | NON RE-TESTÉ VISUELLEMENT | Correction d’extension (`/\.(png|jpe?g|webp|gif|bmp|heic|heif)$/i`) présente dans `app.js`, mais pas de test visuel reproductible via adb dans cet audit ; à valider manuellement. |
| **Automatisations (exécution)** | NON TESTÉ | CRUD OK ; l’exécution réelle dépend de Qwen4 (indisponible, voir ci-dessus). De plus `runAutomationNow` crée une nouvelle session à chaque passage sans purge, et si `runMessage` lève une exception `nextRunAt` n’avance pas → boucle de retry toutes les 30 s. |
| **MCP sortant réel** | NON RE-TESTÉ | 0 serveur configuré actuellement ; testé précédemment avec serveur factice. |
| **Téléchargement complet 7–33 Go** | NON TERMINÉ | Test réel partiel seulement (pause/reprise/SHA) ; 12 Go libres bloquent les Qwen4 25–33 Go. Le job vit en mémoire du backend : si Android tue le processus, pas de reprise automatique (fichiers partiels conservés, relance manuelle OK). |
| **Actions UI natives** (`android_tap/input/key/swipe/longpress/open_url/launch`, `oem_ocr_scan`, `oem_oconnect`, `oem_translate`, lancement GameOpt/Remote Control) | NON EXHAUSTIF | Effets de bord non tous déclenchés ; `android_ui` ne voit que 2 nœuds pour notre WebView → les taps « par texte » dans l’app échouent, seuls les taps par coordonnées fonctionnent. Les apps natives devraient exposer leur arbre. |

---

## 4. Bugs corrigés pendant l’audit (6)

1. **Vibration cassée** : `android.permission.VIBRATE` absente du manifeste →
   `SecurityException` à chaque appel. Permission ajoutée ; retest « Vibration 50 ms. » OK.
2. **`android_ui` vide en mode embarqué** : `adb.mjs` appelait
   `run(['exec-out', 'cat /sdcard/hexora_ui.xml'])` au lieu de
   `['exec-out', 'cat', '/sdcard/hexora_ui.xml']` ; en mode pont `list[2]` était `undefined`.
   Corrigé ; l’arbre remonte (2 nœuds pour notre WebView).
3. **Presse-papiers HS sur Android 16** : `cmd clipboard get-primary-clip` renvoie
   « No shell command implementation ». Ajout d’endpoints natifs `ClipboardManager`
   (`/oem/clipboard/get|set`) et routage bridge dans `adb.mjs` ; set/get testés OK.
4. **Fuite OCR** : `TextRecognizer` ML Kit n’était fermé qu’en cas de succès ; le `close()`
   est maintenant dans `finally` (fermeture garantie même sur timeout/erreur).
5. **Robustesse flux SSE** : `sseRun` n’avait pas de `finally` ; `sseEnd` est désormais toujours
   appelé. **WebView** : `onDestroy` libère le callback de choix de fichier, retire la WebView de
   son parent avant `destroy()`.

---

## 5. Mémoire, ressources et fuites potentielles

### Mesures réelles

- **Backend Node** : stress 93 requêtes (60 health, 15 catalog, 10 shared-models, 8 captures) :
  RSS **42,4 → 45,0 Mo**, threads 7, fds 21 → 19. Ensuite, après la suite complète et ~700 requêtes
  supplémentaires : RSS monté jusqu’à **148 Mo puis redescendu à 138 Mo** (heap V8 qui s’étend/GC
  paresseux). Pas de croissance monotone prouvée, mais :
  - `/api/shared-models` lit et parse `manifest.json` (~310 Ko) + README à **chaque appel** ->
    allocations inutiles ; mettre en cache par (chemin, mtime/taille).
  - `/api/health` fait un fetch bridge à chaque appel ; ~300 appels ont fait +17 Mo de heap V8
    temporaire (redescendu ensuite) ; un cache court / une réponse plus légère réduirait ça.
- **App Android** : `dumpsys meminfo com.hexora.harness` : **TOTAL PSS 194,9 Mo**,
  **RSS 360 Mo** (EGL/WebView ~47 Mo, Native Heap 20,7 Mo, Dalvik 10,8 Mo) ; processus Node
  ~70–110 Mo RSS. Normal pour WebView + Node + ML Kit, mais lourd pour un appareil à 16 Go
  déjà à 1,2 Go dispo.
- **Crash buffer** : trace native `libnode.so` / `v8::HandleScope::Initialize` à 13:14:20
  (com.hexora.harness) dans le buffer crash ; non reproduite depuis, backend actuel stable.
  À surveiller (node tué/relancé ou arrêt brutal pendant un handle V8).

### Risques / lenteurs identifiés dans le code

- **Mirror écran** : `setInterval(1200 ms)` + capture `screencap` ~1,17 s pour 1,5 Mo PNG.
  Chaque capture passe par `rootExec` **synchronisé par `suLock`** → sature le root et bloque
  tous les autres outils root tant que le miroir tourne (CPU/batterie/réseau local).
- **OP15 dashboard** : polling **toutes les 2 s** alors que `/api/op15/status` met **4,45 s**
  (83 zones thermiques + CPU + RAM + processus via root) → `op15Busy` enchaîne presque en continu.
  Cache 700 ms seulement côté serveur ; prévoir 10–15 s, échantillonnage natif ou delta.
- **`android_screenshot`** écrit des PNG de ~1,5 Mo dans `data/screenshots/` sans purge ni limite.
- **BridgeService** : `Executors.newCachedThreadPool()` non borné (DoS local possible), aucun
  token d’auth ; `onDestroy` n’arrête pas les sockets clients actives ; `rootExec` en timeout
  destroy le `su` mais pas forcément ses descendants (thread lecteur daemon + buffer retenus).
- **TTS** : `ttsInitLatch.await(4 s)` à chaque appel si l’init TTS échoue ; pas de shutdown des
  requêtes en cours. **`listen_speech`** crée/détruit un `SpeechRecognizer` à chaque appel (ok).
- **Sessions / automatisations** : `sessions.json` réécrit en entier à chaque sauvegarde, jamais
  purgé ; chaque exécution d’automatisation crée une session permanente ; sur exception,
  `nextRunAt` n’avance pas → retry toutes les 30 s.
- **Téléchargement** : `fs.writeSync` dans la boucle événementielle Node (ok pour un seul DL mais
  peut bloquer légèrement les autres requêtes) ; pas de `WakeLock` Android → risque de mise en
  veille réseau écran éteint ; pas de notification de progression ; état du job en mémoire
  seulement (fichiers partiels + `.hexora-state.json` persistent).
- **WebView** : `allowFileAccess = true` inutile pour l’UI locale ; `usesCleartextTraffic=true`
  global ; pas de nettoyage des timers/retries `onReceivedError` dans `onDestroy` (mineur).

---

## 6. Angles morts sécurité (priorité maximale)

1. **Pont natif `127.0.0.1:8790` sans auth** — toute app locale peut appeler
   `POST /root/exec` (`cmd`), `/root/write`, `/oem/*`, `/aicore/*`, `/ocr`, `/aiunit/*`.
   `/root/exec` exécute **uid 0** via Magisk. → RCE root pour n’importe quelle app installée.
2. **Backend `127.0.0.1:4317` sans auth** — `/mcp` accepte `tools/call` avec
   `__confirmed=true` fourni par l’appelant (pas de vraie confirmation utilisateur) → exécution
   d’outils sensibles (`root_exec`, `root_write`, `root_delete`…) ; `/api/op15/terminal`
   (`root:true`) = shell root direct ; `/api/screen/frame` = capture d’écran ; `/api/sessions`,
   `/api/notes`, `/api/memory`, `/api/op15/kill` lisibles/exécutables. Le code prévoit
   `HARNESS_TOKEN` mais il n’est **pas activé** dans l’APK.
3. **Token à implémenter** : générer un secret par installation (SharedPreferences/Keystore),
   l’exiger sur 8790 et 4317 (header `X-Hexora-Token` ou Bearer), passer le token au frontend
   via cookie/URL initiale et l’inclure dans tous les fetch/SSE ; pour le pont, limiter aussi les
   commandes root à une liste blanche ou exiger une confirmation native.
4. **`android:usesCleartextTraffic="true"`** et WebView `allowFileAccess=true` : à restreindre
   (network security config limitée à 127.0.0.1, file access false).
5. **MCP** : le champ `__confirmed` ne doit pas être accepté d’un client externe sans session
   utilisateur authentifiée ; exiger une confirmation dans l’UI ou un token séparé.

---

## 7. Gros fichiers sur le téléphone (état 27/12/2026 14:17–14:22)

`df` : 457 Go au total, **445 Go utilisés (98 %), 12 Go libres**.
Rappels : `/data/data` et `/data/user/0` = mêmes fichiers (alias) ; `/sdcard` et `/data/media/0`
= mêmes fichiers ; les tailles ci-dessous sont en **GiB** (`1024^3`).

### Par répertoire

| Répertoire | Taille | Détail |
| --- | ---: | --- |
| `/data/local/tmp` | **255,4 Go** | modèles GGUF/Torc, images de partitions, backups, benchmarks |
| `/data/user/0` | **124,4 Go** | données privées des apps (dont 2× MobiInfer ≈ 63 Go) |
| `/data/media/0` (`/sdcard`) | **32,2 Go** | backups, logs OTA, quelques GGUF |
| `/data/app` | 17,6 Go | APK installés (dont APK Hexora ~50 Mo) |
| `/data/gsi` | 5,6 Go | images GSI/OTA |
| autres (`/data/adb`, `/data/system`, `/data/misc`, dalvik) | ~1,5 Go | |

Top `/data/local/tmp` : `torc` 24,8 Go, `qwen4` 21,8 Go, `torc-0116` 19,8 Go, `gemma-q5km.gguf`
18,0 Go, `qwen4-les-hexagon.gguf` 12,3 Go, `gemma_O12_dev.gguf` 12,0 Go, `Inkling-2-Mini...`
10,3 Go, `hermes36-q2_0.gguf` 9,6 Go, `Qwen3.8-27B-Q2_K.gguf` 9,3 Go, `marco_mini_q4.gguf`
9,2 Go, `geniex` 8,6 Go, `qwen9b-obl-Q4_K_M.gguf` 5,2 Go, `qwen3-8b-w4a16` 5,2 Go,
`models_marco_v2` 5,0 Go, `mystock_cn.img` 4,4 Go, `op15_bench` 4,4 Go, `llama` 4,3 Go,
`marco-nano.q4_0-fixed.gguf` 4,2 Go, `ab_stride_data` 2,8 Go, `Frost-Cyber...` 2,8 Go,
`odm_eu.img` 2,8 Go, `sweep` 2,7 Go, `mystock_eu.img` 2,7 Go, `myproduct_eu.img` 2,7 Go…

Top `/data/user/0` : `com.mobiinfer.demo` **31,4 Go**, `com.mobiinfer.demo.dev` **31,2 Go**,
`chat.atomic.app` 12,1 Go, `com.alibaba.mnnllm.android` 6,8 Go, `com.op15.unified` 6,6 Go,
`com.nexus.assistant` 6,1 Go, `com.jegly.offlineLLM` 5,4 Go, `com.yugahashimoto.andcode` 3,0 Go,
`com.example.agentic` 3,0 Go, `com.google.android.aicore` 3,0 Go, `com.oplus.aiunit` 2,9 Go,
`com.runanywhere.runanywhereai` 2,1 Go, `com.op15.opencoderoot` 2,0 Go, `com.termux` 1,7 Go,
`com.danemadsen.maid` 1,4 Go, `dev.shelly.terminal` 1,0 Go.

### Fichiers uniques > 1 GiB (51 fichiers, ~285,9 GiB cumulés ; alias `/data/data` et `/sdcard` fusionnés)

| Taille | Chemin |
| ---: | --- |
| 21,79 | `/data/local/tmp/qwen4/qwen4.torc` |
| 19,49 | `/data/local/tmp/torc-0116/models/gemma-q5km.torc` |
| 17,99 | `/data/local/tmp/gemma-q5km.gguf` |
| 12,49 | `/data/user/0/com.mobiinfer.demo/files/models/qwen4-35b-a3b-q40/models/qwen4-les-hexagon.gguf` |
| 12,49 | `/data/user/0/com.mobiinfer.demo.dev/files/models/qwen4-35b-a3b-q40/models/qwen4-les-hexagon.gguf` |
| 12,31 | `/data/local/tmp/qwen4-les-hexagon.gguf` |
| 12,01 | `/data/local/tmp/gemma_O12_dev.gguf` |
| 11,78 | `/data/local/tmp/torc/models/qw36-35b.torc` |
| 11,27 | `/data/local/tmp/torc/models/inkling2.torc` |
| 10,24 | `/data/local/tmp/Inkling-2-Mini-fid010-7.5GiB.gguf` |
| 10,02 | `/sdcard/op15_toolkit_data_backup_20261202.tar.gz` |
| 9,55 | `/data/local/tmp/hermes36-q2_0.gguf` |
| 9,27 | `/data/local/tmp/Qwen3.8-27B-Q2_K.gguf` |
| 9,15 | `/data/local/tmp/marco_mini_q4.gguf` |
| 7,94 | `/data/user/0/chat.atomic.app/files/llama-models/marco-nano.q8_0.gguf` |
| 7,30 | `/sdcard/Android/data/com.geniex.demo/files/local_models/Qwen3.5-9B-D2-A-MTP.gguf` |
| 5,38 | `/data/user/0/com.jegly.offlineLLM/files/models/qwen3.5-9b-pocketpal.Q4_K_M.gguf` |
| 5,24 | `/data/local/tmp/qwen9b-obl-Q4_K_M.gguf` |
| 5,00 | `/data/local/tmp/models_marco_v2/Marco-Nano-Instruct.Q4_K_M.requant.gguf` |
| 4,62 | `/data/user/0/com.alibaba.mnnllm.android/.../blobs/896bf5a7...c033af` (Qwen3.5-9B-MNN) |
| 4,41 | `/data/local/tmp/mystock_cn.img` |
| 4,27 | `/data/local/tmp/llama/Marco-Nano-INSTRUCT-8B-A0.6B-V2.i1-Q4_0.gguf` |
| 4,22 | `/data/user/0/com.nexus.assistant/files/marco_test.gguf` |
| 4,22 | `/sdcard/marco_test.gguf` |
| 4,22 | `/data/local/tmp/marco-nano.q4_0-fixed.gguf` |
| 3,54 | `/data/user/0/chat.atomic.app/.../Bonsai-27B-Q1_0.gguf` |
| 2,81 | `/data/local/tmp/ab_stride_data/Qwen_Qwen3.5-4B-Q4_K_M.gguf` |
| 2,77 | `/data/local/tmp/Frost-Cyber-Mini-Uncensored-v1.1-Q5_K_M.gguf` |
| 2,76 | `/data/local/tmp/odm_eu.img` |
| 2,70 | `/data/local/tmp/mystock_eu.img` |
| 2,65 | `/data/local/tmp/myproduct_eu.img` |
| 2,64 | `/data/gsi/ota/odm_b-cow-img.img.0000` |
| 2,41 | `/data/local/tmp/Qwen3.5-4B-Q4_0.gguf` |
| 2,21 | `/data/local/tmp/sweep/Qwen3-4B-Q4_0.gguf` |
| 1,89 | `/data/user/0/com.alibaba.mnnllm.android/.../blobs/d87d444a...58afe` |
| 1,89 | `/data/local/tmp/runtime_backup_current/mnn-model/embeddings_bf16.bin` |
| 1,89 | `/data/local/tmp/runtime_apk_test/current_snapshot/mnn-model/embeddings_bf16.bin` |
| 1,89 | `/data/local/tmp/op15_bench/mnn-model/embeddings_bf16.bin` |
| 1,89 | `/data/local/tmp/gemma-les.gguf` |
| 1,45 | `/data/user/0/com.op15.unified/files/geniex/models/qualcomm/Qwen3-8B/part5_of_5.bin` |
| 1,45 | `/data/local/tmp/geniex/models/Qwen3-8B-QAIRT/part5_of_5.bin` |
| 1,44 | `/data/local/tmp/qwen3-8b-w4a16/part5_of_5.bin` |
| 1,41 | `/data/user/0/com.nexus.assistant/files/local_model.gguf` |
| 1,41 | `/data/local/tmp/qwen08_f16.gguf` |
| 1,36 | `/data/local/tmp/myproduct_cn.img` |
| 1,22 | `/data/user/0/com.google.android.aicore/.../aicore-models/files/b47098dd...` |
| 1,16 | `/data/user/0/com.op15.unified/files/geniex/models/qualcomm/Qwen3-8B/part1_of_5.bin` |
| 1,16 | `/data/local/tmp/qwen3-8b-w4a16/part1_of_5.bin` |
| 1,16 | `/data/local/tmp/geniex/models/Qwen3-8B-QAIRT/part1_of_5.bin` |
| 1,04 | `/data/user/0/com.google.android.aicore/.../aicore-models/files/4a6637db...` |
| 1,01 | `/data/gsi/ota/my_stock_b-cow-img.img.0000` |

Également gros mais < 1 GiB : les **4×10 fichiers `layer_*.bin` de 432 Mo** par copie Qwen4
(dans `experts-htp-tiled/` des deux copies MobiInfer = 40 × 432 Mo ≈ 18,1 Go par modèle),
`mmproj-Qwen4-35B-A3B-f16.gguf` 858 Mo (×2), `qwen4-les-hexagon.gguf` 313 Mo draft, etc.
Les dossiers modèle MobiInfer complets pèsent **33,2 Go chacun** (48 fichiers).

Pistes de libération (aucune suppression faite — à valider par l’utilisateur) :
`/data/local/tmp` (255 Go, dont nombreux doublons d’anciens tests), une des deux copies
MobiInfer (31 Go, si une seule est conservée), `/sdcard/op15_toolkit_data_backup_20261202.tar.gz`
(10,8 Go), logs OTA et backups anciens sur `/sdcard`. Libérer ~35 Go rendrait les Qwen4
téléchargeables.

---

## 8. Améliorations prioritaires

### P0 — sécurité
1. Token d’authentification par installation sur le pont 8790 **et** le backend 4317
   (activer `HARNESS_TOKEN` côté app ; header sur MCP/API/UI).
2. Ne plus accepter `__confirmed=true` d’un appel MCP non authentifié ; confirmation uniquement
   via UI/session utilisateur.
3. Restreindre l’exécution root via le pont (liste blanche ou confirmation native) ; revoir
   `usesCleartextTraffic`, `allowFileAccess`.

### P1 — fonctions manquantes / instables
4. **Runtime Qwen4 embarqué** (libs HTP v81 + MoE + DFlash, lancé en root/global) pour supprimer
   la dépendance au clone et au port 8080 ; en attendant : libérer de la RAM, message d’erreur
   explicite « clone tué par LMK / RAM insuffisante » + retry/relance.
5. **STT du bouton micro** : remplacer Web Speech API par un endpoint backend → pont
   `/oem/listen` (déjà fonctionnel).
6. **Photo & retouche** : test manuel picker/canvas dans l’APK et corriger si le canvas reste vide ;
   vérifier `accept`/URI content:// WebView.
7. **Téléchargements** : notification de progression + wake lock, purge/annulation d’un partiel,
   bouton Supprimer un modèle, reprise auto au redémarrage (persister le job), afficher seulement
   les modèles tenant dans l’espace libre.
8. **Gmail OAuth** : fournir un guide/Client ID + tester réellement ; extraire le texte traduit
   OEM ; implémenter ou masquer `text_process` hors agent.

### P2 — ressources, perf, qualité
9. Optimiser miroir écran (5–10 s ou ImageReader/MediaProjection natif, pause quand invisible)
   et dashboard OP15 (cache/intervalle 10–15 s) pour éviter la contention `suLock` et la batterie.
10. Cacher/parse unique de `manifest.json` dans `/api/shared-models` ; cache `/api/health`.
11. Purger les sessions d’automatisation / plafonner sessions ; avancer `nextRunAt` en cas
    d’erreur ; limiter/purger `data/screenshots`.
12. Borner le pool de threads du pont, fermer les sockets et tuer les descendants `su` au
    timeout/`onDestroy`, rendre `android_ui` capable de voir le DOM WebView (ou bridge JS dédié).
13. Découper `tools.mjs` (81 Ko), `server.mjs` (33 Ko), `BridgeService.kt` (29 Ko) ; ajouter des
    tests unitaires downloader/parseur + tests d’intégration des endpoints ; CI locale.
14. Nettoyage stockage guidé (UI « Gros fichiers ») — gros gain : `/data/local/tmp` 255 Go.

---

## 9. Journal des tests (extraits)

- `node --test` : pass 17, fail 0.
- Health : `{"ok":true,"node":"v24.22.1","adb":{"ok":true,"devices":["hexora-local"]}}`.
- Engines : `qwen4=ok, op15=KO, op15_toolkit=KO, aicore=ok, aiunit=ok, mobiinfer_shared=ok`.
- Screen frame : HTTP 200, 1 509 590 octets PNG, 1,17 s.
- OP15 status : 4,45 s ; terminal root : 108 ms `uid=0`.
- OCR : `OP15 PHOTO TEST` (API + pont).
- AICore : `AVAILABLE (3)` ; génération « Paris » 181 ms ; résumé 745 ms ; correction 271 ms ;
  réécriture 221 ms.
- TTS 1,42 s ; STT 2,02 s (timeout 1,5 s sans parole) ; vibration 50 ms (après fix) ;
  presse-papiers set/get OK (après fix).
- MCP : `web_fetch example.com` OK ; `web_search/research OpenAI` OK.
- Qwen4 : provider `/test` 3 ms OK ; chat → erreur 2,0 s puis LMK kill du clone à 14:20:11
  (log `lowmemorykiller ... Kill 'com.mobiinfer.demo.dev' (6667) ... critical pressure`).
- Android UI après fix : 2 nœuds (content + WebView cliquable plein écran).
- Stockage : 51 fichiers uniques > 1 GiB (~285,9 GiB), `/data/local/tmp` 255,4 Go,
  `/data/user/0` 124,4 Go, `/data/media/0` 32,2 Go ; 12 Go libres (98 %).

---

## 10. Addendum — durcissement et améliorations appliqués après l'audit

- **P0 sécurité** :
  - Jeton secret par installation (64 caractères hex, SharedPreferences `hexora_auth`) généré par
    `BridgeService` ; le pont 8790 exige l'en-tête `X-Hexora-Token` (toute requête sans jeton
    renvoie 401, y compris `/health` et `/root/exec`).
  - Le backend 4317 reçoit `HARNESS_TOKEN` + `NATIVE_BRIDGE_TOKEN` au démarrage ; toutes les
    routes `/api/*`, `/mcp` et `/files/screenshots/*` exigent `Authorization: Bearer` ou
    `?token=`. MainActivity ajoute `?token=` à l'URL locale ; le frontend mémorise le jeton
    (localStorage), l'ajoute aux fetch/SSE et aux URL d'images (miroir, captures).
  - Contournement `__confirmed` supprimé : les outils sensibles (`confirm: true`) sont refusés
    via MCP ; ils restent disponibles uniquement dans l'interface/agent avec confirmation.
  - Pool de threads du pont borné (4–16, file 128), suivi/fermeture des sockets clients à
    `onDestroy`.
- **P1** :
  - Bouton micro de l'UI chat branché sur `POST /api/oem/listen` → STT natif `SpeechRecognizer`
    du pont (testé : timeout 1,2 s propre `Aucune parole reconnue`), plus de dépendance Web Speech API.
- **P2** :
  - Cache 5 s pour `/api/shared-models` (évite de relire/parser 310 Ko de manifeste à chaque appel)
    et cache 1 s pour `/api/health`.
  - Dashboard OP15 : polling 2 s → 8 s, cache serveur 0,7 s → 3 s ; miroir écran : 1,2 s → 2,5 s,
    pause si onglet caché (`document.hidden`).
  - Purge automatique des captures `data/screenshots` (max 50), purge des sessions
    d'automatisation (max 40), avancement de `nextRunAt` en cas d'erreur (plus de retry toutes
    les 30 s).
- **Tests après durcissement** :
  - Sans jeton : pont `/health` = 401, pont `/root/exec` = 401, backend `/api/health` = 401,
    `/mcp` = 401.
  - Avec jeton : pont `/health` 200, backend `/api/health` 200, `/api/shared-models` OK
    (namespace global), OCR `OP15 PHOTO TEST`, `/api/oem/listen` timeout 1,2 s, capture PNG OK.
  - MCP avec jeton : `shared_models` OK ; `root_write` (outil sensible) refusé
    (« Action sensible ... refusee via MCP »).
  - UI WebView chargée authentifiée (capture d'écran : NEXUS + « Qwen4 hors ligne », overlay OK).
  - `node --test` : 17/17 OK ; APK SHA-256 `9017F90C5DBFC82682E9A5CCDAB29A3FB7259936402C88AB96013CE4F1574DF0`.
- **Reste à faire** (non traité dans ce lot) : runtime Qwen4 embarqué / RAM, Gmail OAuth réel,
  extraction du texte traduit OEM, re-test visuel photo, wake lock + notification de téléchargement
  + suppression d'un modèle depuis l'UI, rendu `android_ui` du contenu WebView, découpage des gros
  fichiers et tests downloader/frontend dédiés.