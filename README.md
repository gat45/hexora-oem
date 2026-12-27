# hexora-oem

Code Kotlin (.kt) de l'application Android **Hexora Harness** (sans les modèles ni les binaires).

## Fichiers

- `android-app/app/src/main/java/com/hexora/harness/BridgeService.kt` — pont natif loopback (AICore ML Kit, OCR, root su, TTS, STT, thermique, traduction OEM, presse-papiers, overlay) + démarrage du backend Node embarqué (namespace global).
- `MainActivity.kt` — WebView plein écran, sélecteur de fichiers, jeton local automatique.
- `OverlayService.kt` — bouton flottant déplaçable.
- `OemTranslate.kt` / `TranslateProxyActivity.kt` — traduction OEM ColorOS.

Aucun modèle de langage, poids ou binaire n'est inclus dans ce dépôt.
