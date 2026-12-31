# 94 — HX54 : bugs du harnais identifiés et corrigés

Date : 2026-12-31. Périmètre : `tools/cache_oracle.py`,
`tools/hx54/hx54.py`, `tools/hx54/efficiency_ab.py`,
`tools/hx54/run_bg.ps1`.

## Bugs observés (preuves des échecs récents)

1. **Déconnexion ADB non classée** : après un crash/restart du serveur adb,
   `adb shell` renvoie `error: device not found` avec code **1**. Les retries
   ne redémarraient le serveur que sur les codes NT (`0xC0000409/...`) ou
   `bad_alloc` → 5 échecs puis abandon, et `efficiency_ab.py` restait bloqué
   ou laissait la config. Observé sur `hx54-effab-p0v` et au lancement
   `campagne 7` (timeout outil 600 s → configs orphelines).
2. **Nettoyage qui masque l'erreur d'origine** : dans `cache_oracle.cmd_capture`,
   les callbacks `ExitStack` appelaient `app()` (check=True, sans retry) ; une
   erreur transitoire levait pendant le `finally` et remplaçait l'erreur
   initiale (`wait_ready` timeout masqué par `CalledProcessError am force-stop`
   puis `rm -f`). Observé au smoke `hx54-smoke-det-…`.
3. **Configs orphelines après arrêt brutal** : `configuration()` renomme
   `rel → rel.hx47-<uid>` puis écrit la config ; si le processus est tué
   (timeout, SIGTERM, crash), le `finally` ne s'exécute pas et le fichier
   d'origine reste en `.hx47-<uid>` (ou `.effab`), la config live n'étant plus
   restaurée. Observé après campagne 5/6/7 tuées.
4. **Course `force-stop` / `wait_ready`** : `stop(); sleep(1); require(pidof
   :qwen == vide)` était trop court et le nouveau démarrage pouvait répondre
   503/être encore en cours ; `efficiency_ab` a reçu un **HTTP 503** sur
   `rep1-fixed1`. `am force-stop` peut renvoyer 1 après perte ADB et faisait
   échouer le cleanup.
5. **Pas de lancement fond sans timeout** : les campagnes longues lancées dans
   l'outil shell étaient tuées par le timeout de la commande (campagnes 5/6/7).
6. **Écriture de config non vérifiée** dans `efficiency_ab.py` (pas de
   readback, contrairement à `cache_oracle`), et restauration non protégée si
   `stop()` échouait.
7. **Aucun retry HTTP 503/500** côté client `/completion` dans l'A/B.
8. **Tri des sauvegardes / backup préexistant** : `configuration()` exige
   `test ! -e backup` (uid neuf) ; un backup stale laissé par un run tué n'est
   jamais récupéré.
9. **`efficiency_ab.py` : `adb shell -n` utilisé aussi pour les écritures de
   config** (`cat > fichier` avec stdin) → fichier vide/readback mismatch
   (observé au 1er lancement 1000 tokens). Corrigé : `shell -T` sans `-n` si
   données, `shell -T -n` sinon.

## Test 1000 tokens (P0, sans warmup, 1er passage)

- `t0_nodraft` : 1000 tokens, 78 884 ms → **12,68 tok/s**.
- `fixed1` : 1000 tokens, 66 211 ms → **15,10 tok/s** (**+19 %** vs T0).
- `n6_p030` et `io_adapt_p065` relancés en fond (2 cellules, ~4 min).
- Conclusion provisoire : à 64 tokens le démarrage/warmup masquait le gain du
  draft ; à 1000 tokens le draft fixed1 rend ~15 tok/s comme « avant ». Le
  débit court (P0 64 tokens 14–14,5) sous-estimait la config.

## Correctifs appliqués

- `cache_oracle.py` :
  - `is_adb_transport_error()` détecte `device not found`, `no devices`,
    `device offline`, `unauthorized`, `protocol fault`, `closed`,
    `connection reset`, `cannot connect`, `daemon not running` ;
  - `retry()` redémarre le serveur adb sur crash **ou** erreur transport
    (6 tentatives) ;
  - `stop()` non bloquant (check=False, sans lever) ; `wait_qwen_exit()` attend
    la disparition de `:qwen` (10 s) avant de relancer ;
  - `recover_stale_backup()` restaure un `.hx47-*` orphelin si la config live
    est absente, supprime les doublons ;
  - cleanup listé puis exécuté via `safe_cleanup()` (retry + exception
    attrapée) : toutes les restaurations sont tentées et l'erreur d'origine
    n'est plus masquée ; suppression des forwards protégée.
- `efficiency_ab.py` :
  - retry/restart ADB sur erreur transport (y compris code 1) ;
  - `recover_stale()` pour `.effab`, readback de configuration, attente
    `:qwen` + 0,5 s après `wait_ready`, retry HTTP 500/503, cleanup/restauration
    en `try/except` par étape ;
  - options `--prompt-index`, `--no-warmup`, variante `io_adapt_p065`
    (reproduction config d'avant) en plus de `t0_nodraft/fixed1/n6_p030/n6_p000`.
- `run_bg.ps1` : lanceur générique détaché (fenêtre cachée, stdout/stderr vers
  log, écriture `.done` avec code de sortie) — testé avec `efficiency_ab`
  (`DONE exit=0`), plus de timeout d'outil. Usage :
  `pwsh -File tools\hx54\run_bg.ps1 -CmdArgs "tools\hx54\hx54.py device ..." -LogPath ... -DonePath ...`.
- Tests : `test_cache_oracle_retry.py` 3 tests (crash + transport + non-crash).

## Résultats A/B efficacité propres obtenus (sans traces HX54)

- P4 (prompt « étoile/planète »), 64 tokens, 3 essais par variante :
  `t0_nodraft` médiane **10,85** tok/s ; `fixed1` **11,01** ;
  `n6_p030` **10,55** ; `n6_p000` **10,65** — écart non significatif/bruit.
- P0 (prompt « compter 1..20 »), 64 tokens, sans warmup, 2 essais :
  `t0_nodraft` 14,34/13,28 ; `fixed1` 14,20/13,95 ; `n6_p030` 13,57/13,37 ;
  `io_adapt_p065` **14,46/14,11**.
  → pas de chute à 10 tok/s sur P0 (le 10–11 était spécifique au prompt P4,
  cohérent docs/78 : P3–P9 9,96–12,23 tok/s) ; le plan fixe n'améliore pas le
  débit et n'est pas la source d'un gain ; `io_adapt_p065` reste légèrement
  devant sur P0.
- Les valeurs ~15–16 tok/s de docs/62 correspondent à une config/prompt
  différente (génération de contrôle/natif, autre prompt, 48–64 tokens) et
  docs/78 : P0 16,05 au 1er passage puis 27–33 seulement en répétant P0 chaud ;
  nos 14–14,5 tok/s P0 64 tokens sont dans la même zone (thermique/état variant).

## Reste à vérifier

- Refaire un A/B P0/P4 avec plus de répétitions (5+) et baseline `io_adapt_p065`
  vs mode statique upstream #658, en alternance thermique contrôlée.
- Vérifier que le mode `--background` est utilisé pour toute campagne > 5 min.
- Ne pas lancer deux harnais ADB en parallèle (forwards/configs partagés).

## Politique temporaires (corrig?e)

- Tous les temporaires du harnais/tests/RAG restent dans le dossier projet :
  `I:\hexora\hexora-hx54\.tmp\` (ignor? par Git), jamais dans `C:\...\Temp`
  ni `E:	emp` central.
- `run_bg.ps1` cr?e le lanceur dans `$WorkDir\.tmp` et pose `TEMP/TMP` vers ce
  dossier pour le processus fils.
- Tests Python (`test_hx54_replay`, `test_replay`, `test_cache_cold`,
  `test_c6_native`, `test_hx51`, `test_hx52`) redirigent `tempfile.tempdir`
  vers `.tmp` du projet.
- Scripts outillage (`token.txt`, `qwen_mem_probe.json`, `pmin_sweep_results.json`,
  logs) utilisent `.tmp` du projet ; les anciens fichiers temporaires cr??s
  dans `E:	emp\opencode` ont ?t? d?plac?s dans `.tmp\legacy\`.
