# 52 - Campagne ABBA froide 150 jetons : control / serial62 / mix62

Date : 2026-12-28. APK : SHA256 4ABBB3269B221E43352A6807985954B2F0E15AA94E664BA23CC582C439BC193D.
Appareil CPH2747, `HEXORA_ALLOC_FNV=off`, `HEXORA_OPENCL=1`, PID neuf par bras,
`HEXORA_HX45` = control / serial62 / mix62. Meme prompt, `max_tokens=150`,
`temperature=0.6`. Capture logcat continue par PID (sans `logcat -c`).

## Ordre ABCCBA
| Bras | idx | PID | jetons | decode tok/s | TTFT ms | total ms | finish |
|---|---:|---:|---:|---:|---:|---:|---|
| control | 1 | 11842 | 72 | 7.52 | 2314 | 11628 | stop |
| serial62 | 1 | 13739 | 81 | 6.42 | 2085 | 15014 | stop |
| mix62 | 1 | 16257 | 74 | 5.22 | 2432 | 16587 | stop |
| mix62 | 2 | 18045 | 79 | 5.28 | 2164 | 16998 | stop |
| serial62 | 2 | 19918 | 85 | 6.80 | 2245 | 14701 | stop |
| control | 2 | 21262 | 130 | 8.60 | 2568 | 17455 | stop |

Moyennes `decode_tps` : control 8.06, serial62 6.61, mix62 5.25.
Les longueurs naturelles different (72-130 jetons) ; `decode_tps` est calcule
sur les intervalles visibles. Dans cette campagne a PID neuf, mix62 est plus
lent que serial62 et control (la mesure unique precedente de 10.07 tok/s n'est
pas reproduite).

## Rejeu / recouvrement (outils du kit HX47)
Tous les bras serial62/mix62 passent `replay.py` et `overlap.py` sans erreur.

| Log | paires | praed observe | LRU32 simule | steps | dispatch ids=6 | wait median us | overlap somme us | max overlap us |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| serial62_1 | 84 | 184025088 | 184025088 | 69 | 207 | 12797 | 0 | 0 |
| serial62_2 | 94 | 198180864 | 198180864 | 73 | 219 | 12382 | 0 | 0 |
| mix62_1 | 76 | 169869312 | 169869312 | 61 | 183 | 15436 | 13297 | 2591 |
| mix62_2 | 86 | 178716672 | 178716672 | 67 | 201 | 11803 | 4911 | 870 |

- `observed_pread == simulated_lru[32]` pour les 4 runs : cache 32 coherent.
- `htp_dispatch_messages = 3 * steps` (gate/up/down, ids=6).
- Recouvrement hote mesurable seulement en mix62 (jusqu'a 2.59 ms) ; pas de
  recouvrement materiel GPU/HTP mesure (pas de CSV d'horloge calibree).

## Oracle 40 couches
Non realise. Seule la couche 0 rang 7 dispose du shadow HX45 (IDs/slots/weights
et reference CPU) ; aucun oracle CPU 40 couches n'existe dans le fork. Les
chiffres ci-dessus ne constituent pas une validation numerique des 40 couches.
