# Résultats 150 tokens + corrections pont F1/F2 + limite 512

Date : 2026-12-28. CPH2747, Qwen4 35B-A3B, APK SHA
`7DEC67769078B7879F417CC934AD56F6B1CDD96B0F9B49A847E7892196EB2998`
`hexora-hx47-f1f2.apk`.

## Mesure 150 jetons (demande utilisateur)
Avant correction, `BridgeService.qwenComplete` plafonnait à 128 jetons
(`coerceIn(1,128)`) : une demande 150 rendait 128 jetons. Limite relevée à
**512** puis test relancé :

| Température | Jetons demandés | Jetons produits | Débit | Prefill | TTFT | Total | finish |
|---:|---:|---:|---:|---:|---:|---:|---|
| 0 | 150 | **150** | **13,29 tok/s** | 28,50 tok/s | 1509 ms | 12 726 ms | length |
| 0,6 | 150 | **150** | **14,57 tok/s** | 29,49 tok/s | 1458 ms | 11 688 ms | length |

Texte cohérent (« Un **cache d'experts** est un mécanisme d'optimisation… »).
`prefill_tps` du pont reste `prompt_tokens*1000/TTFT` (indicatif ; timings
natifs à exposer selon rapport 43).

## Corrections appliquées (rapport 43)
- **F1** `BridgeService.kt` : `lifecycleIO` + `closing` atomique ; plus d’attente
  IPC de démarrage sur le fil principal ; `onDestroy` coupe l’exécuteur avant
  `stop()`.
- **F2** `QwenProcessClient.kt` : vérification d’identité de la
  `ServiceConnection` dans tous les callbacks, `bound` conservé sur
  déconnexion récupérable, `unbindService` explicite hors verrou sur
  `onBindingDied`/`onNullBinding`.
- Limite `max_tokens` du pont : 128 → **512**.

## Reste du rapport 43
F3 (file longue séparée + 503 + timeout absolu + tryLock), F4 (httpOk finally,
lectures bornées, rootWrite atomique, température zéro), flux SSE strict
([DONE], JSON invalide, fragment sans newline, troncature avant tool calls),
UI WebView tok/s + prefill + TTFT et persistance des métriques.
Campagne HX47 matérielle complète (shadow/serial62/mix62 avec oracle) reste à
refaire proprement ; résultats préliminaires : control 8,72 tok/s, serial62
8,35, mix62 8,11 (prompts courts, chauds).
