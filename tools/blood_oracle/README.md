# HX50 — second oracle, Blood 0.0.28

Vérificateur hors ligne du format Qwen4 top-8 sur 40 couches. Aucun import du
simulateur historique, aucune connexion ADB. Utiliser un répertoire de travail
sur PC Linux avec Blood 0.0.28, Clang 19 et Python 3.10+.

```sh
cd tools/blood_oracle
blood check
blood lint
blood test
blood build
python3 test_replay.py -v
python3 replay.py ../../artifacts/cache_oracle_20261230/routes_pager_persistent
python3 replay.py /chemin/essais/r1-p0-C6 --single C6
python3 replay.py /chemin/essais --cold
```

Le binaire local oracle ne doit pas être commité. Pour un autre emplacement,
passer --exe. Le lanceur écrit le résumé JSON sur stdout. Un code de sortie
non nul interrompt la validation. Le mode --cold attend les 420 répertoires
r1-p0-C0 à r6-p9-C6 et compare modèle, prompt et IDs finaux par prompt.
Le mode --single attend un seul pN.txt et ses fichiers voisins. Un passage
isolé ne valide pas l'identité des tokens par rapport à C0.

## Ce qui est vérifié

- replay.py lit les journaux bruts, joint RT2/L/S/HX47W par époque et couche,
  rejette les clés dupliquées et exige les 40 couches. Les phases VERIFY doivent
  être alignées. Chaque étape fournit une largeur de proposition égale aux lignes
  moins un. L39 isolée reste comptée dans HX47W mais ne crée pas une étape.
- main.blood reçoit des entiers sur stdin via l'adaptateur. Type 1 recalcule
  les ensembles top-8, les hits et les défauts sur les masques de 256 bits.
  Le masque après installation S est vérifié séparément de L sous verrou.
- Type 2 distingue les rejets complets des acceptations partielles. Les rejets
  complets ne contribuent pas à draft_rollback_rows dans
  [server-context.cpp](https://github.com/gat45/Mobiinfer-Fix/blob/5fbe8510/tools/server/server-context.cpp#L6072-L6090).
  Une programmation dynamique teste s'il existe une affectation des largeurs
  observées aux étapes zéro/partielles/complètes qui explique exactement les
  compteurs sans perte de crédit de replay. Chaque partielle de largeur w
  autorise entre 1 et w−1 rejets. REVIEW indique qu'il faut examiner le préfixe
  de replay, sans conclure automatiquement à un bug. Limites de ce profil court
  de capture, 64 étapes et 512 propositions par réponse. Seule la cohérence
  des agrégats est prouvée, pas l'ordre réel des rollbacks ni le KV restauré.
  Pour prouver chaque étape, instrumenter request_id, step, n_draft, matched,
  spec_replay_draft_prefix, positions KV avant/après et IDs publiés.
- Type 3 rejoue les transitions alloc/free par couche et chunk et contrôle les
  écarts du nombre de chunks résidents. L'état initial inconnu est toléré.
  Les décisions du pager ne constituent pas une deuxième opération. Type 5
  contrôle les bornes des événements evict physiques, sans les attribuer à C6.
- Type 4 compare la décision native shared à la politique C3–C6 attendue.
  C6 impose enabled=1 et replace=0. C5 exige enabled=0 et replace=eligible.
  Les couches observées et celles avec delta éligible sont séparées. La portée
  est celle des décisions journalisées, sans preuve de la survie de chaque
  expert pendant un shrink. Une telle preuve demande des événements de victime
  avec expert, opération, couche, chunk et génération corrélés à la requête.
  Un dossier persistant historique sans qwen.log ne reçoit aucun verdict C6.

## Contrôle effectué sur les archives

Base hexora-oem 71cfcfc5, routes_pager_persistent. Sur les dix prompts,
207 époques, 7 851 événements fenêtre, 13 440 défauts, 37 opérations physiques,
320 tokens, 188 étapes VERIFY et 222 propositions dont 114 créditées.
94 rejets complets, 8 acceptations partielles, 86 complètes, 12 lignes de
rollback partiel. Ces traces précèdent C6. Les décisions C6 injectées en test
sont synthétiques. Aucun nouveau résultat de débit appareil.

La bibliothèque [verify](https://github.com/anomalyco/blood/blob/main/pkg/verify/model.blood)
sépare transitions et invariants. Ici le moteur exécute un rejeu déterministe
et une recherche bornée directement en Blood, sans dépendance au paquet verify.
