"""The songs the window can play: what is in the downloads folder, a persistent SQLite+FTS5 index,
and a local HTTP server that hands audio and cached cover thumbnails to the page.

The window is a file:// or appassets page, so the browser treats every audio it loads as coming from another origin
and silences it as soon as the equalizer touches it. The server therefore answers with `Access-Control-Allow-Origin: *`.
A random token in every address and a list of only the scanned files keep the rest of the disk out."""
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import mimetypes
import os
import re
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from PIL import Image, UnidentifiedImageError

import library_index
import tagwriter
from exceptions import MetadataError, UnsupportedAudioFormat
from pathutils import long_path

CHUNK = 64 * 1024
COVER_SIZE = 320
COVERS_KEPT = 200
DISK_COVERS_MAX_BYTES = 40 * 1024 * 1024
MIME = {".mp3": "audio/mpeg", ".flac": "audio/flac", ".m4a": "audio/mp4", ".ogg": "audio/ogg", ".oga": "audio/ogg", ".opus": "audio/ogg"}
RANGE = re.compile(r"bytes=(\d*)-(\d*)$")


def _from_file_name(path):
    stem = os.path.splitext(os.path.basename(path))[0].replace("_", " ").strip()
    artist, separator, title = stem.partition(" - ")
    return (title.strip(), artist.strip()) if separator and title.strip() and artist.strip() else (stem, "")


def _place(root, path):
    """Where a file is in the downloads folder, as the downloader lays it out: albums/<album>/, playlists/<playlist>/, liked/ and
    tracks/. Only a way of grouping: `kind` says which sort of place, `group` the name of the album or playlist (else empty).
    A file straight into albums/ or playlists/ belongs to no album or playlist."""
    try:
        rel = os.path.relpath(path, root)
    except ValueError:
        return {"kind": "other", "group": ""}
    parts = rel.split(os.sep)
    first = parts[0].casefold()
    if first in ("albums", "playlists") and len(parts) >= 3:
        return {"kind": "album" if first == "albums" else "playlist", "group": parts[1]}
    if first == "liked" and len(parts) >= 2:
        return {"kind": "liked", "group": ""}
    if first == "tracks" and len(parts) >= 2:
        return {"kind": "track", "group": ""}
    return {"kind": "other", "group": parts[0] if len(parts) > 1 and first not in ("albums", "playlists") else ""}


def _is_under(root, path):
    try:
        root_n = os.path.normcase(os.path.abspath(root))
        path_n = os.path.normcase(os.path.abspath(path))
        return path_n == root_n or os.path.commonpath([root_n, path_n]) == root_n
    except ValueError:
        return False


def _source_meta(path, folder, extra_folders):
    for ef in (extra_folders or ()):
        if ef and _is_under(ef, path) and not _is_under(folder, ef):
            return True, os.path.basename(os.path.normpath(ef)) or "Burdamix"
    return False, "Burdamix"


def _walk_audio(scan_root):
    """Collect supported audio files under `scan_root` via os.scandir. Returns `(entries, unreadable)`."""
    entries = []
    perm_error = False
    stack = [scan_root]
    while stack:
        cur_dir = stack.pop()
        try:
            it = os.scandir(long_path(cur_dir))
        except FileNotFoundError:
            continue
        except NotADirectoryError:
            continue
        except PermissionError:
            if cur_dir == scan_root:
                return [], True
            perm_error = True
            continue
        except OSError:
            if cur_dir == scan_root:
                return [], True
            continue
        with it:
            for entry in it:
                full = os.path.join(cur_dir, entry.name)
                try:
                    if entry.is_dir(follow_symlinks=False):
                        stack.append(full)
                        continue
                except OSError:
                    continue
                if not tagwriter.is_supported(entry.name):
                    continue
                try:
                    stat = entry.stat(follow_symlinks=False)
                except OSError:
                    try:
                        stat = os.stat(long_path(full))
                    except OSError:
                        continue
                mtime_ns = getattr(stat, "st_mtime_ns", int(stat.st_mtime * 1_000_000_000))
                entries.append((full, mtime_ns, stat.st_size, stat.st_mtime))
    return entries, (perm_error and not entries)


class Library:
    def __init__(self, index_path=None):
        self._paths = {}
        self._by_id = {}
        self._known = {}     # path -> ((mtime_ns, size), track)
        self._listing = []   # what the last scan found
        self._forgotten = set()
        self._lock = threading.Lock()
        self._index_path = index_path
        self._index = library_index.LibraryIndex(index_path) if index_path else None
        self._last_root = None

    @staticmethod
    def _id(path):
        return hashlib.sha1(os.path.normcase(os.path.abspath(path)).encode("utf-8", "surrogatepass")).hexdigest()[:16]

    def quick_listing(self, folder, extra_folders=()):
        """Return persisted tracks from SQLite immediately before a full filesystem walk completes."""
        if not self._index:
            return self.listing()
        known = self._index.load_known(folder)
        if not known and hasattr(self._index, "load_known_all"):
            all_known = self._index.load_known_all()
            valid_roots = [r for r in [folder, *(extra_folders or ())] if r]
            known = {p: v for p, v in all_known.items() if any(_is_under(r, p) for r in valid_roots)}
        if not known:
            return []
        found = []
        for _, (_, track) in known.items():
            t_copy = dict(track)
            is_ext, source_name = _source_meta(t_copy["path"], folder, extra_folders)
            t_copy["external"] = is_ext
            t_copy["source_folder"] = source_name
            found.append(t_copy)
        found.sort(key=lambda t: (t["artist"].casefold(), t["title"].casefold()))
        with self._lock:
            self._last_root = folder
            if not self._known:
                self._known = known
            if not self._listing:
                self._paths = {t["id"]: t["path"] for t in found}
                self._by_id = {t["id"]: t for t in found}
                self._listing = found
        return found

    @classmethod
    def _read_track_meta(cls, item):
        path, scan_root, stamp, mtime, is_ext, source_name = item
        place = _place(scan_root, path)
        title, artist, album, duration, cover, complete, number, disc = *_from_file_name(path), "", 0, False, False, 0, 0
        try:
            tags = tagwriter.read_tags(path)
            title, artist, album = tags.title or title, tags.artist or artist, tags.album
            duration, cover, complete = int(round(tags.duration)), tags.has_cover, tagwriter.is_complete(tags)
            number, disc = tags.track, tags.disc
        except (MetadataError, UnsupportedAudioFormat):
            pass
        track = {
            "id": cls._id(path), "path": path, "title": title, "artist": artist, "album": album,
            "duration": duration, "cover": cover, "complete": complete, "number": number, "disc": disc,
            "added": mtime, "external": is_ext, "source_folder": source_name, **place,
        }
        return path, stamp, track

    def scan(self, folder, extra_folders=()):
        """Every playable file under `folder` (and `extra_folders`) as a dict for the window; remembers which paths may be served."""
        found = []
        with self._lock:
            if self._index and not self._known:
                self._known = self._index.load_known_all() if hasattr(self._index, "load_known_all") else self._index.load_known(folder)
            known = self._known
            self._forgotten = set()          # what is deleted while this scan runs must not come back from it
        fresh = {}
        roots = [folder] + [f for f in (extra_folders or ()) if f and os.path.normcase(os.path.abspath(f)) != os.path.normcase(os.path.abspath(folder))]
        seen_paths = set()
        to_read = []

        for scan_root in roots:
            is_ext = scan_root != folder
            source_name = "Burdamix" if not is_ext else (os.path.basename(os.path.normpath(scan_root)) or "Burdamix")
            walked, unreadable = _walk_audio(scan_root)
            if unreadable:
                for k_path, (k_stamp, k_track) in known.items():
                    if k_path in seen_paths or not _is_under(scan_root, k_path):
                        continue
                    seen_paths.add(k_path)
                    place = _place(scan_root, k_path)
                    track_copy = {**k_track, **place, "external": is_ext, "source_folder": source_name}
                    fresh[k_path] = (k_stamp, track_copy)
                    found.append(track_copy)
                continue
            for path, mtime_ns, size, mtime in walked:
                if path in seen_paths:
                    continue
                seen_paths.add(path)
                stamp = (mtime_ns, size)
                kept = known.get(path)
                if kept and kept[0] == stamp:
                    place = _place(scan_root, path)
                    track_copy = {**kept[1], **place, "external": is_ext, "source_folder": source_name}
                    fresh[path] = (stamp, track_copy)
                    found.append(track_copy)
                else:
                    to_read.append((path, scan_root, stamp, mtime, is_ext, source_name))

        if to_read:
            if len(to_read) > 4:
                with ThreadPoolExecutor(max_workers=4) as pool:
                    read_results = list(pool.map(self._read_track_meta, to_read))
            else:
                read_results = [self._read_track_meta(item) for item in to_read]
            for path, stamp, track in read_results:
                fresh[path] = (stamp, track)
                found.append(track)

        found.sort(key=lambda t: (t["artist"].casefold(), t["title"].casefold()))
        with self._lock:
            forgotten_snapshot = set(self._forgotten)
            found = [t for t in found if t["path"] not in forgotten_snapshot]
            fresh = {p: v for p, v in fresh.items() if p not in forgotten_snapshot}
            self._paths = {t["id"]: t["path"] for t in found}
            self._by_id = {t["id"]: t for t in found}
            self._known = fresh
            self._listing = found
            self._last_root = folder
        if self._index is not None:
            self._index.sync(folder, list(fresh.values()), forgotten_snapshot)
        return found

    def query(self, q="", kind="", group_name="", sort="artist", offset=0, limit=200):
        """Indexed search/pagination when SQLite index is active, with safe in-memory fallback."""
        if self._index is not None and self._last_root:
            return self._index.query(self._last_root, q=q, kind=kind, group_name=group_name, sort=sort, offset=offset, limit=limit)
        items = self.listing()
        if kind:
            items = [t for t in items if t.get("kind") == kind]
        if group_name:
            items = [t for t in items if t.get("group") == group_name]
        ql = (q or "").strip().lower()
        if ql:
            items = [t for t in items if ql in f"{t.get('title', '')} {t.get('artist', '')} {t.get('album', '')}".lower()]
        if sort == "title":
            items.sort(key=lambda t: t["title"].casefold())
        elif sort == "recent":
            items.sort(key=lambda t: -t["added"])
        elif sort == "artist":
            items.sort(key=lambda t: ((not t["artist"]), t["artist"].casefold(), t["title"].casefold()))
        total = len(items)
        return total, items[max(0, offset):max(0, offset) + max(1, limit)]

    def listing(self):
        """The songs of the last scan (a copy of the list)."""
        with self._lock:
            return list(self._listing)

    def get_track(self, track_id):
        """O(1) lookup by track id."""
        with self._lock:
            return self._by_id.get(track_id)

    def forget(self, path):
        """A file that was deleted: it is no longer served nor remembered."""
        with self._lock:
            self._forgotten.add(path)
            gone_ids = [k for k, v in self._paths.items() if v == path]
            for k in gone_ids:
                self._paths.pop(k, None)
                self._by_id.pop(k, None)
            self._known.pop(path, None)
            self._listing = [t for t in self._listing if t["path"] != path]
        if self._index is not None:
            self._index.remove_path(path)

    def path_of(self, track_id):
        with self._lock:
            return self._paths.get(track_id)

    def close(self):
        if self._index is not None:
            self._index.close()


class MediaServer:
    """Serves /audio/<token>/<id> (with byte ranges, so the progress bar can jump), /cover/<token>/<id>, and custom playlist covers."""

    def __init__(self, library, cover_cache_dir=None, playlist_covers_dir=None):
        self._library = library
        self.token = secrets.token_urlsafe(16)
        self._covers = OrderedDict()
        self._covers_lock = threading.Lock()
        self._max_covers = 80 if os.environ.get("BURDAMIX_PLATFORM") == "android" else COVERS_KEPT
        self._disk_writes = 0
        self._cover_cache_dir = cover_cache_dir
        self._playlist_covers_dir = playlist_covers_dir
        self._server = None
        self._start_lock = threading.Lock()
        self.port = 0

    def clear_memory_cache(self):
        """Release cached cover thumbnails from RAM (e.g. on Android low-memory signals)."""
        with self._covers_lock:
            self._covers.clear()

    def start(self):
        with self._start_lock:
            if self._server:
                return   # two requests at once (page start and opening the library) must not start two servers
            self._start()

    def _start(self):
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            def log_message(self, *args):
                pass
            def do_HEAD(self):
                owner._handle(self, head=True)
            def do_GET(self):
                owner._handle(self, head=False)
            def do_OPTIONS(self):
                self.send_response(204)
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Headers", "Range")
                self.send_header("Content-Length", "0")
                self.end_headers()

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self.port = self._server.server_address[1]
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def stop(self):
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    def audio_url(self, track_id):
        return f"http://127.0.0.1:{self.port}/audio/{self.token}/{track_id}"

    def cover_url(self, track_id):
        return f"http://127.0.0.1:{self.port}/cover/{self.token}/{track_id}"

    def playlist_cover_url(self, filename):
        if not filename:
            return ""
        return f"http://127.0.0.1:{self.port}/plcover/{self.token}/{filename}"

    # --- one request ---

    def _handle(self, request, head):
        parts = request.path.split("?")[0].strip("/").split("/")
        if len(parts) == 3 and parts[1] == self.token and parts[0] == "plcover":
            return self._plcover(request, parts[2], head)
        path = self._library.path_of(parts[2]) if len(parts) == 3 and parts[1] == self.token else None
        if path is None or parts[0] not in ("audio", "cover"):
            return self._empty(request, 404)
        try:
            if parts[0] == "audio":
                self._audio(request, path, head)
            else:
                self._cover(request, path, head)
        except (OSError, ConnectionError):
            pass   # the page cancelled the request (skipping a song): nothing to report

    def _plcover(self, request, filename, head):
        if not self._playlist_covers_dir or "/" in filename or "\\" in filename or ".." in filename or not filename.endswith(".jpg"):
            return self._empty(request, 404)
        full = os.path.join(self._playlist_covers_dir, os.path.basename(filename))
        if not os.path.isfile(full):
            return self._empty(request, 404)
        try:
            with open(full, "rb") as f:
                data = f.read()
        except OSError:
            return self._empty(request, 404)
        request.send_response(200)
        request.send_header("Content-Type", "image/jpeg")
        request.send_header("Access-Control-Allow-Origin", "*")
        request.send_header("Cache-Control", "max-age=3600")
        request.send_header("Content-Length", str(len(data)))
        request.end_headers()
        if not head:
            try:
                request.wfile.write(data)
            except OSError:
                pass

    @staticmethod
    def _empty(request, status, extra=None):
        request.send_response(status)
        request.send_header("Access-Control-Allow-Origin", "*")
        request.send_header("Content-Length", "0")
        for key, value in (extra or {}).items():
            request.send_header(key, value)
        request.end_headers()

    def _audio(self, request, path, head):
        try:
            size = os.path.getsize(long_path(path))
        except OSError:
            return self._empty(request, 404)
        start, end, status = 0, size - 1, 200
        wanted = RANGE.match((request.headers.get("Range") or "").strip())
        if wanted:
            first, last = wanted.groups()
            if first == "" and last == "":
                return self._empty(request, 416, {"Content-Range": f"bytes */{size}"})
            if first == "":
                start, end = max(0, size - int(last)), size - 1
            else:
                start, end = int(first), min(int(last), size - 1) if last else size - 1
            if start >= size or start > end:
                return self._empty(request, 416, {"Content-Range": f"bytes */{size}"})
            status = 206
        extension = os.path.splitext(path)[1].lower()
        request.send_response(status)
        request.send_header("Content-Type", MIME.get(extension) or mimetypes.guess_type(path)[0] or "application/octet-stream")
        request.send_header("Accept-Ranges", "bytes")
        request.send_header("Access-Control-Allow-Origin", "*")
        request.send_header("Content-Length", str(end - start + 1))
        if status == 206:
            request.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        request.end_headers()
        if head:
            return
        with open(long_path(path), "rb") as f:
            f.seek(start)
            left = end - start + 1
            while left > 0:
                data = f.read(min(CHUNK, left))
                if not data:
                    break
                request.wfile.write(data)
                left -= len(data)

    def _cover(self, request, path, head):
        jpeg = self._small_cover(path)
        if jpeg is None:
            return self._empty(request, 404)
        request.send_response(200)
        request.send_header("Content-Type", "image/jpeg")
        request.send_header("Access-Control-Allow-Origin", "*")
        request.send_header("Cache-Control", "max-age=3600")
        request.send_header("Content-Length", str(len(jpeg)))
        request.end_headers()
        if not head:
            request.wfile.write(jpeg)

    def _disk_cache_path(self, path, mtime):
        if not self._cover_cache_dir:
            return None
        digest = hashlib.sha1(f"{os.path.normcase(os.path.abspath(path))}|{mtime}".encode("utf-8", "surrogatepass")).hexdigest()[:20]
        return os.path.join(self._cover_cache_dir, f"{digest}.jpg")

    def _prune_disk_cache(self):
        if not self._cover_cache_dir or not os.path.isdir(self._cover_cache_dir):
            return
        try:
            entries = []
            total = 0
            for name in os.listdir(self._cover_cache_dir):
                full = os.path.join(self._cover_cache_dir, name)
                if not os.path.isfile(full):
                    continue
                st = os.stat(full)
                total += st.st_size
                entries.append((st.st_mtime, st.st_size, full))
            if total <= DISK_COVERS_MAX_BYTES:
                return
            entries.sort(key=lambda e: e[0])
            for _, size, full in entries:
                if total <= int(DISK_COVERS_MAX_BYTES * 0.8):
                    break
                try:
                    os.remove(full)
                    total -= size
                except OSError:
                    pass
        except OSError:
            pass

    def _small_cover(self, path):
        try:
            mtime = os.path.getmtime(long_path(path))
            key = (path, mtime)   # a new cover (Completar etiquetas) is a new version of the file
        except OSError:
            return None
        with self._covers_lock:
            if key in self._covers:
                self._covers.move_to_end(key)
                return self._covers[key]

        disk_path = self._disk_cache_path(path, mtime)
        if disk_path and os.path.isfile(disk_path):
            try:
                with open(disk_path, "rb") as f:
                    jpeg = f.read()
                with self._covers_lock:
                    while len(self._covers) >= self._max_covers:
                        self._covers.popitem(last=False)
                    self._covers[key] = jpeg
                return jpeg
            except OSError:
                pass

        jpeg = None
        data = tagwriter.read_cover(path)
        if data:
            try:
                image = Image.open(io.BytesIO(data))
                if getattr(image, "format", None) == "JPEG":
                    try:
                        image.draft("RGB", (COVER_SIZE * 2, COVER_SIZE * 2))
                    except Exception:
                        pass
                image.load()
                image = image.convert("RGB")
                resample = getattr(getattr(Image, "Resampling", Image), "BILINEAR", getattr(Image, "BILINEAR", Image.LANCZOS))
                image.thumbnail((COVER_SIZE, COVER_SIZE), resample)
                out = io.BytesIO()
                image.save(out, "JPEG", quality=82)
                jpeg = out.getvalue()
            except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
                jpeg = None
        if jpeg and disk_path:
            try:
                os.makedirs(self._cover_cache_dir, exist_ok=True)
                with open(disk_path + ".tmp", "wb") as f:
                    f.write(jpeg)
                os.replace(disk_path + ".tmp", disk_path)
                with self._covers_lock:
                    self._disk_writes += 1
                    should_prune = (self._disk_writes % 25) == 0
                if should_prune:
                    self._prune_disk_cache()
            except OSError:
                pass
        with self._covers_lock:
            while len(self._covers) >= self._max_covers:
                self._covers.popitem(last=False)
            self._covers[key] = jpeg
        return jpeg
