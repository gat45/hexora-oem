# Nouveau document 8 — HX41 (bits I32/F32), tenseur top-k et état POISONNED

Source : `Nouveau Document texte8.txt` (1 711 lignes, SHA-256
`537B415F41F19C11E4D4C815F82EFBE6AF6C6AA308924AF65F8640FA0E72422B`).
Document d'analyse/plan (aucun test physique dedans). Certaines hypothèses du document sont
corrigées par les mesures réelles ci-dessous.

## 1. Correction préalable : `err=1` et `buf=85`

Le document suppose `err=1` = « session déjà dégradée ». Dans le code (`htp/htp-ops.h`),
**`HTP_STATUS_OK = 1`** : `err=1` est l'état **sain**. `buf=85`/`102` est le nombre de buffers
vivants au moment de l'appel, pas une preuve de fuite (et `action=0`, `fatal=0` montre que #544 ne
demande aucune récupération). L'epoch `1` est l'epoch de step/graphe, pas une preuve que la
session DSP n'a pas changé. En revanche, l'hypothèse **float32 relu comme index** est testée et
confirmée par les faits ci-dessous.

## 2. HX41 — dump binaire des 8 identifiants (implémenté et testé sur CPH2747)

Ajout dans `llama-moe-slot.cpp` :
- `hx_bits(...)` : imprime chaque identifiant en `i32`, `hex` et `f32` (même valeur, interprétations
  binaires) au premier rejet `READ_A`/`READ_B` et au point `INVALID` ;
- `HX40 TENSOR` : nom, type, `ne[]`, `nb[]`, adresse `data` et `buffer` du tenseur `expert_ids`.

Résultat réel après stop/start same-process (relancement propre nécessaire ensuite) :

```
HX40 READ_A epoch=1 layer=0 i=0 row=0 rank=0 id=-1067909120 limit=256 width=8
HX40 BITS point=READ_A epoch=1 layer=0 row=0 rank=0 i32=-1067909120 hex=c0590000 f32=-3.390625
HX40 BITS point=READ_A ... rank=1 hex=c01c2000 f32=-2.43945312
... (8 valeurs toutes des flottants négatifs plausibles : -2.12 à -3.39)
HX40 TENSOR point=READ_A epoch=1 layer=0 name=CPU#ffn_moe_topk-0#0 type=26
  ne=8,24,1,1 nb=4,32,768,768 data=0x74b3877c00 buffer=0xb400006bf5822b00
HX40 INVALID epoch=1 layer=0 i=0 row=0 rank=0 id=-1067909120 limit=256 width=8
```

- `type=26` est `GGML_TYPE_I32` (type déclaré correct), dimensions `8×24` (top-8 × 24 lignes),
  pas de type `F32` dans le descripteur.
- Les **8 valeurs** de la ligne 0 sont cohérentes entre elles comme des `float32` (valeurs
  négatives raisonnables de scores/logits de routeur : `-3.390625`, `-2.43945312`,
  `-2.22070312`, `-2.12304688`, `-2.40820312`, `-2.13476562`, `-2.21679688`, `-2.44921875`),
  pas comme des indices d'experts.
- `READ_A` et `INVALID` lisent exactement les mêmes octets : le bug est en amont de
  `read_i32_ids` (contenu du tampon déclaré `ffn_moe_topk` faux ou lié à un autre producteur),
  pas dans la validation.
- HX42 (comparaison binaire avec les logits/producteur) reste à faire pour identifier l'origine
  exacte (mauvais binding graphe/offset, tampon réutilisé, écriture débordante, etc.).
  Ne pas corriger le type de `read_i32_ids` avant d'avoir identifié le producteur.

## 3. État `POISONED` du moteur (implémenté)

`QwenEngineHost.kt` :
- nouvel état `poisoned` (distinct de `arrêté`) ; tout échec de chargement survenu après un
  premier chargement réussi dans le même processus (reload chaud) passe le moteur en
  `empoisonne: reload same-process echoue (redemarrer l'application)` ;
- `ensureStarted` refuse alors tout redémarrage dans ce processus ; seul un redémarrage du
  processus (force-stop/relance) repart d'un état sain.
- Test réel : après l'échec de reload, `POST /qwen/start` reste `empoisonne: redemarrage dans ce
  processus interdit` ; après `force-stop` + relance, Qwen4 redevient `prêt` et le backend `ok`.

## 4. Projets communautaires cités (pistes, non intégrées dans cette passe)

Le document liste GGML-Hexagon/JZ, mappings dynamiques llama.cpp (~3,5 Go DSP), R2H AI Engine
(processus `:engine` + AIDL), OmniInfer (un seul modèle chargé), EdgeDroid/PolyEngineInfer,
MoE-Infinity (cache/prefetch), PowerInfer/KTransformers, Perfetto/heapprofd, Mem0/Graphiti/Letta,
Hindsight, MemEval/mem-bench/LongMemEval V1/V2. Retenus comme pistes d'architecture :
- isolation future du moteur dans un processus dédié (`:qwen`) pour un cold reload robuste ;
- identité de buffer (`session_epoch`, `allocation_id`, `mapping_epoch`, `content_version`) et
  invalidation des bindings physiques du cache de graphes ;
- mémoire procédurale (succès/échec d'actions) et évaluation LongMemEval/MemEval réelle.
Non implémentés ici : SQLite FTS5/vecteurs, embeddings, graphe temporel, processus moteur isolé,
Perfetto, cache MoE-Infinity, ordonnancement hétérogène.

## 5. État de validation

- Backend : **28/28 tests** (`node --test`).
- Appareil : HX41 testé, POISONNED testé, appareil remis en état sain (Qwen4 prêt, backend ok).
- Worktree MobiInfer : `fix/q40-session-544` avec HX40/HX41/TOP8.
- APK : `I:\hexora\clone-compare\hexora-harness.apk`
  SHA-256 `16D9FA32E940705AC80B2839530A2EC9410B854A57C84A8E388F4E2686013302`
  (86 991 973 octets).
- `libllama.so` : 5 286 680 o SHA-256 `A6B674C778F5C3F93715BE3921DFA297D7946705FDDA1E3B5C39AEEC5289921F`.
