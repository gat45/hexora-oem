# HX39 validé dans `:qwen` : OpenCL optionnel, sans enregistrement global

Date : 2026-12-27. APK SHA `C6E395BAD62060A3D569A32B9C12FCB3CA7FF0A37E7541FBEA9C59CF32211A9A`
(`stage.py --apk` OK, pile GGML de référence sans `libggml-opencl.so` lié,
module `libhx39-opencl.so` staged séparé).

## Bras A — `HEXORA_OPENCL=0`
```
Java_com_mobiinfer_demo_LlamaEngine_init: Backend count: 2
HX39 initial cache=132 lookahead=1 depth=12 refresh=1 opencl=off routed=0
```

## Bras B — `HEXORA_OPENCL=1` (PID neuf)
```
Java_com_mobiinfer_demo_LlamaEngine_init: Backend count: 2
ggml_opencl: device: 'QUALCOMM Adreno(TM) 840 (OpenCL 3.0 Adreno(TM) 840)'
HX39 initial cache=132 lookahead=1 depth=12 refresh=1
  opencl=enumerated device0=QUALCOMM Adreno(TM) 840 routed=0
```

- Chargement à la demande du module uniquement si `HEXORA_OPENCL=1`
  (`dlopen("libhx39-opencl.so")`, énumération sans enregistrement global :
  Backend count reste 2).
- `debug_env.properties` supprimé, redémarrage propre : app prête.
- Aucune soumission GPU / aucun dosage HTP+GPU ni tok/s GPU revendiqué.
  HX45 (DMA-BUF/FastRPC shadow) reste à tester séparément dans une copie dédiée.
