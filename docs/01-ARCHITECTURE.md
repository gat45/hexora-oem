# Architecture — backend / frontend

## Vue d'ensemble

```
┌──────────────────────────── Frontend (frontend/) ────────────────────────────┐
│  Shell mobile PWA (thème Glass Live Nexus, cadre téléphone / plein écran)    │
│  Chat (SSE, Markdown, Stop/Copier/Régénérer/Modifier, cartes outils,        │
│        captures écran, carte Confirmer/Annuler, voix navigateur)             │
│  Tiroir : conversations + Chat/Moteurs & IA/Outils/Mémoire/Automatisations   │
│  Moteurs & IA : état Qwen4, OP15, OP15 Toolkit, AICore, AI Unit              │
└───────────────▲──────────────────────────────────────────────┬──────────────┘
                │ fetch /api/* (JSON) + text/event-stream       │ static files
┌───────────────┴──────────────── Backend Node (backend/src) ──▼──────────────┐
│ server.mjs   routes HTTP, SSE, statique, auth token, /api/engines,           │
│              automatisations (ticker 30 s), fichiers captures                │
│ agent.mjs    boucle modèle↔outils (≤12 tours), sessions, confirmations,      │
│              compaction de contexte, régénérer / éditer                      │
│ providers.mjs client OpenAI-compatible (stream SSE, tool_calls, fallback    │
│              protocole texte TOOL_CALL, briefs lean + tool_docs, timings)    │
│ tools.mjs    registre 31 outils, validation, activation, journal, plugins    │
│ adb.mjs      adb (résolution auto platform-tools), shell, uiautomator XML    │
│ store.mjs    persistance JSON (sessions, mémoire, journal, réglages, autos)  │
└──────────────────────────────────────────────────────────────────────────────┘
                │
        adb / uiautomator / appareil Android (CPH2747…)   +   serveur LLM local
```

## Flux d'un tour de conversation

1. `POST /api/sessions/:id/messages` `{text, provider}` → réponse `text/event-stream`.
2. Backend ajoute le message utilisateur, injecte les souvenirs pertinents, compacte le contexte
   si besoin (> ~24 000 caractères), appelle le fournisseur avec les outils actifs/disponibles.
3. Événements SSE émis :
   - `text` `{delta}` — tokens au fil de l'eau (stream) ou bloc unique (fournisseur sans stream) ;
   - `tool_start` `{id, toolId, args}` puis `tool_end` `{id, toolId, ok, text, durationMs}` ;
   - `confirmation` `{toolId, description, args, expiresAt}` — la boucle est **suspendue** ;
   - `done` `{message, tokensPerSecond}` ou `error` `{message}`.
4. Si une action sensible est demandée, la session garde `pending = {call, remaining, ...}`.
   L'utilisateur clique **Confirmer** ou **Annuler** → `POST /api/sessions/:id/confirm`
   `{approve}` → même flux SSE qui exécute (ou refuse) l'outil, ajoute le message `tool`
   correspondant, traite les appels restants puis reprend la boucle modèle.
5. Chaque exécution réelle d'outil est ajoutée au journal (page Outils). Un seul `pending` par
   session ; une action expire après 120 s.

Autres routes : `POST /api/sessions/:id/regenerate`, `POST /api/sessions/:id/edit`,
`POST /api/sessions/:id/model`, `GET/POST /api/automations`, `POST /api/automations/:id/run`,
`GET /api/engines`, `GET /api/providers`, `POST /api/providers/:key`, `POST /api/providers/:key/test`,
`GET/POST/DELETE /api/memory`, `GET/POST /api/tools`, `GET/DELETE /api/tools/journal`.

Le client peut annuler un flux en fermant la requête : le serveur propage l'abandon au
fournisseur (`AbortController`).

## Outils (32)

**Façade MCP** : `POST /mcp` (JSON-RPC 2.0 Streamable HTTP) expose `initialize`, `tools/list`,
`tools/call` aux clients MCP ; un outil sensible exige `__confirmed: true` dans les arguments
après accord explicite de l'utilisateur. **Épinglage** : les outils `pinned` sont toujours
proposés au modèle ; les autres sont filtrés par intention (mots-clés) et sans correspondance
tout est proposé. **Cartes d'applications** : `app_card` (get/set/list) + éditions dans l'UI
Mémoire (`/api/app-cards`), avec cartes intégrées pour Paramètres, Chrome, Fichiers, Téléphone, Appareil photo.

| Domaine | Outils |
| --- | --- |
| Mémoire / diagnostic | `memory_add`, `memory_search`, `list_tools`, `tool_docs`, `app_card` |
| Lecture Android | `android_ui`, `android_screenshot`, `android_foreground`, `android_apps`, `android_clipboard_get`, `android_notifications`, `android_logcat`, `android_crash`, `android_device_info`, `android_hardware`, `android_contacts`, `android_calendar_events` |
| Fichiers Android | `android_files` (`list`/`read`), `android_write_file` (confirmé) |
| Actions Android (confirmées) | `android_tap`, `android_swipe`, `android_longpress`, `android_input`, `android_key`, `android_launch`, `android_open_url`, `android_clipboard_set` |
| Attente | `android_wait` |
| OP15 Toolkit | `op15_toolkit_status`, `op15_toolkit_get`, `op15_toolkit_post` (confirmé) |
| Shell | `device_shell` (confirmé, `ALLOW_SHELL=1`) |

Tout outil peut être désactivé depuis la page Outils (`POST /api/tools/:id`). Les plugins locaux
`plugins/*.mjs` peuvent enregistrer d'autres outils via `export function register({ register, store, adb }) {}`.

**Registre lean (principe ToolFunnel)** : le modèle ne reçoit qu'un résumé court de chaque outil
(`brief`, ~110-140 caractères) ; la documentation complète (paramètres, type, confirmation) est
obtenue à la demande via l'outil `tool_docs`.

## Protocole texte pour modèles sans tool-calling

Pour `qwen4` (clone MobiInfer 8080), le prompt système liste les outils et demande :
`TOOL_CALL identifiant {"param":"valeur"}`. Le backend analyse la réponse, la convertit en
`tool_calls` internes, exécute, et réinjecte les résultats comme messages `tool` au tour
suivant. Les champs `chat_template_kwargs` ne sont **pas** envoyés à ce fournisseur.

## Sécurité

- Aucune action Android à effet de bord n'est exécutée sans confirmation (sauf les lectures et
  la mémoire).
- `device_shell` désactivé par défaut ; jamais de root implicite (`su` non utilisé).
- `HARNESS_TOKEN` protège toutes les routes `/api/*` (Bearer ou `?token=`).
- CORS : même origine par défaut (frontend servi par le backend).
- Limites : corps JSON ≤ 1 Mo, sortie outil tronquée à 8 000 caractères dans l'historique.

## Persistance (`DATA_DIR`, défaut `../data`)

- `sessions.json` — conversations, messages OpenAI, fournisseur, pending.
- `memory.json` — souvenirs `{id, text, source, createdAt}`.
- `journal.json` — 200 dernières exécutions d'outils.
- `tool-controls.json` — outils désactivés.
- `automations.json` — routines périodiques.
- `providers.json` — surcharges des fournisseurs.
- `screenshots/` — captures PNG ; `tmp/` — fichiers temporaires de push adb.
