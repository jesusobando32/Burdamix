# TASKS — Distribución y Seguimiento de Tareas

| ID | Prioridad | Fase | Descripción | Responsable | Estado |
|---|---|---|---|---|---|
| T-001 | P0 | 0 | Rama de trabajo, `docs/engineering/qa-optimization/`, baseline pytest & APK | Antigravity | En progreso |
| T-002 | P0 | 0 | Script reproducible `scripts/bench_library.py` y medición baseline (100..25k canciones) | Antigravity | Pendiente |
| T-003 | P0 | 1 | Auditoría independiente backend/concurrencia/seguridad/Windows (`CODEX_AUDIT.md`) | Codex (`t4`) | Pendiente de envío |
| T-004 | P0 | 1 | Auditoría independiente Android/WebView/UI/apis/CI (`AUDIT.md`) | Antigravity | Pendiente |
| T-005 | P0 | 2 | Motor de reproducción nativo Media3/ExoPlayer + `PlaybackService` persistente + EQ/Crossfade | Antigravity | Pendiente |
| T-006 | P0 | 2 | Índice SQLite + FTS5 incremental (`library_index.py`) y caché en disco de portadas | Codex / Antigravity | Pendiente |
| T-007 | P0 | 2 | Virtualización de listas (`virtual.js`) y optimización `crate.js` / `player.js` | Antigravity | Pendiente |
| T-008 | P0 | 2 | Download Manager centralizado + clasificación de errores + recuperación/diagnóstico yt-dlp | Codex / Antigravity | Pendiente |
| T-009 | P0 | 2 | Almacenamiento seguro persistente en Android (`Storage.kt`) y papelera de 30 días | Antigravity | Pendiente |
| T-010 | P1 | 3 | Completado inteligente de etiquetas por lotes con cola persistente y prioridad de reproducción | Codex / Antigravity | Pendiente |
| T-011 | P1 | 3 | Optimización profunda de Android (arranque diferido, polling, bridge, RAM, CPU, batería) | Antigravity | Pendiente |
| T-012 | P1 | 4 | Auditoría visual Playwright (`?demo` desktop y móvil) y correcciones UI/UX | Antigravity | Pendiente |
| T-013 | P2 | 5 | Auditoría dependencias (`moviepy`, `yt-dlp-ejs`, 16 KB ELF), seguridad y `.github/workflows/android.yml` | Antigravity / Codex | Pendiente |
| T-014 | P0 | 6 | Validación Android (APK ARM64+x86_64, emulador, logcat, meminfo, gfxinfo, benchmarks) | Antigravity | Pendiente |
| T-015 | P2 | 7 | Paridad Windows (tests, PyWebView/Api, PyInstaller spec, verificación completa) | Codex / Antigravity | Pendiente |
| T-016 | P0 | 8-9 | Revisión cruzada final, benchmarks finales, actualización docs y `FINAL_REPORT.md` | Ambos | Pendiente |
