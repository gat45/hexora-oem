# A/B prélecture d'experts avec `expert_wait_ns` / `expert_pread_bytes`

Date : 2026-12-27. Qwen4 35B-A3B, mode stable `HEXORA_ALLOC_FNV=off`, même
prompt, 48 tokens, température 0,6, métriques hx31 actives.

| Run | Configuration | tok/s | TTFT | total | `expert_pread_bytes`/token | `expert_wait_ns`/token | `miss`/token |
|---|---|---:|---:|---:|---:|---:|---:|
| A | défaut (prélecture active) | **11,49** | 1396 ms | 5489 ms | **43,72 Mo** | **40,50 ms** | 24,7 |
| B | `LLAMA_MOE_LOOKAHEAD_PREFETCH=0` + `LLAMA_MOE_PREFETCH_REFRESH=0` | 10,87 | 1428 ms | 5754 ms | 69,34 Mo | 50,29 ms | 39,2 |

- Prélecture active : lectures experts par token **−36,9 %** (69,34 → 43,72 Mo),
  attente d'installation **−19,5 %** (50,29 → 40,50 ms), débit **+5,7 %**
  (10,87 → 11,49 tok/s).
- Limite méthodologique : A tournait dans le processus déjà chauffé (cache
  d'experts partiellement rempli) et B dans un processus neuf ; il faut répéter
  en ABBA avec même état de départ avant de conclure fermement. L'ordre de
  grandeur reste cohérent avec le goulot mesuré (~54 % du temps en attente I/O).
- `debug_env.properties` supprimé, redémarrage propre : app prête.
- Aucune intégration OpenCL réalisée dans cette passe : le backend OpenCL du
  fork exige un build `GGML_OPENCL=ON` dédié, non encore produit.
