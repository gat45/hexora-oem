# Banc CLI `hx28.c` sur CPH2747 (experts Qwen4 réels)

Date : 2026-12-27. `hx28.c` (fourni, conservé intact) compilé avec le NDK r27
`aarch64-linux-android29` (`-std=c11 -O2 -Wall -Wextra`), exécuté en lecture
seule sur `experts-htp-tiled/layer_000.bin` (432 Mio / 256 experts), via racine.

| Cas | Bloc | Blocs | Workers | API | Rep 1 | Rep 2 | Max (MiB/s) |
|---|---:|---:|---:|---|---:|---:|---:|
| Couche complète 256 experts | 1728 Kio | 256 | 4 | preadv direct | 2123,8 | 2225,0 | 2225,0 |
| Couche complète 256 experts | 1728 Kio | 256 | 4 | pread direct | 2278,0 | 2168,6 | 2278,0 |
| 384 Mio | 4 Mio | 96 | 2 | pread direct | 2406,4 | 2516,1 | 2516,1 |
| 384 Mio | 4 Mio | 96 | 4 | preadv direct | 2566,5 | 2550,2 | 2566,5 |
| 384 Mio | 4 Mio | 96 | 8 | preadv direct | 2627,4 | 2620,5 | 2627,4 |
| 384 Mio | 4 Mio | 96 | 16 | preadv direct | 2821,4 | 2901,4 | **2901,4** |
| 384 Mio | 1 Mio | 384 | 8 | preadv direct | 2375,8 | 2455,4 | 2455,4 |
| 384 Mio | 64 Kio | 6144 | 8 | preadv direct | 1746,3 | 1850,6 | 1850,6 |

- Le rejeu du cas exact du rapport (`1728 Kio × 256 blocs, 4 workers, preadv
  direct`) donne **2 123,8–2 225,0 MiB/s** (pread : 2 168,6–2 278,0) sur la
  couche réelle Qwen4.
- Meilleur point mesuré ici : **2 901,4 MiB/s** (4 Mio, 16 workers, preadv
  direct), proche des 3 180,1 MiB/s historiques mais **3 180,1 et 3 747,84
  MiB/s (3,66 GiB/s) ne sont pas atteints** dans cette passe.
- `preadv` et `pread` sont proches ; 64 Kio reste nettement plus lent.
- `hx28.c` a été utilisé tel quel (lecture seule, alignements vérifiés, aucun
  repli silencieux). Aucun GGUF copié/modifié.
