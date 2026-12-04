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


def migrate_music(old_dir, new_dir, renamed=None):
    """Moves the songs of the app's private folder to the public Music/Burdamix (the user can see it in any file manager).
    `renamed(old_path, new_path)` is told of every song moved: likes and playlists point at paths. A song that already exists in the
    new folder is never overwritten (it stays where it was). Returns how many songs moved."""
    if not old_dir or not os.path.isdir(old_dir) or os.path.abspath(old_dir) == os.path.abspath(new_dir):
        return 0
    moved = 0
    for root, _, names in os.walk(old_dir):
        for name in names:
            source = os.path.join(root, name)
            target = os.path.join(new_dir, os.path.relpath(source, old_dir))
            if os.path.exists(target):
                continue
            try:
                os.makedirs(os.path.dirname(target), exist_ok=True)
                shutil.move(source, target)
            except OSError:
                continue                                # the song stays in the old folder: the next launch tries again
            moved += 1
            if renamed:
                renamed(source, target)
    for root, folders, names in os.walk(old_dir, topdown=False):       # the empty folders left behind
        if root != old_dir and not os.listdir(root):
            try:
                os.rmdir(root)
            except OSError:
                pass
    return moved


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


def start(files_dir, music_dir, ffmpeg, lib_dirs, share_dir=None, old_music_dir=None, cache_dir=None, extra_music_dirs=None, app_version=None):
    """Prepares the environment and creates the Api. Must be called before the page loads."""
    global _api
    os.environ["BURDAMIX_PLATFORM"] = "android"
    if not os.environ.get("BURDAMIX_DEVICE_NAME"):
        try:
            from java import jclass
            model = str(jclass("android.os.Build").MODEL or "").strip()
            if model:
                os.environ["BURDAMIX_DEVICE_NAME"] = model
        except Exception:
            pass
    if app_version:
        os.environ["BURDAMIX_APP_VERSION"] = str(app_version)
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
    if old_music_dir:
        migrate_music(old_music_dir, music_dir, _api._collections.renamed)

    def open_folder(path=None):
        """The system's file manager at the songs' folder (Platform.openFolder); False when no app can show it."""
        from java import jclass
        return bool(jclass("app.burdamix.Platform").openFolder(path or _api._downloads_dir()))

    _api.open_folder = open_folder

    def _is_on_wifi():
        try:
            from java import jclass
            return bool(jclass("app.burdamix.Platform").isOnWifi())
        except Exception:
            return True

    _api._is_on_wifi = _is_on_wifi


def update_music_dirs(primary_dir, extra_json=None):
    """Promote downloads/extra directories live after Android storage permission is granted."""
    import const
    if isinstance(primary_dir, str) and primary_dir.strip():
        const.DOWNLOADS_DIR = primary_dir.strip()
        try:
            os.makedirs(const.DOWNLOADS_DIR, exist_ok=True)
        except OSError:
            pass
    if extra_json is not None:
        os.environ["BURDAMIX_EXTRA_MUSIC_DIRS"] = str(extra_json)
    api = _api
    if api is not None:
        apply_fn = getattr(api, "_apply_settings", None)
        if callable(apply_fn):
            apply_fn()
    return True


def busy():
    """Whether a download or a tag job is running. The service that keeps the app alive in the background asks this every few
    seconds and stops itself when the answer is no, so it never outlives the work (even if the page is gone)."""
    api = _api
    if api is None:
        return False
    return bool(getattr(api, "_busy", False) or getattr(getattr(api, "_tags", None), "_busy", False))


def trim_memory():
    """Free non-essential in-memory caches (cover thumbnails & GC) on Android low-memory signals."""
    api = _api
    if api is None:
        return False
    fn = getattr(api, "trim_memory", None)
    if callable(fn):
        fn()
    import gc
    gc.collect()
    return True


def set_connect_active(active=True):
    """Pause or resume LAN Connect listener when Android enters/leaves background to preserve battery."""
    api = _api
    if api is None:
        return False
    fn = getattr(api, "connect_set_active", None)
    if callable(fn):
        fn(bool(active))
        return True
    return False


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


def is_liked(track_id):
    """Return whether `track_id` is currently liked."""
    api = _api
    if api is None or not isinstance(track_id, str) or not track_id:
        return False
    try:
        items = api._library.listing()
        return track_id in api._liked_ids(items)
    except Exception:
        return False


def toggle_like(track_id):
    """Toggle like state for `track_id` from notification / Android Auto. Returns new boolean state."""
    api = _api
    if api is None or not isinstance(track_id, str) or not track_id:
        return False
    try:
        res = api.like_toggle(track_id)
        return bool(res.get("liked", False))
    except Exception:
        return is_liked(track_id)


def _auto_track_payload(t, path, media):
    cover_url = f'{media.cover_url(t["id"])}?v={int(t.get("added", 0))}' if (media and media.port and t.get("cover")) else ""
    return {
        "id": t["id"],
        "browsable": False,
        "title": t.get("title", ""),
        "artist": t.get("artist", ""),
        "album": t.get("album", ""),
        "duration": int(t.get("duration", 0) or 0),
        "path": path or "",
        "cover_url": cover_url,
    }


def auto_children(parent_id):
    """Browse hierarchy for Android Auto (`MediaLibraryService`)."""
    api = _api
    if api is None:
        return "[]"
    lib = getattr(api, "_library", None)
    media = getattr(api, "_media", None)
    if lib is None:
        return "[]"
    tracks = lib.listing() or lib.scan(api._downloads_dir(), extra_folders=api._extra_music_dirs())
    by_id = {t["id"]: t for t in tracks}

    if parent_id in ("", "root"):
        cats = [
            {"id": "likes", "browsable": True, "title": "Me gusta", "subtitle": "Tus canciones favoritas"},
            {"id": "playlists", "browsable": True, "title": "Playlists", "subtitle": "Tus listas"},
            {"id": "albums", "browsable": True, "title": "Álbumes", "subtitle": "Tu biblioteca por álbum"},
            {"id": "songs", "browsable": True, "title": "Todas las canciones", "subtitle": f"{len(tracks)} pistas"},
        ]
        return json.dumps(cats, ensure_ascii=False)

    if parent_id == "likes":
        liked = api._liked_ids(tracks)
        out = [_auto_track_payload(t, lib.path_of(t["id"]), media) for t in tracks if t["id"] in liked]
        return json.dumps(out[:200], ensure_ascii=False)

    if parent_id == "songs":
        out = [_auto_track_payload(t, lib.path_of(t["id"]), media) for t in tracks[:200]]
        return json.dumps(out, ensure_ascii=False)

    if parent_id == "playlists":
        cats = [
            {
                "id": f"pl:{pl['id']}",
                "browsable": True,
                "title": pl["name"],
                "subtitle": f"{len(pl.get('paths', []))} canciones",
            }
            for pl in getattr(api._collections, "playlists", [])
        ]
        return json.dumps(cats, ensure_ascii=False)

    if parent_id.startswith("pl:"):
        pid = parent_id[3:]
        by_path = {os.path.normcase(os.path.abspath(t["path"])): t for t in tracks if t.get("path")}
        pl = next((p for p in api._collections.playlists if p["id"] == pid), None)
        if not pl:
            return "[]"
        out = []
        for p in pl.get("paths", []):
            t = by_path.get(p)
            if t:
                out.append(_auto_track_payload(t, lib.path_of(t["id"]), media))
        return json.dumps(out[:200], ensure_ascii=False)

    if parent_id == "albums":
        groups = {}
        for t in tracks:
            if t.get("kind") == "album" and t.get("group"):
                groups.setdefault(t["group"], 0)
                groups[t["group"]] += 1
        cats = [
            {"id": f"alb:{name}", "browsable": True, "title": name, "subtitle": f"{count} canciones"}
            for name, count in sorted(groups.items(), key=lambda kv: kv[0].casefold())
        ]
        return json.dumps(cats, ensure_ascii=False)

    if parent_id.startswith("alb:"):
        alb = parent_id[4:]
        out = [
            _auto_track_payload(t, lib.path_of(t["id"]), media)
            for t in tracks
            if t.get("kind") == "album" and t.get("group") == alb
        ]
        return json.dumps(out[:200], ensure_ascii=False)

    if parent_id in by_id:
        t = by_id[parent_id]
        return json.dumps([_auto_track_payload(t, lib.path_of(t["id"]), media)], ensure_ascii=False)
    return "[]"


def auto_search(query):
    """Search tracks for Android Auto voice/text queries."""
    api = _api
    if api is None or not isinstance(query, str) or not query.strip():
        return "[]"
    lib = getattr(api, "_library", None)
    media = getattr(api, "_media", None)
    if lib is None:
        return "[]"
    _total, items = lib.query(q=query.strip(), limit=30)
    out = [_auto_track_payload(t, lib.path_of(t["id"]), media) for t in items if lib.path_of(t["id"])]
    return json.dumps(out, ensure_ascii=False)
