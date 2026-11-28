# PROGRESS — Registro Cronológico de Avance

## 2026-11-28 — Fase 0: Preparación y Línea Base
- **Agente**: Antigravity (`t5`).
- **Git**: Rama de trabajo `feat/burdamix-engineering-optimization` creada desde `movil` (`e8a7da4`). `main` en `640f999` (25 commits detrás de `movil`). Árbol inicial limpio.
- **Tests base**: `.\.venv\Scripts\python.exe -m pytest -q --tb=short` -> **653 passed, 3 warnings** en 34.23s (`MissingConfigurationWarning` de `tekore` en `test_core.py`).
- **Dependencias**: `pip check` -> sin conflictos (`yt-dlp 2026.11.23`, `yt-dlp-ejs` NO instalado, `tekore 6.2.0`, `mutagen 1.48.1`, `eyed3 0.9.9`, `pillow 13.0.0`, `requests 2.34.2`, `flask 3.1.3`, `pywebview 6.2.1`, `moviepy 1.0.3`, `imageio-ffmpeg 0.6.0`, `segno 1.6.6`, `pytest 9.2.0`).
- **Herramientas**: Python 3.13.17, Java 21.0.12.1, Gradle 8.10.2, NDK `27.1.12297006`, FFmpeg 9.0, Node v24.12.0, `adb` disponible, AVD `Medium_Phone_API_37.0` disponible (0 dispositivos físicos conectados).
- **Herdr / Codex**: Instancia activa `herdr-core` v0.1.22. Codex en `t4` (`codex-cli 0.172.0`, idle, cuota semanal ~2% restante).
- **En progreso**: Benchmark baseline de biblioteca sintética y compilación baseline APK debug vía unidad `subst`.
