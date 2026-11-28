# Burdamix para Android

Rama de optimización sobre `movil`: la aplicación móvil descarga **en el propio teléfono**, sin PC, y funciona como reproductor **sin internet**.

## Estado Actual Real

La carpeta `android/` contiene ya la aplicación completa integrada sobre la interfaz web compartida (`gui/web`) y el núcleo Python compartido (Chaquopy 17.2.0 / Python 3.13 + FFmpeg empaquetado):

- **Reproductor nativo Media3 (`NativeAudioEngine.kt` + `PlaybackService.kt`)**: basado en `androidx.media3:media3-exoplayer` `1.4.1` (`MediaSessionService`, notificación multimedia con `DefaultMediaNotificationProvider`, controles en pantalla de bloqueo, foco de audio transitorio y ducking, ecualizador de 10 bandas, `LoudnessEnhancer` y crossfade), totalmente independiente de `WebActivity.onDestroy()`.
- **Arranque asíncrono sin ANR (`WebActivity.kt`)**: Python/Chaquopy y FFmpeg se inicializan en un hilo dedicado (`initPool` + `CompletableFuture`) mientras WebView carga inmediatamente la interfaz. El puente JavaScript↔Python usa un pool acotado (`bridgePool` de 4 hilos) y restringe enlaces externos a `https`/`http`.
- **Almacenamiento persistente (`Storage.kt`)**: guarda la música en `Music/Burdamix` del almacenamiento público compartido (sobrevive a desinstalaciones), lee carpetas heredadas (`extraMusicDirs`), exporta vía MediaStore y ofrece diagnóstico/migración desde Ajustes.
- **Escalabilidad, descargas y papelera**: índice SQLite + FTS5 (`library_index.py`), listas DOM virtualizadas (`gui/web/virtual.js`), `DownloadManager` SQLite (`workers=1` en Android), `yt-dlp-ejs` empaquetado, Centro de Diagnóstico en Ajustes y papelera de 30 días con restauración en UI.

## Cómo compilar localmente (Windows con ruta no ASCII)

AGP y Chaquopy fallan si la ruta del proyecto contiene caracteres no ASCII (como `ó` en `programación`). Usa una unidad `subst` ASCII:

```powershell
subst B: "C:\Users\jesus\Desktop\Escritorio\Jesus\Proyectos de programación\Burdamix"
B:\android\gradlew.bat assembleDebug testDebugUnitTest --no-daemon
```

- **Artefacto ARM64 generado**: `android/dist/burdamix-debug-arm64.apk`.
- **APK multi-ABI para emulador x86_64**: añadir `-Pburdamix.abis=arm64-v8a,x86_64`.

## Validación y Limitaciones Documentadas

- **Emulador `Medium_Phone_API_37.0` (`x86_64`)**: validados compilación multi-ABI, instalación (`adb install`), arranque en frío (`TotalTime: 6025 ms`), memoria (`TOTAL PSS = 136,754 KB`), actualización (`adb install -r`, `402 ms`) y `logcat` sin crashes ni ANR.
- **Alineación ELF 16 KB (Android 15/16)**: Python/Chaquopy/OpenSSL/SQLite/`libc++_shared.so` cumplen `16384`/`65536` B; `libffmpeg.so` y `libffprobe.so` (`youtubedl-android 0.16.0`) permanecen en `4096` B por limitación upstream.
- **Pendiente en teléfono ARM64 físico real** (`BLOCKED` por ausencia de dispositivo conectado): reproducción continua 1h/3h/8h con pantalla apagada, desconexión física de Bluetooth/auriculares, comportamiento Doze OEM (Xiaomi/Samsung/Pixel) y handoff Wi-Fi↔4G durante descargas reales. Ver guía paso a paso y matriz completa en [`docs/engineering/qa-optimization/FINAL_REPORT.md`](../docs/engineering/qa-optimization/FINAL_REPORT.md).

## Pruebas automatizadas

```bash
python -m pytest tests/test_android_static.py tests/test_android_bridge_js.py tests/test_web_scripts.py -q
python -m pytest -q
```

## Firma

El APK generado usa la clave debug para pruebas. Para releases reales se debe generar y resguardar un keystore propio fuera del repositorio (`*.keystore` y `*.jks` están ignorados en `.gitignore`).
