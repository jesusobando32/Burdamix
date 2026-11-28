# Traspaso: estado actual de Burdamix Android (`movil` v0.5.0-prueba) y escritorio

Este archivo resume el estado actual en la rama `movil` tras integrar las mejoras de ingeniería, Media3, SQLite + FTS5 y escalabilidad sobre la base `0.4.0` (escáner QR, paleta de 16 tonos, `KeepAliveService` y almacenamiento en `Music/Burdamix`).

## Qué es y qué arquitectura usa

- **Código compartido**: interfaz web en `gui/web/` (HTML/CSS/JS puro + virtualización `virtual.js` + paleta `theme.js`) y núcleo Python en la raíz del repo + `gui/` + `apis/`.
- **Windows**: `gui_app.py` (PyWebView 6.2.1 / WebView2) en `main`.
- **Android (`android/`)**: `WebActivity.kt` (WebView + `WebViewAssetLoader` + escáner QR), `NativeAudioEngine.kt` + `PlaybackService.kt` (Media3 ExoPlayer `1.4.1` en `MediaSessionService`), `KeepAliveService.kt`, `Storage.kt` (`Music/Burdamix` + MediaStore + migración), y Python 3.13 dentro de Chaquopy 17.2.0 + FFmpeg + `yt-dlp-ejs`.

## Estado verificado

- **Regresión Python y tests Android**: suite completa en verde (ver `docs/engineering/qa-optimization/TEST_MATRIX.md`).
- **Compilación Android ARM64**: `B:\android\gradlew.bat assembleDebug testDebugUnitTest --no-daemon` (`0.5.0-movil-prueba`, `versionCode = 6`).
- **Documentación detallada**: auditoría, decisiones, comparativas de benchmarks, matriz de pruebas y guía para pruebas físicas en ARM64 en [`../docs/engineering/qa-optimization/FINAL_REPORT.md`](../docs/engineering/qa-optimization/FINAL_REPORT.md).

## Trabajo pendiente para el siguiente paso humano

1. Instalar el APK `Burdamix-prueba-arm64.apk` en un teléfono físico ARM64 y validar audio continuo con pantalla apagada, auriculares Bluetooth/cable, migración de `Music/Burdamix` y descargas en red móvil/Wi-Fi.
2. En releases de producción futuras, firmar con un keystore propio seguro y evaluar reemplazo de `libffmpeg.so` (actualmente 4 KB ELF en `youtubedl-android 0.16.0`) por un binario alineado a 16 KB.
