# Compléments d'audit — 27/12/2026 (après 28fef72)

## Corrigé / testé dans cette passe

### Notifications (`POST_NOTIFICATIONS`)
- `MainActivity` demande la permission runtime `POST_NOTIFICATIONS` sur Android 13+.
- `oemNotify` vérifie la permission : si refusée → message explicite
  (`Permission notifications refusee (POST_NOTIFICATIONS)...`) sans prétendre avoir posté.
- Si accordée : `notify(1001)` puis attente courte (jusqu'à 800 ms) de `activeNotifications`.
- Test réel CPH2747 : permission refusée → message d'erreur explicite ; permission accordée
  via la boîte de dialogue système → `Notification postee et observee (id 1001)`.

### Écriture root atomique (`/root/write`)
- Validation : chemin absolu obligatoire, base64 strict, refus sinon.
- Écriture dans `$chemin.tmp.$$` (même dossier), `chmod 644`, puis `mv -f` (rename atomique) ;
  suppression du temporaire en cas d'échec.
- Test réel : `/data/local/tmp/hexora_rw_test.txt` → contenu `hello atomique` correct,
  aucun fichier `.tmp` résiduel, fichier supprimé après test.

### Diagnostic ressources (`GET /diag/sample`)
Nouvelle route JSON : `pss_kb`, `vm_rss_kb`, `vm_hwm_kb`, `threads`, `fds`,
`mem_available_kb`, `mem_free_kb`, `swap_free_kb`, `thermal_status`,
`thermal_headroom_10s`, `battery_temp_c`, `battery_level`, `battery_status`.

Mesures réelles pendant une inférence Qwen4 (CPH2747, 96 tokens, 39 prompt tokens) :
- PSS : 417 855 → 487 160 Ko (min/max sur 32 échantillons)
- RSS : 360 960 → 436 272 Ko ; pic VmHWM : 827 888 Ko
- Threads : 122 → 180 ; descripteurs : 521 → 539
- MemAvailable : 1 285 584 → 1 524 504 Ko
- Batterie : 41,6 °C ; thermal_status : 3 (MODÉRÉ) ; headroom 10 s : 0,022–0,038
- Sortie : paragraphe cohérent sur Paris, `finish_reason=stop`.

Répétition sur 3 cycles de 64 tokens (même app, même processus) :
- débit décodage : 10,74 / 12,78 / 13,25 tok/s
- TTFT : 1 838 / 1 650 / 1 579 ms
- PSS : 405 978 → 487 888 Ko ; RSS : 251 428 → 401 220 Ko ; VmHWM stable 827 888 Ko
- Threads : 176 → 194 (fin 183) ; fds : 519 → 539 (fin 523)
- Batterie 41,6 °C stable ; thermal_status 3 ; headroom 0,056–0,075
- Aucune tendance de fuite évidente sur 3 cycles, sans prétendre à une endurance longue.

## Trace par couche (propriétés natives `debug.mobiinfer.q4_trace` / `q4_ckpt_trace`)

Test réel : `setprop debug.mobiinfer.q4_trace 1` et `q4_ckpt_trace 1` → au chargement,
le natif journalise `Qwen4 trace: LLAMA_Q4_TRACE=1` puis échoue :
`échec load rc=4 ... failed to persist traced expert configuration`.
Les propriétés ont été remises à `0`. La trace native Qwen4 n'est donc pas exploitable en
l'état dans l'APK ; aucune route ne l'active. La trace par couche 0→39 reste non instrumentée.

## Rechargement même processus

- Retirer `shutdown()` du nettoyage n'a rien changé : après `/qwen/stop` puis `/qwen/start`,
  la génération de contrôle échoue encore (timeout puis worker MoE arrêté).
- Le code détecte l'échec, ferme le port et libère le natif ; un `force-stop` + relance
  de l'app recharge correctement.
- Piste externe signalée par l'utilisateur : correctif officiel publié après MobiInfer 0.5.12
  pour une erreur Hexagon persistant après déchargement — à confirmer/appliquer au binaire natif.

## Toujours ouverts

- Oracle déterministe (comparaison modèle/entrées identiques versus CPU externe) ;
- trace native par couche 0→39 par phase ;
- effet du boost non relu par PowerManager ;
- extraction du texte traduit OEM (le panneau s'ouvre, pas de récupération du résultat) ;
- reprise de tâche/approbations et gestionnaire de téléchargement persistant côté pont Android ;
- backend Node toujours root (architecture de partage inter-apps/pont global) ;
- découpage complet de `BridgeService` en plusieurs classes non réalisé.
