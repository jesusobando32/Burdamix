# TEST_MATRIX — Matriz de Verificación y Evidencia

Estados permitidos: `PASS`, `FAIL`, `BLOCKED`, `NOT TESTED`.

| ID | Categoría | Prueba / Escenario | Entorno | Estado | Evidencia / Resultado |
|---|---|---|---|---|---|
| TM-001 | Regresión Python | Suite base (`pytest -q`) | Windows `.venv` Py 3.13 | PASS | 653 passed, 3 warnings en 34.23s (baseline) |
| TM-002 | Dependencias | `pip check` | Windows `.venv` | PASS | No broken requirements found (baseline) |
| TM-003 | Android Build | Compilación APK Debug (`assembleDebug`) | Windows + Gradle 8.10.2 (`subst B:`) | NOT TESTED | En ejecución baseline |
| TM-004 | Reproductor Nativo | Pruebas unitarias / emulador Media3 ExoPlayer | Android Emulador / JVM | NOT TESTED | Pendiente implementación |
| TM-005 | Reproductor Real | Reproducción continua 1h/3h/8h + Bluetooth + teléfono ARM64 físico | Teléfono ARM64 real | BLOCKED | Sin dispositivo físico conectado en `adb devices -l` |
| TM-006 | Biblioteca Escala | Escaneo/consulta/búsqueda 100..25.000 pistas | Windows Python + Playwright | NOT TESTED | Pendiente `bench_library.py` |
| TM-007 | Download Manager | Cola persistente, clasificación errores, circuit breaker, mocks HTTP, protección datos | Pytest | NOT TESTED | Pendiente implementación |
| TM-008 | UI/UX Visual | Capturas desktop y móvil (`?demo`) sin desbordes ni errores consola | Playwright Chromium/Edge | NOT TESTED | Pendiente Fase 4 |
| TM-009 | Seguridad & 16KB | Auditoría puente, paths, FFmpeg, alineación ELF 16KB en APK | Script ELF + Pytest | NOT TESTED | Pendiente Fase 5 |
| TM-010 | Windows Paridad | Arranque `gui_app.py`/Api + suite completa + PyInstaller check | Windows 11 | NOT TESTED | Pendiente Fase 7 |
