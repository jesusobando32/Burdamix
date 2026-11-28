"""Detector for corrupt, empty, or truncated audio files in the library."""
import os
import subprocess

import tagwriter
import utils
from pathutils import long_path

MIN_VALID_BYTES = 2048


def _no_window_kwargs() -> dict:
    if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def _deep_ffmpeg_error(path: str, timeout: float = 15.0) -> str | None:
    try:
        proc = subprocess.run(
            [utils.ffmpeg_command(), "-v", "error", "-i", long_path(path), "-f", "null", "-"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            **_no_window_kwargs(),
        )
    except (OSError, subprocess.SubprocessError) as err:
        return f"No se pudo decodificar ({type(err).__name__})"
    stderr = (proc.stderr or "").strip()
    if proc.returncode != 0 or stderr:
        first = stderr.splitlines()[0].strip() if stderr else f"Código FFmpeg {proc.returncode}"
        return f"Audio dañado o cortado: {first[:120]}"
    return None


def scan_corrupt(tracks: list[dict], path_of, deep: bool = False, cancel_event=None) -> dict:
    """Scan library files for zero-byte, unreadable, malformed, or (with deep=True) FFmpeg decode errors."""
    broken = []
    scanned = 0
    for t in tracks:
        if cancel_event and cancel_event.is_set():
            break
        tid = t.get("id")
        if not tid:
            continue
        path = t.get("path") or path_of(tid)
        scanned += 1
        reason = None
        size = 0

        if not path or not os.path.isfile(long_path(path)):
            reason = "Archivo no encontrado o inaccesible"
        else:
            try:
                size = os.path.getsize(long_path(path))
            except OSError:
                reason = "No se pudo leer el archivo"
            if reason is None and size < MIN_VALID_BYTES:
                reason = f"Archivo vacío o truncado ({size} B)"
            if reason is None:
                try:
                    tags = tagwriter.read_tags(path)
                    if (tags.duration or 0) <= 1.0:
                        reason = f"Duración inválida ({round(tags.duration or 0, 1)} s)"
                except Exception:
                    reason = "Cabecera o etiquetas corruptas"
            if reason is None and deep:
                reason = _deep_ffmpeg_error(path)

        if reason:
            broken.append({
                "id": tid,
                "title": t.get("title") or os.path.basename(path or "") or "Desconocido",
                "artist": t.get("artist") or "",
                "album": t.get("album") or "",
                "kind": t.get("kind") or "other",
                "group": t.get("group") or "",
                "size_kb": round(size / 1024, 1),
                "reason": reason,
            })

    return {"ok": True, "scanned": scanned, "deep": bool(deep), "items": broken}
