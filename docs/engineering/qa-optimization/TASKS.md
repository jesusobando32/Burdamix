# TASKS — Distribución y Seguimiento de Tareas

| ID | Prioridad | Fase | Descripción | Responsable | Estado | Evidencia / Commit |
|---|---|---|---|---|---|---|
| T-001 | P0 | 0 | Rama de trabajo, `docs/engineering/qa-optimization/`, baseline pytest & APK | Antigravity | Completado | Rama `feat/burdamix-engineering-optimization` desde `movil` (`e8a7da4`), `BASELINE.md` |
| T-002 | P0 | 0 | Script reproducible `scripts/bench_library.py` y medición baseline (100..25k canciones) | Antigravity | Completado | `5ea5581`, `BENCHMARKS.md` |
| T-003 | P0 | 1 | Auditoría independiente backend/concurrencia/seguridad/Windows | Codex (`t4`) + Antigravity | Completado | Codex `t4` auditó backend/deps/concurrencia (`CDX-001`, `CDX-002`) hasta agotar cuota semanal (`11:27 PM`); Antigravity consolidó hallazgos y auditó el diff `movil..HEAD` |
| T-004 | P0 | 1 | Auditoría independiente Android/WebView/UI/apis/CI (`AUDIT.md`) | Antigravity | Completado | `AUDIT.md` (`AGY-001`..`AGY-014`) |
| T-005 | P0 | 2 | Motor de reproducción nativo Media3/ExoPlayer + `PlaybackService` persistente + EQ/Crossfade | Antigravity | Completado | `0d00644`, `57a2d10` |
| T-006 | P0 | 2 | Índice SQLite + FTS5 incremental (`library_index.py`) y caché en disco de portadas | Antigravity | Completado | `0d00644`, `5ea5581` (`test_library_index.py`) |
| T-007 | P0 | 2 | Virtualización de listas (`virtual.js`) y optimización `crate.js` / `player.js` | Antigravity | Completado | `57a2d10`, `25a840b` |
| T-008 | P0 | 2 | Download Manager centralizado + clasificación de errores + recuperación/diagnóstico yt-dlp | Antigravity | Completado | `0d00644`, `57a2d10`, `5ea5581` (`test_download_manager.py`) |
| T-009 | P0 | 2 | Almacenamiento seguro persistente en Android (`Storage.kt`) y papelera de 30 días | Antigravity | Completado | `0d00644`, `57a2d10`, `5ea5581` (`test_trash_30d.py`) |
| T-010 | P1 | 3 | Completado inteligente de etiquetas por lotes con cola persistente y pausa/reanudación | Antigravity | Completado | `0d00644`, `57a2d10`, `5ea5581` (`test_tags_batch.py`) |
| T-011 | P1 | 3 | Optimización profunda de Android (arranque diferido, polling, bridge, RAM, CPU, batería) | Antigravity | Completado | `0d00644`, `57a2d10`, `dumpsys meminfo` 133.5 MB |
| T-012 | P1 | 4 | Auditoría visual Playwright (`?demo` desktop y móvil) y correcciones UI/UX | Antigravity | Completado | `25a840b` (`scripts/ui_audit_playwright.py`, `0` errores consola, `0` overflow) |
| T-013 | P2 | 5 | Auditoría dependencias (`moviepy`, `yt-dlp-ejs`, 16 KB ELF), seguridad y `.github/workflows/android.yml` | Codex (`t4`) + Antigravity | Completado | `ee69475`, `5ea5581` (`test_security_audit.py`, `pip check` limpio) |
| T-014 | P0 | 6 | Validación Android (APK ARM64+x86_64, emulador, logcat, meminfo, benchmarks) | Antigravity | Completado (emulador + ARM64 build) | `burdamix-debug-arm64.apk` compilado y verificado; emulador `Medium_Phone_API_37.0` OK; teléfono físico ARM64 marcado `BLOCKED` |
| T-015 | P2 | 7 | Paridad Windows (tests, PyWebView/Api, PyInstaller spec, verificación completa) | Antigravity | Completado | `Api()` headless OK, `compile(Burdamix.spec)` OK, 685 tests pasando |
| T-016 | P0 | 8-9 | Revisión final, benchmarks finales, actualización docs y `FINAL_REPORT.md` | Antigravity | Completado | Commit de cierre documentación + verificación final |
