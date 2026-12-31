# 61 — HX55-A : corrections sécurité et fiabilité du harnais Android

Date : 2026-12-31
Base : `origin/main` (`17e8e30`), branche `exp/hx55-a-securite-20261231`.
Périmètre : `android-app` Kotlin uniquement ; aucun changement natif, aucun
changement de protocole backend, sauvegardes intactes.

## Corrections A01–A15

| ID | État | Correction appliquée | Fichier(s) |
|---|---|---|---|
| A01 | Fait | Extra `url` de `MainActivity` validé (`isAllowedBackend`) avant usage ; `withLocalToken` n'ajoute le jeton que pour le backend local exact (`http`, `127.0.0.1`/`localhost`, port 4317, sans userInfo/chemin/query/fragment) — jamais pour un préfixe `http://127.0.0.1:4317@attacker...`. | `MainActivity.kt` |
| A02 | Fait (mitigation) | Jeton retiré des URLs (`/api/health` utilise `Authorization: Bearer`) ; fichier `/data/local/tmp/hexora-bridge.token` supprimé du script de lancement et nettoyé ; comparaison du jeton bridge en temps constant ; envoi de la clé API locale 8080 conditionné à l'état IPC « prêt » du processus `:qwen` et clé non vide. Limite : le moteur natif 8080 n'offre pas encore d'authentification mutuelle ; une refonte du protocole local exigerait une modification native. | `BridgeService.kt` |
| A03 | Fait | Le redémarrage `:qwen` tue le processus depuis le looper principal 150 ms après la réponse IPC, insensible au `worker.quitSafely()` de `onDestroy`. | `QwenProcessService.kt` |
| A04 | Fait | `ensureStarted` sérialisé (`startLock`) et boucle de reprise active après `restart` (reset liaison, backoff borné, deadline) au lieu d'un `sleep(900)` unique ; `remoteReady.signalAll()` sur déconnexion. | `QwenProcessClient.kt` |
| A05 | Fait | `ensureStarted` initial déplacé de `onCreate` vers le thread cycle de vie ; opérations longues/contrôle restent séparées. | `QwenProcessService.kt` |
| A06 | Fait | `/qwen/stop` retiré du pool long ; exécuté sur un exécuteur dédié `controlOps` (un seul arrêt, indépendant des générations). | `BridgeService.kt` |
| A07 | Fait | Superviseur backend (boucle 10 s) : relance si le PID backend vérifié est mort ou après 3 échecs de santé consécutifs ; vérifie l'identité du PID avant relance. | `BridgeService.kt` |
| A08 | Fait | `kill -9` conditionné à `/proc/<pid>/cmdline` contenant `libnode.so` + `server.mjs` (côté shell root et via `isBackendPid` uid + cmdline côté app). | `BridgeService.kt` |
| A09 | Fait | `telemetry()` et `resetTelemetry()` sérialisés sur l'exécuteur natif unique (`onNativeSerialized`, timeout 3 s) : plus d'appel JNI concurrent de `stop`/`unload`/`load`. | `QwenEngineHost.kt` |
| A10 | Déjà conforme | Vérification UTF-8 de tous les `.kt/.java` : aucun `U+FFFD` ni mojibake ; textes français valides. | tous |
| A11 | Fait | Lecture presse-papiers : exception `SecurityException` gérée et message explicite « illisible : pas de focus (Android 10+) » au lieu de « vide » trompeur en arrière-plan. | `BridgeService.kt` |
| A12 | Fait | `onDestroy` ne fait plus de lecture `/proc` ni de `kill` sur le thread principal : arrêt IPC non bloquant + thread de teardown daemon. | `BridgeService.kt` |
| A13 | Fait | Journal AICore (`aicore_trials.jsonl`) : écriture/rotation et lecture sous verrou `aiCoreLogLock`. | `BridgeService.kt` |
| A14 | Fait | Synchronisation `nodelibs` versionnée par `versionCode:versionName:lastUpdateTime` (marqueur `.synced`) au lieu de `.synced_v2` fixe ; recopie après mise à jour de l'APK. | `BridgeService.kt` |
| A15 | Fait | `rootExecGlobal` (inutilisé) supprimé ; champ `backendProcess` mort supprimé. | `BridgeService.kt` |

## Vérification

- `gradlew.bat :app:compileDebugKotlin --offline` : **BUILD SUCCESSFUL**.
- `gradlew.bat :app:assembleDebug --offline` : **BUILD SUCCESSFUL** (APK debug
  généré, seul avertissement : `versionCode` déprécié).
- Compilation réalisée avec SDK Android 35, JDK 25, Gradle 8.10 hors ligne.
- Aucune installation sur appareil effectuée dans cette étape ; aucun modèle,
  aucune sauvegarde ni configuration téléphone modifiés.

## Reste ouvert (hors HX55-A)
- Authentification mutuelle réelle du port local 8080 (moteur natif).
- HX55-B (Rust/C/C++), HX54 (T4/T7 et première divergence), puis campagnes.
- Confirmation sur appareil des parcours : extra `url` hostile, arrêt/relance
  backend, redémarrage `:qwen` empoisonné (marqueur `qwen_no_restart`).
