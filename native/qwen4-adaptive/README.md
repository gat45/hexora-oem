# Qwen4 Q4_0 · DFlash2 adaptatif expérimental

Supplément du fork externe OEM avec HXNS, après les overlays du dossier qwen4-r4. Référence common de MobiInfer e41bd9d29c2ca7c80d7116e5eefb6cadcc7297d6. Dans une copie neuve du fork, depuis ce dossier sous PowerShell avec FORK défini et Git, Python et un C++17 disponibles, exécuter les contrôles suivants.

~~~powershell
python test_adaptive.py $env:FORK
if ($LASTEXITCODE) { throw "test échoué" }
git -C $env:FORK apply --check "$PWD/adaptive.patch"
if ($LASTEXITCODE) { throw "base incompatible" }
git -C $env:FORK apply "$PWD/adaptive.patch"
~~~

Reconstruire tout le moteur hôte, y compris common, serveur et JNI, dans une nouvelle arborescence. La structure common_params_speculative_draft change. Reconstruire également le skeleton v81 avec l’overlay HXNS compatible pour l’oracle. Le test hôte compile le contrôleur et les planificateurs natifs, pas le moteur Android complet.

## Politique

HEXORA_DFLASH_ADAPTIVE=1 active le mode sur Q4_0 DFlash2 mono-séquence adaptatif. Enlever les surcharges explicites de p_min et n_max (configuration, propriétés et environnement) dans le profil expérimental. Vérifier HXDF active=1. Les chemins A4, DSpark, DDTree et adaptive_len sont exclus. Les propositions n-gram ne participent pas aux statistiques. Aucune modification du sampler cible ou du top-8.

Par requête, démarrage à 0,65 et plafond 5. Après quatre lots, le rapport des sommes acceptés/vérifiés fait descendre le seuil d’un cran à partir de 70 %, ou monter d’un cran à 45 % et moins. Les couples expérimentaux plancher de confiance / plafond de propositions sont 0,50/6, 0,65/5 et 0,80/3. Le seuil natif peut être plus restrictif. Le contrôleur ne dépasse jamais les limites du plan natif. Avec io=1, MobiInfer garde seul la décision de profondeur, y compris zéro. Sans lui le plafond est appliqué après les limites de fenêtre, en respectant n_min dans la limite du plan disponible. Ce sont des hypothèses à mesurer.

## P1 et P2

Mêmes binaires et conditions thermiques. En control, alterner A (défaut natif), B (adaptatif) puis comparer B au témoin fixe à 0,65, adaptation désactivée. Trois cycles ABBA par comparaison, PID neuf par paire P1/P2, conserver les échecs. Vérifier dans une passe de diagnostic HEXORA_DFLASH_TRACE=1 les lignes HXDF plan et HXDF verify. Éteindre la trace et les sondes d’oracle pour la vitesse. Activer HEXORA_DFLASH_CLOCK=1 dans chaque processus avant chargement.

Après READY, pont local de test sur 127.0.0.1:8790 et HEXORA_BRIDGE_TOKEN fourni par l’environnement local, enregistrer uniquement les lignes de la paire du même PID dans un nouveau journal. Exclure le warmup. Aucun autre client simultané. Le premier appel ci-dessous envoie les deux prompts historiques. Le second lit seulement les résultats.

~~~powershell
python p1p2.py essai-001
python p1p2.py essai-001 --log essai-001.log
~~~

Le débit natif mesure N−1 intervalles entre le premier ID et la dernière frontière de validation, pauses internes comprises. Plusieurs IDs vérifiés ensemble ont une seule date. Un désaccord avec completion_tokens invalide la paire. La correspondance avec le PID et les limites de la paire reste à contrôler lors de la collecte. Ne pas mélanger le débit avec les événements SSE ni le temps mural HTTP.

## Précision

Séparer le profilage de l’oracle. Suivre le README qwen4-r4 pour HXNS sans split sur les préfixes identiques de P1/P2, couches 0..39, rows 1/2, IDs, poids, slots et logits. La sonde de rejeu direct ne fait pas tourner la boucle spéculative du serveur. Contrôler aussi dans le serveur les décisions de vérification, les largeurs réellement utilisées et la distribution du sampling cible. Un passage simulé ou un rejeu seul ne valide pas cette politique. Ne pas promouvoir de réglage avant les contrôles appareil.
