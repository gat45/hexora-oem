# Hexora OEM et OpenCode

Préserver sauvegardes, modèles, mémoires et branches historiques. Utiliser un worktree dédié. Examiner les changements locaux et les PR liées. Aucune fusion automatique. Conserver les captures brutes hors Git et sans données privées.

Pour HX47 charger hexora-hexagon, hexora-opencl-optimize, hexora-general-debug et hexora-test-ci. Les guides MNN sont des références méthodologiques. Utiliser le build GGML du fork. Aucun déploiement automatique de bibliothèques MNN.

Sur CPH2747 confirmer le binaire chargé et le chemin v81. Avec DFlash2 actif et sans mix CPU, utiliser HEXORA_OPENCL=1, HEXORA_HX45=serial62, HEXORA_HX47_BENCH=oracle, HEXORA_HX47_STAGES=1. Relancer le processus pour HEXORA_HX47_Q8=0 puis 1. Capturer une vraie génération avec un chemin HEXORA_HX47_TOP8 absolu inédit par essai. Depuis Mobiinfer-Fix lancer python3 tools/hx47_swiglu40.py capture.txt. Refaire sans sondes avant toute conclusion sur la fusion. Comparer les tokens validés après rollback. Garder HTP en production si divergence.

Séparer résultats hôte, simulateur et appareil. Rapporter SHA, erreurs, couverture, mesures et limites. Pour le débit désactiver les sondes et le profilage. Respecter les règles de contribution et de signature du dépôt cible.

Sources adaptées
- https://github.com/IPADS-SAI/Mobiinfer-Android/blob/0cd6f2af26de850d6b9c07417cba986328381497/AGENTS.md
- https://github.com/IPADS-SAI/Mobiinfer-Android/blob/0cd6f2af26de850d6b9c07417cba986328381497/Android-App/AGENTS.md
- https://github.com/IPADS-SAI/Mobiinfer-HarmonyOS/blob/7792c871933ab7b91e5597701344530678d8bdc1/AGENTS.md
