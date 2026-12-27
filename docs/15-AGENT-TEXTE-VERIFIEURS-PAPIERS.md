# Corrections guidées par 01/04/07 et les papiers (27/12/2026)

Sources : `01-Agent-OP15-fin-et-reprise.md`, `04-Qualite-reecriture-et-traduction.md`,
`07-Hexora-MobiInfer-544-Hexagon-trace-40-couches.md`, et
[LongMemEval 2410.10813](https://arxiv.org/abs/2410.10813),
[V-Droid 2503.15937](https://arxiv.org/abs/2503.15937),
[τ-bench 2406.12045](https://arxiv.org/abs/2406.12045).

## 1. Agent : terminer, reprendre, ne pas doubler les effets (doc 01 + τ-bench)

`backend/src/agent.mjs` :
- **Journal de tâche persistant** dans la session (`session.task = { id, revision, status, steps[] }`,
  sauvegardé dans `sessions.json`). Chaque action a une clé canonique
  `toolId + stableStringify(args)` ; une étape est écrite `started` **avant** l'exécution puis
  `done`/`error` avec `ok`, `text`, `durationMs` après.
- **Reprise sans double effet** : si une action effective a déjà `done + ok`, la boucle réutilise
  son résultat (`reused: true`) sans rappeler l'outil. Si une action est restée `started` ou
  `awaiting_confirmation` sans preuve de fin, elle n'est **pas rejouée** : retour
  `uncertain: true` « effet incertain, vérifier l'état avant de relancer ».
- **Décisions liées à l'action** : confirmation → étape `awaiting_confirmation` avec description ;
  approbation → `approved` + `callId` ; refus/expiration → `cancelled`/`expired` + `decision`.
  Tout est visible dans `GET /api/sessions/:id` (champ `task`).
- **Détection d'absence de progrès** : deux appels d'outil identiques consécutifs dans la même
  boucle → arrêt, `task.status='blocked'`, `blockedReason`, message d'erreur explicite (pas de
  troisième essai aveugle). Plafond de 12 étapes inchangé ; `task.status` passe `completed` sur
  réponse finale, `blocked` au plafond.
- Les outils en lecture seule (`memory_search`, `note_list`, `web_*`, `android_ui`, etc.) ne sont
  pas mis en cache pour éviter des résultats périmés ; les autres sont traités conservativement
  comme effectifs (sauf `readOnly` explicite).
- Tests ajoutés (smoke.test.mjs) : effet interrompu non rejoué, résultat prouvé réutilisé sans
  nouvelle exécution, même action répétée → blocage. **19/19 tests backend passent**.
- Limite : le journal couvre les actions d'agent ; une vérification métier indépendante après
  reprise (relire la cible/état final) reste à la charge de l'agent/outil de lecture. Pas de
  banc τ-bench complet `pass^k` exécuté ici.

## 2. Qualité du texte : réécriture, correction, traduction, résumé (doc 04)

`backend/src/textguard.mjs` + `tools.mjs` :
- **Nombres** : chiffres, décimaux, dates jour+mois **et nombres en mots** FR/EN
  (`trois`/`three`, `douze`/`twelve`, `cent`, `mille`…) ; les pertes déclenchent
  `fait numerique perdu (…)`.
- **Nuances** : groupes `negation` (ne/n'/pas/jamais/rien/aucun/sans/interdit/not/never/without…),
  `condition` (sauf/except/unless/hormis/si/if) et `obligation` (doit/il faut/obligatoire/must/shall…).
  Une catégorie présente dans la source et absente de la sortie est refusée (`nuance perdue`).
- **Noms/entités** : mots capitalisés hors début de phrase/stopwords (ex. `Lea`, `Paris`) doivent
  être conservés (insensible à la casse pour la vérification).
- **Questions** : un `?` source doit rester un `?` en correction/réécriture/traduction.
- **Résumé** : refuse les nombres inventés (absents de la source) et la perte de négation/condition ;
  refuse toujours copie et longueur excessive.
- **Traduction** : vérifie la présence de marqueurs anglais si la source est française ; conserve
  nombres/noms/négations/conditions.
- **Fallback** : nouvelle tentative avec stratégie explicite par mode (reecrire phrase par phrase,
  corriger uniquement les segments fautifs, traduction complète, résumé fidèle) ; si le contrôle
  échoue encore, retourne `Garde-fou : sortie refusee (raison). Texte source conserve inchange.`
  suivi du texte source (ou conseil « autre moteur autorisé » pour la traduction).
- Exemple du rapport couvert : « Ne confirme pas les trois commandes avant le 6 juin, sauf si Lea
  valide les 120 EUR. » — perte de négation, de condition, de `Lea`, de `trois`/`120` ou de `6 juin`
  est refusée.
- Tests ajoutés : négation/condition/nom perdu, nombre en mots, question perdue, ajout numérique
  dans un résumé, traduction correcte/refusée, fallback avec source conservée. **19/19 passent.**
- Limite : la vérification reste lexicale/déterministe (pas de juge LLM aveugle) ; une paraphrase
  valide mais inhabituelle peut être refusée (conservateur).

## 3. Vérificateur d'action Android (V-Droid 2503.15937)

`BridgeService.kt` `/ui/act` :
- `require`: précondition textuelle/desc/id devant être présente dans l'observation **avant** action ;
  sinon `executed=false`, raison `precondition absente`, aucune action.
- `verify` + `verify_ms`: après l'action (exécutée une seule fois), l'observation UI est répétée
  jusqu'à voir le texte attendu ; réponse enrichie `verify`, `verified:true/false`.
- Testé sur CPH2747 : précondition absente (`NEXUS-ABSENT`) → `executed=false`, raison
  `precondition absente` ; `tap_desc "Menu"` avec `verify:"Paramètres"` → `executed=true`,
  `verified=true`. Ce n'est pas un vérificateur LLM comme V-Droid, mais un contrôle déterministe
  avant/après qui empêche de rejouer une action sur une cible changée.

## 4. Mémoire long terme (LongMemEval 2410.10813)

Constat honnête : le backend a `memory_add` / `memory_search` (stockage local horodaté, recherche
lexicale) mais **pas** de mise à jour de connaissance, raisonnement multi-session/temporel ni
abstention évalués façon LongMemEval. Aucun banc des 500 questions n'a été exécuté. Pistes :
indexation par session/fait, expansion de requête temporelle, supersession des faits, tests
d'abstention. Non implémenté dans cette passe.

## 5. Hexagon #544 / trace 0→39 (doc 07)

Voir `docs/14-SESSION-544-Q40-ROOT-TRACE.md` : #544 reconstruit et intégré, testé 5 cycles
stop/start (0/5, erreur `MoE expert id is out of range` persistante) ; trace handoff 0→39
opérationnelle (44 397 événements, `lost=0`, 3 427 couples couche/expert) ; backend Node non-root
uid app ; `qwen4_serve` testé (~4,5 s/token, non intégré). Les sondes natives HX40 `INVALID`/`READ`/`TOP`
proposées au §4-5 de 07 n'ont pas été ajoutées au binaire dans cette passe ; la trace handoff
fournit la couverture des couches sans modification du graphe.
