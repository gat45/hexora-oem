# Réponse à l'audit croisé (base 7dd02b3) — 27/12/2026

Source : `Hexora-OEM-audit-croise-7dd02b3 (1).md` (revue lecture seule de 7dd02b3).
Les correctifs ont été appliqués sur la version courante (moteur Qwen4 embarqué + jeton + correctifs
précédents), testés sur CPH2747. Les fichiers d'audit restent intacts, non suivis par Git.

## Corrigé dans le code

| Priorité audit | Écart | Correction |
| --- | --- | --- |
| P0 | `started` pouvait rester vrai après erreur ; arrêt pendant le délai initial suivi d'un chargement tardif | `ensureStarted` vérifie l'annulation après le délai ; `failStart` remet `started=false` (génération courante) ; `load` vérifie `cancelled(gen)` avant/après chaque étape (init, load, mmproj, prepare, API, contrôle) ; `stop()` sérialisé sur le même exécuteur et n'écrase pas l'état d'un nouveau démarrage. Test réel : start puis stop pendant le délai → état `arrêté`, aucun ancien moteur prêt. |
| P0 | Libération native absente après échec / arrêt | `try/finally` dans `load()` : si `load`, `prepare`, l'API ou la génération de contrôle échoue, ou si arrêt demandé, `stopLocalApiNative()`, `unload()` et `shutdown()` sont appelés et `engine=null`. Test réel : après échec de contrôle, le port 8080 n'est plus en écoute (`ss` aucun listener) et l'état n'est plus « prêt ». |
| P0 | Backend arrêté et dossiers effacés avant validation | Déjà corrigé : copie dans `$R/.stage`, validation, puis seul `pkill`/bascule ; `DATA_DIR` jamais supprimé. Revérifié : note créée avant redémarrage retrouvée après arrêt forcé/relance, `notes.json`/`sessions.json` conservés, aucun `stage-*` résiduel. |
| P0 | Demande vide → `{}` ; `enable` de boost/overlay valait `true` par défaut | Tout POST/PUT/PATCH sans corps → **HTTP 400** ; `enable` doit être explicitement présent (booléen ou `"true"`/`"false"`), sinon **HTTP 400** ; paramètres requis stricts (`cmd`, `path`, `package`, `key`, `text`, `imageBase64`, `prompt`) sinon 400. Test réel : corps vide → 400, `{"enable"}` absent → 400 pour overlay et boost. |
| P1 | `/health` annonçait root/AICore en dur ; erreurs métier en HTTP 200 | `/health` renvoie des faits calculés : `aicorePackage=true`, `aicoreAvailable=unknown` (présence ≠ disponibilité), `rootBinary=true`, `rootAuthorized=true` (sonde `su -c id -u`). Les erreurs de protocole/paramètres sont en 400/413/431 ; les échecs d'action sont libellés explicitement (`échec`, `non confirmé`, `non extrait`). |
| P1 | Pas d'observation structurée / action ciblée / contrôle après action | Ajout de `/ui/observe` (focus fenêtre + arbre uiautomator JSON : text, desc, id, classe, bounds, clickable, enabled) et `/ui/act` : `tap` (x/y), `tap_text`/`tap_desc`/`tap_id` (cible résolue par bounds), `text`, `key`. Garde `expectPackage` (refus si le paquet attendu n'a pas le focus), action exécutée **une seule fois**, puis nouvelle observation (`beforeFocus`/`afterFocus`, `afterNodes`). Tests réels : focus Settings refusé pour un autre paquet ; `tap_text "Rechercher"` exécuté (cible centre 699,605) ; `text "batterie"` et `tap_text`/`text` sur l'app exécutés ; `key HOME` exécuté et focus changé. |
| P1 | Lancement app / notification / overlay / boost annoncés réussis dès la demande | `oemOpenApp` vérifie le focus réel après lancement (`Application lancee et observee...` sinon `non confirme`) ; `oemNotify` vérifie `activeNotifications` (sinon `demande, presence non confirmee`) ; `oemOverlay` suit `OverlayService.active` (démarré/arrêté observé sinon `non confirme`) ; `oemBoost` distingue échec de commande et succès non relu (`Effet non relu par PowerManager`). |
| P1 | Contrôle thermique consultatif / budget non mesuré | `/qwen/status` expose désormais l'état vérifié : `api_port`, `api_port_natif`, `api_bind`, `api_cle_interne` (booléen, sans secret), `low_vmem`, compteurs MoE natifs, et **refuse « prêt »** si `/v1/status` n'est pas prêt. Une génération de contrôle SSE (1 jeton) est exécutée après démarrage ; le statut reste `vérification...` pendant celle-ci. |
| P1 | Préremplissage / premier jeton / décodage amalgamés | Ajout de `/qwen/complete` : renvoie `text`, `finish_reason`, `prompt_tokens`, `completion_tokens`, `ttft_ms`, `decode_ms`, `total_ms`, `prefill_tps`, `decode_tps`. Test réel : « capitale de la France ? » → `Paris`, 34 tokens prompt, 2 générés, TTFT 1192 ms, total 1627 ms, prefill 28,52 tok/s ; après redémarrage app : TTFT 1281 ms, total 1728 ms, prefill 26,54 tok/s. (Test prose antérieur : décodage ~11,3 tok/s.) |
| P2 | Pas de routes d'annulation voix | Ajout `/oem/speak/stop` (`tts.stop()`) et `/oem/listen/cancel` (annule le `SpeechRecognizer` actif, réveille l'attente, libère l'état). Une écoute concurrente est refusée explicitement. |
| P2 | Statut AI Unit déduisait le traducteur du paquet AI Unit ; panneau = traduction | `aiunitStatus` vérifie séparément `com.oplus.aiunit`, `com.coloros.translate` et le résolveur `ACTION_PROCESS_TEXT` ; indique explicitement `Extraction du texte traduit: non implementee`. `TranslateProxyActivity` ne renvoie plus l'ouverture du panneau comme une traduction : message « Panneau ... ouvert ... Traduction non extraite par le pont ». |

## Identité du modèle et experts (section 4/5 de l'audit)

`QwenEngineHost.validateModel()` contrôle désormais avant chargement :
- GGUF : magie, version, nombre de tenseurs, métadonnées lues dans l'en-tête ;
- experts : 40 fichiers `layer_000.bin`…`layer_039.bin` présents et non vides, `manifest.json` valide,
  40 couches × 3 familles (120 entrées), `arch=qwen4exp`, `expert_count=256`, `expert_used_count=8`.

Relevé réel via `/qwen/status` :
```
modele=qwen4-les-hexagon.gguf taille=13408242336 gguf=v3 tensors=902 kv=62
  arch=qwen4exp nom=Qwen4 35B A3B block_count=40 context_length=1048576 embedding_length=2048
  expert_count=256 expert_used_count=8 quant_version=2 file_type=15
experts=arch:qwen4exp layers=40 tensors=120 experts:256 top:8 fichiers:ok
```
(Rappel : `context_length` d'entraînement 1 048 576 ; le contexte utilisé par l'app reste 16 384.)

## Méthodes natives auparavant sans appel (section 3)

Toutes les déclarations de `LlamaEngine.kt` ont maintenant un site d'appel :
`nativeIsLowVmem` (`low_vmem`), `localApiPortNative` / `localApiBindHostNative` /
`localApiInternalTokenNative` (cohérence port/hôte + booléen clé interne, jamais le secret),
`nativeCancelGeneration` via `POST /qwen/cancel`. La génération de contrôle appelle l'API locale.

## Points restant ouverts (honnêteté)

- **Rechargement dans le même processus après arrêt** : après un `/qwen/stop` puis `/qwen/start`,
  la bibliothèque native échoue parfois (`MoE runtime: worker failed: ... MoE expert id is out of range`)
  pendant la génération de contrôle. Le correctif ne masque pas l'échec : le statut passe en
  `échec génération de contrôle`, le port est fermé et le natif est libéré. Un `force-stop` + relance
  de l'app recharge le moteur de façon fiable (vérifié : prêt + Paris). `nativeCancelGeneration()`
  appelé avant `unload()` aggravait ce rechargement ; il est donc exposé via `/qwen/cancel` mais pas
  utilisé dans le nettoyage d'arrêt. Une correction définitive demande le code natif MobiInfer.
- **Arrêt pendant `init/load/prepare`** : l'état revient à `arrêté` et aucun nouveau moteur n'est
  annoncé prêt ; le rechargement même processus reste soumis à la limitation native ci-dessus.
- **`/oem/notify`** : la notification est postée mais `activeNotifications` ne l'a pas confirmée lors
  du test ; la réponse le dit explicitement (`presence non confirmee`).
- **Effet réel du boost** : non relu par PowerManager ; seule la sortie de commande est contrôlée.
- **Traduction OEM** : le panneau ColorOS s'ouvre, le texte traduit n'est pas extrait.
- **Décisions/confirmations/reprise de tâche** : la confirmation MCP existe côté backend, mais il
  n'y a pas encore de journal d'approbations/reprise consultable via le pont.
- **Gestionnaire de téléchargement persistant Android** (reprise, verrou, notification) : non ajouté
  au pont ; le backend garde ses jobs de téléchargement.
- **Trace par couche 0..39 par phase, oracle de précision déterministe, PSS/température pendant
  l'inférence, cycles longs** : non instrumentés dans le wrapper ; les compteurs MoE natifs sont
  exposés dans `/qwen/status` (`pressure_tier=3`, `pool_bytes=0`, `streamer_*` à 0 au repos).
- Sections 7/8 (FastRPC/DSP, attendants, experts, gains) : aucun chiffre de débit/énergie n'est
  revendiqué à partir des journaux ; le correctif DMA/attente demanderait le code natif.

## État final vérifié (CPH2747)

- APK : `I:\hexora\clone-compare\hexora-harness.apk`
- SHA-256 : `7658C165C442E0663CED0E7B1BBC7FEBDB16D8C3DDEB5F49400F8FE4EA32907E`
- Backend `/api/health` 200, pont `/health` 200 (`rootAuthorized=true`).
- Moteur : `prêt (port 8080, génération de contrôle OK)`, `NPU_HEXAGON (Hexagon NPU v81)`,
  complétion Paris OK.
- Persistance : note créée → `force-stop`/relance → note retrouvée.
