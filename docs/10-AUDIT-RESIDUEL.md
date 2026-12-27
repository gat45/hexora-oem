# Corrections résiduelles — audit Qwen4 / cycle de vie (27/12/2026)

Réponse au rapport « Hexora OEM — état des preuves sur Qwen4 » (problèmes résiduels P0/P1/P2).

## Corrigé dans le code

| Priorité | Point | Correction |
| --- | --- | --- |
| P0 | `QwenEngineHost` chargement concurrent avec l'arrêt | Cycle de vie sérialisé sur un exécuteur mono-thread (`hexora-qwen-native`) : `ensureStarted()` et `stop()` sont ordonnés ; drapeau `stopRequested` + génération vérifiés avant/après chaque étape native. |
| P0 | Libération native absente après échec | `load()` encapsule tout dans `try/finally` : si `load`, `prepare` ou l'API échoue, ou si l'arrêt est demandé, `stopLocalApiNative()`, `unload()` et `shutdown()` sont appelés exactement une fois ; `engine` remis à null. |
| P0 | Backend supprimé avant validation du remplacement | `ensureBackend()` copie d'abord les nouveaux fichiers dans `$R/.stage` (échec → ancien backend conservé), puis `pkill`, puis bascule `mv` ; `DATA_DIR` n'est jamais touché. `pkill` + attente avant relance. |
| P0 | Suppression du répertoire DATA_DIR | Déjà corrigé (staging temporaire + `$R/data` persistant) ; vérifié par redémarrage (note conservée). |
| P1 | `BridgeIO.run` : lecteur non attendu après interruption | `finally` ferme les flux, interrompt le lecteur puis `join(1000)` ; pas de thread lecteur résiduel. |
| P1 | `OemTranslate` : réponse tardive d'une ancienne demande | Identifiant `reqId` par demande ; `complete(reqId, value)` ignore toute réponse dont l'id ne correspond plus. `TranslateProxyActivity` transmet le `reqId`. |
| P1 | `/health` annonce AICore/root codés en dur | `aicore` = présence réelle du package `com.google.android.aicore`, `root` = présence réelle d'un binaire `su`. |
| P1 | En-tête interrompu par fin de flux sans 431 | `readHeaders` distingue connexion vide (`null`) et en-tête partiel (`ProtocolError(431)`) ; un en-tête > 16 Kio renvoie bien `HTTP/1.1 431` (testé). |
| P1 | Thread de déploiement indépendant du cycle de vie | `backendThread` suivi et dédupliqué (`synchronized`), vérification `running` avant copie/relance ; l'arrêt du service empêche le lancement. |
| P1 | Validation de destination WebView | URL de l'écran de secours limitée à `http(s)` loopback/réseau privé (10.x, 192.168.x, 172.16-31.x), sans userinfo ; `shouldOverrideUrlLoading` bloque toute navigation hors de l'origine du backend. |
| P2 | Journal backend écrasé au redémarrage | `$R/backend.log` ouvert en ajout (`>>`) avec séparateur daté à chaque redéploiement. |
| P2 | Preuves moteur dans `/qwen/status` | Le statut expose désormais `stats=<nativeMoeStats()>` après préparation (contexte, fenêtre MoE, slots, octets). |

## Preuves matérielles complémentaires (CPH2747, APK testé)

- Qwen4 : `prêt (port 8080) — NPU_HEXAGON (Hexagon NPU v81)`.
- Inférence complète : « capitale de la France ? » → **Paris**, 2 tokens générés / 34 prompt tokens, **3,49 s** (streaming direct).
- Débit mesuré (même méthode, 27/12) : prefill **25–33 tok/s**, décodage **11–13 tok/s** en prose soutenue, jusqu'à **21 tok/s** sur liste courte ; TTFT ~1,2–1,6 s.
- Mémoire après chargement (app au repos) : `TOTAL PSS 286 559 Ko` (~280 Mio), `TOTAL RSS 251 524 Ko`, `TOTAL SWAP PSS 140 977 Ko`.
- Couches : la trace native de préparation indique `chunk-paging: on layers=40 width=…` et le GGUF chargé expose `40 layers / 256 experts / 8 utilisés` (manifeste) ; la génération complète (Paris, paragraphes, liste, vision) s'exécute sur le backend HTP v81.
- `/health` pont : `{"ok":true,"service":"hexora-bridge","aicore":true,"root":true}` (valeurs désormais calculées).
- En-tête > 16 Kio : **HTTP 431** confirmé.
- Persistance après redémarrage : note conservée, `data/notes.json` et `sessions.json` intactes.
- Vision : image 64×64 rouge → **« rouge »** en 4,0 s (test précédent, mmproj Q8).

## Non couvert / reste ouvert

- Validation de **précision contre un oracle** (comparaison déterministe) non réalisée : le chemin `temperature: 0` du fork local API bloque le worker ; il faudrait un oracle CPU/reference hors app.
- Trace par couche 0..39 pendant un prefill/décodage donné (instrumentation native supplémentaire) non ajoutée : le wrapper ne reçoit que la progression des jetons.
- Mesure PSS **pendant** l'inférence et pics mémoire/température sur cycles longs non instrumentés ici.
- `rootWrite` non atomique ; backend Node toujours root (architecture) ; découpage de `BridgeService` non fait.
