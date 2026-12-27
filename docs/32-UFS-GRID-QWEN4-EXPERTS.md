# UFS Qwen4 experts : grille lecteurs et tailles de bloc (CPH2747)

Date : 2026-12-27. Banc `hexora_ufs_grid` (réutilise `ufs_worker`/`pread_full`
de `E:\hexora\android\app\src\main\cpp\ufs_bench.c`, O_DIRECT, blocs alignés),
fichier réel `experts-htp-tiled/layer_000.bin` (452 984 832 o), 384 MiB lus
par passage.

## Lecteurs (bloc 4 MiB, 96 blocs, 3 répétitions)

| Threads | Rep 1 | Rep 2 | Rep 3 | Médiane | Pic |
|---:|---:|---:|---:|---:|---:|
| 1 | 2092,7 | 2325,7 | 2330,3 | 2325,7 | 2330,3 |
| 2 | 2982,7 | 2423,0 | **3307,8** | 2982,7 | **3307,8** |
| 4 | 2808,7 | 2589,7 | 2432,7 | 2589,7 | 2808,7 |
| 8 | 2729,8 | 2640,3 | 2574,2 | 2640,3 | 2729,8 |
| 16 | 2865,9 | 2802,8 | 2859,4 | **2859,4** | 2865,9 |
| 32 | 2876,7 | 2478,8 | 2192,5 | 2478,8 | 2876,7 |

## Tailles de bloc (8 threads, 384 MiB, 2 répétitions)

| Bloc | Blocs | Rep 1 | Rep 2 | Max |
|---:|---:|---:|---:|---:|
| 64 Kio | 6144 | 489,7 | 1658,6 | 1658,6 |
| 256 Kio | 1536 | 2388,9 | 2344,5 | 2388,9 |
| 1 Mio | 384 | 2816,8 | 2443,0 | 2816,8 |
| 4 Mio | 96 | 2712,6 | 2724,7 | 2724,7 |

## Constat

- Le pic ponctuel **3307,8 MiB/s** (2 lecteurs, 4 MiB) dépasse les **3180,1
  MiB/s** historiques (Gemma, 8 lecteurs/4 MiB), mais la variance est forte
  (2423–3308) ; la médiane la plus stable est 2859,4 MiB/s à 16 lecteurs.
- Les petits blocs (64 Kio) chutent nettement (490–1659 MiB/s) ; 4 MiB ou
  1 MiB sont nécessaires pour approcher 2,7–2,8 GiB/s.
- Le record **3,66 GiB/s = 3747,84 MiB/s** n’est pas reproduit.
- À 125,6 Mo/token lus en inférence réelle (docs/30), même 3,3 GiB/s plafonne
  à ~26 tok/s côté UFS seule.
