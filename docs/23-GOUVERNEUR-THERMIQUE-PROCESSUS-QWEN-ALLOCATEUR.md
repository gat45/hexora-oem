# Gouverneur thermique récupéré, processus moteur `:qwen` isolé, correctif allocateur GGML

Date : 2026-12-27. Cible CPH2747 (SM8850), Qwen4 35B-A3B.

## 1. Gouverneur thermique historique récupéré et corrigé

Sources récupérées dans `E:\hexora\deps\htp-npu-runtime` (clone de
`gat45/htp-npu-runtime`, commit `aee98ca`) : `device/thermal_governor.sh`,
`thermal_governor2_short.sh`, `thermal_governor3.sh`, `governor/op15.py`,
`governor/op15_hw.py`, `governor/engine.py`.

Corrections poussées sur la branche `fix/thermal-governor-units`
(commit `d29092c`, https://github.com/gat45/htp-npu-runtime/tree/fix/thermal-governor-units) :

- `op15.py::_profile_layers_real` : l'ancien code faisait
  `per_token_us = 1000.0 / measured_tps` puis `total_us = per_token_us * 1e6 * frac`
  (facteur 1000 en trop). Corrigé en `per_token_us = 1_000_000.0 / measured_tps`
  et `total_us = round(per_token_us * frac)`. `staging/compute/sync` restent des
  estimations, pas des mesures.
- `thermal_governor.sh`, `thermal_governor3.sh`, `thermal_governor2_short.sh`,
  `gpu_temp.sh` : `read_gpu_temp()` / `read_max_temp()` ne renvoient plus `0`
  quand aucune zone réelle n'est trouvée (`NA`), distinction millidegrés/degres,
  filtre `*trip*`, valeur 0 ignorée. Une comparaison numérique sur `NA` est gérée.

Nouveau régulateur autonome dans `tools/thermal_governor.py` (lecture seule,
n'écrit aucun sysfs, ne désactive jamais les protections OEM) :

- politique 0..6 : NONE, LIGHT, MODERATE, SEVERE, CRITICAL (suspend les benchmarks,
  pas de migration GPU↔NPU), EMERGENCY (arrêt propre de l'inférence via
  `--stop-command`), SHUTDOWN (respecte l'arrêt système, termine le régulateur) ;
- priorité au statut Android (`dumpsys thermalservice`) ; statut inconnu → au moins LIGHT ;
- seuil GPU historique 60/50 °C conservé comme candidat secondaire avec hystérésis,
  plafonné à MODERATE, ne peut jamais réduire le niveau Android ;
- vitesse de montée (°C/s) ajoutée ; un bump de rampe est plafonné à CRITICAL (4),
  jamais EMERGENCY, pour ne pas arrêter l'inférence sur une simple pente ;
- champs : fréquences CPU max, mémoire disponible, coût de migration et débit utile
  optionnels (jamais fabriqués), sortie JSONL.

Vérifications réelles :

```
python tools/thermal_governor.py --self-test
SELF-TEST OK (thermal governor)

python tools/thermal_governor.py --once --source adb --serial <numero_de_serie> --useful-tps 15.87
{"level": 0, "name": "NONE", "android_status": 0, "gpu_temp_c": 31.0,
 "gpu_temp_available": true, "max_zone_temp_c": 50.0, "temp_level": 0,
 "mem_available_mb": 1015.1, "cpu_freq_mhz_max": 1996.8, "useful_tps": 15.87, ...}
```

## 2. Processus moteur isolé `:qwen`

- `QwenProcessService` (`android:process=":qwen"`) héberge `QwenEngineHost` et
  l'API locale 8080.
- `QwenProcessClient` (processus principal) parle par `Messenger` (réponses dans
  `Message.data`, `obj` non Parcelable interdit par Android) ; `BridgeService`
  n'appelle plus le moteur natif dans son propre processus.
- Si `QwenEngineHost.isPoisoned()` (HX40), `/qwen/start` demande au processus
  `:qwen` de se tuer puis le client rebinde et redémarre un moteur neuf sans
  toucher au backend ni à l'UI.

Tests réels CPH2747 :

- deux processus : `com.hexora.harness` (principal, backend Node) et
  `com.hexora.harness:qwen` (moteur) ;
- `/qwen/status` prêt, `/qwen/telemetry` `engine_loaded=true`, vision single-flight
  par IPC (`vision chargee en 423 ms`, `vision_loaded=true`) ;
- `kill -9` du processus `:qwen` (PID 32649) : le processus principal (929) et
  Node (`libnode.so`, PID 1163) restent vivants, `/health` OK ; `/qwen/start`
  recrée `:qwen` (PID 26916) prêt en 11 s ;
- 6 cycles stop/start dans le même `:qwen` (appareil refroidi, statut thermique 0,
  sans génération entre les cycles) : 6/6 prêts, PID inchangé.
- **HX40 n'est pas corrigé** par l'isolation : c'est un contournement ; les échecs
  de reload observés sur appareil chaud ou après génération restent possibles et
  mènent à `empoisonne` puis redémarrage du seul processus `:qwen`.

## 3. Ancien correctif allocateur GGML retrouvé et porté

Code historique retrouvé dans `E:\oneplus\ab-wt` (commits `5618c3058` et
`fdfedd6fb`, fix #28448) : empreinte FNV-1a structurelle par position (op,
dimensions, chaîne de vues, buffer_id, sources), `debug_mismatch_count`,
`ggml_gallocr_debug_mismatch_count()`, test adverse de changement de topologie
et test de déterminisme pass 4.5.

Porté dans `I:\hexora\Mobiinfer-Fix` sur la branche `fix/hx40-allocation-lifetime`
(commit `1081a61e`) : ajout de l'empreinte, du compteur et du realloc forcé sur
mismatch (un faux positif coûte un realloc, un faux négatif corrompt la mémoire).

Validation sur CPH2747 avec les binaires historiques de `ab-wt` :

```
test-pass45-determinism:
PASS: old == new on 450 graphs (dup modes 0/1/2), topology valid
RESULT: PASS

test-alloc (binaire historique, test écrit pour l'ancien mode log-only):
ggml_gallocr_needs_realloc: plan/identity mismatch at node 1 (x6):
  plan signature 1d081ee839b9cf46, current 2ff0b39d4bca537f
  [A] m0.data = 0x10, m1.data = 0x30
  [A] memory_overlap(m0, m1) = false -> pas de corruption
  puis GGML_ASSERT(n_mismatch > 0 && overlap) échoue
```

Le mismatch est bien détecté et le realloc forcé évite le chevauchement
(`m0 != m1`) ; l'assertion du vieux test suppose encore l'ancien comportement
(log-only laissant le chevauchement).

Test adapté et ajouté dans le fork (`tests/test-alloc.cpp`, commit `d54424c6`
sur `fix/hx40-allocation-lifetime`), compilé avec le NDK r27 (clang++ arm64) et
exécuté sur CPH2747 avec les bibliothèques du fork :

```
test_adversarial_topology_change: ggml_gallocr_needs_realloc:
  plan/identity mismatch at node 1 (x6): plan signature 19ae14ad8da53d5c,
  current 239b67d4f4e41851 ... forcing realloc to avoid silent corruption
  PASSED
```

Tous les tests `test-alloc` du fork passent (anciens + adverse + non-régression
graphe identique `debug_mismatch_count == 0`). Le build natif du fork avec ce
correctif est en cours ; le test de reload HX40 avec ces bibliothèques reste à
faire.

## 4. OpenCL Adreno 840 (rappel des mesures)

Sur CPH2747 avec `E:\hexora\engine\build-opencl\bin` (backend `GPUOpenCL`) :

- `test-backend-ops -b GPUOpenCL -o ADD` : **115/117 passés**, 2 échecs de
  tolérance f16 (`ERR 1.25e-7` et `1.29e-7` > seuil `1e-7`), bf16/f8 non supportés ;
- `test-backend-ops -b GPUOpenCL -o MUL_MAT -p "type_a=q4_0,type_b=f32"` :
  **122/122 passés** ;
- non intégré dans l'APK ; aucun débit mesuré encore.

## 5. Prochaines étapes

1. Adapter le test adverse du fork (assert mismatch détecté + realloc forcé sans
   chevauchement) et compiler/exécuter `test-alloc` + `test-pass45-determinism`.
2. Tester les nouveaux `libllama.so`/`libggml-hexagon.so` (allocateur) sur les
   cycles reload Qwen4 pour voir si HX40 change.
3. Greedy natif température 0 + oracle CPU 40 couches (16 tokens d'abord).
4. Intégrer OpenCL dans l'APK (libs + sélection) avec matrice CPU/GPU/NPU et ABBA.

APK de cette passe : SHA-256 `B70B864948A398E6E5C0281BFD4345244375AEA7284C7449C8D50194EB4C013C`
(86 991 973 octets, avec processus `:qwen` ; les mesures OpenCL/allocateur
utilisent des binaires poussés séparément dans `/data/local/tmp`).
