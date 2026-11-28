# BASELINE — Estado Inicial del Repositorio

- **Fecha**: 2026-11-28
- **Commit base**: `e8a7da4bf9af78946fc030a89b069b04303c6b0f` (`movil`)
- **Rama `main`**: `640f999` (`movil` está 25 commits por delante de `main`)
- **Rama de trabajo**: `feat/burdamix-engineering-optimization`

## Verificaciones Base
| Chequeo | Resultado | Detalle |
|---|---|---|
| `pytest -q --tb=short` | PASS | 653 passed, 3 warnings (`MissingConfigurationWarning` de `tekore` en `test_core.py`) en 34.23s |
| `pip check` | PASS | No broken requirements found |
| Python `.venv` | 3.13.17 | `yt-dlp 2026.11.23`, `tekore 6.2.0`, `mutagen 1.48.1`, `eyed3 0.9.9`, `pillow 13.0.0`, `requests 2.34.2`, `flask 3.1.3`, `pywebview 6.2.1`, `moviepy 1.0.3`, `imageio-ffmpeg 0.6.0`, `segno 1.6.6` |
| `yt-dlp-ejs` | NO INSTALADO | Ausente en `.venv` y en `android/app/build.gradle.kts` |
| Android Toolchain | Disponible | Gradle 8.10.2, AGP 8.7.3, Kotlin 2.0.21, Chaquopy 17.2.0, JDK 21.0.12.1, NDK `27.1.12297006`, `adb`, AVD `Medium_Phone_API_37.0` |
| Dispositivo físico Android | BLOCKED | 0 dispositivos físicos conectados en `adb devices -l` |
| Build baseline APK | PASS | `GRADLE_EXIT=0` en 16.19s (`subst B:`), tamaño `60,854,912` bytes (~58.03 MB). Alineación ELF 16 KB: Chaquopy + `libc++_shared.so` = `16384` (OK); `libffmpeg.so` de `youtubedl-android 0.16.0` = `4096` (4 KB). |
| Benchmark baseline biblioteca | PASS | 3.000 cold=17.44s; 10.000 cold=70.05s (2.5 MB JSON); 25.000 cold=169.80s (6.25 MB JSON). Ver `BENCHMARKS.md`. |
