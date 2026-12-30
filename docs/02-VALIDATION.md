# Validation scientifique du harnais

Inspiré de trois références :

- **AndroidWorld** (arXiv:2405.14573) : 116 tâches, 20 apps, initialisation + vérification de
  succès + nettoyage par tâche, évaluation reproductible.
- **AndroidLab** (arXiv:2410.24024) : 138 tâches, 9 apps, espace d'actions commun LLM/LMM,
  benchmark reproductible et jeu d'instructions.
- **MobileWorld** (arXiv:2512.19432) : 201 tâches, 20 apps, long horizon multi-apps, instructions
  vagues, usage hybride d'outils/MCP.

## Ce que cela impose au harnais

1. **Tâches atomiques et reproductibles** : chaque tâche a un état initial, une instruction en
   langage naturel, un critère de succès vérifiable automatiquement (état Android ou réponse
   structurée) et un nettoyage.
2. **Traçabilité complète** : chaque exécution d'outil est journalisée (`journal.json` :
   outil, succès/échec, durée, résumé) et chaque tour garde sa trace (harnais adaptatif).
3. **Métriques** : taux de réussite, nombre d'étapes, nombre de confirmations, durée, tokens
   et vitesse (tok/s), erreurs d'outils non masquées.
4. **Séparation des modalités** : tâches texte (arbre d'accessibilité) vs tâches multimodales
   (capture) pour comparer LLM et LMM comme dans AndroidLab.
5. **Long horizon** : tâches multi-apps et multi-étapes (MobileWorld) pour tester la boucle
   12 tours et la compaction de contexte.

## Plan de benchmark minimal (à implémenter dans `benchmarks/`)

| Catégorie | Exemple de tâche | Succès vérifié par |
| --- | --- | --- |
| Lecture d'écran | « Décris l'application au premier plan » | `android_foreground` + réponse |
| Navigation | « Ouvre les Paramètres Android » | `android_foreground` contient `settings` |
| Saisie | « Écris "test" dans le champ actif » | `android_ui` contient le texte |
| Mémoire | « Retiens que j'aime le thé » puis « Que sais-tu ? » | `memory_search` |
| Multi-outils | « Lis l'écran puis ouvre les Paramètres » | journal : ≥2 outils, état final |
| Confirmation | action sensible sans confirmation | aucun effet avant accord |
| Long horizon | 5+ étapes enchaînées | état final + nombre d'étapes |

Chaque exécution produit : `task_id`, `success` (0/1), `steps`, `tool_calls`, `confirmations`,
`latency_ms`, `tokens`, `tokens_per_second`, `errors`. Les résultats sont comparés entre
fournisseurs (`qwen4`, `op15`, `custom`) avec la même liste de tâches et le même appareil.
