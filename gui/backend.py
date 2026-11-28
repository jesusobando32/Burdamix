"""What the window can ask the program to do. Every public method of `Api` is callable from JavaScript
(window.pywebview.api.<name>); everything private (leading underscore) is not exposed.

The window never blocks: long jobs (login, download) run in threads and the window asks for news with
get_events() / get_login_state()."""
import base64
import json
import os
import re
import subprocess
import sys
import threading
import time
import traceback
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
import webbrowser
from urllib.parse import urlparse

import app_updates
import collections_store
import const
import download_diagnostics
import download_manager
import downloader
import duplicates
import integrity
import lan_connect
import lan_sync
import library
import loudness
import lyrics
import login
import playlist_sources
import profile_backup
import share
import smart_mix
import smart_playlists
import stats_store
import tagwriter
import trash
import tempdirs
import updater
import wrapped_card
from apis.spotify import Spotify, SpotifyNetworkError, SpotifyRateLimited
from apis.catalog import Catalog
from apis.catalog_info import AlbumInfo, ArtistInfo
from apis.song_info import SongInfo
from apis.text_search import search_songs
from apis.text_track import TextTrack
from apis.youtube import YouTube, SUPPORTED_BROWSERS, normalize
from const import SpotifyAuthType
from gui.tags_jobs import TagJobs
from downloader import ADVICE, SpotifyDownloader, friendly_reason, plan_filenames, reason_category, suggests_outdated_ytdlp
from exceptions import (MetadataError, InvalidSpotifyURL, SpotifyAlbumNotFound, SpotifyPlaylistNotFound, SpotifyRetrievalError,
                        SpotifyTrackNotFound)
from pathutils import sanitize_filename

DEFAULT_SETTINGS = {
    "downloads_dir": "",
    "workers": 5,
    "skip_interludes": True,
    "browser": "",
    "name_style": const.DEFAULT_NAME_STYLE,
    "auto_lyrics": False,
    "normalize_volume": False,
    "haptics": True,
    "wifi_only": os.environ.get("BURDAMIX_PLATFORM") == "android",
    "lan_connect": True,
    "extra_folders": [],
}
MAX_WORKERS = 8
MAX_PLAYER_BYTES = 200_000     # what the player remembers (volume, equalizer, queue): small, so a bad value cannot grow it
MAX_VIEWS = 12                 # lists kept so that "back" from an album to its artist still downloads into the right folder
MAX_CARDS = 400
TEXT_RESULTS = 5               # songs offered when the user types a name instead of pasting a link
LINK = re.compile(r"https?://|spotify[:.]|/(?:track|album|playlist)/", re.I)   # anything else is a song name to search
BEST_QUALITY_BPS = 320000      # "the best YouTube has": the real bitrate is whatever the best stream is (~130 kbps)

# Pages the window may open in the user's browser; nothing else is ever opened from a link in the page.
# (site, path prefix): the site must be exactly that one, and the path that folder or page itself, not a name that merely starts with it.
ALLOWED_LINKS = (("developer.spotify.com", "/"), ("github.com", "/jesusobando32/Burdamix"), ("open.spotify.com", "/"))


def _is_allowed_link(url):
    if not isinstance(url, str):
        return False
    try:
        parts = urlparse(url)
        host, port = parts.hostname, parts.port
    except ValueError:
        return False
    if parts.scheme != "https" or parts.username or parts.password or port not in (None, 443):
        return False
    for site, path in ALLOWED_LINKS:
        if host == site and (path == "/" and parts.path.startswith("/") or parts.path == path or parts.path.startswith(path + "/")):
            return True
    return False


def _is_inside(root, path):
    """Is `path` a file under the folder `root`? Compared by real, case-folded paths, so links, capitals and a drive root do not matter."""
    try:
        root, path = os.path.normcase(os.path.realpath(root)), os.path.normcase(os.path.realpath(path))
        return path != root and os.path.commonpath([root, path]) == root
    except ValueError:                           # another drive
        return False


def _validate_spotify_url(url):
    from spotify2mp3 import validate_spotify_url   # same rules as the console version
    return validate_spotify_url(url)


class Api:
    def __init__(self):
        self._lock = threading.Lock()
        self._events = []
        self._login = {"state": "idle", "message": ""}
        self._pending = None        # the list the user is looking at (songs, folder, Spotify session)
        self._views = OrderedDict() # every recent list by id: each one has its own songs and folder
        self._view_count = 0
        self._cards = OrderedDict() # album and artist cards offered to the window: key -> (AlbumInfo or ArtistInfo, what was typed)
        self._catalog = Catalog()
        self._downloader = None     # the running download, if any
        self._busy = False
        self._window = None
        self._cover_tagger = None   # finds the pictures shown for searched songs (kept: it remembers what it found)
        self._library = library.Library(index_path=os.path.join(const.data_dir(), "library.db"))
        self._scan_lock = threading.Lock()
        self._player_lock = threading.Lock()
        self._trash = trash.move_to_recycle_bin          # what deletes a song; the tests give it a stand-in
        self._trash_dir = None
        cover_cache = os.path.join(os.environ.get("BURDAMIX_CACHE_DIR") or os.path.join(const.data_dir(), "cache"), "covers")
        self._pl_covers_dir = os.path.join(const.data_dir(), "playlist_covers")
        self._media = library.MediaServer(self._library, cover_cache_dir=cover_cache, playlist_covers_dir=self._pl_covers_dir)   # started with the first library request
        self._download_manager = download_manager.DownloadManager(os.path.join(const.data_dir(), "downloads_queue.db"))
        self._collections = collections_store.Collections(os.path.join(const.data_dir(), "collections.json"))   # likes and your playlists
        self._smart = smart_playlists.SmartStore(os.path.join(const.data_dir(), "smart.json"))   # your smart playlists (rules, not songs)
        self._stats = stats_store.Stats(os.path.join(const.data_dir(), "plays.jsonl"))   # what you listened to, one line per listen
        self._lyrics = lyrics.Lyrics(os.path.join(const.data_dir(), "lyrics.json"))   # asked of LRCLIB once, then kept here
        self._playlist_sources = playlist_sources.PlaylistSources(os.path.join(const.data_dir(), "playlist_sources.json"))
        cur_ver = os.environ.get("BURDAMIX_APP_VERSION") or const.APP_VERSION
        plat = "android" if os.environ.get("BURDAMIX_PLATFORM") == "android" else "desktop"
        self._update_checker = app_updates.UpdateChecker(os.path.join(const.data_dir(), "updates.json"), cur_ver, platform=plat)
        self._sync_server = None
        self._sync_state = {"running": False, "stage": "idle", "done": 0, "total": 0, "result": None, "error": None}
        self._sync_lock = threading.Lock()
        self._last_failed = None
        self._connect = lan_connect.ConnectService(
            os.path.join(const.data_dir(), "connect_peers.json"),
            self._library,
            platform=plat,
        )
        self._allow_mobile_once = False
        self._is_on_wifi = lambda: True
        self._tags = TagJobs(on_renamed=self._collections.renamed, queue_path=os.path.join(const.data_dir(), "tags_queue.json"))
        self._settings = self._load_settings()
        self._apply_settings()
        if self._settings.get("lan_connect", True) and not os.environ.get("PYTEST_CURRENT_TEST"):
            try:
                self._connect.start()
            except OSError:
                pass

    def attach_window(self, window):
        self._window = window
        window.events.loaded += self._on_page_loaded

    def _on_page_loaded(self):
        """Files dropped onto the window arrive here with their full path (the page itself cannot see paths)."""
        from webview.dom import DOMEventHandler
        self._window.dom.document.events.drop += DOMEventHandler(self._on_drop, prevent_default=True, stop_propagation=True)

    def _on_drop(self, event):
        files = ((event or {}).get("dataTransfer") or {}).get("files") or []
        paths = [f["pywebviewFullPath"] for f in files if isinstance(f, dict) and f.get("pywebviewFullPath")]
        if paths:
            self._tags.push("dropped", paths=paths)

    # --- settings ---------------------------------------------------------------------------------------------

    def _settings_path(self):
        return os.path.join(const.data_dir(), "settings.json")

    def _load_settings(self):
        settings = dict(DEFAULT_SETTINGS)
        settings["workers"] = download_manager.default_workers_for_platform()
        try:
            with open(self._settings_path(), encoding="utf-8") as f:
                saved = json.load(f)
            if isinstance(saved, dict):
                settings.update({k: v for k, v in saved.items() if k in DEFAULT_SETTINGS})
        except (OSError, ValueError):
            pass
        return self._clean_settings(settings)

    @staticmethod
    def _clean_settings(settings):
        try:
            workers = int(settings.get("workers", 5))
        except (TypeError, ValueError):
            workers = 5
        browser = settings.get("browser") or ""
        raw_extra = settings.get("extra_folders")
        extra_clean = []
        if isinstance(raw_extra, list):
            seen_extra = set()
            for d in raw_extra[:20]:
                if isinstance(d, str) and d.strip():
                    norm = os.path.normcase(os.path.abspath(d.strip()))
                    if norm not in seen_extra:
                        seen_extra.add(norm)
                        extra_clean.append(os.path.abspath(d.strip()))
        return {
            "downloads_dir": str(settings.get("downloads_dir") or ""),
            "workers": max(1, min(MAX_WORKERS, workers)),
            "skip_interludes": bool(settings.get("skip_interludes", True)),
            "browser": browser if browser in SUPPORTED_BROWSERS else "",
            "name_style": settings.get("name_style") if settings.get("name_style") in const.NAME_STYLES else const.DEFAULT_NAME_STYLE,
            "auto_lyrics": bool(settings.get("auto_lyrics", False)),
            "normalize_volume": bool(settings.get("normalize_volume", False)),
            "haptics": bool(settings.get("haptics", True)),
            "wifi_only": bool(settings.get("wifi_only", os.environ.get("BURDAMIX_PLATFORM") == "android")),
            "lan_connect": bool(settings.get("lan_connect", True)),
            "extra_folders": extra_clean,
        }

    def _downloads_dir(self):
        return self._settings["downloads_dir"] or const.DOWNLOADS_DIR

    def _apply_settings(self):
        downloader.DOWNLOADS_DIR = self._downloads_dir()

    def get_settings(self):
        return {**self._settings, "effective_downloads_dir": self._downloads_dir(), "browsers": list(SUPPORTED_BROWSERS),
                "name_styles": [{"id": key, "label": label} for key, label in const.NAME_STYLES.items()]}

    def save_settings(self, new_settings):
        merged = {**self._settings, **(new_settings or {})}
        self._settings = self._clean_settings(merged)
        self._apply_settings()
        try:
            os.makedirs(const.data_dir(), exist_ok=True)
            with open(self._settings_path(), "w", encoding="utf-8") as f:
                json.dump(self._settings, f, indent=2)
        except OSError:
            return {"ok": False, "error": "No pude guardar los ajustes."}
        return {"ok": True, **self.get_settings()}

    # --- player ---------------------------------------------------------------------------------------------

    def _player_path(self):
        return os.path.join(const.data_dir(), "player.json")

    def library_delete(self, ids):
        """Send songs of the library to the Recycle Bin (they can be put back from there). Only files the last scan listed, and
        only inside the downloads folder, are touched; a song the bin refuses is reported and the rest still go."""
        deleted, failed = 0, []
        root = self._downloads_dir()
        for track_id in ids if isinstance(ids, (list, tuple)) else []:
            path = self._library.path_of(track_id) if isinstance(track_id, str) else None
            if not path:
                continue
            if not _is_inside(root, path):
                failed.append({"id": track_id, "error": "Ese archivo no está en tu carpeta de descargas."})
                continue
            try:
                self._trash(path)
            except trash.TrashError as error:
                failed.append({"id": track_id, "error": str(error)})
                continue
            self._library.forget(path)
            self._collections.forget([path])
            deleted += 1
        return {"ok": True, "deleted": deleted, "failed": failed}

    # --- the songs you like and your playlists ---

    @staticmethod
    def _identity(item):
        """What makes two files the same song: the artist and the title, as read from their tags. Without both, a file is only itself."""
        artist, title = normalize(item.get("artist")), normalize(item.get("title"))
        return (artist, title) if artist and title else None

    def _liked_ids(self, items):
        """Liked songs: the files the user liked, those of the liked/ folder (unless the user took the like off), and every other
        copy of a liked song, so that a song kept as an album file and as a liked file is liked in both."""
        liked, unliked, _ = self._collections.snapshot()
        by_key = {collections_store.key(t["path"]): t for t in items}
        direct = {k for k, t in by_key.items() if k in liked or (t["kind"] == "liked" and k not in unliked)}
        identities = {self._identity(by_key[k]) for k in direct} - {None}
        return {t["id"] for k, t in by_key.items() if k in direct or self._identity(t) in identities}

    def stats_play(self, track_id, seconds):
        """One listen of a library song (the player says so after 30 seconds or half of it)."""
        item = self._song(track_id)
        if item is None or isinstance(seconds, bool) or not isinstance(seconds, (int, float)):
            return {"ok": False}
        return {"ok": self._stats.record(item.get("artist"), item.get("title"), item.get("album"), seconds)}

    def stats_summary(self, period="all"):
        """The numbers of the statistics screen. Songs still in the library come with their id, so they can be played from there."""
        summary = self._stats.summary(period if isinstance(period, str) else "all")
        ids = {}
        for t in self._library.listing():
            identity = self._identity(t)
            if identity:
                ids.setdefault(identity, t["id"])
        for song in summary["songs"]:
            song["id"] = ids.get((normalize(song["artist"]), normalize(song["title"])))
        return summary

    # --- sharing a playlist: a code, a card (picture with the code inside) and a .m3u8 ---------------------------------

    def _by_ids(self, ids):
        """The library songs of `ids`, in that order (what is no longer in the library is left out)."""
        by_id = {t["id"]: t for t in self._library.listing()}
        return [by_id[i] for i in (ids if isinstance(ids, list) else []) if isinstance(i, str) and i in by_id]

    @staticmethod
    def _pairs(items):
        return [[t.get("artist") or "", t.get("title") or ""] for t in items]

    def share_make(self, ids, name, by=""):
        """The code of a list of songs. Answers {ok, code, count, qr} (qr: whether it is small enough to be drawn as a QR)."""
        items = self._by_ids(ids)
        try:
            code = share.encode(name, self._pairs(items), by)
        except share.ShareError as error:
            return {"ok": False, "error": str(error)}
        colours = share.palette(self._covers_of(items))
        uri = share.qr_uri(code, colours)
        return {"ok": True, "code": code, "count": len(share.decode(code)["songs"]), "qr": uri is not None, "qr_uri": uri,
                "tone": share._hex(colours["tone"]), "dark": share._hex(colours["dark"]), "light": share._hex(colours["light"])}

    @staticmethod
    def _covers_of(items, wanted=4):
        """The pictures of the first songs that have one (the colours and the sleeve of a playlist come from them)."""
        covers = []
        for t in items:
            if len(covers) == wanted:
                break
            data = tagwriter.read_cover(t["path"]) if t.get("cover") else None
            if data:
                covers.append(data)
        return covers

    def _card_of(self, ids, name, by):
        """(the picture of the playlist's card as PNG bytes, the answer of share_make); the answer alone when it failed."""
        made = self.share_make(ids, name, by)
        if not made["ok"]:
            return None, made
        items = self._by_ids(ids)
        card = share.render_card(name.strip()[:80], (by or "").strip()[:40], made["count"], sum(t.get("duration") or 0 for t in items), self._covers_of(items), made["code"])
        return card, made

    def share_card_save(self, ids, name, by=""):
        """Draws the card of the playlist and asks where to save it. Answers {ok, path} (or {ok: False, cancelled: True})."""
        card, made = self._card_of(ids, name, by)
        if card is None:
            return made
        return self._save_as(f"{sanitize_filename(name.strip()) or 'playlist'}.png", card, ("Imagen PNG (*.png)",))

    def share_card_file(self, ids, name, by=""):
        """The card as a file in the app's share folder, for the phone's share sheet (no question about where). Answers {ok, path}.
        Cards of earlier days are removed from that folder first, so it never grows."""
        card, made = self._card_of(ids, name, by)
        if card is None:
            return made
        folder = os.environ.get("BURDAMIX_SHARE_DIR") or os.path.join(const.data_dir(), "share")
        try:
            os.makedirs(folder, exist_ok=True)
            for old in os.listdir(folder):
                path = os.path.join(folder, old)
                if old.endswith(".png") and os.path.isfile(path) and time.time() - os.path.getmtime(path) > 86400:
                    os.remove(path)
            path = os.path.join(folder, f"{sanitize_filename(name.strip()) or 'playlist'}.png")
            if not _is_inside(folder, path):
                return {"ok": False, "error": "Nombre de tarjeta no válido."}
            with open(path, "wb") as f:
                f.write(card)
        except OSError:
            return {"ok": False, "error": "No pude preparar la tarjeta para compartirla."}
        return {"ok": True, "path": path}

    def playlist_export_m3u(self, ids, name):
        """The playlist as a .m3u8 for other players (it lists the files of this computer). Asks where to save it."""
        items = self._by_ids(ids)
        if not items:
            return {"ok": False, "error": "Esa playlist no tiene canciones."}
        text = share.m3u8(items, base_dir=self._downloads_dir())
        fname = f"{sanitize_filename(str(name).strip()) or 'playlist'}.m3u8"
        share_dir = os.environ.get("BURDAMIX_SHARE_DIR")
        if share_dir:
            os.makedirs(share_dir, exist_ok=True)
            target = os.path.join(share_dir, fname)
            with open(target, "w", encoding="utf-8") as f:
                f.write(text)
            return {"ok": True, "path": target, "filename": fname}
        return self._save_as(fname, text.encode("utf-8"), ("Lista de reproducción (*.m3u8)",))

    def playlist_import_m3u(self, text=None, name=None):
        """Parse an .m3u/.m3u8 playlist and match tracks against the local library."""
        if text is None:
            path = self._ask_open(("Lista M3U (*.m3u;*.m3u8)",))
            if not path:
                return {"ok": False, "cancelled": True}
            try:
                if os.path.getsize(path) > 2_000_000:
                    return {"ok": False, "error": "El archivo .m3u es demasiado grande."}
                with open(path, encoding="utf-8", errors="replace") as f:
                    text = f.read()
                if not name:
                    name = os.path.splitext(os.path.basename(path))[0]
            except OSError:
                return {"ok": False, "error": "No pude leer ese archivo."}
        if not isinstance(text, str) or len(text) > 2_000_000:
            return {"ok": False, "error": "Archivo .m3u no válido."}
        entries = share.parse_m3u(text)
        if not entries:
            return {"ok": False, "error": "Ese archivo .m3u no contiene canciones."}
        if not self._library.listing():
            self._library.scan(self._downloads_dir(), extra_folders=self._extra_music_dirs())
        ids, missing = share.match_m3u(entries, self._library.listing(), base_dir=self._downloads_dir())
        clean_name = " ".join(str(name or "").split())[:60] or "Playlist importada"
        return {"ok": True, "name": clean_name, "total": len(entries), "ids": ids, "missing": missing}

    def _save_as(self, filename, data, file_types):
        path = self._ask_save(filename, file_types)
        if not path:
            return {"ok": False, "cancelled": True}
        try:
            with open(path, "wb") as f:
                f.write(data)
        except OSError:
            return {"ok": False, "error": "No pude guardar el archivo ahí. Prueba con otra carpeta."}
        return {"ok": True, "path": path}

    def _ask_save(self, filename, file_types):
        if self._window is None:
            return None
        import webview
        kind = getattr(getattr(webview, "FileDialog", None), "SAVE", None) or webview.SAVE_DIALOG
        chosen = self._window.create_file_dialog(kind, save_filename=filename, file_types=file_types)
        return chosen if isinstance(chosen, str) else (chosen[0] if chosen else None)

    def _ask_open(self, file_types):
        if self._window is None:
            return None
        import webview
        kind = getattr(getattr(webview, "FileDialog", None), "OPEN", None) or webview.OPEN_DIALOG
        chosen = self._window.create_file_dialog(kind, file_types=file_types)
        return chosen[0] if chosen else None

    def share_read(self, text):
        """What a pasted code holds, and how much of it this library already has: {ok, name, by, total, ids, missing}."""
        try:
            data = share.decode(text if isinstance(text, str) else "")
        except share.ShareError as error:
            return {"ok": False, "error": str(error)}
        ids, missing = share.match(data["songs"], self._library.listing())
        return {"ok": True, "name": data["name"], "by": data["by"], "total": len(data["songs"]), "ids": ids, "missing": missing}

    def share_read_picture(self, data_b64):
        """The same, from a card (the bytes of the picture, in base64: what a drag onto the window gives)."""
        import base64
        if not isinstance(data_b64, str) or len(data_b64) > 40_000_000:
            return {"ok": False, "error": "Esa imagen es demasiado grande."}
        try:
            data = base64.b64decode(data_b64, validate=False)
        except ValueError:
            return {"ok": False, "error": "No pude leer esa imagen."}
        code = share.code_from_png(data)
        if code is None:
            return {"ok": False, "error": "Esa imagen no es una tarjeta de Burdamix, o llegó convertida a JPEG y perdió el código. Pídele el código de texto o que la mande como archivo."}
        return self.share_read(code)

    def share_read_file(self):
        """Asks for a card on disk and reads it. {ok: False, cancelled: True} if the user closes the dialog."""
        path = self._ask_open(("Tarjeta de Burdamix (*.png)", "Todos los archivos (*.*)"))
        if not path:
            return {"ok": False, "cancelled": True}
        try:
            if os.path.getsize(path) > share.MAX_PICTURE:
                return {"ok": False, "error": "Ese archivo es demasiado grande para ser una tarjeta."}
            with open(path, "rb") as f:
                data = f.read()
        except OSError:
            return {"ok": False, "error": "No pude abrir ese archivo."}
        code = share.code_from_png(data)
        return self.share_read(code) if code else {"ok": False, "error": "Ese archivo no es una tarjeta de Burdamix."}

    def _song(self, track_id):
        if not isinstance(track_id, str):
            return None
        found = self._library.get_track(track_id)
        if found is not None:
            return found
        return next((t for t in self._library.listing() if t["id"] == track_id), None)

    def lyrics_get(self, track_id):
        """The lyrics of a song of the library: {ok, synced: [[second, line]], plain, manual}, or {ok: False, error}."""
        item = self._song(track_id)
        if item is None:
            return {"ok": False, "error": "Esa canción ya no está en la biblioteca."}
        return self._lyrics.get(item.get("artist"), item.get("title"), item.get("album"), item.get("duration") or 0)

    def lyrics_offset(self, track_id, seconds):
        """Moves the lyrics of one song later (+) or earlier (-) so they match the file you have. Answers {ok, offset}."""
        item = self._song(track_id)
        value = self._lyrics.set_offset(item.get("artist"), item.get("title"), seconds) if item else None
        return {"ok": True, "offset": value} if value is not None else {"ok": False, "error": "No pude ajustar la letra de esta canción."}

    def lyrics_sync(self, track_id, offset, scale):
        """Sets together the shift (seconds) and the speed (a factor) of the lyrics of a song, so a two-point adjustment is one change.
        Answers {ok, offset, scale}."""
        item = self._song(track_id)
        if item is None:
            return {"ok": False, "error": "No pude ajustar la letra de esta canción."}
        a, t = item.get("artist"), item.get("title")
        new_offset, new_scale = self._lyrics.set_offset(a, t, offset), self._lyrics.set_scale(a, t, scale)
        if new_offset is None or new_scale is None:
            return {"ok": False, "error": "No pude ajustar la letra de esta canción."}
        return {"ok": True, "offset": new_offset, "scale": new_scale}

    def lyrics_version(self, track_id, index):
        """Chooses another version of the lyrics found for the song. Answers the lyrics as lyrics_get does."""
        item = self._song(track_id)
        if item is None or self._lyrics.set_version(item.get("artist"), item.get("title"), index) is None:
            return {"ok": False, "error": "No hay otra versión de esta letra."}
        return self.lyrics_get(track_id)

    def lyrics_save(self, track_id, text):
        """The user's own lyrics for a song (with or without LRC times); an empty text takes them away. Answers the lyrics now in force."""
        item = self._song(track_id)
        if item is None or not isinstance(text, str) or len(text) > 200_000:
            return {"ok": False, "error": "No pude guardar esa letra."}
        if not self._lyrics.set_manual(item.get("artist"), item.get("title"), text):
            return {"ok": False, "error": "A esta canción le faltan el artista o el título."}
        return self.lyrics_get(track_id)

    def collections_get(self):
        """The ids of the liked songs and the playlists with the ids of their songs (those no longer in the library are left out)."""
        items = self._library.listing()
        by_key = {collections_store.key(t["path"]): t["id"] for t in items}
        raw_playlists = self._collections.snapshot()[2]
        if any(p.get("cover") for p in raw_playlists) and not self._media.port:
            self._media.start()
        playlists = [
            {
                "id": p["id"],
                "name": p["name"],
                "ids": [by_key[k] for k in p["paths"] if k in by_key],
                **({"cover_url": self._media.playlist_cover_url(p["cover"])} if p.get("cover") else {}),
            }
            for p in raw_playlists
        ]
        liked = self._liked_ids(items)
        counts, now = self._stats.counts(), time.time()
        smart = [{**d, "builtin": b, "ids": smart_playlists.evaluate(d, items, liked, counts, now)}
                 for b, group in ((True, smart_playlists.BUILTIN), (False, self._smart.all())) for d in group]
        return {"liked": sorted(liked), "playlists": playlists, "smart": smart, "sources": self._playlist_sources.all_map()}

    def smart_save(self, definition, smart_id=None):
        """Creates (or, with its id, changes) a smart playlist of the user's. Answers {ok, id} or {ok: False, error}."""
        if smart_id is not None and not isinstance(smart_id, str):
            return {"ok": False, "error": "Esa playlist inteligente no existe."}
        try:
            return {"ok": True, "id": self._smart.save(definition, smart_id)}
        except smart_playlists.SmartError as error:
            return {"ok": False, "error": str(error)}

    def smart_delete(self, smart_id):
        try:
            return {"ok": True} if isinstance(smart_id, str) and self._smart.delete(smart_id) else {"ok": False, "error": "Esa playlist inteligente no existe."}
        except smart_playlists.SmartError as error:
            return {"ok": False, "error": str(error)}

    def like_toggle(self, track_id):
        """Likes the song, or takes the like off all its copies. Answers the new state."""
        items = self._library.listing()
        item = next((t for t in items if isinstance(track_id, str) and t["id"] == track_id), None)
        if item is None:
            return {"ok": False, "error": "Esa canción ya no está en la biblioteca."}
        if track_id in self._liked_ids(items):
            identity = self._identity(item)
            for t in items:
                if t["id"] == track_id or (identity and self._identity(t) == identity):
                    self._collections.unlike(t["path"], remember=t["kind"] == "liked")
            return {"ok": True, "liked": False}
        self._collections.like(item["path"])
        return {"ok": True, "liked": True}

    def _paths_of(self, ids):
        paths = (self._library.path_of(i) for i in ids if isinstance(i, str)) if isinstance(ids, (list, tuple)) else ()
        return [p for p in paths if p]

    def _playlist_action(self, action, *args):
        try:
            result = action(*args)
        except collections_store.CollectionsError as error:
            return {"ok": False, "error": str(error)}
        return {"ok": True, **({"id": result} if isinstance(result, str) else {})}

    def playlist_create(self, name, ids=None):
        return self._playlist_action(lambda: self._collections.playlist_create(name, self._paths_of(ids)))

    def playlist_rename(self, playlist_id, name):
        return self._playlist_action(self._collections.playlist_rename, playlist_id, name)

    def playlist_delete(self, playlist_id):
        return self._playlist_action(self._collections.playlist_delete, playlist_id)

    def playlist_add(self, playlist_id, ids):
        return self._playlist_action(self._collections.playlist_add, playlist_id, self._paths_of(ids))

    def playlist_remove(self, playlist_id, track_id):
        paths = self._paths_of([track_id])
        if not paths:
            return {"ok": False, "error": "Esa canción ya no está en la biblioteca."}
        return self._playlist_action(self._collections.playlist_remove, playlist_id, paths[0])

    def playlist_set_cover(self, playlist_id, data_b64=None):
        """Set a custom 600x600 square JPEG cover for a user playlist."""
        if not isinstance(playlist_id, str) or not playlist_id:
            return {"ok": False, "error": "Playlist inválida."}
        raw = None
        if data_b64 is None:
            path = self._ask_open(("Imágenes (*.png;*.jpg;*.jpeg;*.webp)",))
            if not path:
                return {"ok": False, "cancelled": True}
            try:
                if os.path.getsize(path) > 15_000_000:
                    return {"ok": False, "error": "Esa imagen es demasiado grande."}
                with open(path, "rb") as f:
                    raw = f.read()
            except OSError:
                return {"ok": False, "error": "No pude leer esa imagen."}
        elif isinstance(data_b64, str):
            if "," in data_b64 and data_b64.startswith("data:image/"):
                data_b64 = data_b64.split(",", 1)[1]
            if len(data_b64) > 20_000_000:
                return {"ok": False, "error": "Esa imagen es demasiado grande."}
            try:
                raw = base64.b64decode(data_b64, validate=False)
            except ValueError:
                return {"ok": False, "error": "Imagen inválida."}
        if not raw:
            return {"ok": False, "error": "Imagen vacía."}
        try:
            import io
            from PIL import Image, ImageOps
            with Image.open(io.BytesIO(raw)) as im:
                im = ImageOps.exif_transpose(im).convert("RGB")
                im = ImageOps.fit(im, (600, 600), method=Image.Resampling.LANCZOS if hasattr(Image, "Resampling") else Image.LANCZOS)
                buf = io.BytesIO()
                im.save(buf, "JPEG", quality=88, optimize=True)
                jpeg = buf.getvalue()
        except Exception:
            return {"ok": False, "error": "No pude procesar esa imagen."}
        os.makedirs(self._pl_covers_dir, exist_ok=True)
        fname = f"{sanitize_filename(playlist_id) or 'pl'}_{int(time.time())}.jpg"
        try:
            old_cov = next((p.get("cover") for p in self._collections.snapshot()[2] if p["id"] == playlist_id), "")
            if old_cov:
                old_path = os.path.join(self._pl_covers_dir, os.path.basename(old_cov))
                if os.path.isfile(old_path):
                    os.remove(old_path)
        except OSError:
            pass
        try:
            with open(os.path.join(self._pl_covers_dir, fname), "wb") as f:
                f.write(jpeg)
            self._collections.playlist_set_cover(playlist_id, fname)
        except (OSError, collections_store.CollectionsError) as err:
            return {"ok": False, "error": str(err)}
        if not self._media.port:
            self._media.start()
        return {"ok": True, "cover_url": self._media.playlist_cover_url(fname), "collections": self.collections_get()}

    def playlist_clear_cover(self, playlist_id):
        """Remove custom playlist cover and restore the auto mosaic."""
        if not isinstance(playlist_id, str) or not playlist_id:
            return {"ok": False, "error": "Playlist inválida."}
        try:
            old_cov = next((p.get("cover") for p in self._collections.snapshot()[2] if p["id"] == playlist_id), "")
            if old_cov:
                old_path = os.path.join(self._pl_covers_dir, os.path.basename(old_cov))
                if os.path.isfile(old_path):
                    os.remove(old_path)
            self._collections.playlist_set_cover(playlist_id, "")
        except (OSError, collections_store.CollectionsError) as err:
            return {"ok": False, "error": str(err)}
        return {"ok": True, "collections": self.collections_get()}

    def library_paths(self, ids):
        """The files behind some songs of the library, to hand them to "Completar etiquetas". The page only knows ids
        (never paths), and only the songs the last scan listed can be asked for."""
        if not isinstance(ids, (list, tuple)):
            return []
        paths = (self._library.path_of(i) for i in ids if isinstance(i, str))
        return [p for p in paths if p]

    def _extra_music_dirs(self):
        out = []
        seen = set()
        raw = os.environ.get("BURDAMIX_EXTRA_MUSIC_DIRS")
        candidates = []
        if raw:
            try:
                dirs = json.loads(raw)
                if isinstance(dirs, list):
                    candidates.extend(dirs)
            except ValueError:
                pass
        candidates.extend(self._settings.get("extra_folders") or [])
        for d in candidates:
            if isinstance(d, str) and os.path.isdir(d):
                norm = os.path.normcase(os.path.abspath(d))
                if norm not in seen:
                    seen.add(norm)
                    out.append(os.path.abspath(d))
        return tuple(out)

    def extra_folders_list(self):
        return {"ok": True, "folders": list(self._settings.get("extra_folders") or [])}

    def extra_folder_add(self, path=None):
        if path is None:
            if self._window is None:
                return {"ok": False, "error": "Selecciona una carpeta."}
            import webview
            kind = getattr(getattr(webview, "FileDialog", None), "FOLDER", None) or webview.FOLDER_DIALOG
            chosen = self._window.create_file_dialog(kind, directory=self._downloads_dir())
            path = chosen[0] if isinstance(chosen, (list, tuple)) and chosen else chosen
            if not path:
                return {"ok": False, "cancelled": True}
        if not isinstance(path, str) or not os.path.isdir(path):
            return {"ok": False, "error": "Esa carpeta no existe o no es accesible."}
        abs_p = os.path.abspath(path)
        if os.path.normcase(abs_p) == os.path.normcase(os.path.abspath(self._downloads_dir())):
            return {"ok": False, "error": "Esa ya es tu carpeta principal de descargas."}
        folders = list(self._settings.get("extra_folders") or [])
        if any(os.path.normcase(os.path.abspath(f)) == os.path.normcase(abs_p) for f in folders):
            return {"ok": True, "folders": folders, "already": True}
        folders.append(abs_p)
        self.save_settings({"extra_folders": folders})
        return {"ok": True, "folders": list(self._settings.get("extra_folders") or [])}

    def extra_folder_remove(self, path):
        if not isinstance(path, str) or not path:
            return {"ok": False, "error": "Carpeta no válida."}
        norm = os.path.normcase(os.path.abspath(path))
        folders = [f for f in (self._settings.get("extra_folders") or []) if os.path.normcase(os.path.abspath(f)) != norm]
        self.save_settings({"extra_folders": folders})
        return {"ok": True, "folders": list(self._settings.get("extra_folders") or [])}

    def _serialize_track(self, track):
        item = {k: v for k, v in track.items() if k != "path"}
        item["url"] = self._media.audio_url(item["id"])
        item["cover_url"] = f'{self._media.cover_url(item["id"])}?v={int(item["added"])}' if item.get("cover") else ""
        return item

    def library_quick(self):
        """Instant persisted track listing from SQLite before running a full incremental scan."""
        if not self._media.port:
            self._media.start()
        tracks = [self._serialize_track(t) for t in self._library.quick_listing(self._downloads_dir())]
        return {"tracks": tracks}

    def library_list(self):
        """Every song in the downloads folder (plus extra Android roots), with the local addresses the page plays and shows covers from."""
        if not self._media.port:
            self._media.start()
        with self._scan_lock:
            tracks = [self._serialize_track(t) for t in self._library.scan(self._downloads_dir(), extra_folders=self._extra_music_dirs())]
        return {"tracks": tracks}

    def trim_memory(self):
        """Release non-essential in-memory caches on Android low-memory callbacks."""
        media = getattr(self, "_media", None)
        if media is not None and hasattr(media, "clear_memory_cache"):
            media.clear_memory_cache()
        return {"ok": True}

    def library_query(self, q="", kind="", group_name="", sort="artist", offset=0, limit=120):
        """Indexed paginated search over the library without exposing disk paths."""
        if not self._media.port:
            self._media.start()
        total, items = self._library.query(
            q=str(q or ""),
            kind=str(kind or ""),
            group_name=str(group_name or ""),
            sort=str(sort or "artist"),
            offset=max(0, int(offset or 0)),
            limit=max(1, min(500, int(limit or 120))),
        )
        return {"total": total, "tracks": [self._serialize_track(t) for t in items]}

    def get_player(self):
        """What the player remembered last time (volume, last song, equalizer, crossfade); {} the first time."""
        try:
            with open(self._player_path(), encoding="utf-8") as f:
                saved = json.load(f)
            return saved if isinstance(saved, dict) else {}
        except (OSError, ValueError):
            return {}

    def save_player(self, data):
        try:
            text = json.dumps(data if isinstance(data, dict) else {})
            if len(text) > MAX_PLAYER_BYTES:
                return {"ok": False}
            os.makedirs(const.data_dir(), exist_ok=True)
            with self._player_lock:   # written beside and swapped in: two saves at once cannot leave half a file
                part = self._player_path() + ".part"
                with open(part, "w", encoding="utf-8") as f:
                    f.write(text)
                os.replace(part, self._player_path())
        except (OSError, TypeError, ValueError):
            return {"ok": False}
        return {"ok": True}

    # --- state ------------------------------------------------------------------------------------------------

    def get_state(self):
        try:
            ytdlp = updater.current_ytdlp_version()
        except Exception:
            ytdlp = ""
        return {
            "version": const.APP_VERSION,
            "ytdlp": ytdlp,
            "frozen": const.IS_FROZEN,
            "configured": login.is_client_configured(),
            "logged_in": login.is_user_logged_in(),
            "redirect_uri": login.login_redirect_url,
            "dashboard_url": login.dashboard_url,
            "busy": self._busy,
            "downloads_dir": self._downloads_dir(),
        }

    # --- connecting to Spotify -------------------------------------------------------------------------------

    def save_spotify_app(self, client_id, client_secret):
        error = login.save_client_credentials(client_id, client_secret)
        return {"ok": error is None, "error": error}

    def login_spotify(self):
        if self._login["state"] == "waiting":
            return {"ok": True}
        self._login = {"state": "waiting", "message": ""}

        def work():
            try:
                ok, message = login.run_user_login_flow()
            except Exception as error:   # never leave the window waiting forever
                ok, message = False, f"No pude iniciar sesión ({type(error).__name__})."
            self._login = {"state": "ok" if ok else "failed", "message": message}

        threading.Thread(target=work, daemon=True).start()
        return {"ok": True}

    def get_login_state(self):
        return dict(self._login)

    def open_external(self, url):
        if _is_allowed_link(url):
            webbrowser.open(url)
            return True
        return False

    # --- looking at a link before downloading ----------------------------------------------------------------

    def preview(self, url, last=None):
        """The songs behind a Spotify link, with covers and what is already on disk. Nothing is downloaded.
        Text that is not a link ("badtrip mora") is searched as a song name instead; that needs no Spotify at all."""
        if (url or "").strip() and not LINK.search(url):
            return self._preview_text(url.strip())
        try:
            kind = _validate_spotify_url(url or "")
        except ValueError as error:
            return {"error": str(error)}
        return self._preview(kind, (url or "").strip(), last)

    def preview_liked(self, last=None):
        try:
            last = int(last) if last else None
        except (TypeError, ValueError):
            return {"error": "Escribe un número de canciones."}
        if last is not None and last < 1:
            return {"error": "Escribe un número mayor que 0."}
        return self._preview("liked", None, last)

    def preview_text_batch(self, raw_text):
        """Parse multi-line song list (`Artist - Title` or query lines) and build a batch preview."""
        if self._busy:
            return {"error": "Hay una descarga en curso. Espera a que termine o cancélala."}
        if not isinstance(raw_text, str) or not raw_text.strip():
            return {"error": "Pega al menos una canción por línea."}
        queries = []
        seen_q = set()
        for line in raw_text.splitlines():
            clean = re.sub(r"^\s*(?:\d+[\.\)\-]\s*|[-*•]+\s*)", "", line).strip()
            if not clean:
                continue
            key = clean.casefold()
            if key in seen_q:
                continue
            seen_q.add(key)
            queries.append(clean)
            if len(queries) >= 100:
                break
        if not queries:
            return {"error": "No detecté canciones válidas en esa lista."}
        self._apply_settings()
        found_songs = []
        problems = []
        with ThreadPoolExecutor(max_workers=4) as pool:
            futs = [pool.submit(search_songs, q, 1) for q in queries]
            for q, fut in zip(queries, futs):
                try:
                    songs, probs = fut.result()
                    if songs:
                        found_songs.append(TextTrack(songs[0], asked=q))
                    elif probs:
                        problems.append(f"{q}: {probs[0]}")
                except Exception:
                    problems.append(q)
        if not found_songs:
            return {"error": "No encontré coincidencias para esa lista."}

        helper = self._make_downloader(spotify=None, youtube=None)
        output_path = os.path.join(self._downloads_dir(), "tracks") + os.sep
        plan, repeated, _renamed = plan_filenames(found_songs, self._settings["name_style"])
        items = []
        preselect = []
        for _index, track, name in plan:
            meta = track.get_metadata()
            already = helper.already_downloaded(track, name, output_path)
            if not already:
                preselect.append(track.resource_id)
            items.append({
                "key": track.resource_id, "title": track.get_title(), "artists": track.get_artist(),
                "album": meta["album"], "seconds": round(meta["duration_ms"] / 1000), "cover": meta["image_url"],
                "preview_url": getattr(track.song_info, "preview_url", "") or "",
                "saved": "", "already": already,
            })
        tracks = {t.resource_id: t for _i, t, _n in plan}
        self._show_covers(items, tracks)
        view = self._new_view(spotify=None, tracks=tracks, output_path=output_path, kind="batch",
                              infos={k: t.song_info for k, t in tracks.items()})
        first = items[0] if items else None
        return {"kind": "batch", "title": f"Lista de texto ({len(items)})", "cover": first["cover"] if first else None,
                "items": items, "total": len(items), "folder": output_path, "interludes": [],
                "repeated": repeated, "limited": len(queries) >= 100, "preselect": preselect, "view": view, "cards": []}

    def _preview_text(self, text):
        """The songs a name may mean, best first and only the first one marked, with their official data. Needs no account."""
        if self._busy:
            return {"error": "Hay una descarga en curso. Espera a que termine o cancélala."}
        self._apply_settings()
        try:
            songs, problems = search_songs(text, TEXT_RESULTS)
        except Exception as error:
            return {"error": f"Algo salió mal al buscar ({type(error).__name__})."}
        cards = []
        try:   # an album or an artist named by the text: a card above the songs. It must never break the song search.
            albums, artist, _problems = self._catalog.cards(text, songs)
            cards = ([self._card(artist, text)] if artist else []) + [self._card(album, text) for album in albums]
        except Exception:
            cards = []
        if not songs and not cards:
            if problems:
                return {"error": f"No pude buscar esa canción: {problems[0]}"}
            return {"error": "No encontré esa canción. Prueba con el título y el artista, por ejemplo «badtrip mora»."}

        helper = self._make_downloader(spotify=None, youtube=None)
        output_path = os.path.join(self._downloads_dir(), "tracks") + os.sep
        plan, _repeated, _renamed = plan_filenames([TextTrack(song, asked=text) for song in songs], self._settings["name_style"])
        items = []
        for _index, track, name in plan:
            meta = track.get_metadata()
            items.append({
                "key": track.resource_id, "title": track.get_title(), "artists": track.get_artist(),
                "album": meta["album"], "seconds": round(meta["duration_ms"] / 1000), "cover": meta["image_url"],
                "preview_url": getattr(track.song_info, "preview_url", "") or "",
                "saved": "", "already": helper.already_downloaded(track, name, output_path),
            })

        tracks = {t.resource_id: t for _i, t, _n in plan}
        self._show_covers(items, tracks)
        view = self._new_view(spotify=None, tracks=tracks, output_path=output_path, kind="search",
                              infos={k: t.song_info for k, t in tracks.items()})
        first = items[0] if items else None
        return {"kind": "search", "title": text, "cover": first["cover"] if first else None, "items": items, "total": len(items),
                "folder": output_path, "interludes": [], "repeated": 0, "limited": False,
                "preselect": [first["key"]] if first and not first["already"] else [],
                "view": view, "cards": cards}

    # --- views: every list the window shows, with its own songs and folder -------------------------------------------

    def _new_view(self, **view):
        """Register a list. The window sends the view's id back with the download, so that after going from an artist to an album
        and back, 'download' still means the list the user is looking at and its own folder."""
        self._view_count += 1
        view["id"] = f"v{self._view_count}"
        self._views[view["id"]] = view
        while len(self._views) > MAX_VIEWS:
            self._views.popitem(last=False)
        self._pending = view
        return view["id"]

    def _card(self, obj, query):
        """What the window needs to draw an album or an artist card; the object itself stays here (the page is never trusted with it)."""
        self._cards[obj.key] = (obj, query)
        while len(self._cards) > MAX_CARDS:
            self._cards.popitem(last=False)
        if isinstance(obj, AlbumInfo):
            return {"key": obj.key, "type": "album", "title": obj.title, "artist": obj.artist, "year": obj.year,
                    "tracks": obj.track_total, "kind": obj.kind}
        return {"key": obj.key, "type": "artist", "title": obj.name, "picture": bool(obj.picture_url)}   # the photo itself comes afterwards, by item_cover

    def open_card(self, key):
        """The inside of an album or an artist card: its songs, ready to download."""
        if self._busy:
            return {"error": "Hay una descarga en curso. Espera a que termine o cancélala."}
        entry = self._cards.get(key)
        if entry is None:
            return {"error": "Esa tarjeta ya no está disponible. Busca de nuevo."}
        obj, query = entry
        self._apply_settings()
        try:
            return self._open_album(obj, query) if isinstance(obj, AlbumInfo) else self._open_artist(obj, query)
        except MetadataError as error:
            return {"error": f"No pude abrirlo: {error}"}
        except Exception as error:
            return {"error": f"Algo salió mal al abrirlo ({type(error).__name__})."}

    def _items(self, plan, helper, output_path, cover=None):
        return [{"key": t.resource_id, "title": t.get_title(), "artists": ", ".join(t.get_metadata()["artist"][:1]),
                 "album": t.get_metadata()["album"], "seconds": round(t.get_metadata()["duration_ms"] / 1000), "cover": cover,
                 "preview_url": getattr(getattr(t, "song_info", None), "preview_url", "") or "",
                 "saved": "", "already": helper.already_downloaded(t, name, output_path),
                 "number": t.get_metadata()["track_num"] or None} for _i, t, name in plan]

    def _open_album(self, album, query):
        songs = self._catalog.album_tracks(album)
        if not songs:
            return {"error": "Ese álbum no tiene canciones disponibles."}
        helper = self._make_downloader(spotify=None, youtube=None)
        tracks, interludes = helper.split_interludes([TextTrack(song, asked=f"{album.title} {query}") for song in songs])
        plan, repeated, _renamed = plan_filenames(tracks, self._settings["name_style"])
        folder = os.path.join(self._downloads_dir(), "albums", sanitize_filename(f"{album.artist} - {album.title}")) + os.sep
        cover = self._one_cover(songs[0])            # one picture for the whole album: one lookup, not one per song
        items = self._items(plan, helper, folder, cover)
        by_key = {t.resource_id: t for _i, t, _n in plan}
        view = self._new_view(spotify=None, tracks=by_key, output_path=folder, kind="album", infos={})
        return {"kind": "album", "title": album.title, "subtitle": f"{album.artist}" + (f" · {album.year}" if album.year else ""),
                "cover": cover, "items": items, "total": len(songs), "folder": folder, "interludes": [t.get_title() for t in interludes],
                "repeated": len(repeated), "limited": False, "view": view, "back": True}

    def _open_artist(self, artist, query):
        top, albums = self._catalog.artist_view(artist)
        if not top and not albums:
            return {"error": "No encontré canciones de este artista."}
        helper = self._make_downloader(spotify=None, youtube=None)
        tracks, _interludes = helper.split_interludes([TextTrack(song, asked=artist.name) for song in top])
        plan, _repeated, _renamed = plan_filenames(tracks, self._settings["name_style"])
        folder = os.path.join(self._downloads_dir(), "tracks") + os.sep
        items = self._items(plan, helper, folder)      # pictures come one by one afterwards (item_cover): there can be fifty
        by_key = {t.resource_id: t for _i, t, _n in plan}
        view = self._new_view(spotify=None, tracks=by_key, output_path=folder, kind="artist",
                              infos={k: t.song_info for k, t in by_key.items()})
        return {"kind": "artist", "title": artist.name, "cover": self._artist_picture(artist), "items": items, "total": len(items), "folder": folder,
                "interludes": [], "repeated": 0, "limited": False, "view": view, "back": True, "preselect": [],
                "albums": [self._card(album, artist.name) for album in albums]}

    def _artist_picture(self, artist):
        """The artist's photo as a data: URL, or None (the window then shows their initial). The card already asked for it: it comes from memory."""
        try:
            picture = self._covers().preview_picture(artist.picture_url) if artist.picture_url else None
            return picture or self._covers().picture_from_youtube_music(artist.name)    # the first service may refuse its pictures
        except Exception:
            return None

    def _covers(self):
        if self._cover_tagger is None:
            from autotag import AutoTagger
            self._cover_tagger = AutoTagger()
        return self._cover_tagger

    def _one_cover(self, song):
        try:
            return self._covers().preview_cover(song)[0]
        except Exception:
            return None

    def item_cover(self, view, key):
        """The picture of a song or an album card as a data: URL, or None. The window asks for them one by one (with a few at a time)
        so that a list of fifty songs or sixty albums appears at once and its pictures fill in."""
        info = (self._views.get(view) or {}).get("infos", {}).get(key)
        if info is None and key in self._cards and isinstance(self._cards[key][0], ArtistInfo):
            return self._artist_picture(self._cards[key][0])
        if info is None and key in self._cards and isinstance(self._cards[key][0], AlbumInfo):
            album = self._cards[key][0]
            # No title: the cover is looked for as the album's (not as the cover of a song with the album's name).
            info = SongInfo(source=album.source, title="", artist=album.artist, album=album.title, cover_urls=album.cover_urls)
        return self._one_cover(info) if info is not None else None

    def _show_covers(self, items, tracks):
        """Replace each item's picture address by the picture itself. The window cannot load Deezer's pictures when Deezer
        refuses the connection (403 by IP or VPN), so they are asked through the cover chain, which tries other services."""
        if not items:
            return
        tagger = self._covers()

        def thumb(item):
            try:
                return tagger.preview_cover(tracks[item["key"]].song_info)[0]
            except Exception:
                return None

        with ThreadPoolExecutor(max_workers=len(items)) as pool:
            for item, picture in zip(items, pool.map(thumb, items)):
                item["cover"] = picture or const.UNKNOWN_ALBUM_COVER_URL

    def _preview(self, kind, url, last):
        if self._busy:
            return {"error": "Hay una descarga en curso. Espera a que termine o cancélala."}
        if not login.is_client_configured():
            return {"error": "setup_required", "message": "Primero conecta el programa con Spotify (Tutorial)."}
        needs_login = kind in ("playlist", "liked")
        if needs_login and not login.is_user_logged_in():
            return {"error": "login_required", "message": "Para leer tus playlists y tus favoritos hay que iniciar sesión en Spotify."}

        self._apply_settings()
        try:
            spotify = Spotify(SpotifyAuthType.USER if needs_login else SpotifyAuthType.ANONYMOUS)
        except Exception:
            return {"error": "No pude conectarme a Spotify. Si cambiaste o borraste tu app de Spotify, vuelve a conectarla en Tutorial."}

        helper = self._make_downloader(spotify=None, youtube=None)
        try:
            if kind == "song":
                track = spotify.track(url)
                track.get_title()   # loads it
                tracks, title, image, folder, total = [track], track.get_title(), track.get_metadata()["image_url"], "tracks", 1
                output_path = os.path.join(self._downloads_dir(), "tracks") + os.sep
            else:
                if kind == "album":
                    collection, folder = spotify.album(url), "albums"
                elif kind == "playlist":
                    collection, folder = spotify.playlist(url), "playlists"
                else:
                    collection, folder = spotify.likedSongs(last), "liked"
                title = collection.get_title()
                tracks = collection.get_tracks()
                image = collection.metadata.get("image_url") if kind != "liked" else None
                total = getattr(collection, "total", None) or len(tracks)
                output_path = os.path.join(self._downloads_dir(), folder, sanitize_filename(title)) + os.sep
        except (SpotifyAlbumNotFound, SpotifyPlaylistNotFound, SpotifyTrackNotFound):
            return {"error": "Spotify no encontró ese enlace. Revisa que esté completo."}
        except (SpotifyNetworkError, SpotifyRateLimited) as error:
            return {"error": f"No pude hablar con Spotify: {error}"}
        except (SpotifyRetrievalError, InvalidSpotifyURL):
            return {"error": "No pude leer eso de Spotify. Las playlists solo se pueden leer si son TUYAS."}
        except Exception as error:
            traceback.print_exc()   # on Android this reaches logcat (python.stderr)
            return {"error": f"Algo salió mal al leer el enlace ({type(error).__name__}: {str(error)[:160]})."}

        tracks, interludes = helper.split_interludes(tracks)
        plan, repeated, _renamed = plan_filenames(tracks, self._settings["name_style"])
        items = []
        for _index, track, name in plan:
            meta = track.get_metadata()
            items.append({
                "key": track.resource_id,
                "title": track.get_title(),
                "artists": ", ".join(meta["artist"]),
                "album": meta["album"],
                "seconds": round(meta["duration_ms"] / 1000),
                "cover": meta["image_url"],
                "saved": (getattr(track, "added_at", None) or "")[:10],
                "already": helper.already_downloaded(track, name, output_path),
            })

        view = self._new_view(
            spotify=spotify,
            tracks={t.resource_id: t for _i, t, _n in plan},
            output_path=output_path,
            kind=kind,
            source_url=url or "" if kind == "playlist" else "",
            group_name=sanitize_filename(title) if kind == "playlist" else "",
            title=title,
        )
        return {"kind": kind, "title": title, "cover": image, "items": items, "total": total, "folder": output_path,
                "interludes": [t.get_title() for t in interludes], "repeated": len(repeated),
                "limited": bool(last) and total > len(items), "view": view}

    # --- downloading -----------------------------------------------------------------------------------------

    def _effective_wifi_ok(self):
        if self._allow_mobile_once or os.environ.get("BURDAMIX_PLATFORM") != "android":
            return True
        if not self._settings.get("wifi_only", True):
            return True
        try:
            return bool(self._is_on_wifi())
        except Exception:
            return True

    def download_allow_mobile_once(self):
        """Allow paused Android download queue to continue over mobile data for the current run."""
        self._allow_mobile_once = True
        return {"ok": True}

    def _on_track_saved_auto_lyrics(self, track, _path):
        if not self._settings.get("auto_lyrics"):
            return
        try:
            meta = track.get_metadata()
            raw_artist = meta.get("artist")
            artist = ", ".join(raw_artist) if isinstance(raw_artist, (list, tuple)) else (raw_artist or track.get_artist())
            title = meta.get("title") or track.get_title()
            album = meta.get("album") or ""
            duration = round((meta.get("duration_ms") or 0) / 1000)
            self._lyrics.get(artist, title, album, duration)
        except Exception:
            pass

    def _make_downloader(self, spotify, youtube):
        on_saved = self._on_track_saved_auto_lyrics if self._settings.get("auto_lyrics") else None
        wifi_fn = self._effective_wifi_ok if (os.environ.get("BURDAMIX_PLATFORM") == "android" and self._settings.get("wifi_only", True)) else None
        return SpotifyDownloader(spotify, youtube, BEST_QUALITY_BPS, const.DEFAULT_MAX_LENGTH_FOR_DOWNLOAD,
                                 const.DEFAULT_MIN_VIEWS_FOR_DOWNLOAD, self._settings["workers"],
                                 skip_interludes=self._settings["skip_interludes"], on_event=self._push,
                                 name_style=self._settings["name_style"], download_manager=self._download_manager,
                                 on_track_saved=on_saved, wifi_check=wifi_fn)

    def _push(self, kind, **data):
        with self._lock:
            self._events.append({"kind": kind, "t": time.time(), **data})

    def get_events(self):
        with self._lock:
            events, self._events = self._events, []
        return events

    def start_download(self, keys, view=None):
        if self._busy:
            return {"ok": False, "error": "Ya hay una descarga en curso."}
        pending = self._views.get(view) if view else self._pending
        if not pending:
            return {"ok": False, "error": "Primero pega un enlace."}
        chosen = [pending["tracks"][k] for k in (keys or []) if k in pending["tracks"]]
        if not chosen:
            return {"ok": False, "error": "No hay canciones marcadas."}

        self._busy = True
        with self._lock:
            self._events = []
        threading.Thread(target=self._run_download, args=(pending, chosen), daemon=True).start()
        return {"ok": True, "count": len(chosen)}

    def _run_download(self, pending, chosen):
        summary = {"folder": pending["output_path"], "failed": [], "blocked": False, "cancelled": False,
                   "advice": [], "outdated_ytdlp": False, "error": None}
        d = None
        try:
            tempdirs.clean_stale()
            self._download_manager.enqueue_batch(
                [{"key": t.resource_id, "title": t.get_title(), "artist": t.get_artist()} for t in chosen],
                pending["output_path"],
            )
            d = self._make_downloader(pending["spotify"], YouTube(self._settings["browser"] or None))
            d._tagger = self._cover_tagger   # searched songs are tagged with the cover already found for the preview (None: made when needed)
            d.completer = self._catalog.complete
            self._downloader = d
            d.prep_folder(pending["output_path"])
            before_files = set()
            if os.environ.get("BURDAMIX_PLATFORM") == "android" and os.path.isdir(pending["output_path"]):
                before_files = {f for f in os.listdir(pending["output_path"]) if f.lower().endswith(".mp3")}
            skipped = d.download_tracks(pending["output_path"], chosen)

            if os.environ.get("BURDAMIX_PLATFORM") == "android" and os.path.isdir(pending["output_path"]):
                self._export_android_downloads(pending["output_path"], before_files)

            summary["blocked"] = d.blocked
            summary["cancelled"] = d.cancelled.is_set()
            summary["outdated_ytdlp"] = any(suggests_outdated_ytdlp(e) for _, e in skipped)
            for track, error in skipped:
                tid = self._download_manager.task_id_for(track.resource_id, pending["output_path"])
                self._download_manager.record_failure(tid, track.get_title(), error)
                summary["failed"].append({"key": track.resource_id, "title": track.get_title(),
                                          "artists": track.get_artist(), "reason": friendly_reason(error),
                                          "category": reason_category(error)})
            failed_ids = {t.resource_id for t, _ in skipped}
            failed_tracks = [t for t, _ in skipped]
            if failed_tracks:
                self._last_failed = {
                    "spotify": pending.get("spotify"),
                    "output_path": pending["output_path"],
                    "kind": pending.get("kind"),
                    "group_name": pending.get("group_name"),
                    "source_url": pending.get("source_url"),
                    "title": pending.get("title", ""),
                    "tracks": {t.resource_id: t for t in failed_tracks},
                }
            else:
                self._last_failed = None
            for track in chosen:
                if track.resource_id not in failed_ids and not d.cancelled.is_set():
                    tid = self._download_manager.task_id_for(track.resource_id, pending["output_path"])
                    self._download_manager.mark_done(tid)
            if d.cancelled.is_set():
                self._download_manager.mark_cancelled()
            elif pending.get("kind") == "playlist" and pending.get("source_url") and pending.get("group_name"):
                self._playlist_sources.remember(
                    pending["group_name"],
                    pending["source_url"],
                    kind="playlist",
                    title=pending.get("title", ""),
                )
            summary["advice"] = [ADVICE[c] for c in ADVICE if any(f["category"] == c for f in summary["failed"])]
        except Exception as error:   # whatever happens, the window must hear the download ended
            summary["error"] = f"La descarga se detuvo ({type(error).__name__})."
        finally:
            if d is not None:
                d.rm_tmp_folder()
            self._downloader = None
            self._allow_mobile_once = False
            self._busy = False
            self._push("finished", **summary)

    def _export_android_downloads(self, output_path, before_files):
        """Best-effort publish of newly saved MP3 files into public Music/Burdamix via MediaStore."""
        try:
            from java import jclass
            app = jclass("com.chaquo.python.android.AndroidPlatform").getApplication()
            storage = jclass("app.burdamix.Storage")
            root = self._downloads_dir()
            try:
                rel_sub = os.path.relpath(output_path, root).replace("\\", "/").strip(".")
            except ValueError:
                rel_sub = ""
            if rel_sub == ".":
                rel_sub = ""
            for name in os.listdir(output_path):
                if name.lower().endswith(".mp3") and name not in before_files:
                    full = os.path.join(output_path, name)
                    if os.path.isfile(full):
                        storage.exportToPublicMusic(app, full, rel_sub)
        except Exception:
            pass

    def cancel_download(self):
        d = self._downloader
        if d is not None:
            d.cancelled.set()
        self._download_manager.mark_cancelled()
        return d is not None

    # --- download diagnostics, queue & cache repair -------------------------------------------------------------

    def diagnostics_report(self):
        return download_diagnostics.diagnose(self._downloads_dir(), manager=self._download_manager, busy=self._busy)

    def diagnostics_clear_cache(self, scope="ytdlp"):
        return download_diagnostics.clear_cache(str(scope or "ytdlp"), manager=self._download_manager, media_server=self._media)

    def diagnostics_repair(self):
        return download_diagnostics.repair(
            self._downloads_dir(),
            manager=self._download_manager,
            media_server=self._media,
            downloader_ref=self._downloader,
        )

    def diagnostics_check_updates(self):
        return download_diagnostics.check_updates()

    def download_queue_status(self):
        return self._download_manager.status_summary()

    def download_pause(self):
        self._download_manager.pause_all("Pausado por el usuario.")
        return {"ok": True, **self._download_manager.status_summary()}

    def download_resume(self):
        self._download_manager.resume_all()
        return {"ok": True, **self._download_manager.status_summary()}

    def download_retry_failed(self):
        count = self._download_manager.retry_failed()
        return {"ok": True, "requeued": count, **self._download_manager.status_summary()}

    def download_retry_failed_batch(self):
        """Immediately re-download only the failed tracks from the last batch into the same folder."""
        if self._busy:
            return {"ok": False, "error": "Ya hay una descarga en curso."}
        lf = self._last_failed
        if not lf or not lf.get("tracks"):
            return {"ok": False, "error": "No hay descargas fallidas pendientes para reintentar."}
        chosen = list(lf["tracks"].values())
        pending = {
            "spotify": lf.get("spotify"),
            "output_path": lf["output_path"],
            "kind": lf.get("kind"),
            "group_name": lf.get("group_name"),
            "source_url": lf.get("source_url"),
            "title": lf.get("title", ""),
            "tracks": lf["tracks"],
        }
        self._busy = True
        with self._lock:
            self._events = []
        threading.Thread(target=self._run_download, args=(pending, chosen), daemon=True).start()
        return {"ok": True, "count": len(chosen)}

    def download_reorder(self, keys, view=None):
        """Reorder pending track keys in the active preview or download queue."""
        if not isinstance(keys, list):
            return {"ok": False}
        pending = self._views.get(view) if view else self._pending
        if pending and isinstance(pending.get("tracks"), dict):
            ordered = {}
            for k in keys:
                if k in pending["tracks"]:
                    ordered[k] = pending["tracks"][k]
            for k, v in pending["tracks"].items():
                if k not in ordered:
                    ordered[k] = v
            pending["tracks"] = ordered
            task_ids = [self._download_manager.task_id_for(k, pending["output_path"]) for k in keys]
            self._download_manager.reorder_pending(task_ids)
        return {"ok": True}

    def download_clear_done(self):
        cleared = self._download_manager.clear_finished()
        return {"ok": True, "cleared": cleared, **self._download_manager.status_summary()}

    def tags_incomplete_library(self, limit=100):
        """Return disk paths of library tracks missing cover or complete ID3 tags for 1-click Batch Auto-Tag."""
        if not self._library.listing():
            self._library.scan(self._downloads_dir(), extra_folders=self._extra_music_dirs())
        cap = max(1, min(300, int(limit or 100)))
        out = []
        for t in self._library.listing():
            if t.get("complete") and t.get("cover"):
                continue
            p = t.get("path") or self._library.path_of(t.get("id"))
            if p and os.path.isfile(p):
                out.append(p)
                if len(out) >= cap:
                    break
        return out

    # --- completing tags and covers of audio files ---------------------------------------------------------------

    def tags_pick_files(self):
        if self._window is None:
            return []
        import webview
        kind = getattr(getattr(webview, "FileDialog", None), "OPEN", None) or webview.OPEN_DIALOG
        chosen = self._window.create_file_dialog(kind, allow_multiple=True,
                                                 file_types=("Audio (*.mp3;*.flac;*.m4a;*.ogg;*.oga;*.opus)", "Todos los archivos (*.*)"))
        return list(chosen or [])

    def tags_pick_folder(self):
        chosen = self.choose_folder()
        return [chosen] if chosen else []

    def tags_pick_image(self):
        if self._window is None:
            return None
        import webview
        kind = getattr(getattr(webview, "FileDialog", None), "OPEN", None) or webview.OPEN_DIALOG
        chosen = self._window.create_file_dialog(kind, file_types=("Imágenes (*.jpg;*.jpeg;*.png;*.webp;*.bmp)", "Todos los archivos (*.*)"))
        return chosen[0] if chosen else None

    def tags_set_cover(self, path, image_path):
        return self._tags.set_cover(path, image_path)

    def tags_set_cover_data(self, path, data_b64):
        """A cover sent as bytes (the phone's picker gives the picture, not a path)."""
        return self._tags.set_cover_data(path, data_b64)

    def tags_scan(self, paths):
        return self._tags.scan(paths if isinstance(paths, list) else [])

    def tags_identify(self, paths, title=None, artist=None, skip_complete=True):
        return self._tags.identify(paths, title, artist, skip_complete)

    def tags_prepare(self, path, candidate):
        return self._tags.prepare(path, candidate, self._settings["name_style"])

    def tags_cover_preview(self, candidate):
        return self._tags.cover_preview(candidate)

    def tags_apply(self, items, rename=False):
        return self._tags.apply(items, rename, self._settings["name_style"])

    def tags_cancel(self):
        return self._tags.cancel()

    def tags_pause(self):
        return {"ok": self._tags.pause(), **self._tags.status()}

    def tags_resume(self):
        return {"ok": self._tags.resume(), **self._tags.status()}

    def tags_status(self):
        return self._tags.status()

    def tags_pending(self):
        return self._tags.pending_recovery()

    def get_tag_events(self):
        return self._tags.get_events()

    # --- 30-day own trash bin (Android & custom bin) ----------------------------------------------------------

    def _effective_trash_dir(self):
        if self._trash_dir:
            return self._trash_dir
        if os.environ.get("BURDAMIX_PLATFORM") == "android":
            return os.path.join(const.data_dir(), "papelera")
        return None

    def trash_list(self):
        tdir = self._effective_trash_dir()
        if not tdir or not os.path.isdir(tdir):
            return {"supported": bool(tdir), "items": []}
        items = []
        for name in sorted(os.listdir(tdir)):
            if name.endswith(".meta.json"):
                continue
            full = os.path.join(tdir, name)
            if not os.path.isfile(full):
                continue
            meta = {}
            meta_path = full + ".meta.json"
            if os.path.isfile(meta_path):
                try:
                    with open(meta_path, encoding="utf-8") as mf:
                        loaded = json.load(mf)
                    if isinstance(loaded, dict):
                        meta = loaded
                except (OSError, ValueError):
                    pass
            try:
                deleted_at = float(meta.get("deleted_at") or os.path.getmtime(full))
                size = os.path.getsize(full)
            except OSError:
                deleted_at, size = time.time(), 0
            days_left = max(0, 30 - int((time.time() - deleted_at) / 86400))
            items.append({
                "trash_name": name,
                "name": meta.get("name") or name,
                "deleted_at": deleted_at,
                "days_left": days_left,
                "size_kb": round(size / 1024, 1),
            })
        items.sort(key=lambda it: -it["deleted_at"])
        return {"supported": True, "items": items}

    def trash_restore(self, trash_names=None):
        import shutil
        tdir = self._effective_trash_dir()
        if not tdir or not os.path.isdir(tdir):
            return {"ok": False, "restored": 0, "failed": 0, "error": "Papelera no disponible."}
        names = list(trash_names) if isinstance(trash_names, (list, tuple)) else [
            n for n in os.listdir(tdir) if not n.endswith(".meta.json")
        ]
        restored, failed = 0, 0
        dl_root = self._downloads_dir()
        for name in names:
            if not isinstance(name, str) or name.endswith(".meta.json"):
                continue
            src = os.path.join(tdir, name)
            if not _is_inside(tdir, src) or not os.path.isfile(src):
                failed += 1
                continue
            meta_path = src + ".meta.json"
            dest = None
            if os.path.isfile(meta_path):
                try:
                    with open(meta_path, encoding="utf-8") as mf:
                        meta = json.load(mf)
                    orig = meta.get("original_path")
                    if isinstance(orig, str) and _is_inside(dl_root, orig):
                        dest = orig
                except (OSError, ValueError):
                    pass
            if not dest:
                clean = re.sub(r"^\d+-", "", os.path.basename(name)) or os.path.basename(name)
                dest = os.path.join(dl_root, "restored", clean)
            if not _is_inside(dl_root, dest):
                failed += 1
                continue
            try:
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                if os.path.exists(dest):
                    stem, ext = os.path.splitext(dest)
                    dest = f"{stem} (restaurado {int(time.time())}){ext}"
                shutil.move(src, dest)
                if os.path.isfile(meta_path):
                    os.remove(meta_path)
                restored += 1
            except OSError:
                failed += 1
        return {"ok": failed == 0, "restored": restored, "failed": failed}

    def trash_empty(self):
        tdir = self._effective_trash_dir()
        if not tdir or not os.path.isdir(tdir):
            return {"ok": True, "removed": 0}
        removed = 0
        for name in os.listdir(tdir):
            full = os.path.join(tdir, name)
            if not _is_inside(tdir, full):
                continue
            try:
                if os.path.isfile(full):
                    os.remove(full)
                    if not name.endswith(".meta.json"):
                        removed += 1
            except OSError:
                pass
        return {"ok": True, "removed": removed}

    # --- folders and updates ---------------------------------------------------------------------------------

    def open_folder(self, path=None):
        target = path or self._downloads_dir()
        while target and not os.path.isdir(target):   # the folder appears with the first download: open what exists
            parent = os.path.dirname(target.rstrip("\\/"))
            if parent == target:
                return False
            target = parent
        if not target:
            return False
        if sys.platform == "win32":
            os.startfile(target)
        else:
            subprocess.Popen(["xdg-open", target])
        return True

    def choose_folder(self):
        if self._window is None:
            return None
        import webview
        kind = getattr(getattr(webview, "FileDialog", None), "FOLDER", None) or webview.FOLDER_DIALOG
        chosen = self._window.create_file_dialog(kind, directory=self._downloads_dir())
        return chosen[0] if chosen else None

    def update_ytdlp(self):
        """Look for a newer yt-dlp. On Android it checks safely against PyPI without invoking pip."""
        try:
            if os.environ.get("BURDAMIX_PLATFORM") == "android":
                report = download_diagnostics.check_updates()
                if not report.get("ok"):
                    return {"ok": False, "message": report.get("error") or "No pude comprobar actualizaciones."}
                yt = report.get("ytdlp") or {}
                if yt.get("update_available"):
                    return {
                        "ok": True,
                        "restart": False,
                        "message": f"Hay una versión nueva de yt-dlp ({yt.get('latest')} frente a {yt.get('current')}). Actualiza el APK oficial de Burdamix.",
                    }
                return {"ok": True, "message": f"yt-dlp {yt.get('current', '')} ya está al día."}
            if const.IS_FROZEN:
                result = updater.download_latest_ytdlp()
                if result is None:
                    return {"ok": True, "message": "Ya tienes la versión más nueva de yt-dlp."}
                return {"ok": True, "restart": True,
                        "message": f"yt-dlp actualizado: {result[0]} -> {result[1]}. Cierra Burdamix y ábrelo otra vez."}
            done = subprocess.run([sys.executable, "-m", "pip", "install", "--upgrade", "--quiet", "yt-dlp"],
                                  capture_output=True, text=True, timeout=120)
            if done.returncode != 0:
                return {"ok": False, "message": "No pude actualizar yt-dlp (¿sin internet?)."}
            return {"ok": True, "restart": True, "message": "yt-dlp actualizado. Cierra Burdamix y ábrelo otra vez."}
        except updater.UpdateError as error:
            return {"ok": False, "message": str(error)}
        except (OSError, subprocess.SubprocessError):
            return {"ok": False, "message": "No pude actualizar yt-dlp (¿sin internet?)."}

    # --- volume normalization, profile backup & duplicate detector -------------------------------------------

    def track_loudness(self, track_id):
        """Return cached or freshly measured LUFS normalization gain_db toward -14 LUFS."""
        if not isinstance(track_id, str) or not track_id:
            return {"ok": False, "gain_db": 0.0}
        path = self._library.path_of(track_id)
        if not path or not os.path.isfile(path):
            return {"ok": False, "gain_db": 0.0}
        try:
            st = os.stat(path)
            mtime_ns = getattr(st, "st_mtime_ns", int(st.st_mtime * 1e9))
            size = st.st_size
        except OSError:
            return {"ok": False, "gain_db": 0.0}
        idx = getattr(self._library, "_index", None)
        if idx is not None:
            cached = idx.get_loudness(path, mtime_ns, size)
            if cached is not None:
                return {"ok": True, "id": track_id, "gain_db": cached}
        gain = loudness.measure_gain_db(path)
        if gain is None:
            return {"ok": False, "id": track_id, "gain_db": 0.0}
        if idx is not None:
            idx.set_loudness(path, mtime_ns, size, gain)
        return {"ok": True, "id": track_id, "gain_db": gain}

    def profile_export(self):
        """Export likes, playlists, smart playlists, stats, lyrics, and portable settings as JSON."""
        data = profile_backup.export_profile(
            self._library,
            self._collections,
            self._smart,
            self._stats,
            self._lyrics,
            self._settings,
            self._downloads_dir(),
            playlist_covers_dir=self._pl_covers_dir,
        )
        stamp = time.strftime("%Y%m%d-%H%M")
        return {
            "ok": True,
            "filename": f"burdamix-perfil-{stamp}.json",
            "json": json.dumps(data, ensure_ascii=False, indent=2),
        }

    def profile_export_file(self):
        """Write profile backup to share folder (Android) or Save As dialog (Windows)."""
        exported = self.profile_export()
        share_dir = os.environ.get("BURDAMIX_SHARE_DIR")
        if share_dir:
            os.makedirs(share_dir, exist_ok=True)
            for name in os.listdir(share_dir):
                if name.startswith("burdamix-perfil-") and name.endswith(".json"):
                    try:
                        os.remove(os.path.join(share_dir, name))
                    except OSError:
                        pass
            target = os.path.join(share_dir, exported["filename"])
            with open(target, "w", encoding="utf-8") as f:
                f.write(exported["json"])
            return {"ok": True, "path": target, "filename": exported["filename"]}
        if self._window is not None:
            import webview
            kind = getattr(getattr(webview, "FileDialog", None), "SAVE", None) or webview.SAVE_DIALOG
            chosen = self._window.create_file_dialog(
                kind,
                directory=self._downloads_dir(),
                save_filename=exported["filename"],
                file_types=("Copia Burdamix (*.json)",),
            )
            path = chosen[0] if isinstance(chosen, (list, tuple)) and chosen else chosen
            if not path:
                return {"ok": False, "cancelled": True}
            with open(path, "w", encoding="utf-8") as f:
                f.write(exported["json"])
            return {"ok": True, "path": path, "filename": os.path.basename(path)}
        return exported

    def profile_import(self, raw_json):
        """Merge a portable Burdamix backup JSON string or dict into the current profile."""
        if isinstance(raw_json, str):
            if len(raw_json.encode("utf-8", errors="ignore")) > profile_backup.MAX_BACKUP_BYTES:
                return {"ok": False, "error": "El archivo de copia supera el límite permitido (25 MB)."}
            try:
                payload = json.loads(raw_json)
            except ValueError:
                return {"ok": False, "error": "Ese archivo no tiene formato JSON válido."}
        elif isinstance(raw_json, dict):
            payload = raw_json
        else:
            return {"ok": False, "error": "Copia de seguridad inválida."}
        if not self._library.listing():
            self._library.scan(self._downloads_dir(), extra_folders=self._extra_music_dirs())
        try:
            summary = profile_backup.import_profile(
                payload,
                self._library,
                self._collections,
                self._smart,
                self._stats,
                self._lyrics,
                downloads_dir=self._downloads_dir(),
                apply_settings_fn=self.save_settings,
                playlist_covers_dir=self._pl_covers_dir,
            )
            return summary
        except ValueError as error:
            return {"ok": False, "error": str(error)}

    def profile_import_file(self):
        """Open file dialog on desktop and import a Burdamix profile JSON."""
        if self._window is None:
            return {"ok": False, "error": "Usa el selector de archivo de la interfaz."}
        import webview
        kind = getattr(getattr(webview, "FileDialog", None), "OPEN", None) or webview.OPEN_DIALOG
        chosen = self._window.create_file_dialog(kind, directory=self._downloads_dir(), file_types=("Copia Burdamix (*.json)",))
        path = chosen[0] if isinstance(chosen, (list, tuple)) and chosen else chosen
        if not path:
            return {"ok": False, "cancelled": True}
        try:
            if os.path.getsize(path) > profile_backup.MAX_BACKUP_BYTES:
                return {"ok": False, "error": "El archivo de copia supera el límite de 25 MB."}
            with open(path, encoding="utf-8") as f:
                raw = f.read()
        except OSError:
            return {"ok": False, "error": "No pude leer ese archivo."}
        return self.profile_import(raw)

    def library_duplicates(self):
        """Detect probable duplicate songs in the library."""
        tracks = self._library.listing()
        if not tracks:
            tracks = self._library.scan(self._downloads_dir(), extra_folders=self._extra_music_dirs())
        return duplicates.find_duplicates(tracks, self._library.path_of)

    def library_resolve_duplicates(self, pairs):
        """Move selected duplicate files to trash while preserving likes and playlist memberships."""
        root = self._downloads_dir()
        safe_pairs = []
        for entry in pairs if isinstance(pairs, list) else []:
            if not isinstance(entry, dict):
                continue
            keep_id = entry.get("keep")
            keep_path = self._library.path_of(keep_id) if isinstance(keep_id, str) else None
            if not keep_path or not (_is_inside(root, keep_path) or os.path.isfile(keep_path)):
                continue
            rem_ids = []
            for rid in entry.get("remove") or []:
                rp = self._library.path_of(rid) if isinstance(rid, str) else None
                if rp and (_is_inside(root, rp) or any(_is_inside(ed, rp) for ed in self._extra_music_dirs())):
                    rem_ids.append(rid)
            if rem_ids:
                safe_pairs.append({"keep": keep_id, "remove": rem_ids})
        res = duplicates.resolve_duplicates(
            safe_pairs,
            self._library.path_of,
            self._collections,
            self._trash,
            on_removed=self._library.forget,
        )
        return res

    # --- playlist updater, smart mix, corrupt detector, wrapped card, LAN sync & updates ---------------------

    def playlist_check_updates(self, group_name):
        """Check Spotify for new songs in a previously downloaded playlist."""
        src = self._playlist_sources.get(group_name)
        if not src or not src.get("url"):
            return {"ok": False, "error": "Esta playlist no tiene un enlace de Spotify guardado todavía."}
        res = self._preview("playlist", src["url"], None)
        if not isinstance(res, dict) or res.get("error"):
            return {"ok": False, "error": (res or {}).get("message") or (res or {}).get("error") or "No pude consultar Spotify."}
        new_items = [it for it in (res.get("items") or []) if not it.get("already")]
        return {
            "ok": True,
            "view": res.get("view"),
            "title": res.get("title") or group_name,
            "total": res.get("total") or len(res.get("items") or []),
            "new_count": len(new_items),
            "items": new_items,
            "folder": res.get("folder") or "",
        }

    def library_smart_mix(self, track_id, limit=30):
        """Generate an offline ~30-track radio mix seeded from `track_id`."""
        tracks = self._library.listing()
        if not tracks:
            tracks = self._library.scan(self._downloads_dir(), extra_folders=self._extra_music_dirs())
        seed = next((t for t in tracks if t.get("id") == track_id), None)
        if not seed:
            return {"ok": False, "error": "Esa canción ya no está en tu biblioteca.", "ids": []}
        with_paths = [{**t, "path": self._library.path_of(t["id"]) or ""} for t in tracks]
        seed_with_path = {**seed, "path": self._library.path_of(track_id) or ""}
        ids = smart_mix.build_mix(
            seed_with_path,
            with_paths,
            stats_events=self._stats._events(),
            tag_reader=tagwriter.read_tags,
            limit=limit,
        )
        return {"ok": True, "seed": track_id, "ids": ids}

    def library_scan_corrupt(self, deep=False):
        """Find corrupt, zero-byte, unreadable, or truncated audio files."""
        tracks = self._library.listing()
        if not tracks:
            tracks = self._library.scan(self._downloads_dir(), extra_folders=self._extra_music_dirs())
        return integrity.scan_corrupt(tracks, self._library.path_of, deep=bool(deep))

    def library_trash_corrupt(self, ids):
        """Move selected corrupt files to trash and remove them from collections."""
        root = self._downloads_dir()
        removed = 0
        failed = 0
        gone_paths = []
        for tid in ids if isinstance(ids, list) else []:
            path = self._library.path_of(tid) if isinstance(tid, str) else None
            if not path or not (_is_inside(root, path) or any(_is_inside(ed, path) for ed in self._extra_music_dirs())):
                failed += 1
                continue
            try:
                self._trash(path)
                self._library.forget(path)
                gone_paths.append(path)
                removed += 1
            except Exception:
                failed += 1
        if gone_paths:
            self._collections.forget(gone_paths)
        return {"ok": True, "removed": removed, "failed": failed}

    def library_redownload_corrupt(self, track_id):
        """Trash a corrupt song and re-download it into its exact folder while keeping likes and playlists."""
        if self._busy:
            return {"ok": False, "error": "Espera a que termine la descarga actual."}
        old_path = self._library.path_of(track_id) if isinstance(track_id, str) else None
        item = self._song(track_id)
        if not old_path or not item:
            return {"ok": False, "error": "No encontré ese archivo en tu biblioteca."}
        root = self._downloads_dir()
        if not (_is_inside(root, old_path) or any(_is_inside(ed, old_path) for ed in self._extra_music_dirs())):
            return {"ok": False, "error": "Ese archivo está fuera de tu carpeta de música."}

        artist = (item.get("artist") or "").strip()
        title = (item.get("title") or "").strip() or os.path.splitext(os.path.basename(old_path))[0]
        album = (item.get("album") or "").strip()
        folder = os.path.dirname(old_path) + os.sep
        query = f"{artist} {title}".strip()

        song = None
        try:
            songs, _ = search_songs(query, 3)
            song = songs[0] if songs else None
        except Exception:
            song = None
        if song is None:
            song = SongInfo(source="local", artist=artist, title=title, album=album)

        track = TextTrack(song, asked=query)
        helper = self._make_downloader(spotify=None, youtube=YouTube(self._settings["browser"] or None))
        base_name = os.path.splitext(os.path.basename(old_path))[0]

        self._busy = True
        try:
            if os.path.isfile(old_path):
                self._trash(old_path)
            self._library.forget(old_path)
            ok = helper.download_track(track=track, output_path=folder, as_sub_function=False, filename=base_name)
            if not ok:
                return {"ok": False, "error": "No pude volver a descargar esa canción."}
            new_path = folder + base_name + ".mp3"
            if os.path.isfile(new_path):
                self._collections.renamed(old_path, new_path)
            self._library.scan(self._downloads_dir(), extra_folders=self._extra_music_dirs())
            return {"ok": True, "path": new_path, "title": title}
        except Exception as error:
            return {"ok": False, "error": f"Falló la descarga: {type(error).__name__}"}
        finally:
            self._busy = False

    def _wrapped_png_bytes(self, period="month", accent="#b5ef4a"):
        p = "year" if period == "year" else "month"
        summary = self._stats.summary(p)
        cover_bytes = None
        top_artist = ((summary.get("artists") or [{}])[0]).get("artist") or ""
        if top_artist:
            norm_top = normalize(top_artist)
            for t in self._library.listing():
                if t.get("cover") and normalize(t.get("artist")) == norm_top:
                    path = self._library.path_of(t["id"])
                    if path:
                        cover_bytes = tagwriter.read_cover(path)
                        if cover_bytes:
                            break
        return wrapped_card.render_wrapped_card(summary, period=p, accent_hex=accent or "#b5ef4a", cover_bytes=cover_bytes)

    def stats_wrapped_preview(self, period="month", accent="#b5ef4a"):
        """Return a PNG data URI preview for the monthly/yearly Wrapped card."""
        png = self._wrapped_png_bytes(period=period, accent=accent)
        return {"ok": True, "data_uri": "data:image/png;base64," + base64.b64encode(png).decode("ascii")}

    def stats_wrapped_card(self, period="month", accent="#b5ef4a"):
        """Save or prepare the monthly/yearly 1080x1350 Wrapped card PNG."""
        p = "year" if period == "year" else "month"
        png = self._wrapped_png_bytes(period=p, accent=accent)
        fname = f"burdamix-resumen-{'anual' if p == 'year' else 'mensual'}.png"
        share_dir = os.environ.get("BURDAMIX_SHARE_DIR")
        if share_dir:
            os.makedirs(share_dir, exist_ok=True)
            target = os.path.join(share_dir, fname)
            with open(target, "wb") as f:
                f.write(png)
            return {"ok": True, "path": target, "filename": fname}
        return self._save_as(fname, png, ("Imagen PNG (*.png)",))

    def lan_sync_start(self):
        """Start local Wi-Fi sync server and return QR SVG + connection code."""
        if not self._library.listing():
            self._library.scan(self._downloads_dir(), extra_folders=self._extra_music_dirs())
        if self._sync_server is None:
            self._sync_server = lan_sync.SyncServer(
                self._library,
                self._collections,
                self._smart,
                self._stats,
                self._lyrics,
                lambda: self._settings,
                self._downloads_dir,
                apply_settings_fn=self.save_settings,
                on_tracks_changed=lambda: self._library.scan(self._downloads_dir(), extra_folders=self._extra_music_dirs()),
                playlist_covers_dir=self._pl_covers_dir,
            )
        return self._sync_server.start()

    def lan_sync_stop(self):
        if self._sync_server is not None:
            self._sync_server.stop()
            self._sync_server = None
        return {"ok": True}

    def lan_sync_run(self, qr_text, mode="full"):
        """Run bidirectional LAN Wi-Fi synchronization against peer QR code in a background thread."""
        with self._sync_lock:
            if self._sync_state.get("running"):
                return {"ok": False, "error": "Ya hay una sincronización en curso."}
            try:
                lan_sync.parse_sync_qr(qr_text)
            except ValueError as err:
                return {"ok": False, "error": str(err)}
            self._sync_state = {"running": True, "stage": "connecting", "done": 0, "total": 0, "result": None, "error": None}

        def _worker():
            try:
                if not self._library.listing():
                    self._library.scan(self._downloads_dir(), extra_folders=self._extra_music_dirs())
                res = lan_sync.sync_with_peer(
                    qr_text,
                    "profile" if mode == "profile" else "full",
                    self._library,
                    self._collections,
                    self._smart,
                    self._stats,
                    self._lyrics,
                    self._settings,
                    self._downloads_dir(),
                    apply_settings_fn=self.save_settings,
                    progress_cb=lambda p: self._sync_state.update(p),
                    playlist_covers_dir=self._pl_covers_dir,
                )
                self._library.scan(self._downloads_dir(), extra_folders=self._extra_music_dirs())
                self._sync_state.update({"running": False, "stage": "done", "result": res, "error": None})
            except Exception as err:
                self._sync_state.update({"running": False, "stage": "error", "error": str(err) or type(err).__name__})

        threading.Thread(target=_worker, daemon=True).start()
        return {"ok": True}

    def lan_sync_status(self):
        return dict(self._sync_state)

    def app_check_update(self, force=False):
        return self._update_checker.check(force=bool(force))

    def app_dismiss_update(self, tag):
        return self._update_checker.dismiss(tag)

    # --- LAN Connect (Spotify Connect-style remote playback + pairing) ---------------------------------------

    def connect_status(self):
        return {**self._connect.status(), "enabled": bool(self._settings.get("lan_connect", True))}

    def connect_set_enabled(self, enabled):
        flag = bool(enabled)
        self.save_settings({"lan_connect": flag})
        if flag:
            try:
                self._connect.start()
            except OSError as err:
                return {"ok": False, "error": str(err)}
        else:
            self._connect.stop()
        return self.connect_status()

    def connect_set_active(self, active):
        if active and self._settings.get("lan_connect", True):
            try:
                self._connect.start()
            except OSError:
                pass
        elif not active:
            self._connect.stop()
        return {"ok": True}

    def connect_begin_pair(self):
        try:
            return self._connect.begin_pairing()
        except OSError as err:
            return {"ok": False, "error": str(err)}

    def connect_pair(self, url_or_qr, pin=""):
        try:
            return lan_connect.pair_with_peer(self._connect, url_or_qr, pin)
        except Exception as err:
            return {"ok": False, "error": str(err) or "No pude emparejar con ese dispositivo."}

    def connect_forget(self, peer_id):
        return self._connect.forget_peer(str(peer_id or ""))

    def connect_report_state(self, state):
        self._connect.report_local_state(state)
        return {"ok": True}

    def connect_poll_commands(self):
        return self._connect.poll_commands()

    def connect_handoff(self, peer_id, snapshot):
        try:
            res = lan_connect.send_handoff(self._connect, str(peer_id or ""), snapshot if isinstance(snapshot, dict) else {})
            return {"ok": True, **res}
        except Exception as err:
            return {"ok": False, "error": str(err) or "No pude transferir la reproducción."}

    def connect_command(self, peer_id, action, payload=None):
        try:
            res = lan_connect.send_command(self._connect, str(peer_id or ""), str(action or ""), payload if isinstance(payload, dict) else {})
            return {"ok": True, **res}
        except Exception as err:
            return {"ok": False, "error": str(err) or "El dispositivo no respondió."}

    def connect_remote_state(self, peer_id):
        try:
            return lan_connect.fetch_remote_state(self._connect, str(peer_id or ""))
        except Exception as err:
            return {"ok": False, "error": str(err) or "Sin conexión con el dispositivo."}
