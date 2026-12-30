# Analyse des compteurs SSE — Hexora OEM + croisement littérature

**Date** : 30 décembre 2026  
**Commit de référence** : `592fd1f`  
**Lié à** : issue #9 §11 (« Corriger définitivement les compteurs »), docs 43/44/58

---

## 1. Preuve de code — compteur biaisé du pont

Fichier : `android-app/app/src/main/java/com/hexora/harness/BridgeService.kt` (fonction `qwenComplete`)

```kotlin
var contentEvents = 0
// ...
if (content.isNotEmpty()) {
    val now = System.nanoTime()
    if (ttftMs == null) { firstNs = now; ttftMs = (now - t0) / 1_000_000L }
    lastNs = now
    contentEvents++
    sb.append(content)
}
// Après [DONE] :
val decodeMs = if (ttftMs != null && contentEvents >= 2 && lastNs > firstNs)
    (lastNs - firstNs) / 1_000_000L else null
val decodeTps = if (decodeMs != null && decodeMs > 0)
    (contentEvents - 1) * 1000.0 / decodeMs else null   // ← N-1 intervalles, compte des ÉVÉNEMENTS
```

**Biais identifiés** :
1. Compte des **événements SSE**, pas des tokens validés (DFlash2 peut mettre plusieurs tokens dans un chunk).
2. Formule **N-1 intervalles**.
3. Exclut les coûts internes (verification, rollback, expert wait, etc.).
4. `prefill_tps = prompt_tokens * 1000 / TTFT` est approximatif.

Les chiffres historiques (docs 19, 44, 58, issue #9) reposent sur ce compteur.

---

## 2. Preuve de code — backend qui lit déjà les timings natifs

Fichier : `backend/src/providers.mjs`

```js
const t = chunk.timings || {};
const d = pos(t.predicted_per_second ?? chunk.tokens_per_second);
if (d !== null) { decodeTps = d; timingTps = d; }
```

Le backend privilégie `timings.predicted_per_second` (horloge serveur, tokens validés).  
Le pont **ignore** ces timings et recalcule à partir des événements SSE.

---

## 3. Croisement littérature — URLs

### Mesure correcte des débits (llama.cpp)

- Guide : compter les tokens **du serveur**, pas des chunks streamés  
  https://vramcalculator.com/llama-cpp-performance-flags/  
  > « Count tokens from the server, not from streamed chunks. Counting chunks from an engine that emits several tokens per chunk reads 20–25 tok/s when the real figure is several times higher. »

- Structure officielle des timings :  
  https://multigrid.ai/learn/measure-local-tokens-per-second  
  `predicted_per_second` = decode, `prompt_per_second` = prefill.

- Correction des métriques dans llama.cpp (PR #26920, août 2026) :  
  https://github.com/ggml-org/llama.cpp/pull/26920  
  Le premier token « gratuit » ne doit plus être compté dans le decode.

- Stats speculative decoding (`draft_n`, `draft_n_accepted`) :  
  https://github.com/ggml-org/llama.cpp/pull/12603

- Progression prefill dans le stream :  
  https://github.com/ggml-org/llama.cpp/pull/15827

### DFlash2 et chunking

- DFlash2 measurements (acceptance length, throughput) :  
  https://xencorenexus.com/guides/dflash-dflash2-speculative-decoding-acceleration

- Liquid AI DFlash2 on mobile (Galaxy S26 Ultra, M5 Max) :  
  https://emergent.sh/news/liquid-ai-dflash2-speeds-lfm3-edge-decoding

- MobiInfer Android — objectif 38,6 tok/s (Q4_0 + DFlash2) :  
  https://xerj.org/science/mobiinfer-mobile-35b-llm-android

### MoE / expert offloading

- BigMoMo (speculative + expert offloading on Hexagon) :  
  https://arxiv.org/html/2609.14643v1

- Expert eviction (AXIOM @ NeurIPS 2026) :  
  https://github.com/carbonforgeAI/moe-expert-eviction

---

## 4. Tableau de synthèse

| Compteur | Source | Mesure réelle | Fiabilité pour 38,6 tok/s | Référence littérature |
|----------|--------|---------------|---------------------------|-----------------------|
| `decode_tps` pont | `(contentEvents-1)×1000/decodeMs` | Événements SSE | Faible (biais DFlash2) | vramcalculator, llama.cpp #26920 |
| `predicted_per_second` | Champ `timings` moteur | Tokens validés serveur | Meilleure | multigrid.ai, llama.cpp server |
| `completion_tokens / total_ms` | Usage + chrono client | Tokens déclarés / temps total | Moyen | — |
| Télémétrie `:qwen` | IPC | Experts, wait, pread | Diagnostic | BigMoMo, HOBBIT |

---

## 5. Corrections proposées (priorités)

1. **P0** — Faire que le pont lise et expose en priorité `timings.predicted_per_second` et `prompt_per_second` (comme le backend).
2. **P0** — Exposer `draft_n` / `draft_n_accepted` pour diagnostiquer DFlash2.
3. **P1** — Dans chaque réponse JSON : `decode_tps_sse`, `decode_tps_natif`, `decode_tps_e2e` + méthode.
4. **P1** — Frontend : afficher la méthode utilisée.
5. **P1** — Test E2E comparant les trois compteurs sur le même flux.
6. **P2** — Mettre à jour docs 44/58 et issue #9 avec la méthode exacte utilisée pour chaque chiffre historique.

---

## 6. CI

Workflow ajouté : `.github/workflows/harness-ci.yml`  
- Job `backend-tests` (`npm test`, Node 20)  
- Job E2E commenté, prêt à être activé une fois les tests de compteurs écrits.

---

*Analyse basée sur le code au commit `592fd1f` et la littérature technique 2025–2026. Aucune nouvelle mesure matérielle.*
