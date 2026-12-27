# A/B « sans draft » (`HEXORA_NO_DRAFT=1`) : échec du warmup

Date : 2026-12-27. Mode stable `HEXORA_ALLOC_FNV=off`. Même prompt, 48 tokens,
température 0,6, Qwen4.

- Référence (défaut avec draft) : `ok=true`, 48 tokens, **10,57 tok/s**,
  TTFT 1510 ms, total 5961 ms.
- `files/debug_env.properties` = `HEXORA_NO_DRAFT=1` : redémarrage → statut
  `échec génération de contrôle: SocketTimeoutException: timeout` (33 s),
  `/qwen/complete` non disponible. **Ce mode n’est pas utilisable tel quel
  pour la mesure « sans MTP »** ; il faut identifier si l’échec vient de la
  désactivation du draft (chemin DFlash2/DSpark requis) ou d’une corruption au
  chargement.
- Nettoyage : fichier supprimé, `force-stop` 5 s, redémarrage →
  `prêt (port 8080, génération de contrôle OK)`.

Conclusion : la comparaison avec/sans MTP n’est pas encore obtenue ; le mode
`HEXORA_NO_DRAFT=1` est à déboguer avant toute conclusion A/B.
