# BENCHMARKS — Línea Base y Comparativa Antes / Después

## Condiciones de Medición
- **Equipo**: Windows 11 amd64, Python 3.13.17 (`.venv`), almacenamiento local NVMe.
- **Biblioteca sintética**: archivos MP3 mínimos válidos (MPEG-1 Layer III + ID3v2.3) generados en directorio temporal desechable (`scripts/bench_library.py`), sin tocar `downloads/` real.
- **Baseline**: 3 repeticiones por tamaño sobre el commit base `movil` (`e8a7da4`).
- **Optimizado**: 2 repeticiones por tamaño (`--sizes 100,1000,3000,5000,10000,25000 --repeats 2`) sobre la implementación con `LibraryIndex` (SQLite + FTS5) y paginación.

---

## Baseline Capturado (`movil` `e8a7da4` — `library.py` sin SQLite)
| Canciones | Cold Scan (s) | Warm Scan Mediana (s) | Búsqueda Lineal p95 (ms) | Payload JSON `library_list` (KB) | Peak Python RAM (MB) |
|---|---|---|---|---|---|
| 100 | 0.7207 | 0.0084 | 0.02 | 25.0 | 0.17 |
| 1.000 | 6.1608 | 0.0680 | 0.20 | 249.9 | 1.66 |
| 3.000 | 17.4442 | 0.2854 | 0.76 | 749.8 | 4.95 |
| 5.000 | 31.5610 | 0.3466 | 1.34 | 1249.6 | 8.25 |
| 10.000 | 70.0471 | 0.7028 | 2.47 | 2499.2 | 16.62 |
| 25.000 | 169.8019 | 1.9035 | 8.11 | 6248.1 | 42.15 |

> **Nota crítica de arquitectura anterior**: Sin persistencia SQLite, cada arranque en frío de la app debía ejecutar `cold_scan` completo (70.05s en PC para 10.000 canciones, 169.80s para 25.000) y transferir 2.5 MB – 6.2 MB de JSON al WebView generando todos los nodos DOM de golpe.

---

## Medición Post-Optimización (`feat/burdamix-engineering-optimization` — `LibraryIndex` SQLite + FTS5)
| Canciones | Cold Scan Inicial (s) | Warm Scan Mediana (s) | Cold Quick Boot SQLite (s) | Incremental Scan sin cambios (s) | FTS5 Search p95 (ms) | Payload Paginado 100 filas (KB) | Peak Python RAM Indexación (MB) |
|---|---|---|---|---|---|---|---|
| 100 | 0.5906 | 0.0086 | 0.0055 | 0.0194 | 1.79 | 25.0 | 0.33 |
| 1.000 | 5.7416 | 0.0912 | 0.0187 | 0.1925 | 3.90 | 25.1 | 3.15 |
| 3.000 | 16.8540 | 0.2400 | 0.0598 | 0.5588 | 4.70 | 25.3 | 9.69 |
| 5.000 | 31.8877 | 0.6138 | 0.0921 | 0.9199 | 7.95 | 25.9 | 16.48 |
| 10.000 | 68.4246 | 0.8713 | 0.2095 | 1.8586 | 17.83 | 26.1 | 31.72 |
| 25.000 | 162.6854 | 1.8040 | 0.4931 | 4.4943 | 53.68 | 26.1 | 83.71 |

---

## Tabla Comparativa (Baseline vs Optimizado — Arranque en Frío y Transferencia al WebView)
| Escala | Arranque en frío Baseline (`cold_scan`) | Arranque en frío Optimizado (`cold_quick_boot` desde SQLite) | Aceleración Arranque | Payload inicial JSON Baseline | Payload Paginado Optimizado (100 filas) | Reducción de Payload Puente |
|---|---|---|---|---|---|---|
| 100 | 0.7207 s | 0.0055 s | **131x** | 25.0 KB | 25.0 KB | 0 % (ya cabe en 1 página) |
| 1.000 | 6.1608 s | 0.0187 s | **329x** | 249.9 KB | 25.1 KB | **-90.0 %** |
| 3.000 | 17.4442 s | 0.0598 s | **292x** | 749.8 KB | 25.3 KB | **-96.6 %** |
| 5.000 | 31.5610 s | 0.0921 s | **343x** | 1249.6 KB | 25.9 KB | **-97.9 %** |
| 10.000 | 70.0471 s | 0.2095 s | **334x** | 2499.2 KB | 26.1 KB | **-99.0 %** |
| 25.000 | 169.8019 s | 0.4931 s | **344x** | 6248.1 KB | 26.1 KB | **-99.6 %** |

---

## Benchmarks UI / WebView (Playwright Chromium — `?demo`)
Escenario de estrés de **10.000 pistas sintéticas** en `scripts/ui_audit_playwright.py` (`docs/engineering/qa-optimization/screenshots/after/report.json`):
- Tiempo total de montaje y renderizado de lista 10.000 canciones (`virtual_10k`): **`71.4 ms`**
- Nodos `.lib-row` montados en el DOM en la parte superior: **`36`** (vs ~10.000 sin virtualización)
- Nodos `.lib-row` montados tras hacer scroll a `250.000 px`: **`36`** (`firstRenderedIndex = "4018"`, `visibleIndex = "4032"`)
- Errores de consola y errores de página: **`0`**
- Desbordes horizontales en 13 vistas (desktop `1366x820`, móvil `390x844`, estrecho `360x740`): **`0`**
- Objetivos táctiles menores de lo recomendado en móvil (`smallTargetsCount`): **`0`**

---

## Métricas de APK y Emulador Android (`Medium_Phone_API_37.0`)
| Métrica | Baseline (`movil` `e8a7da4`) | Optimizado (`feat/burdamix-engineering-optimization`) | Observación |
|---|---|---|---|
| Tamaño APK Debug ARM64 | 60,854,912 bytes (~58.03 MB) | 68,616,747 bytes (~65.44 MB) | Incluye Media3 `1.4.1`, `yt-dlp-ejs 0.8.0` y nuevas vistas/lógica; `moviepy` retirado de dependencias Python |
| Tiempo compilación `assembleDebug` | 16.19 s | 22 s (ARM64) / 1m 02s (multi-ABI `arm64-v8a,x86_64`) | Compilado limpio vía `subst B:` |
| Arranque en frío (`am start -W`) | No medido en baseline | `TotalTime: 6025 ms` | Emulador `Medium_Phone_API_37.0` x86_64, UI carga sin bloqueo de Python/FFmpeg |
| Reinstalación / Upgrade (`adb install -r`) | No medido en baseline | `Success` (relanzamiento `402 ms`) | Conserva datos sin errores de firma/esquema |
| Memoria proceso (`dumpsys meminfo app.burdamix`) | No medido en baseline | `TOTAL PSS = 136,754 KB` (~133.5 MB) | WebView + Python 3.13 Chaquopy activos; 0 crashes/ANRs en `logcat` |
