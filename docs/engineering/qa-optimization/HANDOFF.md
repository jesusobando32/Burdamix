# HANDOFF — Intercambio de Contexto entre Agentes

## Estado Actual
- **Fecha**: 2026-11-28
- **Fase**: 0 -> 1 (Preparación, línea base y arranque de auditoría independiente).
- **Rama activa**: `feat/burdamix-engineering-optimization` (base `movil` `e8a7da4`).
- **Directorio del repo**: `C:\Users\jesus\Desktop\Escritorio\Jesus\Proyectos de programación\Burdamix` (Nota Windows/AGP: usar unidad `subst` ASCII `B:` para builds Android con Gradle/Chaquopy debido al carácter `ó` en `programación`).

## Canales de Coordinación Reales
- **Herdr (`herdr-core`)**: `C:\Users\jesus\AppData\Local\Programs\herdr-core\herdr-core.exe`
  - Antigravity: terminal `t5` (activo, liderando ejecución completa)
  - Codex: terminal `t4` (`codex-cli 0.172.0`). Participó en Fase 1 auditando backend/empaquetado (`utils.py`, `login.py`, `updater.py`, `Burdamix.spec`, `installer.iss`, `requirements.in`, `gui_app.py`) y ejecutando `pytest`; confirmó código muerto de `moviepy` y carreras de concurrencia en temporales. Alcanzó límite de cuota semanal (`You've hit your usage limit... try again at 11:27 PM`) tanto en `GPT-6.2-Sol` como en `GPT-6-Luna` antes de volcar `CODEX_AUDIT.md`. Se conserva la terminal `t4` intacta y se continúa autónomamente con Antigravity y subagentes de revisión independiente.

## Reglas para el Siguiente Agente
1. Leer `PROGRESS.md`, `TASKS.md` y `DECISIONS.md` antes de editar.
2. No modificar `main` ni hacer force-push.
3. No tocar ni borrar `downloads/` reales del usuario.
4. Registrar toda decisión técnica relevante en `DECISIONS.md` y cada verificación real en `TEST_MATRIX.md` y `BENCHMARKS.md`.
