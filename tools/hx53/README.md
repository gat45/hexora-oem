# HX53 — anticipation d'un expert sur la couche suivante

Recompiler le moteur Android HTP v81 et l'APK de test avec [Mobiinfer-Fix 2efb43ed](https://github.com/gat45/Mobiinfer-Fix/tree/2efb43edb69e0c20e11f8ae8865cb3a50f20fa95). Utiliser un appareil de test avec ADB, run-as, le modèle et DFlash2 déjà configurés pour le harnais HX50. Laisser les sauvegardes hors du répertoire de travail. Ne pas désinstaller l'application ni effacer ses données.

Quand la fenêtre réduite bloque le prefetch natif, HX53 peut reprendre une prédiction C1 pour la couche suivante. Un thread lit un expert dans un tampon privé de 4 Mio maximum. À la demande, le moteur vérifie l'identité du fichier, la position, la géométrie, l'époque, la couche et l'expert. Si les données sont indisponibles, il conserve la lecture normale. HEXORA_HX53 vaut zéro par défaut. C6 et HX52 restent désactivés.

## Essai P4 depuis la racine du harnais

Sous Linux avec Python 3, Blood 0.0.28 et Clang 19, fournir SERIAL et TOKEN_FILE dans l'environnement. Choisir un chemin OUT neuf hors Git. Le harnais pilote les configurations temporaires et redémarre le processus de test.

```bash
set -eo pipefail
(cd tools/blood_oracle && blood build && blood test)
python3 tools/hx53/test_hx53.py -v
OUT="$(mktemp -d)/hx53-p4"
python3 tools/hx53/hx53.py device --serial "$SERIAL" --token-file "$TOKEN_FILE" --out "$OUT" | tee "$OUT.jsonl"
python3 tools/hx53/hx53.py replay --out "$OUT"
```

Deux références C0 puis ABBA avec profiler et ABBA sans sondes, soit dix générations de 32 tokens. A utilise C1 et B ajoute HX53. Les deux demandent CRC actif et lectures fusionnées désactivées. Le redémarrage ne vide pas le cache de pages du noyau. Toute divergence des IDs avec C0 bloque la suite. P4 est obligatoire en premier. Après validation, utiliser un autre OUT et ajouter aux deux commandes les options `--prompts 4 0 1 2 3 5 6 7 8 9 --repeats 6`.

## Interprétation

- Les passes profilées confrontent les demandes aux traces sur 40 couches et à l'oracle Blood. Q indique une soumission, R une lecture terminée, D une demande, H une copie consommée et E un échec ou une annulation. Aucun H sur le prompt bloque les mesures sans sondes.
- Le seuil thermique est inférieur à 3 et la mémoire disponible doit atteindre 768 Mio. Les paires retenues ont un état thermique identique. Avec sondes, les moyennes de capacité doivent aussi rester à deux chunks près.
- Attendre la réussite complète et examiner les exclusions. Utiliser les médianes de différences appariées clean=true pour les tok/s validés DFlash2 et le gain relatif. Deux paires constituent un test préliminaire.
- before_demand_ns mesure la portion des lectures antérieure à la demande. Pour prouver la simultanéité matérielle, corréler les événements bloc UFS et les intervalles d'exécution HTP sur une horloge commune. Une lecture tamponnée peut être servie en RAM.
- Aucun gain matériel HX53 établi à la publication.
