# Corrections suite aux rapports Q40 / audit croisé (27/12/2026)

Sources : `Hexora-OEM-integration-autres-moteurs-Q40.md` (§10–16) et
`Hexora-OEM-audit-croise-7dd02b3.md` (§12–17). Travail sur le dépôt courant (après `c471c4f`).

## Corrigé et vérifié sur CPH2747

### 1. Validation modèle renforcée (`QwenEngineHost.validateModel`)
- **GGUF strict** : signature `GGUF`, version 2–3, tenseurs/KV > 0, puis refus explicite si
  `general.architecture != qwen4exp`, `block_count != 40` ou `expert_count/expert_used_count != 256/8`.
  Un en-tête illisible/invalide ne peut plus devenir un simple texte descriptif.
- **Experts Q40** : 40 fichiers `layer_000.bin`…`layer_039.bin` à la taille exacte **452 984 832 octets**,
  manifeste `qwen4exp` / 256 experts / top-8, et contrôle de la disposition `layer_major_expert` :
  3 familles par couche, `repacked_offset` contigus dans le `expert_stride`, `exact_byte_length`
  divisible par 256, `256 × stride == taille du fichier`, familles dans les limites du stride.
  (Le premier essai « plages contiguës sur le fichier » était faux : la disposition est entrelacée
  par expert ; corrigé et vérifié.)
- Statut réel après contrôle : `tailles/plages:ok`.

### 2. Cycle de vie sérialisé (`QwenEngineHost`)
- Décision d'état **et** publication de la tâche font désormais partie du même bloc `synchronized(lock)`
  pour `ensureStarted`, `stop` et `cancelGeneration` : l'ordre de la file FIFO correspond à l'ordre
  des décisions (corrige la course décrite au §10.3).
- `cancelGeneration` capture le moteur **et** sa génération, puis revalide à l'exécution que le
  moteur appartient toujours à cette génération et que l'arrêt n'est pas demandé.
- `stop()` publie l'état `arrêt demandé` puis le nettoyage sépare les résultats des trois étapes
  natives (`stopLocalApiNative`, `unload`, `shutdown`) dans un bilan ; état final `arrêté` si `OK`,
  sinon `nettoyage incomplet`.
- Nouvelle option `POST /qwen/stop {"wait_ms": N}` : attente synchrone bornée du nettoyage et retour
  du bilan. Test réel : `arrêt terminé : OK (stopLocalApi, unload, shutdown)`, statut `arrêté`.
- `POST /qwen/start` et `/qwen/stop` restent disponibles ; le rechargement même processus reste
  soumis au défaut natif Hexagon/MoE (voir §15 du rapport et §Limites ci-dessous).

### 3. Mesures `/qwen/complete` corrigées (§10.4)
- `max_tokens` borné à **128** (limite inter-moteurs) au lieu de 512.
- **Flux tronqué refusé** : sans marqueur `[DONE]`, réponse `ok=false`, `error="flux tronque ..."`.
- Fin normale sans texte distinguée : `ok=true`, texte vide, `finish_reason` fourni, métriques absentes
  à `null`.
- `decode_tps` corrigé du biais N−1 : `(content_events − 1) / decode_ms` (au lieu de
  `completion_tokens / decode_ms`), uniquement si ≥ 2 événements visibles ; `decode_ms`, `decode_tps`
  et `prefill_tps` restent `null` quand non calculables. Champ `content_events` et
  `decode_tps_methode="intervalles_visibles"` exposés.
- Déconnexion HTTP garantie dans `finally` ; télémétrie native (`natif`) attachée à la réponse.
- Test réel : « Paris » → `ok=true`, `content_events=1`, `ttft_ms=1236`, `decode_ms=null`,
  `decode_tps=null` (un seul événement) ; paragraphe Paris → 90 événements, `decode_ms=8641`,
  `decode_tps=10.3` (et non ~10.5 par N/Δt).

### 4. Télémétrie native structurée (§13.1)
- `LlamaEngine.kt` expose en plus `readPerformanceStatsNative(): DoubleArray?`,
  `resetPerformanceStatsNative`, `getLocalApiTelemetryJsonNative(): String?`,
  `resetLocalApiTelemetryNative`, `wasContextTruncatedNative(): Boolean`.
- `GET /qwen/telemetry` : relevé JSON actualisé à la demande (`engine_loaded`, `generation`,
  `moe_stats`, `perf_stats`, `api_telemetry`, `context_truncated`, `low_vmem`) sans secret.
- `POST /qwen/telemetry/reset` remet les compteurs perf/API à zéro.
- `readPerformanceStatsNative` retourne bien un `double[]` (vérifié JNI ; la première déclaration
  `String` provoquait un abort JNI, corrigée).
- `/qwen/complete` inclut ce relevé `natif` (compteurs MoE, télémétrie API) après la requête.

## Ce qui reste ouvert / non revendiqué

- **Correctif officiel #544 (session Hexagon)** : identifié dans les rapports (commit `250f7d32`,
  tests #550), il nécessite une reconstruction du binaire natif MobiInfer ; nous n'avons pas de
  bibliothèque compilée avec ce correctif. `libmobiinfer.so` local identifié par SHA-256
  `70791E14D7424DAEF87B1E111964D6FC997F6BDA40EE8EEEF81D15579A29E708` (3 820 984 octets).
  Le rechargement même processus reste en échec détecté ; un `force-stop` + relance restaure le moteur.
- **Intégration d'un second moteur Q40 (Hexora NPU/GPU via `qwen4_serve`, ToRc, JZ, GenieX)** :
  non réalisée ; nécessite les binaires/services externes, un registre de profils et une campagne
  de validation dédiée. Aucun processus tiers n'est arrêté par nom.
- **Trace 0→39** : les propriétés `debug.mobiinfer.q4_trace` / `q4_ckpt_trace` ont été testées et
  provoquent `échec load rc=4 ... failed to persist traced expert configuration` ; remises à 0.
  Pas de route d'activation dangereuse.
- **Oracle déterministe CPU externe** : non réalisé ; température 0 du fork local bloque le worker.
- **Profondeur de préchargement D=0/2/4/8/12/16** : non modifiée ; le profil automatique reste utilisé.
- **Mesures de fuite/quarantaine sur 10 cycles** : pas de campagne longue complète ; les mesures
  courtes PSS/thermique sont dans `docs/12-COMPLEMENTS-AUDIT.md`.
- **Traduction OEM extraite**, **boost relu par PowerManager**, **reprise/approbations et
  téléchargement persistant côté pont**, **backend Node root**, **découpage de BridgeService** :
  toujours ouverts (inchangés).
