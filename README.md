# hexora-oem

Code Kotlin/Java de l'application Android **Hexora Harness** (sans modèles, poids ni binaires).
L'application embarque le moteur d'inférence Qwen4 (MobiInfer, backend Hexagon HTP v81) dans
son propre processus et sert un backend Node local (API OpenAI-compatible + pont natif loopback).

## Fichiers

- `android-app/app/src/main/java/com/hexora/harness/BridgeService.kt` — pont natif HTTP loopback `127.0.0.1:8790` :
  santé réelle (`/health`), statut Qwen4 (`/qwen/status`, `/qwen/start`, `/qwen/stop`, `/qwen/cancel`),
  complétion mesurée (`/qwen/complete` : jetons, TTFT, décodage, tok/s), diagnostic ressources (`/diag/sample`),
  observation/action UI (`/ui/observe`, `/ui/act`), AICore (`/aicore/*`), OCR (`/ocr`), root (`/root/*` dont
  écriture atomique), OEM (`/oem/*` voix, thermique, vibration, notification, lancement vérifié, getprop,
  overlay, presse-papiers, boost), AI Unit (`/aiunit/*`), capture écran (`/screen/frame`), démarrage du backend
  Node embarqué **non-root** (uid de l'app u0_a454, `files/backend/data`, journal en ajout, migration des
  anciennes données, lancement via `su -d` à cause de SELinux `untrusted_app`). Jeton `X-Hexora-Token`
  obligatoire sur toutes les routes.
- `android-app/app/src/main/java/com/hexora/harness/BridgeIO.java` — E/S bornées : sortie processus plafonnée
  256 Kio avec destruction/join, lecture exacte du corps HTTP (400/413/431), publication/fermeture de socket
  synchronisée avec l'arrêt du service.
- `android-app/app/src/main/java/com/hexora/harness/QwenEngineHost.kt` — cycle de vie du moteur Qwen4 :
  décision et publication des tâches sous le même verrou (ordre FIFO start/stop/cancel), bilan séparé des
  trois étapes de nettoyage (`stopLocalApi`, `unload`, `shutdown`), arrêt synchrone optionnel, validation
  stricte GGUF (qwen4exp, 40 blocs, 256 experts top-8) et des experts Q40 (40 fichiers de 452 984 832 octets,
  offset/stride/tailles par famille), statut « prêt » uniquement après `/v1/status` + génération de contrôle SSE,
  télémétrie native structurée (`/qwen/telemetry`, compteurs MoE/perf/API).
- `android-app/app/src/main/java/com/hexora/harness/MainActivity.kt` — WebView plein écran, jeton local transmis
  dans le fragment `#token=…` puis nettoyé de l'URL, sélecteur de fichiers, écran de secours avec validation
  loopback/réseau privé, reprise automatique bornée, demande de permission `POST_NOTIFICATIONS`.
- `android-app/app/src/main/java/com/hexora/harness/OemTranslate.kt` / `TranslateProxyActivity.kt` — traduction
  OEM ColorOS : `CompletableFuture` par requête avec identifiant (`reqId`), timeout/interruption sans blocage,
  réponse tardive ignorée ; ne présente pas l'ouverture du panneau comme une traduction extraite.
- `android-app/app/src/main/java/com/hexora/harness/OverlayService.kt` — bouton flottant déplaçable, état
  d'activité exposé pour vérification.
- `android-app/app/src/main/java/com/mobiinfer/demo/LlamaEngine.kt` — passerelle JNI vers `libmobiinfer.so`
  (package `com.mobiinfer.demo` requis par les symboles natifs).

Aucun modèle de langage, poids, `libmobiinfer.so` ni autre binaire n'est inclus dans ce dépôt.
Les modèles et bibliothèques restent locaux sur l'appareil.

## Routes principales du pont (jeton `X-Hexora-Token` requis)

| Méthode | Route | Rôle |
|---|---|---|
| GET | `/health` | présence AICore, binaire `su`, autorisation root réelle |
| GET | `/qwen/status` | état du moteur, identité GGUF/experts, API, compteurs MoE |
| POST | `/qwen/start` / `/qwen/stop` / `/qwen/cancel` | cycle de vie sérialisé ; `stop` accepte `wait_ms` et renvoie le bilan de nettoyage |
| POST | `/qwen/complete` | complétion SSE bornée à 128 jetons : `[DONE]` obligatoire, métriques absentes à `null`, `decode_tps` corrigé (N−1 intervalles), télémétrie native jointe |
| GET | `/qwen/telemetry` | relevé JSON actualisé (MoE, perf native, télémétrie API, troncature contexte) ; `POST /qwen/telemetry/reset` |
| POST/GET | `/qwen/route-trace` | trace de routage MoE par couche/expert (`LLAMA_MOE_HANDOFF_TRACE`, écrite au déchargement) : activer puis `GET` pour le résumé 0..39 (couches vues, experts, événements, `lost`) |
| GET | `/diag/sample` | PSS/RSS, threads, fds, mémoire, thermique, batterie |
| GET | `/ui/observe` | focus fenêtre + arbre uiautomator JSON |
| POST | `/ui/act` | `tap`, `tap_text`, `tap_desc`, `tap_id`, `text`, `key` (garde `expectPackage`, précondition `require`, une seule action, re-observation, post-vérification optionnelle `verify` + `verify_ms` → `verified`) |
| GET/POST | `/screen/frame`, `/ocr` | capture PNG et OCR ML Kit |
| POST | `/root/exec`, `/root/write` | commande root bornée, écriture atomique (temp + `mv`) |
| GET/POST | `/aicore/*`, `/aiunit/*`, `/oem/*` | AICore, AI Unit, voix, notification, vibration, thermique, lancement, overlay, presse-papiers |

## Dernier état vérifié (27/12/2026)

- **#544 Hexagon reconstruit et intégré** (libmobiinfer SHA `2E41E7F0…`, libggml-hexagon SHA `BCF15981…`) ;
  testé sur 5 cycles stop/start dans le même processus (même instance `LlamaEngine`, `unload` puis `load`
  sans `shutdown`) : l'échec `MoE expert id is out of range` persiste (0/5). #544 traite une session
  malade après erreur DSP, pas ce rechargement Q40 sain.
- **Trace 0→39 opérationnelle** via `/qwen/route-trace` : essai réel Paris → 44 397 événements,
  0 perdu, couches 0..39 toutes vues, 3 427 couples (couche, expert), 31 276 644 octets ; trace
  désactivée après essai.
- **Backend non-root** : Node uid u0_a454 (aucun `server.mjs` root) ; données `files/backend/data`,
  health 200, note persistante après redémarrage. Contexte SELinux `magisk` conservé (lancement via `su -d`).
- **`qwen4_serve`** testé sur 8081 avec poids partagés : démarre, `/health` OK, mais ~4,5 s/token
  (dense CPU) ; non intégré comme moteur par défaut.

## Limites connues

- Rechargement dans le même processus après `/qwen/stop` puis `/qwen/start` : l'échec
  (`MoE expert id is out of range`) persiste même avec #544 ; l'échec est détecté, le port fermé et le
  natif déchargé ; un `force-stop` + relance de l'app recharge correctement.
- Trace par couche : disponible seulement à la demande (handoff trace), agrégée sur l'essai et écrite
  au déchargement ; `debug.mobiinfer.q4_trace` n'est plus nécessaire.
- Oracle déterministe CPU externe non réalisé ; température 0 du fork local bloque le worker.
- Effet du boost non relu par PowerManager ; texte traduit OEM non extrait ; backend Node toujours root
  (partage inter-apps / pont global) ; `BridgeService` non découpé en plusieurs classes.
- Détails des audits et validations : `docs/09-CORRECTIONS-AUDIT.md`, `docs/10-AUDIT-RESIDUEL.md`,
  `docs/11-AUDIT-CROISE-7DD02B3.md`, `docs/12-COMPLEMENTS-AUDIT.md`, `docs/13-CORRECTIONS-AUDIT-Q40.md`,
  `docs/14-SESSION-544-Q40-ROOT-TRACE.md`, `docs/15-AGENT-TEXTE-VERIFIEURS-PAPIERS.md`.
- Second moteur Q40 (Hexora NPU/GPU/ToRc/JZ/GenieX) non intégré à l'UI ; `qwen4_serve` testé mais lent ;
  oracle CPU déterministe non réalisé.
