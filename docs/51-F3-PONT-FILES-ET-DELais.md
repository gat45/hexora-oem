# 51 - F3 : pool long separe, 503, delais absolus, admission generation

Date : 2026-12-28
APK : SHA256 4ABBB3269B221E43352A6807985954B2F0E15AA94E664BA23CC582C439BC193D

## Corrections dans BridgeService.kt
- Pool d'entree `workers` : 4 fils, max 8, file bornee 16, `AbortPolicy` ; rejet => 503 et fermeture.
- Pool long `longOps` : 2 fils, file bornee 4, `AbortPolicy` ; les requetes longues y sont transferees apres en-tetes/authentification/corps, sans attendre dans le pool d'entree ; rejet => 503 `file longue saturee`.
- Un seul proprietaire ferme la socket : `handle` si non transferee, `runOwned` si transferee ; `clients` retire par le proprietaire.
- Delais absolus : en-tetes 8 s depuis l'acceptation (verification par octet + `soTimeout` borne), corps 18 s, requete courte 35 s, requete longue 240 s ; `ScheduledExecutorService` ferme la socket a l'echeance (clients abandonnes) ; le timer est annule a la fin.
- Admission exclusive de `/qwen/complete` par `ReentrantLock.tryLock()` ; si une generation est en cours => 503 `generation deja en cours`.
- `rootExec` : `suLock` devient `ReentrantLock` ; `tryLock(budget)` puis `BridgeIO.run` avec le temps restant (l'attente du verrou compte dans le delai).
- Temperature : refus de `0` et des valeurs hors `(0, 2]` cote pont (400) et cote `providers.mjs` (erreur, defaut 0.6).

## Validation appareil (CPH2747)
- Temperature 0 : HTTP 400.
- Generation longue + deuxieme generation concurrente : `g1=200 ok=true`, `g2=503 generation deja en cours`.
- `/health` pendant generation : 200 en 14 ms.
- 7 `/root/exec` longs simultanes (`sleep 1.5`) : 6 reponses 200, le 7e 503 `file longue saturee` ; `/health` pendant saturation : 200 en 24 ms.
- Tests backend : `node --test` 28/28 PASS.
