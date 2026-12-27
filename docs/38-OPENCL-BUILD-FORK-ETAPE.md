# OpenCL fork : build du backend réussi, intégration `:qwen` encore partielle

Date : 2026-12-27. Apr\u00e8s `cmake` sur le build natif existant avec
`GGML_OPENCL=ON`, `OpenCL_INCLUDE_DIR=E:/hexora/third_party/OpenCL-Headers`,
`OpenCL_LIBRARY=E:/hexora/third_party/opencl/lib/libOpenCL.so`,
`GGML_OPENCL_ADRENO_BIN_KERNELS_FETCH=OFF` :

- correction ABI dans `ggml-opencl.cpp` : ajout de
  `ggml_backend_opencl_buffer_type_get_alloc_size(buft, tensor)` retournant
  `ggml_nbytes(tensor)` (le fork déclare le callback à 2 arguments) ;
- compilation réussie : `bin/libggml-opencl.so` (6 279 056 o, AArch64),
  `NEEDED` = `libggml-base.so`, `libOpenCL.so`, `libm.so`, `libdl.so`, `libc.so` ;
- `libggml.so` ne dépend pas encore de `libggml-opencl.so` : le backend est un
  module optionnel à charger explicitement (ou via `GGML_BACKEND_DL`).
  L'app `:qwen` ne charge pas encore ce module et n'expose pas de drapeau
  d'activation OpenCL ; l'APK et les tests d'inf\u00e9rence mixte CPU/HTP/GPU restent
  \u00e0 faire apr\u00e8s ce c\u00e2blage.
- Aucun test d'inf\u00e9rence GPU n'est revendiqu\u00e9 dans cette passe ; les tests
  isol\u00e9s ant\u00e9rieurs restent : ADD 115/117, MUL_MAT Q4_0 122/122,
  MUL_MAT_ID Q4_0 112/112.
- Sauvegarde de l'ancien `CMakeCache.txt` dans `E:\temp\opencode\CMakeCache.backup`.
