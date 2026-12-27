# Audits 01 à 05, 07, intégration Q40 et papiers — intégration réelle (27/12/2026)

Sources relues : `01-Agent-OP15-fin-et-reprise.md`, `02-Memoire-Jarvix-et-couverture-RAG.md`,
`03-AICore-AIUnit-et-OEM.md`, `04-Qualite-reecriture-et-traduction.md`,
`05-Performances-et-memoire-CPH2747.md`, `07-Hexora-MobiInfer-544-Hexagon-trace-40-couches.md`,
`Hexora-OEM-integration-autres-moteurs-Q40.md`, `Hexora-OEM-audit-croise-7dd02b3.md` (+ variante),
et les papiers LongMemEval (`2410.10813`), V-Droid (`2503.15937`), τ-bench (`2406.12045`).

## 1. Mémoire long terme et couverture RAG (doc 02 + LongMemEval)

Nouveaux modules `backend/src/memory.mjs` et `backend/src/coverage.mjs` :
- **Faits horodatés avec provenance** : `validFrom`, `validTo`, `source`, `sessionId`, `kind`
  (`fact`/`preference`/`task`/`hypothesis`), clé stable (`key`, déduite pour « j'habite… »,
  « je préfère… », « je m'appelle… », etc.).
- **Mise à jour de connaissance (supersession)** : un nouveau fait de même clé remplace l'ancien
  dans la **vue active** (`supersededBy`, `validTo`, `supersedes`) tout en conservant l'ancien
  dans l'historique. Les anciens souvenirs sans clé sont migrés par inférence à la volée.
- **Raisonnement temporel** : `memory_search` accepte `as_of` ; un fait remplacé plus tard reste
  la bonne réponse pour une date antérieure à sa période de validité.
- **Abstention explicite** : sans souvenir actif correspondant, la réponse est
  `Abstention: … Ne pas inventer de fait.` (distinction « aucun souvenir » / « aucun correspondant »).
- **Registre de preuves séparé** : `evidence_add` / `evidence_search` (statuts `hypothese`,
  `validee`, `refutee`, `remplacee`, `incertaine`, champ `contradicts`).
- **Couverture RAG (doc 02)** : `rag_coverage` distingue `SOURCE_ABSENTE`,
  `REPERTOIRE_NON_CHARGE`, `RECHERCHE_SANS_RESULTAT`, `RESULTAT_TROUVE` ; les tentatives adaptatives
  sont identifiées par `(texte, moteur, profondeur)` et `dedupeAttempts` n'élimine plus un
  approfondissement BM25 8 → 20.
- Outils : `memory_add`, `memory_search` (actif/historique/as_of/kind), `memory_history`,
  `evidence_add`, `evidence_search`, `rag_coverage`. API HTTP `/api/memory` enrichie
  (`q`, `as_of`, `include_history`, `active`, `kind` ; POST avec `key`/`valid_from`).
- **Testé sur l'appareil** (backend réel, token) : ajout Paris puis Lyon → `supersedes` rempli ;
  requête active renvoie Lyon seul ; `as_of=2025-03-01` renvoie Paris avec période
  `2025-01-01 -> 2025-06-01` ; question « voiture » → abstention. Outils présents dans
  `/api/tools` : `memory_history`, `evidence_add/evidence_search`, `rag_coverage`, `aicore_trials`,
  `mem_sample`.
- Tests hôte `backend/test/memory.test.mjs` : extraction/multi-session/update/temporel/abstention,
  migration, couverture RAG, preuves, agent n'injecte que la vue active. **27/27 tests backend.**
- Limite honnête : ce n'est pas le banc LongMemEval complet (500 questions) ni un juge LLM ;
  l'extraction de faits reste heuristique et volontairement conservatrice.

## 2. Agent : terminer et reprendre (doc 01 + τ-bench)

`backend/src/agent.mjs` + `providers.mjs` :
- **Réponse tronquée** (`finish_reason=length`/`max_tokens` ou `truncated`) : aucun appel d'outil
  n'est exécuté (même si le parseur en voyait un) ; **une** régénération bornée avec consigne de
  concision ; si elle est encore tronquée → tâche `blocked` (`reponse tronquee`), erreur explicite.
- **Refus explicite** : une action refusée/expirée (`decision=denied/expired`) n'est plus jamais
  exécutée si le modèle la repropose ; pas de nouvelle demande de confirmation, `tool_end`
  `refused:true`.
- **Échéance** : `task.deadline` persistée (défaut 5 min ou `deadline_ms`) ; dépassée → arrêt sans
  nouvelle action, `task.status='blocked'`, `blockedReason='echeance depassee'`.
- **Journal** : `goal`, `createdAt`, `deadline`, empreinte de cible/arguments, `afterFocus`,
  `verified` (si JSON), étape `awaiting_confirmation` liée à `taskId` + `revision`.
- Déjà en place (commit 8a4330a) : clé canonique `toolId+args`, écriture `started` avant effet,
  réutilisation `done+ok` (`reused`), effet incertain non rejoué (`uncertain`), blocage après deux
  actions identiques sans progrès (mesure d'état final τ-bench).
- Tests : troncature (1 seule action au second essai ; 2 troncatures → 0 action), refus → 0 effet,
  échéance → 0 effet, reprise/idempotence. **27/27.**

## 3. Qualité du texte (doc 04)

`backend/src/textguard.mjs` + `tools.mjs` :
- Nombres en mots FR/EN, dates, noms/entités, négation, condition/exception, obligation, `?`.
- Résumé : refuse ajouts numériques non prouvés et perte de négation/condition.
- Traduction : vérifie marqueurs anglais cibles et conserve faits/noms/nuances.
- **Réparation par segment** : après deux refus en `rewrite`/`fix`, chaque phrase est retentée
  séparément ; seules les phrases validées remplacent l'original, les phrases fautives conservent
  leur texte source, avec mention `N phrase(s) conservee(s)…`.
- Fallback final : source conservée + raison (ou conseil autre moteur pour la traduction).
- Test ajouté : deux phrases dont une perd la négation → une seule phrase transformée, l'autre
  conservée telle quelle.

## 4. AICore, AI Unit, traduction OEM (doc 03)

`BridgeService.kt`, `OemTranslate.kt`, `TranslateProxyActivity.kt` :
- `/aicore/status` et `/aicore/generate` renvoient un **JSON structuré** : `provider`, `schema`,
  `android`, `sdk`, `aicorePackage`, `mlkit`, `client`, `activityImportance`, `activityVisible`,
  `state`, `code`, `text`, `errorCode`, `durationMs`, `time_ms`. `/aicore/trials` expose les 50
  derniers essais (métadonnées + résultat, jamais le prompt) ; outil `aicore_trials`.
- Mesuré sur CPH2747 : Android 16 / SDK 36, AICore `26.11.12.6…RC06`, ML Kit `genai-prompt:1.0.0-beta2`,
  `activityVisible:true`, `AVAILABLE` code 3 en 54 ms ; journal d'essais opérationnel.
- `/aiunit/status` JSON : `aiunitInstalled:true` (17.0.31, 25 permissions),
  `translateInstalled:true` (16.1.26), `processTextResolver:true`,
  `translationExtractionAvailable:false`, `directInferenceAvailable:false`.
- `/aiunit/translate` renvoie `{provider:"coloros.translate", status:"panel_open", translated:false,
  text:null, detail:…}` : **un panneau ouvert n'est jamais une traduction**. Réponse corrélée par
  `requestId` (déjà en place) ; durée ajoutée.
- **TTS silencieux** : `oemSpeak` détecte une réponse panneau-seul/non traduite et refuse de parler
  (`Synthese vocale silencieuse…`). Testé sur CPH2747 (réponse obtenue sans lecture).
- Limite : pas d'interface d'inférence directe AI Unit autorisée démontrée ; test arrière-plan AICore
  non refait (journal prêt pour les essais).

## 5. Mémoire / performances CPH2747 (doc 05)

- `/diag/sample` enrichi : PID app, PSS (`totalPss`, privé/partagé), RSS/VmHWM/RssAnon/RssFile/
  RssShmem/VmSwap/threads/fds, `smaps_rollup`, `node_processes` (PSS/RSS par PID, repli root via
  `ps` + `smaps_rollup`), `mem_total/available/free`, Buffers/Cached/Shmem/SReclaimable,
  SwapTotal/Free, `zram` (swaps + taille/used, mm_stat si lisible), PowerManager + headroom,
  **24 zones thermiques** avec type/température, batterie, loadavg, horloge `elapsed_realtime_ms`.
- Observé sur CPH2747 : app PSS ~472 Mo, Node PSS ~16,7 Mo, MemAvailable ~1,08 Go, zram ~2,9 Go
  utilisés, 24 zones thermiques. `mm_stat` refusé même root (SELinux) → repli `/proc/swaps`.
- `backend/src/memprofile.mjs` : extraction normalisée, médianes par étape, **pente de rétention**
  après déchargement (`slopeKbPerCycle`) et seuil ; un pic de chauffe n'est pas une fuite.
- Limite : les 10 cycles complets avant/après déchargement avec pente ne sont pas tous exécutés
  dans cette passe (mêmes contraintes que le redémarrage Qwen4 ci-dessous).

## 6. Intégration Q40 / autres moteurs

- Fournisseur `hexora` ajouté (`qwen4_serve`, `http://127.0.0.1:8081/v1`, modèle
  `qwen4-les-hexagon`) avec **contrat strict** : 1–128 messages, ≤128 jetons, charge ≤65 536 octets,
  rôle `tool` refusé, redirection HTTP refusée (`redirect:'error'`), réponse non streaming.
  Test unitaire ajouté. `qwen4` (MobiInfer 8080) reste le défaut.
- Q40 local : validation GGUF + 40 experts/tailles/plages déjà en place (commit a3cf030) ; le
  backend non-root/staging/arrêt propre du lanceur Node corrigé (voir §7).
- Non fait : bascule arbitrée multi-profils (MobiInfer/Hexora/ToRc/JZ) avec attente de fin réelle
  de calcul et registre Android ; `torc-probe` ; adaptation ToRc tuiles ; placements/prédiction
  Hexora. Le provider `hexora` est disponible explicitement, pas sélectionné automatiquement.

## 7. Correction du lanceur de backend découverte pendant les tests

Le lanceur `launch.sh` lançait Node sans `exec` : `backend.pid` contenait le PID du shell et non
celui de Node, donc `kill oldPid` laissait l'ancien Node survivre (et servait l'ancien code après
mise à jour). Corrigé : `exec 'libnode.so' './server.mjs'` + arrêt de l'ancien motif
`[l]ibnode.so ./server.mjs`. Vérifié : après réinstallation/redémarrage, nouveau PID Node et
nouveaux outils visibles via `/api/tools`.

## 8. Hexagon #544 / sondes HX40 (doc 07)

- Travail de construction dans `I:\hexora\Mobiinfer-Fix` (branche `fix/q40-session-544`, commit
  local à créer avec les sondes) : ajout
  - `HX40 INVALID epoch=… layer=… i=… row=… rank=… id=… limit=… width=…` au point de rejet exact
    (`llama-moe-slot.cpp`, avant le `throw`) + événement handoff `DEMAND_INVALID` ;
  - `HX40 READ_A` / `READ_B` juste après les deux lectures `experts` (process et decode split) ;
  - `HX40 RECOVER dev=… allow=… action=… fatal=… err=… back=… buf=… evt=… borrow=… quiet=… req=… rsp=… recovery=…`
    dans `ggml-hexagon.cpp` avant le `switch` de récupération ;
  - `tools/check_hx40_capture.py` (vérificateur de capture TOP, codes 0/1/2).
- Bibliothèques locales reconstruites (`buildCMakeRelease` + `ninja llama` pour la sonde TOP8,
  `llvm-strip --strip-unneeded`) et intégrées dans `jniLibs/arm64-v8a` :
  `libllama.so` 5 286 680 o SHA-256 `A6B674C7…` (TOP8 + HX41 bits, voir doc 18) ; `libggml-hexagon.so` 1 574 072 o
  SHA-256 `D4532817…` (anciennes sauvegardées dans
  `E:\temp\opencode\old_mobi_libs_before_hx40_probe`).

## 9. Résultat matériel de la sonde #544 sur CPH2747 (27/12/2026)

Installation de l'APK avec les deux bibliothèques instrumentées, démarrage à froid :
`prêt (génération de contrôle OK)`. Puis `POST /qwen/stop {wait_ms:15000}` →
`arrêt terminé : OK (stopLocalApi, unload)` ; `POST /qwen/start` dans le **même PID** →
échec (timeout de la génération de contrôle). Logcat :

```
HX40 RECOVER dev=HTP0 allow=1 action=0 fatal=0 err=1 back=2 buf=99 evt=0 borrow=0 quiet=0 req=43 rsp=43 recovery=0
HX40 READ_A epoch=1 layer=0 i=0 row=0 rank=0 id=-1067909120 limit=256 width=8
HX40 INVALID epoch=1 layer=0 i=0 row=0 rank=0 id=-1067909120 limit=256 width=8
MoE runtime: worker failed: Inference stopped; reload the model. MoE expert id is out of range
...
HX40 RECOVER dev=HTP0 allow=0 action=0 fatal=0 err=1 back=0 buf=85 evt=0 borrow=0 quiet=0 req=44 rsp=44 recovery=0
```

- **Première valeur fautive localisée** : dès la couche 0, ligne 0, rang 0, `id=-1067909120`
  (limite 256, largeur 8). `READ_A` et `INVALID` sont **identiques** : la valeur est déjà invalide
  immédiatement après `read_i32_ids`, il n'y a pas de corruption entre la lecture et le contrôle.
  L'entier ressemble à des bits de pointeur/flottant lus dans un mauvais tampon ou un tenseur non
  réinitialisé ; aucune correction par modulo/saturation n'est appliquée.
- **Session Hexagon — correction d'interprétation** : `HTP_STATUS_OK = 1` dans
  `htp-ops.h` ; `err=1` n'est donc **pas une erreur** mais l'état sain. `HX40 RECOVER` affiche
  `fatal=0 action=0` (aucune récupération demandée) à l'arrêt comme au redémarrage, avec
  `req=rsp`. La session Hexagon est saine tout du long ; le défaut n'est donc pas une erreur DSP
  persistante de session (#544 n'a rien à récupérer ici), mais la valeur relue côté routage /
  tampon au premier passage après reconstruction du contexte dans le même processus.
- **Sonde TOP8** : ajout de `HEXORA_TRACE_TOP8=1` dans `llama-context.cpp` (capture
  `ffn_moe_topk-*` via `kv_stream_eval_cb`), activable par
  `POST /qwen/route-trace {"enable":false,"top8":true}` (marqueur `.top8`, env relu au chargement)
  et vérificateur `tools/check_hx40_capture.py`. Test réel après relance : la sonde TOP8 est
  active (`HX40 TOP8 active (logcat)`), mais **aucune ligne `HX40 TOP` n'est émise** sur ce chemin
  (tenseur probablement fusionné/consommé côté HTP ou non exposé au callback hôte) ; le mode échoue
  alors plus tôt avec `llama_decode=-3` / HTTP 500. Conformément à la prudence du doc 07, ce
  résultat ne prouve pas que les couches ignorent le top-k et le mode TOP8 n'est pas utilisé pour
  conclure un gain. Marqueurs et traces supprimés, `HEXORA_TRACE_TOP8=0` au chargement suivant.
- **Suite** : vérifier `scratch_experts`/références de buffers et le cache de graphes au moment du
  reload, ou isoler le moteur dans un processus dédié. Aucun identifiant n'est corrigé
  silencieusement.
- APK final (TOP8 désactivé par défaut, HX41 + état POISONNED inclus) :
  SHA-256 `16D9FA32E940705AC80B2839530A2EC9410B854A57C84A8E388F4E2686013302`
  (86 991 973 octets). Voir doc 18. L'appareil a été remis en état de marche par `force-stop` +
  relance (processus neuf), Qwen4 prêt, backend non-root actif, outils
  `mission_checkpoint`/`mission_status` présents dans `/api/tools`.
