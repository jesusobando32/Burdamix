"""Download engine diagnostics, targeted cache cleaning, safe repair, and update checking.

Allows users to diagnose and fix local yt-dlp / FFmpeg / cache issues in one click without
reinstalling the app and without ever touching user songs, playlists, likes, stats, tags, or EQ.
"""
import importlib.metadata
import os
import shutil
import subprocess
import sys
import time

import const
import tempdirs
import updater
import utils
from download_manager import ytdlp_cache_dir


def _dir_size_bytes(path: str) -> int:
    if not path or not os.path.isdir(path):
        return 0
    total = 0
    for root, _, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return total


def _package_version(name: str) -> str | None:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def _detect_js_runtimes() -> list[dict]:
    found = []
    for exe in ("deno", "node", "qjs", "quickjs"):
        path = shutil.which(exe)
        if path:
            found.append({"name": exe, "path": path})
    for pkg in ("quickjs", "quickjs_ng"):
        ver = _package_version(pkg.replace("_", "-"))
        if ver:
            found.append({"name": pkg, "version": ver})
    return found


def _check_ffmpeg() -> dict:
    try:
        cmd = utils.ffmpeg_command()
    except Exception as error:
        return {"ok": False, "command": "", "version": "", "error": str(error)}
    if not cmd:
        return {"ok": False, "command": "", "version": "", "error": "No se encontró el binario de FFmpeg."}
    try:
        done = subprocess.run(
            [cmd, "-version"],
            capture_output=True,
            text=True,
            timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        first_line = (done.stdout or "").splitlines()[0] if done.stdout else ""
        return {"ok": done.returncode == 0, "command": cmd, "version": first_line[:120], "error": "" if done.returncode == 0 else (done.stderr or "")[:200]}
    except (OSError, subprocess.SubprocessError) as error:
        return {"ok": False, "command": cmd, "version": "", "error": str(error)}


def _check_writable(path: str) -> bool:
    try:
        os.makedirs(path, exist_ok=True)
        probe = os.path.join(path, f".burdamix_write_check_{os.getpid()}")
        with open(probe, "w", encoding="utf-8") as f:
            f.write("ok")
        os.remove(probe)
        return True
    except OSError:
        return False


def diagnose(downloads_dir: str, manager=None, busy: bool = False) -> dict:
    """Inspect all download engine components and produce a clear report for both users and technical debugging."""
    platform = os.environ.get("BURDAMIX_PLATFORM") or ("windows" if sys.platform == "win32" else sys.platform)
    try:
        ytdlp_ver = updater.current_ytdlp_version()
    except Exception:
        ytdlp_ver = None

    ejs_ver = _package_version("yt-dlp-ejs")
    js_runtimes = _detect_js_runtimes()
    ffmpeg = _check_ffmpeg()
    cache_path = ytdlp_cache_dir()
    cache_bytes = _dir_size_bytes(cache_path)
    temp_bytes = _dir_size_bytes(tempdirs.ROOT)

    data_path = const.data_dir()
    data_writable = _check_writable(data_path)
    downloads_writable = _check_writable(downloads_dir)

    try:
        disk = shutil.disk_usage(downloads_dir if os.path.isdir(downloads_dir) else data_path)
        free_mb = round(disk.free / (1024 * 1024), 1)
    except OSError:
        free_mb = None

    queue_status = manager.status_summary() if manager is not None else {}

    issues = []
    if not ytdlp_ver:
        issues.append({"severity": "critical", "code": "missing_ytdlp", "message": "yt-dlp no está disponible en este entorno."})
    if not ffmpeg["ok"]:
        issues.append({"severity": "critical", "code": "ffmpeg_error", "message": "FFmpeg no responde correctamente para convertir a MP3."})
    if not downloads_writable:
        issues.append({"severity": "critical", "code": "storage_unwritable", "message": "La carpeta de descargas no tiene permisos de escritura."})
    if free_mb is not None and free_mb < 150:
        issues.append({"severity": "warning", "code": "low_space", "message": f"Queda poco espacio libre ({free_mb} MB)."})
    if not ejs_ver:
        issues.append({"severity": "warning", "code": "missing_ejs", "message": "Falta el paquete yt-dlp-ejs para desafíos recientes de YouTube."})
    if not js_runtimes:
        issues.append({
            "severity": "info" if platform == "android" else "warning",
            "code": "no_js_runtime",
            "message": "No hay un motor JavaScript externo (Deno/Node/QuickJS); algunos enlaces de YouTube pueden requerir alternativas.",
        })
    if queue_status.get("circuit_open"):
        issues.append({
            "severity": "warning",
            "code": "circuit_open",
            "message": queue_status.get("circuit_reason") or "YouTube limitó temporalmente las solicitudes.",
        })

    if any(i["severity"] == "critical" for i in issues):
        overall = "critical"
        summary = "Detectamos un problema en el motor de descargas. Puedes repararlo sin perder tus canciones."
    elif any(i["severity"] == "warning" for i in issues):
        overall = "warning"
        summary = "El motor funciona con avisos. Revisa los detalles si notas fallos."
    else:
        overall = "ok"
        summary = "El motor de descargas está en buen estado y listo para usar."

    return {
        "ok": True,
        "overall": overall,
        "summary": summary,
        "platform": platform,
        "busy": bool(busy),
        "ytdlp": {"installed": bool(ytdlp_ver), "version": ytdlp_ver or "no instalado"},
        "ejs": {"installed": bool(ejs_ver), "version": ejs_ver or "no instalado"},
        "js_runtimes": js_runtimes,
        "ffmpeg": ffmpeg,
        "storage": {
            "downloads_dir": downloads_dir,
            "downloads_writable": downloads_writable,
            "data_dir": data_path,
            "data_writable": data_writable,
            "free_mb": free_mb,
        },
        "cache": {
            "ytdlp_cache_dir": cache_path,
            "ytdlp_cache_kb": round(cache_bytes / 1024, 1),
            "temp_kb": round(temp_bytes / 1024, 1),
        },
        "queue": queue_status,
        "issues": issues,
        "checked_at": time.time(),
    }


def clear_cache(scope: str = "ytdlp", manager=None, media_server=None) -> dict:
    """Safely clear only non-user cache files (`ytdlp`, `search`, `covers`, `temp`, or `all_caches`).
    Never removes user songs, playlists, likes, stats, tags, settings, or Spotify credentials."""
    removed_bytes = 0
    scope = (scope or "ytdlp").lower()

    if scope in ("ytdlp", "all_caches"):
        cdir = ytdlp_cache_dir()
        removed_bytes += _dir_size_bytes(cdir)
        shutil.rmtree(cdir, ignore_errors=True)
        os.makedirs(cdir, exist_ok=True)

    if scope in ("temp", "all_caches"):
        removed_bytes += _dir_size_bytes(tempdirs.ROOT)
        tempdirs.clean_stale(now=time.time() + tempdirs.STALE_AFTER_SECONDS + 1)

    if scope in ("search", "all_caches") and manager is not None:
        manager.clear_search_cache()

    if scope in ("covers", "all_caches") and media_server is not None:
        with media_server._covers_lock:
            media_server._covers.clear()
        cdir = getattr(media_server, "_cover_cache_dir", None)
        if cdir and os.path.isdir(cdir):
            removed_bytes += _dir_size_bytes(cdir)
            shutil.rmtree(cdir, ignore_errors=True)
            os.makedirs(cdir, exist_ok=True)

    return {"ok": True, "scope": scope, "freed_kb": round(removed_bytes / 1024, 1)}


def repair(downloads_dir: str, manager=None, media_server=None, downloader_ref=None) -> dict:
    """Controlled repair of local download engine state without losing pending queue or user data."""
    actions = []
    if downloader_ref is not None:
        try:
            downloader_ref.cancelled.set()
            actions.append("Se detuvieron descargas bloqueadas en curso.")
        except Exception:
            pass

    cleared = clear_cache("ytdlp", manager=manager, media_server=media_server)
    clear_cache("temp", manager=manager, media_server=media_server)
    actions.append(f"Caché local de yt-dlp y temporales limpiados ({cleared['freed_kb']} KB).")

    if manager is not None:
        manager.reset_circuit()
        actions.append("Estado del circuit breaker reiniciado conservando las tareas pendientes.")

    os.makedirs(downloads_dir, exist_ok=True)
    report = diagnose(downloads_dir, manager=manager, busy=False)
    return {
        "ok": True,
        "actions": actions,
        "report": report,
        "message": "Motor de descargas reparado. Tus canciones, playlists y cola pendiente siguen intactas.",
    }


def check_updates(get=None) -> dict:
    """Check official PyPI versions of yt-dlp and yt-dlp-ejs without downloading untrusted binaries."""
    if get is None:
        import requests
        get = requests.get

    platform = os.environ.get("BURDAMIX_PLATFORM") or ("windows" if sys.platform == "win32" else sys.platform)
    try:
        cur_ytdlp = updater.current_ytdlp_version()
    except Exception:
        cur_ytdlp = None
    cur_ejs = _package_version("yt-dlp-ejs")

    def fetch_latest(pkg: str) -> str | None:
        resp = get(f"https://pypi.org/pypi/{pkg}/json", timeout=15)
        if getattr(resp, "status_code", 200) != 200:
            return None
        return (resp.json().get("info") or {}).get("version")

    try:
        latest_ytdlp = fetch_latest("yt-dlp")
        latest_ejs = fetch_latest("yt-dlp-ejs")
    except Exception as error:
        return {"ok": False, "error": f"No pude consultar PyPI ({type(error).__name__}).", "platform": platform}

    ytdlp_outdated = bool(cur_ytdlp and latest_ytdlp and updater._version_key(latest_ytdlp) > updater._version_key(cur_ytdlp))
    ejs_outdated = bool(latest_ejs and (not cur_ejs or updater._version_key(latest_ejs) > updater._version_key(cur_ejs)))

    if platform == "android" and (ytdlp_outdated or ejs_outdated):
        advice = "En Android se requiere actualizar el APK o paquete oficial para integrar las nuevas versiones de forma segura."
    elif ytdlp_outdated or ejs_outdated:
        advice = "Hay una actualización oficial disponible. Puedes aplicar la actualización segura de yt-dlp."
    else:
        advice = "Todos los componentes verificables están al día."

    return {
        "ok": True,
        "platform": platform,
        "ytdlp": {"current": cur_ytdlp or "desconocido", "latest": latest_ytdlp or "desconocido", "update_available": ytdlp_outdated},
        "ejs": {"current": cur_ejs or "no instalado", "latest": latest_ejs or "desconocido", "update_available": ejs_outdated},
        "apk_update_recommended": platform == "android" and (ytdlp_outdated or ejs_outdated),
        "advice": advice,
    }
