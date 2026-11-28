"""What the Android WebView talks to. WebActivity calls `start(...)` once, then `methods()` once and `call(name, args_json)` for
every call of the page; both go through bridge.py (copied from gui/bridge.py at build time), the same rules as the desktop window.

The Api is the program's own `gui.backend.Api`. Only what Windows did differently is replaced here: where the data and the songs
live, which ffmpeg converts, what deleting a song means (30-day own trash bin), and resolving track paths for the native
Media3 playback service without exposing local paths to JavaScript.
"""
import json
import os
import shutil
import time

import bridge

HIDDEN = ("attach_window",)

_api = None


def _open_url(url, *ignored):
    """webbrowser.open for Android: the system opens the link (Kotlin side: Platform.openUrl)."""
    from java import jclass
    return bool(jclass("app.burdamix.Platform").openUrl(url))


def _purge_old_trash(trash_dir, max_age_seconds=30 * 86400):
    """Remove items left in the app's own trash bin for more than 30 days."""
    if not os.path.isdir(trash_dir):
        return
    now = time.time()
    for name in os.listdir(trash_dir):
        full = os.path.join(trash_dir, name)
        try:
            if now - os.path.getmtime(full) > max_age_seconds:
                if os.path.isdir(full):
                    shutil.rmtree(full, ignore_errors=True)
                else:
                    os.remove(full)
        except OSError:
            pass


def start(files_dir, music_dir, ffmpeg, lib_dirs, share_dir=None, cache_dir=None, extra_music_dirs=None):
    """Prepares the environment and creates the Api. Must be called before the page loads."""
    global _api
    os.environ["BURDAMIX_PLATFORM"] = "android"
    if share_dir:
        os.environ["BURDAMIX_SHARE_DIR"] = share_dir
    if cache_dir:
        os.environ["BURDAMIX_CACHE_DIR"] = cache_dir
    if extra_music_dirs:
        os.environ["BURDAMIX_EXTRA_MUSIC_DIRS"] = extra_music_dirs
    os.environ["XDG_CONFIG_HOME"] = files_dir
    os.environ["BURDAMIX_FFMPEG"] = ffmpeg
    os.environ["LD_LIBRARY_PATH"] = lib_dirs + (":" + os.environ["LD_LIBRARY_PATH"] if os.environ.get("LD_LIBRARY_PATH") else "")
    os.makedirs(music_dir, exist_ok=True)

    import webbrowser
    webbrowser.open = _open_url

    import const
    const.DOWNLOADS_DIR = music_dir
    import trash
    import login
    login.USE_THREAD_SERVER = True
    from gui.backend import Api

    trash_dir = os.path.join(files_dir, "Burdamix", "papelera")
    _purge_old_trash(trash_dir)

    def move_to_trash(path):
        """Move song to the app's own 30-day bin with metadata sidecar for restoration."""
        if not isinstance(path, str) or not os.path.isfile(path):
            raise trash.TrashError("El archivo ya no está en su sitio.")
        os.makedirs(trash_dir, exist_ok=True)
        stamp = int(time.time())
        base = os.path.basename(path)
        dest = os.path.join(trash_dir, f"{stamp}-{base}")
        shutil.move(path, dest)
        meta = {"original_path": path, "deleted_at": stamp, "name": base}
        try:
            with open(dest + ".meta.json", "w", encoding="utf-8") as mf:
                json.dump(meta, mf, ensure_ascii=False)
        except OSError:
            pass

    _api = Api()
    _api._trash = move_to_trash
    _api._trash_dir = trash_dir
    _api.open_folder = lambda path=None: False


def methods():
    """The names the page may call, as JSON text."""
    return json.dumps(bridge.methods(_api, HIDDEN))


def call(name, args_json):
    return bridge.call(_api, name, args_json, HIDDEN)


def resolve_tracks(ids_json):
    """Resolve track IDs to local file paths & metadata for Kotlin's NativeAudioEngine."""
    if _api is None:
        return "[]"
    try:
        ids = json.loads(ids_json) if isinstance(ids_json, str) else list(ids_json or [])
    except ValueError:
        return "[]"
    out = []
    lib = getattr(_api, "_library", None)
    media = getattr(_api, "_media", None)
    by_id = {t["id"]: t for t in lib.listing()} if lib else {}
    for tid in ids:
        if not isinstance(tid, str):
            continue
        path = lib.path_of(tid) if lib else None
        if not path:
            continue
        t = by_id.get(tid, {})
        cover_url = f'{media.cover_url(tid)}?v={int(t.get("added", 0))}' if (media and media.port and t.get("cover")) else ""
        out.append({
            "id": tid,
            "path": path,
            "title": t.get("title", ""),
            "artist": t.get("artist", ""),
            "album": t.get("album", ""),
            "duration": int(t.get("duration", 0) or 0),
            "cover_url": cover_url,
        })
    return json.dumps(out, ensure_ascii=False)
