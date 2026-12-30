# CPH2747 — diagnostic HTP chaud

Utiliser une APK debug com.hexora.harness recompilée avec le moteur https://github.com/gat45/Mobiinfer-Fix/commit/b8e5bd2f2455f81be08954a0f1ffbca117859292 (HX47 et OpenCL activés au build). Utiliser ce même worktree pour --fork. Le script ne déploie rien. Python 3.10+, adb, run-as. Aucune autre requête pendant l’essai.

```powershell
python tools/htp_warm10/test_warm10.py
python tools/htp_warm10/warm10.py --fork I:\hexora\Mobiinfer-Fix --token-file E:\temp\opencode\token.txt --out "I:\hexora\mesures\warm10-$(Get-Date -Format yyyyMMdd-HHmmss)" --repeat 6
```

336 requêtes dont 60 oracles. Par répétition, dix processus témoins, une série chaude de trois contrôles identiques puis dix prompts en ordre tournant, même matrice avec profilage, puis dix oracles Q8. Le premier prompt fait partie des dix. Le processus froid peut bénéficier du cache Linux. L’activation de GGML_HEXAGON_PROFILE demande le profilage DSP sans prouver son émission. Les sommes pread_ns incluent des lectures concurrentes et ne mesurent pas les octets UFS. Comparer les temps d’installation wall_ns et les compteurs DFlash2 dans metrics.json. Les durées de profilage et oracle sont exclues des gains.

Code 2 si parité interne inexacte. Une capture incomplète ou un changement de tokens invalide la comparaison. Conserver les résultats localement. Les fichiers de configuration sont renommés puis rétablis dans finally. Si coupure USB, vérifier les originaux .hx47-<uid> avant toute reprise. Le processus est arrêté à la sortie.