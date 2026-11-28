# Traspaso: estado actual de Burdamix Android y escritorio

Este archivo resume el estado real actual tras la misión **BURDAMIX ENGINEERING & OPTIMIZATION** en la rama `feat/burdamix-engineering-optimization` (basada en `movil`).

## Qué es y qué arquitectura usa

- **Código compartido**: interfaz web en `gui/web/` (HTML/CSS/JS puro + virtualización `virtual.js`) y núcleo Python en la raíz del repo + `gui/` + `apis/`.
- **Windows**: `gui_app.py` (PyWebView 6.2.1 / WebView2).
- **Android (`android/`)**: `WebActivity.kt` (WebView + `WebViewAssetLoader`), `NativeAudioEngine.kt` + `PlaybackService.kt` (Media3 ExoPlayer `1.4.1` en `MediaSessionService`), `Storage.kt` (`Music/Burdamix` + MediaStore + migración), y Python 3.13 dentro de Chaquopy 17.2.0 + FFmpeg + `yt-dlp-ejs`.

## Estado verificado

- **Regresión Python**: **685 passed, 3 warnings** (`pip check` limpio, sin `moviepy`, con `yt-dlp-ejs 0.8.0`).
- **Compilación Android ARM64**: `B:\android\gradlew.bat assembleDebug testDebugUnitTest --no-daemon` en verde (`android/dist/burdamix-debug-arm64.apk`, `68,616,747` bytes, SHA-256 `28D7381EDB2DBBBE2F27367AFACD9DE6745E3727F2BB8B806729A90E5F282DDD`).
- **Emulador Android**: validado en `Medium_Phone_API_37.0` (`arm64-v8a,x86_64`), arranque `6025 ms`, `meminfo` `136,754 KB` PSS, actualización `adb install -r` sin fallos y 0 crashes/ANRs en `logcat`.
- **UI/UX**: Playwright verificó 13 vistas (`?demo` escritorio/móvil/360px) + lista virtualizada de 10.000 pistas (`36` nodos DOM en `71.4 ms`, `0` errores de consola, `0` desbordes).
- **Documentación detallada**: toda la auditoría, decisiones, comparativas de benchmarks, matriz de pruebas e instrucciones para pruebas físicas en ARM64 están en [`../docs/engineering/qa-optimization/FINAL_REPORT.md`](../docs/engineering/qa-optimization/FINAL_REPORT.md).

## Trabajo pendiente para el siguiente paso humano

1. Probar `android/dist/burdamix-debug-arm64.apk` en un teléfono físico ARM64 (ver guía en `FINAL_REPORT.md`).
2. Decidir cuándo fusionar `feat/burdamix-engineering-optimization` en `movil` y cuándo generar una release firmada / instalador Windows final.
