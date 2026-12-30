# Sources, reverse et provenance des briques du harnais

Ce document garde la trace des sources et du travail de reverse utilisés pour construire
l'app unique `com.hexora.harness`. Aucun de ces chemins n'est requis à l'exécution de l'APK :
ils servent de référence pour les évolutions (runtime Qwen4 embarqué, outils OEM/AICore/AI Unit).

## 1. Sources projets (PC)

| Projet | Chemin | Ce qui en vient |
| --- | --- | --- |
| Nexus Hexora | `I:\hexora\nexus-hexora-main` | UI Glass Live, AiCore.kt (ML Kit GenAI), AiUnitBridge/Osense, outils OEM, thème, historique |
| Assistant hybride OP15 | `F:\oneplus\assistant_hybride_op15` | Web research + garde-fou SSRF, ProcessTextGuard/Prompts (garde-fou texte), vision 768 px, ModeRouter LOCAL/INTERNET/AUTO |
| OP15 Toolkit | `F:\oneplus\app\app` (source `src/main/java/com/op15/toolkit/agent/`) | 31+ outils OEM/forensics, HttpApiServer, AiCoreTools (ML Kit genai-prompt 1.0.0-beta2), contrats endpoints |
| MobiInfer-Android (clone) | `I:\hexora\Mobiinfer-Android` (Android `Android-App/MobiInfer-Android/app/src/main/cpp`) | Moteur d'inférence Qwen4 (llama.cpp fork + MoE runtime + HTP v81 + DFlash), LlamaEngine.kt, JNI |
| AICore probes / reverse | `F:\oneplus\aicore_work`, `F:\oneplus\op15-aicore-20261013`, `F:\oneplus\reverse_npu`, `F:\oneplus\op15-forensics` | Signatures ML Kit GenAI, preuves checkStatus()/generateContent(), libs HTP |
| APK OP15 Toolkit installée | `com.op15.toolkit` (API 8766, jeton `shared_prefs/http_api_server.xml`) | Découverte des 63 outils natifs et de leurs schémas (référence pour le portage natif) |
| OpenCode Android | `D:\oneplus\opencode-android-main` | Patrons client natif (RootHelper su, SSE Kotlin, SecureStorage) |
| Outils de reverse | `rea` MCP, `reverse_npu/scripts`, `d2_live_oracle`, `capstone`/`jadx` selon besoin | Analyse des `.so` et APK (déjà utilisés pour Nexus et le clone) |

## 2. Reverse du moteur clone MobiInfer (pour l'embarquement futur)

Extraction de l'APK clone (`pm path com.mobiinfer.demo.dev`) → `lib/arm64-v8a/` :

- `libmobiinfer.so` (3,8 Mo) : JNI `Java_com_mobiinfer_demo_LlamaEngine_*` (60 symboles exportés :
  `init`, `load`, `prepare`, `processUserPrompt`, `generateNextToken`, `startLocalApiWithHostNative`,
  `stopLocalApiNative`, `prefillImage`, `loadMmproj`, etc.) + TTS `TtsEngine`.
- `libllama.so`, `libllama-common.so`, `libmtmd.so`, `libomni.so`, `libggml*.so`,
  `libggml-hexagon.so`, `libggml-htp-v81.so`, `libkleidiai.so`, `libomp.so` (~20 Mo au total).
- Source JNI correspondante : `Android-App/MobiInfer-Android/app/src/main/cpp/llama_jni.cpp`
  (191 Ko), `moe_runtime.cpp` (207 Ko), `moe_memory.h`, `moe_config.h`, `moe_kvsnap.cpp`,
  `local_api_status.h`, `image_jni.cpp`, `omni_jni.cpp`, `CMakeLists.txt`.

Séquence minimale observée dans `LlamaEngine.kt` pour lancer le serveur local dans le même process :
`init(nativeLibDir, allowHtp, probePath)` → `setElasticResizeEnabledNative`, `setDmaPaceModeNative`,
`load(modelPath, expertsPath, memoryBudgetMb, contextSize)` → `loadMmproj(...)` → `prepare()` →
`startLocalApiWithHostNative(host, port, key)`.

### Accès aux poids : partage sur le même disque (résolu, voir `04-PARTAGE-MODELES.md`)

1. Les poids (~31 Go) sont dans la data privée des apps MobiInfer :
   - clone `com.mobiinfer.demo.dev` → `/data/user/0/com.mobiinfer.demo.dev/files/models/qwen4-35b-a3b-q40`
   - original `com.mobiinfer.demo` → `/data/user/0/com.mobiinfer.demo/files/models/qwen4-35b-a3b-q40`
   L'app `com.hexora.harness` (UID 10454) ne peut pas les lire directement (DAC 700, SELinux MCS
   c196/c167 vs c198, namespace de montage par app qui masque `/data/user/0` des autres apps).
2. `/data` est à ~98 % (≈12 Go libres) : inutile de copier 31 Go. Le backend Node de l'APK tourne
   en **root dans le namespace de montage global** (`nsenter -t 1 -m` depuis le su Magisk), il lit
   donc directement les fichiers du clone et de l'original sur le même disque, sans copie ni
   modification (`GET /api/shared-models`, outil `shared_models`, entrée `mobiinfer_shared` des moteurs).
3. JNI lié au package `com.mobiinfer.demo.LlamaEngine` : il faut fournir une classe Java de même nom
   (dans notre APK) déclarant les méthodes natives utilisées, charger les ~20 libs dans le bon ordre
   (`ggml-cpu`, `ggml-hexagon`, `ggml-htp-v81`, `mobiinfer`, …) et vérifier les espacements mémoire
   (MoE prefill pool) — le clone réserve ~944 Mio et le pool échoue si la RAM disponible est trop basse.
4. Pour le futur runtime embarqué : le lancer comme processus **root dans le namespace global**
   (enfant du backend Node, déjà root/global) pour qu'il ouvre les mêmes fichiers que MobiInfer ;
   un code exécuté dans le process de l'app (UID 10454) resterait bloqué par SELinux/DAC.

## 3. Vision multimodale — validation réelle (clone, 27/12)

Test direct sur le clone avec image 64×64 rouge (data URL `image_url`) :
- Réponse : **`Rouge.`** (`vision_encode_ms: 60.3`, 5 tokens générés, 39,3 tok/s prefill).
- Condition : **RAM disponible ≥ ~1,3 Go** (`MemAvailable` 1 306 000 Ko après arrêt de l'app Hexora).
  Avec l'app ouverte (~1,0 Go dispo), le clone répond 503 :
  `Shared MoE prefill pool could not allocate ... requested 71-155 expert slots`.
- Le fournisseur `qwen4` du harnais a désormais `supportsVision: true` par défaut ; en cas de 503,
  fermer des apps (ou l'UI) pour libérer ~300 Mo puis réessayer.

## 4. APK : provenance des binaires embarqués

- `libnode.so` + `assets/nodelibs/*` : binaire Node v24.22.1 et bibliothèques (libc++_shared,
  libcrypto, libssl, libicu*, libsqlite3, libcares, libz) extraits de Termux (`com.termux`) sur
  le CPH2747 puis embarqués dans l'APK. Termux n'est plus requis à l'exécution.
- Backend `backend/src/*.mjs` et frontend `frontend/*` synchronisés en assets par Gradle
  (`syncHarnessAssets`).
- Pont natif `BridgeService` (port 8790) : AICore ML Kit genai-prompt 1.0.0-beta2, OCR ML Kit
  text-recognition 16.0.1, root su local, TTS, STT SpeechRecognizer, thermique PowerManager,
  vibration, notification, open_app, getprop, capture écran, encre root, traduction OEM ColorOS,
  overlay flottant.
