# OpenCL Adreno 840 : test MUL_MAT_ID Q4_0 (experts MoE) sur CPH2747

Date : 2026-12-27. Binaires `E:\hexora\engine\build-opencl\bin`
(`test-backend-ops`, backend `GPUOpenCL`), poussés dans
`/data/local/tmp/hexora-gpu-test`, exécuté sur CPH2747 (Adreno 840, OpenCL 3.0
QUALCOMM build 0842.41).

Commande :
```
./test-backend-ops test -b GPUOpenCL -o MUL_MAT_ID -p "type_a=q4_0,type_b=f32"
```

Résultat :
```
112/112 tests passed
Backend OpenCL: OK
2/2 backends passed
OK
```

- `MUL_MAT_ID` (Q4_0 × F32, experts MoE) est **validé fonctionnellement sur
  Adreno 840** : n_mats=8, n_used=1/2/4, b=0/1, m=512, n=1/4/16/33/129, k=256,
  avec décalages d’IDs (`skip=1`).
- Ce test utilise les **poids de test synthétiques**, pas encore les experts
  Qwen4 tuilés réels ; aucune mesure de débit tok/s GPU n’est faite et le
  backend n’est pas encore intégré dans `:qwen`.
- Cumul OpenCL mesuré : `ADD` 115/117 (2 écarts f16), `MUL_MAT` Q4_0 122/122,
  `MUL_MAT_ID` Q4_0 112/112.
- Étape suivante : intégrer `libggml-opencl.so` dans le processus `:qwen` avec
  activation optionnelle, puis test sur les vrais experts Q4_0 Qwen4
  (`layer_000.bin`, format tuilé à adapter/vérifier) et comparaison/oracle.
