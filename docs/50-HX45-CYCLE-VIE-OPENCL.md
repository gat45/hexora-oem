# 50 - HX45 shadow rows=2 : cause racine cycle de vie OpenCL

Date : 2026-12-28
Appareil : CPH2747 (Adreno 840), `com.hexora.harness:qwen`, APK debug.
Configuration : `HEXORA_ALLOC_FNV=off`, `HEXORA_OPENCL=1`, `HEXORA_HX45=shadow`, DFlash2 actif.

## Symptomes
- Crash differe de `:qwen` apres une generation shadow rows=2 reussie (valeurs `max_abs ~0.001-0.003`, `rel_l2 ~0.010-0.013`, `weight_write_bytes=0`).
- Tombstones 00-11 : `SIGSEGV SEGV_MAPERR` adresse basse `0x20xxxxxx` ; d'abord dans Okio Watchdog, puis `CheckJNI::CallMethodV` apres suppression d'OkHttp.
- `HEXORA_HX45_NO_EXEC=1` (retour avant `hx45::execute`) : le processus survit.
- `HEXORA_HX45_SKIP_WRITE=1` (sans `memmove` vers `dst->data`) : le processus meurt encore.
- `dst` et `r` sont contigus, de taille egale 131072 o, dans le meme buffer GGML (`dst - r = 0x20000`).

## Isolation par etapes (`HEXORA_HX45_STAGE=N`)
Implementation dans `Job::run` (`src/hx45.cpp`) :
- stage 1 : geometrie seulement -> vivant.
- stage 2 : imports DMA-BUF seuls (sans acquire/kernel) -> mort.
- stage 3 : imports + buffers temporaires + write -> mort.
- stage 4 : + acquire/release externe (`give_back`) -> mort.
- stage 5 : complet (kernels + readback) -> mort.
- stage 20 : imports avec `close(fd)` mais sans `clReleaseMemObject` -> vivant.
- stage 21 : imports sans `close(fd)` ni release -> vivant.
- stage 22 : imports sans `close(fd)` mais avec release -> mort.
- stage 5 + `HEXORA_HX45_LEAK_IMPORTED=1` (les cl_mem importes ne sont jamais liberes, temporaires liberes) -> vivant, valeurs shadow correctes.

Conclusion : ni `memmove`, ni la fuite de fd, ni les noyaux OpenCL. L'appel **`clReleaseMemObject` sur un `cl_mem` importe DMA-BUF** (Adreno 840) corrompt la memoire du processus et provoque un SIGSEGV differe.

## Correction
Dans `hx45.cpp` :
- cache global `g_imports` (cle : `(st_dev, st_ino, st_size, bytes)` via `fstat`) : chaque buffer DMA-BUF n'est importe qu'une fois, le `cl_mem` est conserve jusqu'a la fin du processus ;
- le `fd` duplique est ferme apres import reussi ;
- `Job::~Job` ne libere plus que les buffers temporaires (`count > imported`) ;
- instrumentation `HEXORA_HX45_STAGE` et logs `HX45 mem` conserves pour diagnostic.

Limite : les cl_mem importes ne sont pas relaches (contournement du bug driver) ; les buffers DMA-BUF restent references jusqu'a la fin du processus. A verifier avant usage production HX45 hors diagnostic.

## Validation appareil (APK SHA256 F8C7173AF50AC7A2BC5893E4FAE6404FF0306AD08D0A47F8EDAAC05DAA1368D2)
- 64 jetons : `ok=true`, 7.02 tok/s, callbacks rows=2, valeurs shadow conformes, `:qwen` vivant.
- 150 jetons demandes : 66 produits (arret naturel), 7.36 tok/s, TTFT 1909 ms, total 10614 ms.
- Logcat `shadow150.log` (PID 25984), outil `49_Hexora_Logcat.py` :
  `callbacks1=1, callbacks2=39, complete_rows1=1, complete_rows2=39, rows2_observed=true, sigsegv_markers=0`.
- 40 callbacks rows=2, 79 lignes `HX45 shadow`, 0 `Fatal signal`, 0 `SIGSEGV`, 0 `HX45 disabled`, 0 `HX45 skip`.
- Aucun nouveau tombstone apres le run (dernier tombstone 23:12, run a 23:20).
- Appareil restaure : `pret (port 8080, generation de controle OK)`, `debug_env.properties` supprime.
