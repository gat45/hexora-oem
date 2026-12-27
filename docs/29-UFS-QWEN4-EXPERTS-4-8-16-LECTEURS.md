# UFS Qwen4 réel : lectures d'experts avec 4, 8 et 16 lecteurs concurrents

Date : 2026-12-27. CPH2747. Banc dérivé du code historique Hexora
(`ufs_bench.c`, `ufs_worker`/`pread_full` réutilisés tels quels, O_DIRECT,
blocs 4 MiB alignés, offsets répartis) avec threads et nombre de blocs
paramétrables. Lecture seule du fichier d'experts réel Qwen4 :
`.../experts-htp-tiled/layer_000.bin` (452 984 832 o), 96 blocs × 4 MiB =
402 653 184 o lus par passage (384 MiB), 3 répétitions.

| Lecteurs | Rep 1 | Rep 2 | Rep 3 | Médiane | Pic |
|---:|---:|---:|---:|---:|---:|
| 4 | 2418,1 | 3009,8 | 2763,5 | **2763,5** | 3009,8 |
| 8 | 2392,6 | 2481,1 | 2668,3 | **2481,1** | 2668,3 |
| 16 | 2836,1 | 2730,4 | 2765,1 | **2765,1** | 2836,1 |

Débits en MiB/s (`bytes / durée / 2^20`). `phys_bytes` diskstats ≈ 1,21 Go
pour 0,403 Go logiques (≈ 3× ; à ventiler par appareil, diskstats global
inclut d'autres E/S et/ou amplification de lecture).

Comparaison aux références historiques (fichiers Gemma préorganisés) :
1 485,7 (1 lecteur), 2 409,0 (2), 2 565,8 (4), 2 693,1 (8), 2 785,2 (16),
2 744,5 (32), pic **3 180,1 MiB/s** à 8 lecteurs / 4 MiB. Ici, sur les experts
Qwen4 réels : pics 2 668–3 010 MiB/s selon le nombre de lecteurs ; **3 180,1
et 3 747,84 MiB/s (3,66 GiB/s) ne sont pas reproduits**. L'écart peut venir du
fichier (Gemma vs Qwen4 tuilé) et des conditions thermiques/E/S système.

- Le modèle et les experts n'ont pas été copiés ; aucune écriture sur les
  GGUF.
- Prochaine étape : même banc sur plusieurs couches et pendant une inférence
  réelle pour mesurer les octets utiles/token, copies et attentes NPU, puis
  tester `MUL_MAT_ID` OpenCL sur ces mêmes experts tuilés.
