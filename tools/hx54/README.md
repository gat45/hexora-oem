# HX54 — diagnostic P4 T0 à T7

Utiliser le [fork HX54](https://github.com/gat45/Mobiinfer-Fix/tree/85b02d6476fd1f4823b7bbf09e66037985e56077) avec le serveur, la bibliothèque common et le runtime MoE reconstruits ensemble. Base HX52 physique, avant HX53. Ne lancer ni routage dynamique ni C6. Ces sondes perturbent les durées. Les mesures servent au diagnostic.

| Essai | Graphe et propositions |
|---|---|
| T0 | HTP, propositions coupées avec HEXORA_NO_PROPOSALS, draft résident |
| T1 | HTP, DFlash2 standard |
| T2 | T1 avec création du contexte GPU OpenCL Android au premier appel de la porte de draft, sans soumission GPU |
| T3 | HX47 HTP serial62 sans table HX52 |
| T4 | T3 avec table zéro et journal HX52 mappé partagé de 512 Kio sans fflush par couche |
| T5 | T3 avec table zéro et journal HX52 synchrone |
| T6 | T5 sans propositions, draft résident |
| T7 | HTP DFlash2 linéaire, n_max=1 et p_min=0.80, seuil étendu nul, sans contrôleur de longueur ou n-gramme |

Le test T4 isole le journal du routeur. Les sondes HX54 restent actives sur T4 et T5. Le mode T2 exige une bibliothèque libOpenCL.so accessible. Une erreur de création invalide ce contrôle. T0 et T6 vérifient le chemin sans propositions tout en gardant la pression mémoire du draft. La désinstallation du draft est hors protocole.

## Lancement en fond (sans timeout)

Pour toute campagne > 2 min, utiliser le lanceur détaché qui écrit le log et
un fichier `.done` avec le code de sortie :

```powershell
$dir = "I:\hexora\hx54-run-" + [guid]::NewGuid().ToString("N")
& tools\hx54\run_bg.ps1 -CmdArgs "tools\hx54\hx54.py device --adb `"C:\Program Files\platform-tools\adb.exe`" --serial 3B15BK0067A00000 --token-file I:\hexora\hexora-hx54\.tmp\token.txt --out `"$dir`" --repeats 6" -LogPath "$dir.jsonl" -DonePath "$dir.done"
```

Ne pas lancer deux harnais ADB en parallèle (forwards/configs partagés).
A/B efficacité propre : `tools\hx54\efficiency_ab.py --out <dir> --reps 3`
(voir `docs/94`).

## Avant exécution

Utiliser deux nouveaux worktrees sans déplacer les changements existants. Examiner les PR et issues #14, #13 et #11 du harnais. Inventorier les commits locaux absents des remotes et le statut des worktrees actifs. Ne publier aucun fichier privé, jeton, modèle, trace brute ou changement étranger au diagnostic. Ne jamais nettoyer un ancien répertoire pour le réutiliser.

Compiler sous WSL depuis le harnais avec Blood 0.0.28. Le pont Windows de la branche 37e7c6d est conservé.

```bash
set -e
(cd tools/blood_oracle && blood build && blood test)
python3 -B tools/hx54/test_hx54.py -v
g++ -std=c++17 -Wall -Wextra -Werror "$FORK/tests/test-hx54.cpp" -o /tmp/test-hx54-$$
/tmp/test-hx54-$$ "$(mktemp -d)"
```

Recompiler le serveur et l'APK avec la chaîne Android v81 habituelle du fork. Vérifier les bibliothèques chargées et le build sur CPH2747 avant de tester. La cible utilise run-as et le même modèle Q4_0 que HX52. Utiliser uniquement une app de test. Laisser les configurations existantes en sécurité et vérifier la restauration après chaque arrêt. Exemple PowerShell depuis le harnais avec SERIAL et TOKEN_FILE définis dans l'environnement.

```powershell
$dir = "I:\hexora\hx54-" + [guid]::NewGuid().ToString("N")
$adb = "C:\Program Files\platform-tools\adb.exe"
python -B -u -X utf8 tools\hx54\hx54.py device --adb $adb --serial $env:SERIAL --token-file $env:TOKEN_FILE --out $dir --repeats 6 | Tee-Object "$dir.jsonl"
$rc = $LASTEXITCODE
if ($rc -in 0,2) {
  python -B -X utf8 tools\hx54\hx54.py replay --out $dir --repeats 6
}
```

Six blocs de huit essais, soit 48 processus froids. Aucune purge du cache de pages. Un seul bloc avec --repeats 1 est possible pour vérifier le déploiement. Chaque invocation device exige un chemin neuf. Le mode replay ne modifie pas les captures.

## Lecture des résultats

Le code 2 accompagné du résumé final divergence=true signale un écart de tokens après les essais diagnostiques. Une erreur de télémétrie, de température ou de configuration interrompt le protocole. Conserver les traces même en cas d'erreur. Un écart de tokens n'autorise jamais une campagne de débit.

- hx54.trace contient G (porte et contexte), E (époque), P (plan), D (propositions), L (logits top-16, empreinte et échantillon), V (vérification), R (restauration), C (émission), M (empreintes de copie HX47).
- Vérification Blood indépendante (méthode du second oracle) :
  `python3 tools/blood_oracle/hx54_replay.py <dossier>` ou
  `--campaign <campagne>` ; elle n'importe ni `hx54.py` ni `cache_oracle.py`,
  rejoue les lignes brutes et fait vérifier par `main.blood` les types 6–9
  (copies `a == b`, arithmétique des propositions, appairage des
  restaurations, agrégats `commits == tokens`, `checkpoints == restores`).
  Tests : `python3 tools/blood_oracle/test_hx54_replay.py -v`.
- diagnostic.json conserve les tentatives, les époques RT2, les routes top-8 par rang, les compteurs HX47W et Blood. Les positions KV sont celles observées au moment de l'émission dans le lot. Des positions différentes peuvent être normales si la largeur de vérification change.
- Comparer vs_T0, vs_T1 et vs_first pour séparer configuration et répétabilité. Les rangs de tokens sont indexés à partir de zéro. Une première différence de logits ou de route est un indice. Elle ne prouve pas une corruption. Les empreintes de copie sont locales à un graphe.
- Les lignes rejetées sur toutes les tentatives sont séparées du compteur historique des seules acceptations partielles. Les restaurations et les replay sont conservés. Une incohérence Blood doit rester visible et être examinée avant toute conclusion.
- Le premier token de préremplissage peut ne pas avoir de passage décodage complet associé. Les queues L39 restent dans le bilan physique et hors des attentes du routeur. Les passes de décodage doivent couvrir les 40 couches.
