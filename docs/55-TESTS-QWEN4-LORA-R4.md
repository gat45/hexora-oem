# 55 - Tests Qwen4 / LoRA R4 et problèmes constatés (2026-12-30)

## 1. Correction du diagnostic test_r4.py
Le C++ embarqué contient déjà `#include <cstdlib>`. L'échec sous Windows/MinGW
(llvm-mingw msvcrt) vient de l'absence des fonctions POSIX `setenv`/`unsetenv`
dans cette bibliothèque C, pas d'un include manquant. Avec un shim `_putenv_s`
côté Windows, le test passe :
`PASS simulated R4 off/on/retry/scale/attach failure/wrong target/conflict`.

## 2. Compilation croisée Android arm64 (NDK r27, fork Mobiinfer-Fix)
- `probe.cpp` compilé en objet arm64 avec `-std=c++17 -Wall -Wextra -Werror`
  contre `include/` et `ggml/include/` du fork : **OK**.
- `unit.cpp` compilé et lié en exécutable arm64 : **OK**.
- `unit_r4_arm64` exécuté sur le CPH2747 avec les adaptateurs synthétiques q4.py
  (`4`, `8`, `cut`) :
  `PASS mock GGML 40 layers rows=1/2, missing layers, buffer reuse, rank/bundle/truncation`.
  => Tests natifs simulés validés sur le vrai CPU ARM64 du téléphone.

## 3. Blocages restants pour la campagne réelle
- Le fork n'émet toujours pas les tenseurs `ffn_out-0..39` ni `result_norm`
  attendus par `probe.cpp` ; lancer la campagne réelle sur les bibliothèques
  actuelles échouerait sur `invalid capture`.
- L'appareil est repassé en état utilisateur **RUNNING_LOCKED** après
  redémarrage : `/data/user/0/com.hexora.harness` (et le pack de 31 Go) est
  inaccessible, `am start com.hexora.harness/.MainActivity` répond
  `Activity class does not exist`. Il faut déverrouiller le CPH2747 avec le PIN
  pour relancer l'app et les mesures réelles.
- `r4.patch` s'applique proprement sur le fork, mais aucune mesure de débit,
  RSS ou non-régression LoRA n'a encore été faite sur le CPH2747.
