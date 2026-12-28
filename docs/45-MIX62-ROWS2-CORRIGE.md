# mix62 rows=2 corrigé : partage GPU/HTP réel sur Qwen4

Date : 2026-12-28. Correctif : contrôle de géométrie `hx47_launch` aligné sur le
layout réel `[width, rows,1,1]` (condition `ggml_nelements(x)==rows*ne[0]` +
contiguïté, sans exiger `ne[2]==rows`). APK `170C6A75425FC3CC05DB6FEAF3086715ACC8395252C5C24958A91B9EEBE4292B`.

## Mesure 150 jetons demandés, mode mix62 (rows=2)
- `ok=true`, 98 jetons produits (arrêt du modèle), **10,07 tok/s**, prefill
  27,89 tok/s, TTFT 1434 ms, total 10 965 ms.
- Logs HX47 réels (541 lignes) :
  - `HX47 graph layer=0 policy=2 split=6+2 rows=2`
  - `HX47 kick epoch=3` … `HX47 kick epoch=70`
  - `HX47 htp_dispatch dev=HTP0 name=ffn_moe_gate-0 ids=6` (up/down idem)
  - `HX47 cache epoch=70 capacity=32 slots=31,8 hits=0 misses=2 evictions=2 bytes=3538944 row=0`
  - `HX47 joined layer=0 epoch=70 gpu_ids=25,76 pread=3538944 gpu_job_us=4477 wait_us=11226 row=0 rows=2`
  - `HX47 cache ... row=1`, `joined ... gpu_ids=202,180 gpu_job_us=7120 wait_us=11314 row=1 rows=2`
- Comparaison même campagne : control 8,36 tok/s, serial62 7,18 tok/s,
  mix62 rows=2 désormais **10,07 tok/s** (mesure unique, appareil chaud, à
  confirmer en ABBA froid).
- Nettoyage : `debug_env.properties` supprimé, redémarrage propre → app prête.

## Note
La demande 150 jetons s'est arrêtée à 98 (fin de génération naturelle), ce
n'est pas la troncature 128 du pont (relevée à 512).
