# HX47 Q8 × STAGES sur CPH2747

Utiliser un worktree de https://github.com/gat45/Mobiinfer-Fix/commit/b0272e5a1dd82d0ce08be70c81c645f8dd4df896 et une APK de débogage com.hexora.harness construite avec ce moteur HX47 et OpenCL. Le script ne compile ni ne remplace l’APK. Vérifier le binaire chargé et la variante HTP v81 séparément. Python 3, adb dans PATH, service :qwen configuré, modèle installé, run-as disponible. Arrêter les autres campagnes avant le test.

Depuis le harnais sous PowerShell, adapter les chemins au worktree actif.

```powershell
python tools/hx47_q8/test_q8.py I:\hexora\Mobiinfer-Fix
python tools/hx47_q8/run_hx47_q8_matrix.py --fork I:\hexora\Mobiinfer-Fix --token-file E:\temp\opencode\token.txt --out "I:\hexora\mesures\q8-$(Get-Date -Format yyyyMMdd-HHmmss)"
```

Le témoin HTP précède quatre processus oracle avec Q8 et STAGES croisés. --repeat 6 répète la matrice dans le même ordre. Utiliser --serial pour un autre numéro de série du même modèle. Les chemins de sortie doivent être nouveaux. Ne pas publier les captures privées.

Pour chaque essai vérifier response.json, runtime.log, top8.txt et report.json. matrix.json compare les identifiants réels. Code 2 si différence ou rapport invalide. Les durées incluent l’instrumentation. HX47P mesure les fenêtres et événements OpenCL, GGML_HEXAGON_PROFILE=1 demande le profil DSP sans garantir son émission. La sonde SiLU peut changer la fusion. L’oracle conserve les sorties HTP.

Les fichiers runtime.json et debug_env.properties sont temporairement renommés sur place puis restaurés même sur exception Python. Après perte USB ou arrêt brutal, interrompre les essais et vérifier les originaux suffixés .hx47-<uid> avant toute reprise. L’UID figure dans config.txt. Les anciens journaux logcat sont conservés. L’application termine arrêtée.
