# RAG local Hexora (skills, oracles, git, reverse, veille)

Base SQLite FTS5 hors Git : `I:\hexora\hx_knowledge\rag.sqlite` (sources :
`I:\hexora\hx_knowledge\sources\`, état agent : `I:\hexora\hx_knowledge\research\`).

## Construire / mettre à jour

```powershell
cd I:\hexora\hexora-hx54
python -B -u -X utf8 tools\rag\build_rag.py
```

Indexe :
- rapports `docs/` de `hexora-hx54/hx53/hx55-a/hx55-b/npu-gpu`, outils
  `tools/` (blood_oracle, cache_oracle, hx54, hx57, rag, etc.) ;
- **toutes les skills** (`C:\Users\videl\.agents\skills`,
  `~/.config/opencode/skills`, `.opencode/skills` des dépôts) : catalogue
  `skill` (nom, description, chemin, hash) + contenu `SKILL.md`/`references` ;
- **tous les dépôts Git** découverts sous `I:\hexora` et `E:\ToRc-Android` :
  catalogue `repo` (branche, commit, date, remote) + README/AGENTS/SPEC/TODO/
  docs/reports/tools ;
- dossiers **reverse** (`I:\hexora\reverse-*`), `reverse_npu`,
  `oracle-skill-lab`, `profiler-v3` (catalogue `reverse|oracle|profiler`) ;
- acquis memoirMd, Inkling, ToRc-Android et sources externes vérifiées
  (arXiv, notes GitHub MobiInfer/Blood).

## Interroger

```powershell
# recherche BM25 (tous types ou filtré)
python -B -X utf8 tools\rag\query.py "MobiInfer PR 658 prior statique" --top 5
python -B -X utf8 tools\rag\query.py "speculative decoding" --type skill --top 5
python -B -X utf8 tools\rag\query.py "oracle" --type oracle --top 5

# catalogue skills / oracles / repos / reverse
python -B -X utf8 tools\rag\query.py --catalog skill
python -B -X utf8 tools\rag\query.py --catalog oracle
python -B -X utf8 tools\rag\query.py --catalog repo
python -B -X utf8 tools\rag\query.py --catalog reverse
```

## Agent de recherche récursif (internet / arXiv / OpenAlex)

```powershell
python -B -u -X utf8 tools\rag\research_agent.py --max-depth 2 --max-tasks 24
# reprend la frontière persistante ; --reset pour repartir des seeds
# puis reconstruit le RAG (sources/research_agent_digest.md indexé)
```

- file de tâches persistante (`frontier.json`), déduplication (`seen.json`),
  journal brut (`sources.jsonl`), chaîne d'origine de chaque source ;
- recherche OpenAlex (search), puis **récursion** sur `cites:` et `refs:`
  jusqu'à `--max-depth`, plus arXiv pour les prépublications récentes ;
- extrait les limites/alertes des résumés (mots-clés « however », « limitation »,
  « bottleneck »…) ;
- lancer les longues explorations en fond via `tools/hx54/run_bg.ps1` ;
- résultats externes = pistes à auditer, jamais des mesures CPH2747 ;
  ne pas télécharger poids/GGUF, pas de secrets.

## Notes

- `build_rag.py` déduplique les documents par (hash, source) et ignore
  build/node_modules/third_party/vendor/artefacts volumineux.
- Reconstruire le RAG après ajout de rapports/sources ; la base reste hors Git.
- Vérifier périodiquement `query.py --catalog skill|oracle|repo` pour lister
  ce que l'agent connaît réellement.
