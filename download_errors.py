"""Granular error classification and recovery policy for yt-dlp / FFmpeg / download operations.

Defines the 16 engineering error categories with clear user-facing Spanish messages,
retry eligibility, backoff/circuit-breaker flags, and recovery procedures while keeping
backward compatibility with existing `downloader.reason_category` / `friendly_reason`.
"""
from dataclasses import dataclass
import re


@dataclass(frozen=True)
class ErrorPolicy:
    category: str
    recoverable: bool
    max_retries: int
    should_pause_queue: bool
    triggers_circuit_breaker: bool
    user_message: str
    recovery_action: str
    legacy_category: str = "otro"


ERROR_POLICIES: dict[str, ErrorPolicy] = {
    "no_connection": ErrorPolicy(
        category="no_connection",
        recoverable=True,
        max_retries=2,
        should_pause_queue=True,
        triggers_circuit_breaker=False,
        user_message="No hay conexión a internet. Tus descargas pendientes están guardadas.",
        recovery_action="Comprueba tu Wi-Fi o datos móviles y reanuda la cola.",
        legacy_category="red",
    ),
    "timeout": ErrorPolicy(
        category="timeout",
        recoverable=True,
        max_retries=3,
        should_pause_queue=False,
        triggers_circuit_breaker=False,
        user_message="El servidor tardó demasiado en responder. Se reintentará automáticamente.",
        recovery_action="Esperar unos segundos; si persiste, revisar la velocidad de red.",
        legacy_category="red",
    ),
    "dns": ErrorPolicy(
        category="dns",
        recoverable=True,
        max_retries=2,
        should_pause_queue=True,
        triggers_circuit_breaker=False,
        user_message="No se pudo resolver la dirección del servidor (error de DNS).",
        recovery_action="Verifica tu conexión o cambia de red / DNS y reanuda la cola.",
        legacy_category="red",
    ),
    "http_403": ErrorPolicy(
        category="http_403",
        recoverable=True,
        max_retries=2,
        should_pause_queue=False,
        triggers_circuit_breaker=True,
        user_message="El servidor rechazó temporalmente la descarga (HTTP 403). Probando otra alternativa o pausando.",
        recovery_action="Limpiar caché de yt-dlp o esperar unos minutos antes de reintentar.",
        legacy_category="temporal",
    ),
    "http_429": ErrorPolicy(
        category="http_429",
        recoverable=True,
        max_retries=1,
        should_pause_queue=True,
        triggers_circuit_breaker=True,
        user_message="YouTube ha limitado temporalmente las solicitudes. Tus descargas pendientes están guardadas.",
        recovery_action="Esperar el tiempo indicado (Retry-After) o cambiar de red antes de reanudar.",
        legacy_category="robot",
    ),
    "verification_required": ErrorPolicy(
        category="verification_required",
        recoverable=False,
        max_retries=0,
        should_pause_queue=True,
        triggers_circuit_breaker=True,
        user_message="El proveedor requiere una verificación adicional. Tus descargas pendientes están guardadas.",
        recovery_action="Esperar antes de reanudar o consultar las opciones de acceso autorizadas en Configuración.",
        legacy_category="robot",
    ),
    "unavailable": ErrorPolicy(
        category="unavailable",
        recoverable=False,
        max_retries=0,
        should_pause_queue=False,
        triggers_circuit_breaker=False,
        user_message="Este audio no está disponible (retirado, privado o bloqueado en tu región).",
        recovery_action="Omitir pista o buscar otra versión en el buscador.",
        legacy_category="no_disponible",
    ),
    "access_restricted": ErrorPolicy(
        category="access_restricted",
        recoverable=False,
        max_retries=0,
        should_pause_queue=False,
        triggers_circuit_breaker=False,
        user_message="El contenido tiene restricción de acceso o edad y requiere una sesión autorizada.",
        recovery_action="Opcionalmente usa una sesión autorizada compatible o elige otra versión.",
        legacy_category="edad",
    ),
    "missing_dependency": ErrorPolicy(
        category="missing_dependency",
        recoverable=False,
        max_retries=0,
        should_pause_queue=True,
        triggers_circuit_breaker=False,
        user_message="Falta un componente del motor de descargas. Abre Diagnóstico para revisarlo.",
        recovery_action="Ejecutar «Diagnosticar motor» o actualizar el componente faltante.",
        legacy_category="otro",
    ),
    "extractor_incompatible": ErrorPolicy(
        category="extractor_incompatible",
        recoverable=False,
        max_retries=0,
        should_pause_queue=True,
        triggers_circuit_breaker=False,
        user_message="Un componente del motor de descargas necesita actualizarse para leer este enlace.",
        recovery_action="Comprobar actualizaciones de yt-dlp en Configuración → Motor de descargas.",
        legacy_category="otro",
    ),
    "corrupt_cache": ErrorPolicy(
        category="corrupt_cache",
        recoverable=True,
        max_retries=1,
        should_pause_queue=False,
        triggers_circuit_breaker=False,
        user_message="Detectamos un problema en la caché local del motor de descargas. Puedes repararlo sin perder tus canciones.",
        recovery_action="Ejecutar «Limpiar caché de yt-dlp» o «Reparar motor de descargas».",
        legacy_category="otro",
    ),
    "js_runtime_error": ErrorPolicy(
        category="js_runtime_error",
        recoverable=False,
        max_retries=0,
        should_pause_queue=True,
        triggers_circuit_breaker=False,
        user_message="El motor JavaScript necesario para procesar el enlace falló o no está disponible.",
        recovery_action="Revisar EJS y motor JavaScript en «Diagnosticar motor».",
        legacy_category="otro",
    ),
    "ffmpeg_error": ErrorPolicy(
        category="ffmpeg_error",
        recoverable=True,
        max_retries=1,
        should_pause_queue=False,
        triggers_circuit_breaker=False,
        user_message="No se pudo convertir el audio a MP3 con FFmpeg.",
        recovery_action="Verificar espacio libre y estado de FFmpeg en Diagnóstico; reintentar la pista.",
        legacy_category="otro",
    ),
    "insufficient_storage": ErrorPolicy(
        category="insufficient_storage",
        recoverable=False,
        max_retries=0,
        should_pause_queue=True,
        triggers_circuit_breaker=False,
        user_message="No hay suficiente espacio libre en el dispositivo para guardar la descarga.",
        recovery_action="Libera espacio en el almacenamiento antes de reanudar la cola.",
        legacy_category="otro",
    ),
    "corrupt_file": ErrorPolicy(
        category="corrupt_file",
        recoverable=True,
        max_retries=1,
        should_pause_queue=False,
        triggers_circuit_breaker=False,
        user_message="El archivo descargado llegó incompleto o dañado.",
        recovery_action="Limpiar temporales y reintentar la descarga de la pista.",
        legacy_category="temporal",
    ),
    "unknown": ErrorPolicy(
        category="unknown",
        recoverable=True,
        max_retries=1,
        should_pause_queue=False,
        triggers_circuit_breaker=False,
        user_message="Ocurrió un error inesperado al descargar esta canción.",
        recovery_action="Reintentar la pista o ejecutar «Diagnosticar motor» si se repite.",
        legacy_category="otro",
    ),
}


_RETRY_AFTER_RE = re.compile(r"retry[-_\s]?after[:=\s]+(\d+)", re.IGNORECASE)


def extract_retry_after(text: str) -> int | None:
    """Extract Retry-After seconds from an error string if present."""
    if not text:
        return None
    m = _RETRY_AFTER_RE.search(str(text))
    if not m:
        return None
    try:
        secs = int(m.group(1))
        return max(1, min(secs, 3600))
    except ValueError:
        return None


def classify_error(error) -> ErrorPolicy:
    """Map an exception or error text into one of the 16 structured ErrorPolicy definitions."""
    from exceptions import (
        ConfigVideoLowViewCount,
        SpotifyTrackNotFound,
        YoutubeBlocked,
        YoutubeItemNotFound,
        YoutubeNetworkError,
        YoutubeTransientError,
        YoutubeVideoUnavailable,
    )

    msg = str(error or "")
    lower = msg.lower().replace("’", "'")
    cls_name = type(error).__name__.lower() if error is not None else ""

    if isinstance(error, OSError) and getattr(error, "errno", None) == 28 or any(
        m in lower for m in ("no space left", "disk full", "enospc", "insufficient storage", "espacio insuficiente")
    ):
        return ERROR_POLICIES["insufficient_storage"]

    if any(m in lower for m in ("no module named", "not installed", "cannot import", "executable not found", "ffmpeg not found", "no se encontró ffmpeg")):
        return ERROR_POLICIES["missing_dependency"]

    if "ffmpeg" in lower or ("convert" in lower and ("lame" in lower or "codec" in lower or "salió con" in lower)):
        return ERROR_POLICIES["ffmpeg_error"]

    if any(m in lower for m in ("js runtime", "no supported javascript runtime", "ejs", "quickjs", "deno", "challenge solving failed")):
        return ERROR_POLICIES["js_runtime_error"]

    if any(m in lower for m in ("unable to extract", "requested format is not available", "nsig", "signature", "player response", "please report this issue")):
        return ERROR_POLICIES["extractor_incompatible"]

    if any(m in lower for m in ("cache", "corrupt", "jsondecodeerror", "bad zipfile", "truncated")) and "video" not in lower:
        if "incompleteread" in lower or "truncated" in lower or "moov atom" in lower or "invalid data found" in lower:
            return ERROR_POLICIES["corrupt_file"]
        return ERROR_POLICIES["corrupt_cache"]

    if any(m in lower for m in ("http error 429", "too many requests", "rate-limited", "rate limited")):
        return ERROR_POLICIES["http_429"]

    if isinstance(error, YoutubeBlocked) or any(m in lower for m in ("not a bot", "sign in to confirm you're not a bot", "captcha", "verify you are human", "try again later")):
        return ERROR_POLICIES["verification_required"]

    if "http error 403" in lower or "403 forbidden" in lower:
        return ERROR_POLICIES["http_403"]

    if any(m in lower for m in ("getaddrinfo", "name or service not known", "failed to resolve", "nodename nor servname", "dns")):
        return ERROR_POLICIES["dns"]

    if any(m in lower for m in ("timed out", "timeout", "read timed out")):
        return ERROR_POLICIES["timeout"]

    if isinstance(error, YoutubeNetworkError) or any(
        m in lower for m in ("network is unreachable", "no route to host", "connection refused", "connection reset", "connection aborted", "urlopen error", "ssl:", "sin conexión", "offline")
    ):
        return ERROR_POLICIES["no_connection"]

    if any(m in lower for m in ("confirm your age", "age-restricted", "sign in to confirm your age", "members-only", "cookie", "login required")):
        return ERROR_POLICIES["access_restricted"]

    if isinstance(error, (YoutubeVideoUnavailable, YoutubeItemNotFound, ConfigVideoLowViewCount, SpotifyTrackNotFound)) or any(
        m in lower for m in ("video unavailable", "private video", "not available in your country", "has been removed", "no youtube video matches")
    ):
        return ERROR_POLICIES["unavailable"]

    if isinstance(error, YoutubeTransientError) or any(m in lower for m in ("incompleteread", "remote end closed", "unexpected eof", "http error 5")):
        return ERROR_POLICIES["corrupt_file"] if "incompleteread" in lower or "unexpected eof" in lower else ERROR_POLICIES["http_403"]

    if "permissionerror" in cls_name:
        return ERROR_POLICIES["access_restricted"]

    return ERROR_POLICIES["unknown"]
