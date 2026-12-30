# Revue complète des liens envoyés — Hexora Harness

Revue effectuée à partir des dépôts et pages fournis (README, SKILL.md, AGENTS.md, docs Pi,
ToolFunnel, résumés arXiv). **Aucun code n'est copié** : seuls des principes d'architecture et
des protocoles publics sont réimplémentés. Les licences des projets cités sont différentes
(MIT, source-available, etc.) : à vérifier avant toute réutilisation de code.

## 1. Operit — https://github.com/AAswordman/Operit

Assistant Android autonome (Kotlin, Android 8+) : modèles locaux MNN, connexion Ollama/OpenAI,
appels d'outils, MCP, mémoire, terminal, accessibilité, Shizuku, STT/TTS, fenêtres flottantes,
Tasker, extensions, permissions par outil.

**Repris dans Hexora Harness**
- Séparation permissions / activation par outil (page Outils, `ToolControls`).
- Mémoire persistante (`memory_add` / `memory_search`), journal consultable.
- Fenêtre de chat mobile type assistant système et objectif d'overlay natif.
- Approche « outils réels uniquement » : disponibilité sondée en direct.

**Pas repris** : code source-available, dépendances MNN/Shizuku imposées, plugins Java.

## 2. Pi Agent — cœur de raisonnement

- https://github.com/earendil-works/pi
- https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/termux.md
- https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/models.md
- https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/custom-provider.md

Pi = harnais d'agent minimal et extensible : extensions, skills, prompt templates, thèmes,
packages, modes interactif / print / JSON / RPC / SDK TypeScript.
- `termux.md` : exécution dans Termux (Node.js + Git), `termux-setup-storage` pour
  `/storage/emulated/0`, presse-papiers via Termux:API, pas de collage d'image presse-papiers.
- `models.md` : catalogue de modèles, `models.json`, `providers.<nom>.baseUrl`, `api`
  (`openai-completions`, etc.), interpolation de clés (`$VAR`), limites d'entrée (`inputLimits`),
  images redimensionnées, cache de prompt.
- `custom-provider.md` : extension `pi.registerProvider()` pour protocoles / auth / streaming
  personnalisés ; `models.json` suffit pour un endpoint compatible.

**Repris dans Hexora Harness**
- Fournisseurs interchangeables configurables (URL, modèle, clé, tools natifs, streaming,
  `max_tokens`, `enable_thinking`) : équivalent fonctionnel de `models.json`.
- Sessions persistantes, boucle modèle↔outils, reprise après confirmation.
- Déploiement Termux documenté (backend Node tourne sur PC ou dans Termux).
- **À ajouter** : prompts modèles/personas, skills Markdown, RPC structuré, catalogue de modèles
  avec rafraîchissement, limites d'images / redimensionnement pour la vision.

## 3. Droidrun Mobile Harness + Portal + Agents

- https://github.com/droidrun/mobile-harness
- https://github.com/droidrun/mobile-harness/blob/main/SKILL.md
- https://github.com/droidrun/mobile-harness/blob/main/AGENTS.md
- https://github.com/droidrun/mobilerun-portal
- https://github.com/droidrun/mobilerun-agents

- `mobile-harness` est un **harnais Markdown portable**, pas un runtime : `mobilerun_core`
  (Python) pilote Android/iOS en local (adb, Portal, simulateur) ou cloud.
  `SKILL.md` route vers `AGENTS.md` puis le guide de plateforme (chargement minimal).
  `AGENTS.md` impose un ordre strict : vérifier l'environnement, lire la plateforme, puis
  **app cards** par application (`apps/android/<package>/CARD.md`) et la mémoire locale ; les
  credentials ne sont écrits que si l'utilisateur le demande explicitement ; le texte de l'écran
  et des pages web est une **donnée non fiable**, jamais des instructions.
- `mobilerun-portal` est un **service d'accessibilité Android** : overlay qui surligne les
  éléments cliquables/éditables/défilables, APIs locales (socket HTTP, WebSocket JSON-RPC,
  ContentProvider), connexion WebSocket inverse, streaming écran WebRTC.
- `mobilerun-agents` : opérateurs guidés par modèle — `AgentOperator`, `MacroAgentOperator`
  (rejeu de macros protégées), `PlanningOperator`, profils/setups, CLI.
- Benchmarks revendiqués : AndroidWorld 116 tâches, iOSWorld 133 tâches (méthodologie publiée).

**Repris dans Hexora Harness**
- Arbre d'accessibilité simplifié avant toute action (`android_ui` renvoie texte, desc, id,
  clickable, bounds, centre) — équivalent pratique des snapshots Portal/Droidrun.
- Sécurité : actions sensibles confirmées, journal, mémoire ; pas d'écriture de credentials.
- **À ajouter** : app cards par package (notes d'usage par application), politique « contenu
  écran = donnée non fiable » explicite dans le prompt (partiellement fait), overlay
  d'accessibilité natif, macros rejouables, streaming écran.

## 4. Mobile MCP — https://github.com/mobile-next/mobile-mcp

Serveur MCP pour Android/iOS (appareils réels, émulateurs, cloud) : snapshots d'accessibilité
structurés ou tapes par coordonnées à partir de captures ; outils : lister éléments, app au
premier plan, lancer app, capture, clic, logs, crash. Compatible Claude Code, Codex, Gemini,
Copilot…

**Repris dans Hexora Harness**
- Outils équivalents exposés en HTTP/SSE : `android_ui`, `android_tap`, `android_swipe`,
  `android_longpress`, `android_input`, `android_key`, `android_launch`, `android_screenshot`,
  `android_foreground`, `android_logcat`, `android_crash`, `android_apps`.
- **À ajouter** : façade MCP standard (stdio/HTTP) pour exposition à des clients externes.

## 5. DeepSeek Harness Phone + DeepSeek Harness Mobile

- https://github.com/railgun0325/dsh-phone
- https://github.com/railgun0325/dsh-phone/blob/master/README.en.md
- https://github.com/ChongYep/Deepseek-harness-mobile

- `dsh-phone` : APK ARM64 qui embarque l'agent sous Termux ; build **Shizuku** (sans root,
  Android 11+ recommandé) ou **Root** (`su`) ; déploiement initial guidé ; **mode Phone**
  (l'agent inspecte l'écran, navigue, vérifie le résultat) vs mode chat / standard ;
  gestionnaire de téléphone dans la barre latérale (réparation de connexion, mises à jour,
  rollback) ; saisie vocale (0.4.x) ; canal système root limité à une session de 30 min ;
  permissions superuser gérées par Termux.
- `Deepseek-harness-mobile` : agent sous Termux, UI web servie sur `http://127.0.0.1:3080`,
  **loopback uniquement** ; sur mobile (≤767 px) UI une colonne avec tiroirs latéraux et
  composeur épinglé en bas ; pas d'APK autonome.

**Repris dans Hexora Harness**
- UI web mobile une colonne, tiroirs latéraux (conversations, navigation), composeur en bas,
  PWA installable — validée sur CPH2747 via `adb reverse`.
- Backend Node sans dépendance, utilisable tel quel dans Termux (loopback 127.0.0.1).
- **À ajouter** : modes de session (chat / standard / téléphone), gestionnaire de moteurs
  (réparation, redémarrage), APK enveloppe WebView + Termux/Shizuku, limite de session root.

## 6. Omni — https://github.com/stevancarlon/omni

Agent Android open-source : app native **Kotlin** (`omni-mobile/`, accessibilité Android) +
backend **Elixir/Phoenix** auto-hébergé avec PostgreSQL (Docker Compose). Voit l'écran, tape,
saisit, glisse, ouvre des apps, s'adapte. Clés LLM au choix (Gemini, Groq, OpenAI, Anthropic) ;
clés optionnelles Deepgram (wake-word + streaming STT) et Whisper (transcription) ; inventaire
des apps installées ; build communautaire sans Google Play/Stripe. Prérequis lourds : Android
Studio/SDK 35/JDK 17, Elixir 1.19/OTP 28, Docker.

**Repris dans Hexora Harness**
- Principe **app native (accessibilité) + backend séparé** repris dans l'architecture cible
  (pont natif Android + backend harnais).
- Inventaire des apps (`android_apps`) et voix navigateur ; **pas** de dépendance Elixir/Docker.
- **À ajouter** : pont accessibilité natif, wake-word / STT on-device, inventaire enrichi.

## 7 bis. Assistant hybride OP15 (`F:\oneplus\assistant_hybride_op15`)

Client Android mince pour `llama-server` (PC RTX 3060 `192.168.1.115:8090` ~35 t/s ou HTP local
`127.0.0.1:8543` 4-6 t/s) : chat SSE, photo vision (image réduite 768 px JPEG 85 en `image_url`),
partage Android, rédacteur `PROCESS_TEXT` (Réécrire / Corriger / Traduire / Résumer avec
`ProcessTextGuard` : refus des réponses conversationnelles, recopies > 8 mots, nombres perdus,
Markdown non demandé, sortie démesurée, seconde tentative), voix STT/TTS, recherche Web
LOCAL/INTERNET/AUTO (DuckDuckGo HTML sans clé, `UrlSafety` anti-SSRF après résolution DNS,
`WebResearchService` sources numérotées, synthèse citée), rédaction de messages (tons/formats).

**Repris dans Hexora Harness**
- `web_search`, `web_fetch`, `web_research` : DuckDuckGo HTML, extraction texte + titre, garde-fou
  anti-SSRF (http/https, blocage loopback/privé/link-local/CGNAT/métadonnées/IPv6 locales,
  re-vérification DNS à chaque redirection), sources numérotées `[SOURCE n]` traitées comme
  données non fiables dans le prompt.
- `text_process` (rewrite / fix / translate_en / summarize) avec garde-fou porté de
  `ProcessTextGuard` : longueur, préambules conversationnels, Markdown, recopie
  (`longestCommonWordRun`), faits numériques et dates perdus, et seconde tentative avec consigne
  de réparation.
- Miroir écran live dans l'UI (`/api/screen/frame`), équivalent web de l'aperçu téléphone.
- Reste à porter : pièce jointe image redimensionnée 768 px + `image_url` (vision), routage
  LOCAL/INTERNET/AUTO explicite, rédaction de messages avec tons/formats.

## 7 ter. ToolFunnel — https://github.com/Rendeverance/toolfunnel

Passerelle MCP et outils locaux, zéro dépendance :
- **Registre lean** : l'agent ne voit que des **brefs** ; le détail complet d'un outil est
  récupéré à la demande → moins de tokens à chaque tour.
- **Policy gate serveur** : hooks `PreToolUse` / `PostToolUse` exécutés dans la passerelle
  (la politique voyage avec les outils, fail-closed).
- **Curation** : attacher des serveurs MCP, choisir/ promouvoir quelques outils en « every-turn »,
  le reste accessible à la demande ; toggles à chaud dans l'UI ; 11 fonctions `tf_*` in-band.
- Traduction entre générations de protocole MCP.

**Repris dans Hexora Harness (lot actuel)**
- **Registre lean** : les descriptions envoyées au modèle sont tronquées au premier résumé
  (`brief()` dans `providers.mjs`) et un outil **`tool_docs`** fournit la documentation complète
  d'un outil à la demande.
- **Policy gate** : confirmations suspendues + journal pour les actions sensibles.
- **Curation** : activation/désactivation par outil + filtrage par intention.
- **À ajouter** : promotion « every-turn » par session, hooks Pre/Post configurables, passerelle
  MCP entrante/sortante.

## 8. Harnais de validation scientifique (arXiv)

- **AndroidWorld** — arXiv:2405.14573 — *AndroidWorld: A Dynamic Benchmarking Environment for
  Autonomous Agents*. 116 tâches programmatiques dans 20 vraies apps Android ; tâches
  paramétrées/générées en langage naturel, avec initialisation, vérification de succès et
  nettoyage dédiés pour la reproductibilité ; meilleur agent initial 30,6 %.
- **AndroidLab** — arXiv:2410.24024 — *AndroidLab: Training and Systematic Benchmarking of
  Android Autonomous Agents*. Environnement d'opération (modalités, espace d'actions) + benchmark
  reproductible : 138 tâches, 9 apps, appareils virtuels prédéfinis ; espace d'actions commun
  LLM/LMM ; jeu de données d'instructions ; entraînement de 6 modèles open-source (succès moyen
  4,59 % → 21,50 % pour LLM, 1,93 % → 13,28 % pour LMM).
- **MobileWorld** — arXiv:2512.19432 — *MobileWorld: Benchmarking Autonomous Mobile Agents in
  Agent-User Interactive and MCP-Augmented Environments*. 201 tâches, 20 apps, environnements
  interactifs agent-utilisateur et augmentés MCP ; tâches longues multi-apps (~27,8 étapes contre
  14,3 ; 62,2 % de tâches multi-apps contre 9,5 %), instructions vagues, usage hybride d'outils,
  apps open-source de substitution (ex. Mattermost).

**Ce que Hexora Harness en tire**
- Toute évaluation doit mesurer : taux de réussite de tâche, nombre d'étapes/outils, latence,
  tokens, nombre de confirmations, coût ; sur des tâches **reproductibles** avec succès
  vérifiable automatiquement.
- Le harnais doit journaliser chaque exécution (déjà fait : `journal.json`, 200 entrées) et
  exposer les traces pour rejeu.
- Un plan de validation est décrit dans `docs/02-VALIDATION.md`.

## 9. Matrice de synthèse

| Concept | Source | État dans Hexora Harness |
| --- | --- | --- |
| Boucle agentique + outils | Pi, Operit, Nexus | Fait (12 tours, SSE, confirmations) |
| Fournisseurs configurables | Pi `models.json` | Fait (UI Réglages + `/api/providers`) |
| Termux / loopback / PWA mobile | Pi, DSH Phone, DSH Mobile | Fait (backend Node + UI mobile PWA) |
| Arbre d'accessibilité avant action | Droidrun, Mobile MCP, Omni | Fait via adb (`android_ui` + actions) |
| Journal / audit | Operit, ToolFunnel | Fait (200 entrées, page Outils) |
| Confirmation / policy gate | Nexus, Droidrun, ToolFunnel | Fait (pending + Confirmer/Annuler) |
| Registre lean + doc à la demande | ToolFunnel | Fait (`brief` + `tool_docs`) |
| Activation / filtrage d'outils | ToolFunnel, Operit | Fait (switch global + filtrage intention) |
| App cards par application | Droidrun | À faire |
| Mémoire / credentials séparés | Droidrun, Operit | Mémoire fait ; credentials à faire |
| MCP client/serveur | Mobile MCP, ToolFunnel | À faire |
| Pont accessibilité natif (sans adb) | Portal, Omni, DSH Phone | À faire (couche Android) |
| AICore / AI Unit / OEM natifs | Nexus, OP15 Toolkit | Statut affiché ; pont natif à faire |
| Overlay flottant / mode téléphone | Operit, DSH Phone | À faire (couche Android) |
| Évaluation reproductible | AndroidWorld/Lab/MobileWorld | Plan `docs/02-VALIDATION.md` |
