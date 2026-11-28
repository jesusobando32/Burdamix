# MISSION — BURDAMIX ENGINEERING & OPTIMIZATION

- **Objetivo**: Auditar integralmente Burdamix y llevarla al nivel de aplicación musical profesional: rápida, estable, eficiente, escalable (10.000+ canciones), segura y visualmente pulida, manteniendo su identidad visual y funcionalidades actuales.
- **Plataforma prioritaria**: Android (Kotlin + WebView + Chaquopy 17.2.0 / Python 3.13 + Gradle 8.10.2 / AGP 8.7.3).
- **Paridad posterior**: Trasladar todas las mejoras compartidas y compatibles a Windows (PyWebView 6.2.1 / WebView2 / PyInstaller).
- **Rama base de referencia**: `movil` (`e8a7da4bf9af78946fc030a89b069b04303c6b0f`).
- **Rama de trabajo**: `feat/burdamix-engineering-optimization` (creada desde `movil`, sin alterar `main` ni `movil`).
- **Rama de referencia Windows**: `main` (`640f999`).
- **Coordinación**: Antigravity (Líder técnico, terminal `t5` en herdr-core) + Codex (Ingeniero colaborador y auditor independiente, terminal `t4` en herdr-core).

## Criterios de Aceptación Principales
- **P0 Reproductor**: Cero cortes inesperados reproducibles; ciclo de vida independiente de `WebActivity` (Media3 ExoPlayer + MediaSessionService + AudioFocus + BecomingNoisy + EQ + Crossfade).
- **P0 Biblioteca**: Indexación persistente SQLite + FTS5 y virtualización de listas; apertura y búsqueda fluida con 3.000, 10.000 y 25.000 canciones.
- **P0 Motor yt-dlp**: Download Manager centralizado persistente, clasificación granular de errores, circuit breaker sin bypass anti-bot, Centro de Diagnóstico y Reparación en UI sin reinstalar ni perder datos.
- **P0 Almacenamiento**: Persistencia de música en almacenamiento público compartido (`Music/Burdamix`) tras desinstalar, compatibilidad con rutas heredadas y papelera propia de 30 días.
- **P1/P2/P3**: Etiquetado por lotes controlado, reducción medible de RAM/CPU/tráfico puente, UI/UX verificada en escritorio y móvil, seguridad endurecida, CI/CD corregido, paridad Windows y suite completa de pruebas en verde.
