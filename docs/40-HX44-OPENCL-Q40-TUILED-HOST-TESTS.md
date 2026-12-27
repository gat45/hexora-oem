# HX44 — Q4_0 tuilé HTP lu directement par OpenCL (tests hôte)

Date : 2026-12-27. Archive `Hexora_HX44_Experts.zip` extraite dans
`E:\temp\opencode\hexora_zips\hx44` (originaux conservés). Test hôte exécuté
avec `bash test.sh /mnt/i/hexora/Mobiinfer-Fix /mnt/e/hexora/third_party/OpenCL-Headers`
(dépôt fork + en-têtes Khronos) :

```
PASS 3072 tiles, 512 gate/up, 2048 down, plan and invalid IDs
PASS mock CL: 2 weight writes, 200 expert calls, failure quarantine, no live buffers
```

- Validation hôte du kernel Q4_0 tuilé (3072 tuiles/expert, gate/up 512,
  down 2048) et du protocole mock OpenCL (2 écritures poids, 200 appels
  experts, quarantaine sur échec, aucun buffer vivant) : **2/2 PASS**.
- Aucun kernel n’est encore connecté au runtime `:qwen` ; aucune mesure
  Adreno réelle ni tok/s GPU revendiquée. `replay.py` nécessite des traces
  calibration/évaluation (matrice 40×8 d’IDs logiques) non fournies ici.
- Le mécanisme lit directement la disposition HTP (tuiles 32×32, 512 o
  quantifiés + 64 o échelles FP16 = 576 o) sans reconversion des 135 Mio.
