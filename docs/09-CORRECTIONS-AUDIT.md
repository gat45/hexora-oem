# Corrections issues de l'audit Hexora OEM (39c2437) — 27/12/2026

Source : `Nouveau Document texte.txt` + `Hexora-OEM-audit-39c2437/` (Audit.md, Hexora.patch, banc).
Les correctifs ont été adaptés à notre code actuel (moteur Qwen4 embarqué, jeton, presse-papiers,
`/qwen/status`, etc.) sans régression.

## Corrigé

| Point audit | Correction appliquée |
| --- | --- |
| **P0 perte de `DATA_DIR`** (rm -rf du runtime + `runtime.deleteRecursively()` à chaque démarrage) | `BridgeService.ensureBackend()` utilise un dossier de staging temporaire (`Files.createTempDirectory("stage-")`), supprimé en `finally`. Le runtime (`/data/local/tmp/hexora-runtime/data`) n'est **plus supprimé** : `mkdir -p $R/data`, remplacement seul de `$R/harness` et `$R/nodelibs`, `cp` vers `$R/`. Test réel : note créée avant redémarrage → **retrouvée après redémarrage** ; `data/notes.json` et `sessions.json` conservés. |
| Suppression récursive du dossier runtime intermédiaire | Staging unique par lancement, supprimé ensuite ; plus de `runtime.deleteRecursively()` préalable. |
| Sockets non fermées / client accepté après arrêt | `BridgeIO.Listener` (publication synchronisée), contrôle `running` après `accept`, fermeture des clients et du listener, `finally` dans le thread serveur. |
| Requêtes HTTP non validées (Content-Length double/negatif, Transfer-Encoding, JSON invalide, en-têtes trop longs, corps incomplet) | `BridgeIO.readExact` (400/413) et `ProtocolError` (400/413/431) ; `readHeaders` exige la fin `\r\n\r\n` sous 16 Ko (sinon 431) ; `Transfer-Encoding` refusé ; JSON invalide → 400. Test réel : JSON invalide → HTTP 400. |
| TTS : listener partagé, résultat écrasé, timeout sans arrêt | `speechLock`, identifiant UUID, `AtomicReference` de résultat, listener retiré dans `finally`, `engine.stop()` sur timeout. |
| `getprop` bloquant sans borne | `BridgeIO.run(ProcessBuilder(...), 3000L)` (sortie plafonnée 256 Kio). |
| STT : `SpeechRecognizer` retenu / destruction non garantie | `Handler` principal, `active` reference, nettoyage `cancel()` + `destroy()` dans `finally`, retrait du callback. |
| Capture écran : fichier fixe, collisions, validations faibles | `File.createTempFile("hexora_cap_", ".png")`, taille 9..32 Mio, vérification signature PNG, suppression garantie en `finally`. Test réel : PNG OK. |
| `rootExec` : timeout laissant enfant/thread lecteur, interruption non traitée | `BridgeIO.run` : plafond 256 Ko + indication troncature, destruction de l'enfant en `finally`, interruption du lecteur, code de sortie propagé. |
| `MainActivity` : callbacks de retry fuyants / ancienne URL | Runnable `retry` unique, `removeCallbacks` à chaque étape et dans `onDestroy`, `requestFailed`, `lastUrl` mis à jour depuis l'écran de secours. |
| **Jeton dans l'URL HTTP** | Le jeton est transmis à la WebView dans le **fragment** `#token=…` (jamais envoyé dans la requête HTTP) ; le frontend le lit dans le hash, le mémorise dans localStorage et nettoie l'URL via `history.replaceState`. |
| `OemTranslate` : résultat partagé, état `waiting` bloqué après interruption | `CompletableFuture` par requête, refus explicite d'une demande concurrente, timeout/interruption remettent `pending` à null. |
| `OverlayService` : exception `updateViewLayout` non gérée | try/catch → retrait de la vue et `stopSelf()`. |

## Vérifications réelles (CPH2747, APK ci-dessous)

- Persistance : note `PERSIST-TEST-…` créée, app forcée à s'arrêter/relancée → note **toujours présente** ; dossier `data` conservé ; staging vidé (0 dossier `stage-*` restant).
- Pont après correctifs : `/health`, `/oem/getprop` (`CPH2747`), `/root/exec` (`0 / okay`), `/screen/frame` (PNG valide), JSON invalide → HTTP 400, `/qwen/status` : prêt port 8080 — `NPU_HEXAGON (v81)`.
- Qwen4 après redémarrage : `/api/engines` qwen4 actif, question capitale → `Paris` en 7,9 s.
- UI WebView chargée avec jeton en fragment : capture d'écran montrant **« Qwen4 actif »**.
- APK : `I:\hexora\clone-compare\hexora-harness.apk` — SHA-256
  `BCD01C55E9D0471B164525F7E1DE573CC4AD75E1881512451F343B572E647D4A`.

## Points restants de l'audit (non corrigés / choix d'architecture)

- Backend Node toujours exécuté en **root** (nécessaire au partage des modèles entre apps et au
  pont root/global) ; le jeton limite l'accès local mais reste un seul secret pour pont + backend.
- Écriture `rootWrite` non atomique (pas de fichier temporaire + rename).
- Validation de destination WebView : l'écran de secours accepte une URL saisie manuellement
  (PC/adb reverse) ; pas de liste blanche stricte.
- Découpage de `BridgeService` en plusieurs classes (framework HTTP, OEM, TTS/STT) et superviseur
  thermique/moteurs dédié : non fait.
- `android_ui` côté WebView, Gmail OAuth réel, extraction traduction OEM, wake lock/notification
  téléchargement, etc. (reste de l'audit précédent).
