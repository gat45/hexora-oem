# Qwen4 Q4_0 · LoRA de sortie R4 dans :qwen

Intégration source expérimentale sur hexora-oem 60e1a8c. Désactivée par défaut. Ne pas publier de poids ou de traces dans Git. Aucun remplacement du modèle, aucune fusion avec un adaptateur existant. Les acquis d’un éventuel parent ne sont pas inclus.

## Construction

Le fork natif est externe. Conserver intact le patch UTF-16 hexora-mobiinfer-hx40-hx41-perf.patch. Appliquer le supplément r4.patch dans une nouvelle copie de travail du fork intégrant déjà les modifications OEM. Vérifier les contextes avant compilation. Depuis la racine OEM, avec FORK et HEXORA pointant sur les deux arbres de travail appropriés, exécuter les contrôles suivants.

~~~sh
python3 native/qwen4-r4/test_r4.py
git -C "$FORK" apply --check "$PWD/native/qwen4-r4/r4.patch"
git -C "$FORK" apply "$PWD/native/qwen4-r4/r4.patch"
~~~

Reconstruire libmobiinfer.so et ses dépendances avec le build Android arm64 du fork, puis le harnais avec ces bibliothèques. Le binaire antérieur ne renvoie pas l’accusé R4 et le démarrage avec candidat sera refusé. Ne jamais ignorer ce refus. L’intégration n’utilise pas setResidualProjectionNative, qui cible une autre projection. Elle configure common_params.lora_adapters avant chaque tentative de chargement serveur. Le contrôle compare le contexte destinataire de llama_set_adapters_lora au contexte cible. Le reçu est vérifié après prepare puis après la génération de contrôle. Aucun nouveau callback de calcul dans HX40. La garde !has_loras dans llama-graph.cpp peut rendre HX45/HX47 inéligibles, même pour la seule sortie. Ne pas supprimer cette garde sans audit du moteur.

## Campagne avant tout essai de l’APK

Utiliser le [profiler Hexora figé](https://github.com/gat45/hexora/tree/1c031d702c1883603ab59df52be117474e299a26/runtime/qwen4_lora) et compiler hx-r4 avec les en-têtes et bibliothèques correspondant au fork. Le script vérifie les empreintes des trois sources et consigne celle du binaire via campaign.py. Python 3 et NumPy sur l’appareil avec accès autorisé au pack et aux bibliothèques. Garder le pack immuable. Ne pas faire tourner deux moteurs en parallèle. Prendre un répertoire privé inexistant, des tokens de référence et le nombre de slots validé pour le téléphone.

~~~sh
python3 native/qwen4-r4/profile.py "$HEXORA" "$PROBE" "$PACK" "$R4" "$TOKENS" "$NEW_OUT" "$SLOTS"
~~~

Six processus séparés, largeurs 1 et 2, référence, candidat, restauration. Comparaison exacte des sorties FFN des 40 couches et HC sur préfixe imposé, contrôle des logits contre le delta attendu, du top-1 et de la KL, mesure du débit instrumenté et du pic RSS. Le rapport profile-r4.json n’est créé que si tous les contrôles passent. Les traces restent privées. Tester aussi des dialogues libres, les outils, les acquis et des corrections inédites. Ce profilage ne mesure pas directement le débit de l’APK. Un résultat favorable ne déclenche aucune activation.

## Sélection réservée au test local

Sur une installation d’essai, processus :qwen arrêté, utiliser le sous-dossier qwen-r4 de Context.noBackupFilesDir. Le candidat doit être un fichier neuf nommé avec son SHA-256 minuscule suivi de .gguf. Le fichier neuf active.sha256 contient uniquement ces 64 caractères et éventuellement une fin de ligne. Aucun endpoint distant. N’écraser aucun fichier existant. Pour revenir à la référence, sortir le sélecteur du dossier actif en le conservant sous un nom inédit, puis repartir dans un nouveau processus. Ne pas changer les fichiers en cours de session.

Le format accepté est le GGUF FP32 canonique de q4.export, cible output.weight, rang et alpha 4, échelle native 1. L’empreinte du tronc et des 40 fichiers est recalculée par lecture séquentielle hors génération. Cette lecture d’environ 31,53 Go peut allonger le démarrage et modifier le cache UFS. Surveiller les délais du superviseur avant déploiement. Le moteur vérifie les dimensions finales. La télémétrie expose lora_r4_sha256 et lora_r4_confirmed. Vérifier que la confirmation reste vraie pendant les requêtes. En cas d’écart, arrêter l’essai. Un reçu de chargement ne garantit pas la qualité du texte ni l’application à chaque slot.

## Vérifications réalisées

Contrôle git apply sur les deux sources publiques IPADS-SAI/Mobiinfer-Android du 29 décembre, avec main observé à c84713d8. Tests des ajouts C++ avec serveur simulé et UBSan. Tests synthétiques du lecteur R4, de la capture, de l’oracle et du calcul des écarts. Le fork local exact, le SDK Android, le CPH2747 et ses poids réels restent nécessaires pour valider la compilation, les délais de démarrage et les performances réelles.
