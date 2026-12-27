# UFS : rejeu du benchmark historique Hexora sur Qwen4 (CPH2747)

Date : 2026-12-27. Source réutilisée telle quelle :
`E:\hexora\android\app\src\main\cpp\ufs_bench.c`
(`read_bytes_per_sec_impl`, O_DIRECT, `pread`, blocs alignés 4 Kio, 4 threads
= moitié des CPU, 4 MiB de bloc adaptatif, 4 GiB lus sur des blocs distincts
répartis dans le fichier). Aucun modèle copié ; lecture seule du GGUF Qwen4
privé via le pont root.

## Résultat mesuré (3 passages)

```
run 1 : 2325896375 B/s = 2218.1 MiB/s
run 2 : 2585674061 B/s = 2465.9 MiB/s
run 3 : 2601060181 B/s = 2480.6 MiB/s
log HexoraUfs: direct=1 threads=4 block=4194304 total_mb=1024
  bytes=4294967296 sec=1.6512 MiB_s=2480.6 phys_bytes=12972855296
```

- Fichier : `qwen4-les-hexagon.gguf` (13 408 242 336 o), lecture seule.
- Débit logique maximal : **2480,6 MiB/s** (~2,42 GiB/s).
- `phys_bytes` (diskstats) = 12,97 Go pendant 1,65 s, mais inclut les autres
  E/S système ; à raffiner avec diskstats isolé par appareil.
- Écart avec les références historiques : 3180 MiB/s et 3,66 GiB/s ne sont pas
  reproduits dans cette configuration fixe (threads=4, bloc=4 MiB). Le code
  historique ne permet pas encore de balayer QD 1/2/4/8/16/32, blocs 64 Kio à
  4 Mio, lecteurs 1/2/4/8, pread/preadv/O_DIRECT/RPCMEM/DMA.

## Interprétation

- Le mécanisme O_DIRECT historique fonctionne sur le Qwen4 réel sans copie
  préalable du modèle.
- Le débit mesuré (2480 MiB/s) reste sous la cible 3180 Mio/s ; il faut un
  banc paramétrable (QD, taille de bloc, nombre de lecteurs, preadv) et une
  mesure diskstats par device avant de conclure sur les 3,66 GiB/s.
- Prochaine étape : instrumenter les octets lus utiles/token et les défauts de
  cache depuis le moteur (`streamer_bytes_read`, `streamer_prefetch_reqs`,
  `streamer_acquire_stall_us` déjà exposés dans `/qwen/telemetry`) et comparer
  Qwen4 avec/sans prélecture.
