# OpenCL chargé dans le processus `:qwen` (backend count 3)

Date : 2026-12-27. Après correction ABI (`get_alloc_size`) et export
`ggml_backend_init` dans `ggml-opencl.cpp` + `<uses-native-library
android:name="libOpenCL.so">` dans le manifeste Android :

Logs réels `:qwen` (APK SHA `0DB4E1CD1ACCEE6CD8B64D811F4E62E3AFBA1AD13F257EBA0BA3E28CEDB8FA83`) :
```
AdrenoVK-0: Vulkan loaded OpenCL driver
ggml_opencl: selected platform: 'QUALCOMM Snapdragon(TM)'
ggml_opencl: device: 'QUALCOMM Adreno(TM) 840 (OpenCL 3.0 Adreno(TM) 840)'
load_backend: loaded OpenCL backend from .../lib/arm64/libggml-opencl.so
Java_com_mobiinfer_demo_LlamaEngine_init: Backend count: 3
ggml device[2]: name=GPUOpenCL desc=QUALCOMM Adreno(TM) 840 type=1 free=6532MiB total=7556MiB
```

- `libggml-opencl.so` (strip 2 078 928 o, SHA `93B2C1010B070A47…`) est
  désormais **chargé automatiquement** par `ggml_backend_load_all_from_path`
  dans `:qwen`, à côté de CPU et HTP (3 backends).
- L'inférence reste sur HTP/Hexagon par défaut (`backend=NPU_HEXAGON`,
  `prêt`) ; aucun placement GPU n'est encore activé.
- Prochain câblage identifié : `moe_runtime.cpp:2090` (`p.devices =
  {htp0, htp1, nullptr}`) / `llama_jni.cpp` pour ajouter GPUOpenCL selon une
  option (`HEXORA_OPENCL`), puis tester les dosages et les vrais experts Qwen4.
