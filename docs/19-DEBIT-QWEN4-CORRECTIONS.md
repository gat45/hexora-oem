# Débit Qwen4 sur CPH2747 — corrections mesurées

Constat initial réel (CPH2747, APK précédent, process neuf) :
- 1er prompt 48 jetons : `decode_tps` ~9,1–10,8 tok/s ;
- 2e prompt 64 jetons : `decode_tps` ~12,3–13,5 tok/s ;
- `runtime.log` : DFlash2 actif avec `draft acceptance` 16–37 %, `eval time` 77–104 ms/jeton
  alors que `t_base` est ~66–86 ms/jeton (le draft peu accepté coûte plus qu'il ne rapporte) ;
- logcat : milliers de lignes `HX40 RECOVER` par inférence (notre instrumentation de diagnostic) ;
- projecteur vision `mmproj` Q8_0 (467 Mo) chargé à chaque démarrage même en texte seul ;
- pression mémoire : `MemAvailable` ~1,1 Go, seuil natif de shrink 1200 Mo → cache experts réduit
  (133 → 99 places) et lectures UFS supplémentaires.

## Corrections appliquées

1. **Spam HX40 RECOVER supprimé du chemin normal**
   - `ggml-hexagon.cpp` : `HX40 RECOVER` n'est journalisé que si `HEXORA_TRACE_RECOVER=1`
     (variable lue une fois). Vérifié : 0 ligne `HX40 RECOVER` pendant les tests de débit.
   - Les sondes d'erreur `HX40 READ/INVALID/BITS/TENSOR` restent actives uniquement en cas
     d'identifiant invalide.

2. **Projecteur vision chargé à la demande (lazy mmproj)**
   - `QwenEngineHost.load` ne charge plus `mmproj-Qwen4-35B-A3B-Q8_0-pad4320.gguf` au démarrage.
   - Nouvelle route `POST /qwen/vision/ensure` et méthode `ensureVision()` sur l'exécuteur unique
     (`loadMmproj` + `setMinicpmvVersionNative(0)`), testée sur CPH2747 : `vision chargee en 1 ms
     (rc=0)`.
   - `providers.mjs` appelle automatiquement `/qwen/vision/ensure` avant une requête contenant
     une image vers le fournisseur Qwen4 (8080).
   - Effet mesuré : `MemAvailable` ~1,1 Go → ~1,5 Go au repos, moins de shrink immédiat du cache.
   - Limite : une inférence image complète n'a pas été rejouée dans cette passe.

3. **Seuil de confiance du draft DFlash2 (`HEXORA_DRAFT_P_MIN=0.80`)**
   - `moe_runtime.cpp` lit `HEXORA_DRAFT_P_MIN` (override env sans propriété système), appliqué
     comme `draft_p_min` (`0.80` par défaut dans `QwenEngineHost`).
   - Effet : filtre les propositions de draft peu fiables ; `draft acceptance` remonte à ~60–70 %
     sur les tests longs, le coût de vérification baisse.
   - Mesures réelles après correction (mêmes prompts) :
     - 1er prompt 48 jetons : **11,4 tok/s** (`ttft` 1503 ms, total 5626 ms) ;
     - 2e prompt 64 jetons : **15,45 tok/s** (`ttft` 1645 ms, total 5724 ms).
   - Variance observée selon le contenu : premier prompt court entre ~10 et 11,4 tok/s, texte
     long soutenu ~14,9–15,9 tok/s selon les essais. Le gain vient surtout du seuil draft ; le
     reste dépend du taux d'acceptation du contenu et de la pression mémoire.

4. **Timeout de la génération de contrôle porté de 15 s à 30 s**
   - Évite un faux échec de démarrage à froid quand le premier prefill est temporairement ralenti ;
     un vrai blocage reste détecté.

## Expériences rejetées (documentées)

- `runtime.json {"dspark":false}` ou `HEXORA_NO_DRAFT=1` : le draft est bien désactivé mais le
  prefill reste bloqué (>15 s) sur ce runtime Qwen4 ; chemin non retenu.
- `debug.mobiinfer.draft_n_max=3` : la génération de contrôle expire ; `n_max=6` conservé.
- Les propriétés de test `debug.mobiinfer.draft_*` et le mode performance fixe ont été remis à
  l'état par défaut après essais.

## Limites

Le débit soutenu atteint ~15,5 tok/s mais le premier prompt court reste autour de 10–11,5 tok/s.
Aller plus loin (18–24 tok/s) demande les corrections natives du rapport (identité/génération de
buffers, scratch privé, cache/prefill UFS, mappings dynamiques), pas un réglage Kotlin.

## Artefacts

- APK final : SHA-256 `DB77E104F23717342074CF0D46C4F16CB3B93E73589D02E53F8CF8FAB617714E`
  (86 991 973 octets).
- `libmobiinfer.so` : 3 821 720 o, SHA-256 `941FCEB7186A1CEECBB85D5ABAB6C3D4ADC53A38DC98B8C3E5067C92893D2A6D`.
- `libggml-hexagon.so` : 1 574 584 o, SHA-256 `CF135FE9B5BB05A003A4D52018E3035A2C8F218366605EFB4424524150EB5A1C`.
- `libllama.so` : 5 286 680 o, SHA-256 `A6B674C778F5C3F93715BE3921DFA297D7946705FDDA1E3B5C39AEEC5289921F`.
- Backend : 28/28 tests. Appareil : Qwen4 prêt, backend ok, processus sain.
