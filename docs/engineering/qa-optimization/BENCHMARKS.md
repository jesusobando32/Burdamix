# BENCHMARKS — Línea Base y Comparativa Antes / Después

## Condiciones de Medición
- **Equipo**: Windows 11 amd64, Python 3.13.17 (`.venv`), almacenamiento local NVMe.
- **Biblioteca sintética**: archivos MP3 mínimos válidos (MPEG-1 Layer III + ID3v2.3) generados en directorio temporal desechable (`scripts/bench_library.py`), sin tocar `downloads/` real.
- **Repeticiones**: 3 por tamaño (mediana y p95).

## Baseline Capturado (`movil` `e8a7da4` — `library.py` sin SQLite)
| Canciones | Cold Scan (s) | Warm Scan Mediana (s) | Búsqueda Lineal p95 (ms) | Payload JSON `library_list` (KB) | Peak Python RAM (MB) |
|---|---|---|---|---|---|
| 100 | 0.7207 | 0.0084 | 0.02 | 25.0 | 0.17 |
| 1.000 | 6.1608 | 0.0680 | 0.20 | 249.9 | 1.66 |
| 3.000 | 17.4442 | 0.2854 | 0.76 | 749.8 | 4.95 |
| 5.000 | 31.5610 | 0.3466 | 1.34 | 1249.6 | 8.25 |
| 10.000 | 70.0471 | 0.7028 | 2.47 | 2499.2 | 16.62 |
| 25.000 | 169.8019 | 1.9035 | 8.11 | 6248.1 | 42.15 |

> **Nota crítica de arquitectura**: En el diseño original sin persistencia SQLite (`Library._known` solo en memoria), **cada arranque en frío de la app** ejecutaba `cold_scan` completo (70.0s en PC para 10.000 canciones, 169.8s para 25.000; mucho mayor en almacenamiento flash móvil + Chaquopy) y enviaba **2.5 MB – 6.2 MB de JSON** al WebView generando **10.000 – 25.000 nodos DOM** de golpe.

## Tabla Comparativa (Baseline vs Optimizado)
Se actualizará tras ejecutar los benchmarks posteriores a la optimización de Fase 2–3.
