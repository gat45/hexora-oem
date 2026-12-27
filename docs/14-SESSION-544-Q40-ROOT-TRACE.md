# Session 27/12/2026 — #544 Hexagon, trace 0→39, backend non-root, qwen4_serve

Travaux menés suite aux rapports Q40/audit croisé. Aucune prétention au-delà des tests listés.

## 1. Correctif officiel Hexagon #544 — reconstruit et testé

- Worktree de build : `I:\hexora\Mobiinfer-Fix` (branche `fix/q40-session-544`), base `af84a87c`
  (main Q40 + profil Q4_0 compact) + cherry-pick propre de `250f7d32` (« recover process-global
  session after DSP error on context reload (#544) ») → commit local `1e1eaac2`.
- Build Android release arm64-v8a avec `HEXAGON_SDK_ROOT=D:\oneplus\6.6.0.0`, NDK 27.0.12077973,
  `-PskipImageGen=1`.
- Nouvelles bibliothèques intégrées dans l'APK (local uniquement, jamais poussées) :
  - `libmobiinfer.so` : 3 820 936 octets, SHA-256 `2E41E7F06432471EA2F1F2868A399050A78E8EED9AD26568C1244A9E751F3860`
    (avant : 3 820 984, `70791E14…`) ;
  - `libggml-hexagon.so` : 1 573 768 octets, SHA-256 `BCF159811132E3F60E65EFF5CE11D3780804D838AA09DD704F4ACB4A0275BC82`
    (avant : 1 561 096, `0B697D3B…`). Présence des symboles #544 vérifiée
    (`drain_and_clear_nonfatal_error`, `recover_session_locked`, `recovery_gen`, etc.).
- **Tests réels CPH2747** :
  - arrêt puis redémarrage dans le même processus, avec le cycle officiel (même instance
    `LlamaEngine` conservée, `stopLocalApiNative + unload` puis `load` sans rappeler `init`,
    sans `shutdown()`), 5 cycles : **0/5 réussi** ; après ~6 s de prepare, le worker échoue
    toujours `MoE runtime: worker failed: Inference stopped; reload the model. MoE expert id is out of range`.
  - Conclusion : #544 est bien compilé et embarqué, mais **ne corrige pas ce cas Q40**
    (`af84a87c` + expert Q4_0 compact). Le rapport 07 le prévoyait : #544 traite une session
    malade après erreur DSP ; ici l'erreur survient sur une session saine lors du rechargement.
  - Un `force-stop` + relance de l'app reste le contournement fiable (vérifié : prêt + Paris).
- Piste suivante : commits dev plus récents touchant MoE/DSP (#581 C-ABI/exceptions, #591
  reclaim chunks, #605 slot map, #662 callbacks IO, #714 reset conversation), ou isolation du
  moteur dans un processus dédié. Non appliqués ici (dev diverge fortement et n'a pas le
  profil Q4_0 compact local).

## 2. Trace 0→39 instrumentée (handoff trace natif)

- Bug corrigé au passage : `QwenEngineHost` passait `cache/qwen4` à `nativeSetCacheDir`, ce qui
  faisait déduire `cache/qwen4/files` au lieu de `files/` (échec `q4-expert-config.json` et
  chemins annexes). Remplacé par `context.cacheDir` comme l'app officielle.
- Nouvelles routes pont (jeton requis) :
  - `POST /qwen/route-trace {"enable":true|false}` : active la trace `LLAMA_MOE_HANDOFF_TRACE`
    (JSONL par couche/expert, capacité 65 536 événements) au chargement suivant ; écrite au
    déchargement (`/qwen/stop`).
  - `GET /qwen/route-trace` : résumé JSON (header attempted/written/lost, événements par type,
    couches 0..39 vues/manquantes, experts distincts par couche). Aucun contenu de conversation.
- **Test réel CPH2747** : trace activée, app relancée, requête « capitale de la France ? » → Paris,
  puis `/qwen/stop {"wait_ms":15000}` (flush) :
  - fichier `handoff-…jsonl` : 31 276 644 octets ; header `attempted=44397`, `written=44397`, `lost=0` ;
  - `layers_seen = [0..39]`, `layers_missing = []`, `layer_events = 36598` ;
  - `experts_seen_distinct = 3427` couples (couche, expert) ; événements : `DEMAND_ROUTE=20352`,
    `SLOT_READY=3150`, `RESIDENT_REUSE=834`, `PREAD_BEGIN/DONE=2510`, `PF_READ_* = 27`, etc. ;
  - événements `CALLBACK_BEGIN=120`, `MAP_BEGIN=80`, `ARM_*`, `REFRESH_*`, `SLOT_EVICT=138`.
- Trace désactivée et fichier supprimé après essai (pas de surcoût permanent).
  Limite : la trace est agrégée sur l'essai (prefill + décodage + génération de contrôle) ;
  le résumé ne sépare pas encore chaque phase, mais couvre bien les 40 couches avec 0 perte.

## 3. Backend Node non-root (uid application)

- `BridgeService.ensureBackend()` ne lance plus Node en root dans `/data/local/tmp/hexora-runtime`.
  Node tourne désormais :
  - uid **u0_a454 (10454)** = uid de l'app, plus aucun processus `root` `server.mjs` ;
  - `libnode.so` exécuté depuis `nativeLibraryDir`, `nodelibs` copiés une fois dans
    `files/backend/nodelibs`, code dans `files/backend/harness`, données dans
    `files/backend/data` (migration unique des anciennes données `/data/local/tmp/hexora-runtime/data`) ;
  - PID dans `files/backend/backend.pid`, log en ajout `files/backend/backend.log`.
- Contrainte SELinux Android : le domaine `untrusted_app` de l'app ne peut pas `execve` un binaire ;
  le lancement passe par `su -d <uid>` (contexte SELinux `magisk` conservé, uid non-root). Ce n'est
  donc pas une isolation SELinux complète, mais Node n'est plus uid 0 et le backend root hérité
  est tué au démarrage.
- **Tests réels** : `ps` → `u0_a454 libnode.so` (aucun `root server.mjs`) ; `/api/health` 200
  (`adb.ok=true`, `providers=[qwen4,op15,custom]`) ; note créée via `/api/notes`, `force-stop` +
  relance, note retrouvée (`PERSIST-NONROOT…`), puis supprimée. Qwen4 prêt + « Paris » après relance.

## 4. Second moteur Q40 — `qwen4_serve` testé

- Binaire existant `I:\hexora\moteur\target\aarch64-linux-android\release\qwen4_serve` (918 472 o)
  testé sur CPH2747 avec les poids partagés de l'app (aucune copie) via `su -mm` :
  - `libhexora_npu_client.so` + `libhexora_npu_skel.so` déployés dans `/data/local/tmp` ;
  - démarrage `/health` 200, `/v1/models` `owned_by=hexora`, `HEXORA_NPU=1` → `backend Hexagon pret` ;
  - génération réelle : 29 tokens prompt + 4 sortie en **151 893 ms** (~4,5 s/token) car les
    opérations denses/GDN restent CPU dans cette version (pas le chemin MobiInfer HTP rapide),
    et `HEXORA_CTX` par défaut 1024 doit être relevé pour 16 384.
- Conclusion : moteur lançable et réel mais **beaucoup trop lent** pour remplacer MobiInfer ;
  non intégré comme profil par défaut ni exposé dans l'UI. Piste : optimisations `hexora-npu-gpu-upd`
  (prédiction, banques) et intégration dédiée ultérieure.

## 5. Autres points vérifiés

- **Boost** : `cmd power set-fixed-performance-mode-enabled true/false` testé ; aucun champ
  observable dans `dumpsys power` ni `settings list global` (sortie identique avant/après).
  Effet toujours non relu par PowerManager.
- **Traduction OEM** : `TextTranslationPanelActivity` ouverte via `ACTION_PROCESS_TEXT` ; le panneau
  affiche `Erreur de service. Échec de la génération.` ; aucun texte traduit n'est produit/extractible.
  Non corrigeable côté pont sans service OEM fonctionnel.
- **Approbations / reprise** : déjà persistées dans `sessions.json` par `agent.mjs` (`pending`
  sauvegardé avec la session, `POST /api/sessions/:id/confirm` reprend la boucle SSE). Non
  modifié ; vérifié par lecture du code.
- **Téléchargement** : `model-download.mjs` possède déjà reprise HTTP Range + état persistant
  `.hexora-state.json` + SHA-256 ; job actif non persisté au redémarrage. Non ajouté au pont.
- **Oracle déterministe** : toujours non réalisé (température 0 du fork local bloque le worker).
