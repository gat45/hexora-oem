# Qwen4 Q4_0 · LoRA de sortie R4 dans :qwen

Intégration source expérimentale sur hexora-oem 60e1a8c. Désactivée par défaut. Ne pas publier de poids ou de traces dans Git. Aucun remplacement du modèle, aucune fusion avec un adaptateur existant. Les acquis d’un éventuel parent ne sont pas inclus.

## Construction

Le fork natif est externe. Conserver intact le patch UTF-16 hexora-mobiinfer-hx40-hx41-perf.patch. Appliquer le supplément r4.patch dans une nouvelle copie de travail du fork intégrant déjà les modifications OEM. Vérifier les contextes avant compilation. Depuis la racine OEM, avec FORK et HEXORA pointant sur les deux arbres de travail appropriés, exécuter les contrôles suivants.

~~~sh
python3 native/qwen4-r4/test_r4.py
git -C "$FORK" apply --check "$PWD/native/qwen4-r4/r4.patch"
git -C "$FORK" apply "$PWD/native/qwen4-r4/r4.patch"
~~~

Reconstruire libmobiinfer.so et ses dépendances avec le build Android arm64 du fork, puis le harnais avec ces bibliothèques. Le binaire antérieur ne renvoie pas l’accusé R4 et le démarrage avec candidat sera refusé. Ne jamais ignorer ce refus. L’intégration n’utilise pas setResidualProjectionNative, qui cible une autre projection. Elle configure common_params.lora_adapters avant chaque tentative de chargement serveur. Le contrôle compare le contexte destinataire de llama_set_adapters_lora au contexte cible. Le reçu est vérifié après prepare puis après la génération de contrôle. Aucun nouveau callback de calcul dans HX40. Le supplément suivant distingue la tête seule des adaptateurs MoE.

## HX45 et HX47 avec R4 en sortie

Ne pas réutiliser l’ancienne sonde à cb_eval, même avec une entrée de cache HTP. Elle peut modifier les splits du scheduler. Le nouveau binaire probe_ns.cpp utilise les sorties publiques de llama_decode après synchronisation et ne demande aucun callback de calcul. Ne pas positionner HEXORA_TRACE_TOP8. Le supplément neutralise aussi le sélecteur natif flag40 du vieux callback. La commande Android de trace top8 historique ne constitue donc plus une preuve de couverture.

Après application du patch R4 précédent, générer le supplément depuis les sources réelles du fork qui contiennent déjà HX45 et HX47. overlay.py lit uniquement les trois fichiers C++ actifs. Il refuse les ancres absentes ou ambiguës et crée un nouveau diff, sans réécrire le patch UTF-16, les fichiers historiques ou les sauvegardes. Employer une nouvelle copie de travail et un chemin de diff inédit.

~~~sh
python3 native/qwen4-r4/overlay.py "$FORK" "$NEW_DIFF"
git -C "$FORK" apply --check "$NEW_DIFF"
git -C "$FORK" apply "$NEW_DIFF"
~~~

Compiler les deux options HEXORA_HX45 et HEXORA_HX47 du moteur. Refaire le build du moteur et de l’APK après les deux patches. En ligne de commande, depuis native/qwen4-r4, CXX désigne le compilateur Android arm64 et LIB le répertoire des bibliothèques de ce même build. Utiliser le [dépôt Hexora figé](https://github.com/gat45/hexora/tree/1c031d702c1883603ab59df52be117474e299a26/runtime/qwen4_lora) pour q4.py uniquement.

~~~sh
"$CXX" -std=c++17 -O2 -I"$FORK/include" -I"$FORK/ggml/include" probe_ns.cpp -L"$LIB" -lllama -lggml -lggml-base -o hx-r4-ns
python3 test_routes.py
PYTHONPATH="$HEXORA/runtime/qwen4_lora" python3 test_profile.py
~~~

### Chemins relus

- llama-graph.cpp amont c84713d8, lignes 1267–1296. Le produit LoRA est ajouté sur correspondance du poids. Le facteur éventuel w_s reste appliqué. La tête finale n’est pas modifiée par le supplément.
- Lignes 1973–2010. La présence globale d’adaptateurs influence aussi les décisions de split et de recouvrement en amont. L’exception est donc locale à build_moe_ffn et conserve la recherche des noms canoniques des vues .dec. Elle exige Qwen4exp, un adaptateur non conditionnel, une seule entrée output.weight, la tête non liée, A et B FP32 de rang 4, alpha 4, échelle 1 et les dimensions de la tête. Les cas mixtes gardent les restrictions existantes.
- Patch OEM décodé, lignes 3527–3538 et 3563–3582. Les gardes de format, routage, couche zéro, rang des experts, exclusivité des fenêtres et géométrie restent en place. HX45 shadow et HX47 serial62 ou mix62 se sélectionnent séparément via HEXORA_HX45. Ne pas interpréter une éligibilité comme une preuve d’exécution.
- Lignes 3432–3479. L’ancien ask=true pour ffn_moe_topk est neutralisé par la configuration du contexte. Aucun nouveau nœud, aucune barrière supplémentaire de scheduler. Le coût des copies et des journaux subsiste.
- llama-moe-slot.cpp, map_custom et map_custom_lookahead. Copie des IDs avant process et des slots après. Pour HX47, six slots HTP et deux rangs GPU, trace du rapprochement après merge. Le chemin HX45 exige le résultat de comparaison du rang 7. Les autres routes non instrumentées entraînent un refus de couverture. Les poids flottants du routeur ne sont pas des entrées du mapping. Aucun pointeur de graphe conservé pour tenter de les récupérer plus tard.

### Campagne de diagnostic

Utiliser Python 3 et NumPy sur l’appareil avec accès autorisé au pack stabilisé, aux bibliothèques et au périphérique. Les fichiers de jetons comprennent préfixe et suite de référence protégée. Ne pas exécuter deux moteurs en parallèle. Le lanceur place lui-même les variables du mode dans le processus fils. Les chemins de sortie privés doivent être neufs.

~~~sh
for mode in control shadow serial62 mix62
do
  python3 profile.py "$HEXORA" ./hx-r4-ns "$PACK" "$R4" "$TOKENS" "$RUN-$mode" "$SLOTS" "$mode" || exit 1
done
~~~

Le binaire précédent refuse la nouvelle signature --no-split-v1. Pour chaque mode, six processus distincts testent référence, candidat et retour à la référence pour une puis deux lignes. Vérifier également les logs de placement HTP du moteur et les éventuels replis. Le fichier profile-r4.json est réservé aux campagnes complètes. L’oracle exige exactement 40 couches par ligne, le même top-8 ordonné à préfixe imposé, des slots distincts par ligne, les preuves shadow ou GPU et les logits originaux après restauration. Les indices physiques ne sont pas comparés entre processus. Un même ID logique peut être hébergé dans un autre slot. Seuils exploratoires sur candidat, même top-1, KL ≤ 0,0001 et baisse de log-probabilité de la cible protégée ≤ 0,0000001. Tester séparément les acquis en dialogue libre. Les temps sont instrumentés et ne mesurent pas le débit de production. Aucune activation automatique. Contrairement à l’ancienne sonde, cette passe ne prétend pas comparer les activations FFN, le mélange HC, les poids du routeur ou le delta analytique XAB.

## Sélection réservée au test local

Sur une installation d’essai, processus :qwen arrêté, utiliser le sous-dossier qwen-r4 de Context.noBackupFilesDir. Le candidat doit être un fichier neuf nommé avec son SHA-256 minuscule suivi de .gguf. Le fichier neuf active.sha256 contient uniquement ces 64 caractères et éventuellement une fin de ligne. Aucun endpoint distant. N’écraser aucun fichier existant. Pour revenir à la référence, sortir le sélecteur du dossier actif en le conservant sous un nom inédit, puis repartir dans un nouveau processus. Ne pas changer les fichiers en cours de session.

Le format accepté est le GGUF FP32 canonique de q4.export, cible output.weight, rang et alpha 4, échelle native 1. L’empreinte du tronc et des 40 fichiers est recalculée par lecture séquentielle hors génération. Cette lecture d’environ 31,53 Go peut allonger le démarrage et modifier le cache UFS. Surveiller les délais du superviseur avant déploiement. Le moteur vérifie les dimensions finales. La télémétrie expose lora_r4_sha256 et lora_r4_confirmed. Vérifier que la confirmation reste vraie pendant les requêtes. En cas d’écart, arrêter l’essai. Un reçu de chargement ne garantit pas la qualité du texte ni l’application à chaque slot.

## Vérifications réalisées

Contrôle git apply sur les deux sources publiques IPADS-SAI/Mobiinfer-Android du 29 décembre, avec main observé à c84713d8. Tests des ajouts C++ avec serveur simulé et UBSan. Tests synthétiques du lecteur R4, de la capture, de l’oracle et du calcul des écarts. Le fork local exact, le SDK Android, le CPH2747 et ses poids réels restent nécessaires pour valider la compilation, les délais de démarrage et les performances réelles.

Supplément du 29 décembre. Compilation objet de probe_ns.cpp avec les en-têtes publics, test C++ UBSan check.cpp avec structures simulées et vrais descripteurs GGML, génération et git apply --check sur assemblage de sources publiques et extraits OEM actifs. Tests synthétiques des six combinaisons mode et largeur, 36 refus et 18 passages simulés du lanceur. Aucun résultat matériel revendiqué.

## Oracle des poids HTP sans split

Le supplément strict ci-dessous remplace la limitation précédente sur les poids. Il est réservé à un build de diagnostic mono-HTP. L’hôte et le DSP doivent être reconstruits ensemble depuis une copie isolée. L’identifiant d’interface est distinct. Ne pas installer ces binaires sur l’APK stable.

Depuis native/qwen4-r4, utiliser un dossier OUT neuf et un FORK jetable. Pour une base publique propre, la révision IPADS-SAI/Mobiinfer-Android e41bd9d29c2ca7c80d7116e5eefb6cadcc7297d6 correspond aux fichiers d’entrée du patch de 74b38da. oem_diff.py vérifie le blob, décode le patch et exclut le fichier .orig. Pour un fork déjà équipé, sauter les étapes déjà appliquées. Vérifier les contextes dans cet ordre. Chaque script produit un nouveau fichier et ne modifie pas le fork.

~~~sh
set -eu
apply_checked() {
    git -C "$FORK" apply --check "$1"
    git -C "$FORK" apply "$1"
}
python3 oem_diff.py "$OUT/oem.diff"
apply_checked "$OUT/oem.diff"
apply_checked "$PWD/r4.patch"
python3 overlay.py "$FORK" "$OUT/r4.diff"
apply_checked "$OUT/r4.diff"
python3 test_q40_defaults.py "$FORK"
python3 q40_defaults.py "$FORK" "$OUT/q40.diff"
apply_checked "$OUT/q40.diff"
python3 test_htp_weights.py "$FORK"
python3 htp_overlay.py "$FORK" "$OUT/htp.diff"
apply_checked "$OUT/htp.diff"
~~~

Utiliser des chemins absolus pour OUT et FORK. Après reconstruction de la bibliothèque hôte, du skel v81 et de la sonde, lancer le profil sur l’appareil avec les chemins locaux du même pack. La commande suivante suppose un environnement Python et NumPy capable d’exécuter la sonde Android.

~~~sh
for mode in control shadow serial62 mix62
do
    python3 profile.py "$HEXORA" ./hx-r4-ns "$PACK" "$R4" "$TOKENS" "$RUN-$mode" "$SLOTS" "$mode" --htp-weights || exit 1
done
~~~

Le mode strict active HEXORA_HTP_WEIGHTS=1 dans les seuls processus de sonde. Il refuse les callbacks concurrents et le streaming KV. Il vérifie les 8 valeurs FP32 finales au point de pondération, les identifiants ordonnés et la couverture de chaque lot synchronisé. Les valeurs sont comparées bit à bit entre largeurs et bras. Un écart peut provenir d’un arrondi et doit être examiné avant toute conclusion. Les logs contiennent les valeurs brutes. Garder ces fichiers locaux. Aucun remplacement par une référence CPU. Un calcul délégué au CPU, une adresse DSP étendue inaccessible ou une file sans espace libre empêchent la validation. Le mode historique sans option conserve son comportement avec htp_weights_verified=false.

Le supplément q40_defaults.py est indépendant de l’oracle. Il corrige la priorité du seuil à 64 slots physiques pour Q4_0 et conserve les surcharges explicites. Le journal HXQ40 distingue seuil automatique et effectif, profondeur de départ et plafond adaptatif. Les valeurs de temps du profil incluent la collecte et les écritures. Mesurer le débit de production séparément avec la même politique.

## Comparaison des quatre modes avec MobiInfer

Le témoin externe est distinct de control. compare_mobi.py lit un dossier d’exports existant. Il ne lance pas d’APK et ne transforme pas les débits SSE en temps de calcul. Le contrat complet est illustré par test_compare_mobi.py, dont les données sont artificielles.

- runs.json contient un ou plusieurs cycles MobiInfer, control, shadow, serial62, mix62 puis ordre inverse. Chaque essai utilise un processus neuf. Utiliser les identités réelles des binaires et le même pack Q4_0, la même politique, les mêmes jetons et le même contexte. Garder le LoRA désactivé pour la comparaison de débit.
- Les dossiers 0, 1, etc. contiennent tokens.npy, ids.npy, weights.npy et logits.npy de la passe oracle à préfixe imposé pour chaque bras. Les traces doivent provenir du backend HTP sans split. Un APK sans export oracle ne peut servir de référence de précision.
- Mesurer séparément les N−1 intervalles natifs de décodage hors instrumentation. Un événement SSE ne garantit pas un jeton. L’analyseur refuse les différences bit à bit, les couples incomplets, les mesures thermiques incompatibles et le même binaire utilisé comme témoin et candidat. Il ne vérifie pas indépendamment la provenance des exports. Les temps de profile.py ne conviennent pas aux mesures de production.

## HX47 expérimental · lancement anticipé mix62

Depuis ce dossier, utiliser une copie neuve du fork OEM après R4, overlay HXNS et HTP. Avant le build natif avec HX47_ENABLED, tester puis appliquer une seule fois le supplément.

~~~sh
python3 test_hx47_overlap.py "$FORK"
git -C "$FORK" apply --check "$PWD/hx47_overlap.patch"
git -C "$FORK" apply "$PWD/hx47_overlap.patch"
~~~

Le test Linux compile les deux callbacks extraits et le véritable BatchFlight avec GGML, mappage et GPU simulés. Il ne valide ni le pilote ni le plan HTP. Le patch cible le code source du fork, sans modifier le patch OEM UTF-16. Si la base OEM contient déjà les défauts Q4_0 du rapport 59, ne pas réappliquer q40_defaults.py.

Après reconstruction, définir HEXORA_HX47_PIPELINE=1 avant de lancer un **nouveau processus** mix62. Valeur par défaut 0. Ne jamais changer le mode d’un graphe vivant. En mode actif, le callback de mappage des six slots est appelé dans le kick construit à cet effet. Sur fenêtre chaude, le worker reçoit les copies privées avant le mappage. Sur fenêtre froide, le mappage reste premier. Vérifier early=1 dans les traces chaudes. Aucun split de l’évaluateur HTP.

Comparer 0 et 1 avec des sorties neuves, les mêmes jetons imposés et le même adaptateur. Pour chaque lancement, conserver la valeur du drapeau avec le rapport.

~~~sh
HEXORA_HX47_PIPELINE=1 python3 profile.py "$HEXORA" "$PROBE_NS" "$PACK" "$R4" "$TOKENS" "$NEW_OUT" "$SLOTS" mix62 --htp-weights
python3 overlap.py "$NEW_OUT/2/base.log"
~~~

Le journal doit contenir les lignes HX47 kick et joined d’un seul processus complet. Si moe_log est redirigé vers Android, fournir le journal correspondant filtré par PID. Les médianes sont par époque. wait couvre uniquement la jonction du lot. job_map et job_window mesurent les intersections de la durée du travail GPU côté hôte (lectures comprises) avec le mappage puis la fenêtre kick → join. submit_window commence avant acquire et finit après lecture bloquante. Ces intervalles ne prouvent pas la simultanéité matérielle. Un mappage externe au kick n’est pas chronométré par job_map. Contrôler séparément les logits entre les deux exécutions, les routes et les poids sur 40 couches avant toute activation par défaut.

## Issue 9 · comparaison dédiée au pipeline

Exécuter `python3 compare_mobi.py DIR --pipeline` sur des mesures déjà acquises. Cet analyseur lit les résultats sans lancer le téléphone. Garder la campagne historique à cinq modes sans cette option.

Dans runs.json, répéter un ou plusieurs cycles complets mobiinfer, mix62_off, mix62_on, mix62_on, mix62_off, mobiinfer. Un processus neuf par passe. Conserver un moteur MobiInfer indépendant et un seul build OEM. Garder les paramètres communs dans policy_sha256. Pour les deux variantes OEM ajouter les champs pipeline (entier 0 ou 1), slots (capacité HTP effective) et skel_sha256 (empreinte du skeleton v81 chargé, identique pour les deux variantes). Les deux variantes utilisent HEXORA_HX45=mix62. Seul HEXORA_HX47_PIPELINE change. Le chronomètre natif sans instrumentation et l’oracle sont deux acquisitions distinctes. Les éventuels essais R4 se font séparément.

En plus des quatre tableaux .npy du protocole de comparaison, placer dans chaque dossier OEM numéroté les journaux de référence sans LoRA base1.log et base2.log issus des deux largeurs avec --htp-weights. Inclure les lignes natives HX47 kick/joined du même processus ainsi que HXNS, HXNS_GPU, HXNS_HTP_W et HX4. Prévoir au moins deux époques par largeur pour observer la fenêtre chaude. Le script contrôle les 40 couches et confronte les IDs et poids des journaux aux tableaux. Les logits proviennent du rejeu indépendant, car profile.py efface les .z après validation. Les fichiers de MobiInfer doivent provenir du véritable moteur de référence. Aucun débit instrumenté ne remplace decode_us.

Les champs delta_pct et delta_tok_s utilisent la médiane MobiInfer. Les champs vs_off_pct et vs_off_tok_s comparent ON à OFF. Une trace de lancement anticipé prouve le chemin logiciel exécuté. La simultanéité matérielle nécessite une trace matérielle.
