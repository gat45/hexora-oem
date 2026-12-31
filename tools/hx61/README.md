# HX61 et HX62 sur Qwen4 Q4_0

Comparateur hors ligne expérimental. Aucun déploiement. Utiliser le fork
https://github.com/gat45/Mobiinfer-Fix/tree/codex/hx61-hx62-ple-universal-20261231
et conserver les captures hors Git. HX61 limite à 256 Kio les conseils
MADV_WILLNEED par petit lot asynchrone PLE. Ce plafond ne borne ni le trafic
physique ni le cache des experts. Inspiration
https://github.com/KyokoTanaami/strata-relic/blob/a385be3f/patches/PATCH_NOTES.md

Pour HX62 utiliser https://huggingface.co/KyokoTanaami/Universal-Qwen4-35B-A3B-DFlash2
avec le convertisseur du fork et un répertoire neuf par variante.

    python tools/hx62/universal.py --src HF_UNIVERSAL --target HF_QWEN4 --out NEW_STAGE1 --quantizer /absolute/llama-quantize --stage stage1 --quant Q8_0

Répéter avec stage2 et NEW_STAGE2. Conversion réelle à valider. Vérifier
manuellement le SHA256 de chaque GGUF déployé contre manifest.json et celui
de la cible inchangée. Le journal vérifie le chemin uniquement.

Dans hexora-oem, python tools/hx61/paired.py imprime les variables des cinq
bras. Chaque essai démarre un processus neuf, sans autre override, avec le
même cache experts, GPU, contexte, n_max fixe et température initiale comparable.
Contrôler le profil thermique et arrêter dès le niveau 3. Conserver la baseline
et les sauvegardes intactes. Par répétition et prompt, recueillir séparément
pour chaque bras greedy, base, bounded, stage1, stage2 les éléments suivants.

- ROOT/profile/BRAS/p4.json et ROOT/speed/BRAS/p4.json contiennent la réponse
  /completion brute avec prompt, tokens entiers, n_predict 32, seed 42,
  température zéro, cache de prompt vide et timings natifs.
- Chaque dossier contient debug_env_actual.txt (variables effectives CLE=valeur)
  et qwen.log (un seul démarrage).
- Dans profile uniquement, p4.txt (RT2/L/S), p4.hx47log (HX47W) et p4.pagerlog
  (budget) couvrent les 40 couches. Désactiver toutes les sondes pour speed.

    python tools/hx61/paired.py ROOT --prompt 4
    python tools/hx61/test_paired.py

Commencer par P4 ×4, puis P0 à P9 ×6 avec ordre alterné et dossiers séparés.
Arrêter à la première divergence. Le débit validé utilise 31 intervalles
divisés par predicted_ms en secondes. Le gain est relatif à base.
Ne publier aucune accélération sans contrôle des captures. L'oracle contrôle
les événements du cache de chaque exécution et l'identité des tokens finaux.
Il ne certifie ni les logits intermédiaires ni l'équivalence numérique GPU.
