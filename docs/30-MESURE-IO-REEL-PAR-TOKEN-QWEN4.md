# Mesure des lectures réelles par token pendant une inférence Qwen4 (CPH2747)

Date : 2026-12-27. Mode stable `HEXORA_ALLOC_FNV=off`, processus `:qwen`
(PID 24418), Qwen4 35B-A3B, API locale `/qwen/complete` (prompt court,
48 tokens, température 0,6). Mesures avant/après via `/proc/<pid>/io` (pont
root) et `/qwen/telemetry`.

## Résultat

- Génération : `ok=true`, 48 tokens, `decode_tps=11.94`, `ttft_ms=1869`,
  `total_ms=5807`.
- `/proc/<pid>/io` avant → après :
  - `rchar` : 4 139 211 818 → 9 723 709 316 (**+5 584 497 498 o**)
  - `read_bytes` (stockage) : 6 100 779 008 → 12 130 373 632 (**+6 029 594 624 o**)
  - `syscr` : 17 079 → 24 588 (**+7 509 lectures**)

| Indicateur | Valeur |
|---|---:|
| `rchar` / token | **116,3 Mo/token** (116 343 698 o) |
| `read_bytes` stockage / token | **125,6 Mo/token** (125 616 555 o) |
| lectures (`syscr`) / token | **156,4** |
| Défauts experts (`miss`) | 8 → 1 725 (**+1 717**) |
| `unique` (compteur interne) | 2 120 → 19 456 |
| `moe_window_slots_cur` | 104 → 97 |
| `pressure_tier` | 3 |
| `streamer_*` | 0 (non instrumenté sur ce chemin / compteurs à 0) |

## Interprétation

- 1 717 défauts d’experts × 1,6875 Mio = **2 896,5 Mio** de poids utiles
  logiques, alors que `rchar` mesure **5 330,4 Mio** et le stockage
  **5 751,4 Mio** : environ **1,8–2,0× de trafic par rapport aux poids utiles**
  (blocs/alignements/lectures non utiles ou compteurs à ventiler).
- À 3 180 Mio/s disponibles, **125,6 Mo/token** plafonne le débit théorique à
  ~25 tok/s rien que pour l’UFS, avant calcul/attentes NPU ; c’est cohérent avec
  le débit observé (~12 tok/s) et confirme que la réduction des lectures
  utiles/cache est le levier principal.
- Les compteurs `streamer_bytes_read`, `streamer_prefetch_reqs`,
  `streamer_acquire_stall_us` sont restés à 0 pendant ce test : il faut
  instrumenter le chemin réellement utilisé (`chunk_paging`/`elastic`) pour
  distinguer octets utiles, prélecture inutile et attentes.
- Prochaine étape : réduire les lectures (cache/prélecture mesurées) puis tester
  `MUL_MAT_ID` OpenCL sur les experts tuilés et le découpage 6+2.
