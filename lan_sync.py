"""Bidirectional non-destructive Wi-Fi LAN synchronization (Windows <-> Android).

Desktop (or either peer) starts a temporary local HTTP server authenticated by an ephemeral
session token encoded in a QR (`burdamix-sync://1?url=...&token=...`). The peer fetches the
manifest, exchanges only missing tracks (deduplicated by relative path then normalized
artist + title), and merges profiles in both directions without deleting files.
"""
import hmac
import io
import json
import os
import secrets
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import segno

import profile_backup
import tagwriter
from apis.youtube import normalize
from pathutils import long_path

SYNC_SCHEME = "burdamix-sync://1"
MAX_FILE_BYTES = 150 * 1024 * 1024
MAX_JSON_BYTES = 26 * 1024 * 1024
CHUNK = 64 * 1024
IDLE_TIMEOUT_SECONDS = 15 * 60


def local_lan_ip() -> str:
    """Best-effort LAN IPv4 address without sending external traffic."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        ip = sock.getsockname()[0]
        return ip or "127.0.0.1"
    except OSError:
        return "127.0.0.1"
    finally:
        sock.close()


def _safe_relpath(rel: str) -> str | None:
    if not isinstance(rel, str):
        return None
    cleaned = rel.replace("\\", "/").strip().lstrip("/")
    if not cleaned or ":" in cleaned or cleaned.startswith("."):
        return None
    parts = [p for p in cleaned.split("/") if p]
    if not parts or any(p in (".", "..") or "\x00" in p for p in parts):
        return None
    if not tagwriter.is_supported(parts[-1]):
        return None
    return "/".join(parts)


def _inside(root: str, target: str) -> bool:
    try:
        base = os.path.normcase(os.path.abspath(root))
        candidate = os.path.normcase(os.path.abspath(target))
        return os.path.commonpath([base, candidate]) == base
    except ValueError:
        return False


def _relpath_of(path: str, downloads_dir: str) -> str:
    if downloads_dir and path:
        try:
            rel = os.path.relpath(path, downloads_dir).replace("\\", "/")
            if not rel.startswith(".."):
                return rel
        except ValueError:
            pass
    return f"tracks/{os.path.basename(path)}"


def parse_sync_qr(raw: str) -> tuple[str, str]:
    """Parse `burdamix-sync://1?url=http://...&token=...` into `(base_url, token)`."""
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("Escanea o pega un código QR de sincronización válido.")
    text = raw.strip()
    parsed = urllib.parse.urlparse(text)
    if parsed.scheme != "burdamix-sync":
        raise ValueError("Ese código no es de sincronización Wi-Fi de Burdamix.")
    qs = urllib.parse.parse_qs(parsed.query)
    url = (qs.get("url") or [""])[0].strip().rstrip("/")
    token = (qs.get("token") or [""])[0].strip()
    u = urllib.parse.urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname or not u.port or not token:
        raise ValueError("El código de sincronización está incompleto o dañado.")
    return url, token


def _qr_data_uri(payload: str) -> str:
    buf = io.BytesIO()
    segno.make(payload, error="m").save(buf, kind="svg", scale=5, border=2, dark="#0b0f0c", light="#ffffff", xmldecl=False)
    import base64
    return "data:image/svg+xml;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


class SyncServer:
    """Temporary authenticated LAN server exposing library manifest, audio download/upload, and profile merge."""

    def __init__(
        self,
        library,
        collections,
        smart_store,
        stats,
        lyrics,
        settings_getter,
        downloads_dir_getter,
        apply_settings_fn=None,
        on_tracks_changed=None,
        host_ip: str | None = None,
        playlist_covers_dir: str = "",
    ):
        self._library = library
        self._collections = collections
        self._smart = smart_store
        self._stats = stats
        self._lyrics = lyrics
        self._settings_getter = settings_getter
        self._downloads_dir_getter = downloads_dir_getter
        self._apply_settings_fn = apply_settings_fn
        self._on_tracks_changed = on_tracks_changed
        self._playlist_covers_dir = playlist_covers_dir
        self.token = secrets.token_urlsafe(24)
        self.ip = host_ip or local_lan_ip()
        self._server = None
        self.port = 0
        self._last_activity = time.time()
        self._stop_timer = None
        self._lock = threading.Lock()

    def start(self) -> dict:
        with self._lock:
            if self._server is not None:
                return self.info()
            owner = self

            class Handler(BaseHTTPRequestHandler):
                protocol_version = "HTTP/1.1"

                def log_message(self, *args):
                    pass

                def _authorized(self) -> bool:
                    owner._last_activity = time.time()
                    got = (self.headers.get("X-Burdamix-Token") or "").strip()
                    if not got or not hmac.compare_digest(got, owner.token):
                        owner._send_json(self, 403, {"ok": False, "error": "Token inválido."})
                        return False
                    return True

                def do_GET(self):
                    if not self._authorized():
                        return
                    path = self.path.split("?", 1)[0]
                    if path == "/sync/manifest":
                        owner._handle_manifest(self)
                    elif path.startswith("/sync/file/"):
                        tid = urllib.parse.unquote(path[len("/sync/file/"):])
                        owner._handle_file(self, tid)
                    else:
                        owner._send_json(self, 404, {"ok": False, "error": "Ruta no encontrada."})

                def do_POST(self):
                    if not self._authorized():
                        return
                    path = self.path.split("?", 1)[0]
                    if path == "/sync/upload":
                        owner._handle_upload(self)
                    elif path == "/sync/profile":
                        owner._handle_profile(self)
                    else:
                        owner._send_json(self, 404, {"ok": False, "error": "Ruta no encontrada."})

            self._server = ThreadingHTTPServer(("0.0.0.0", 0), Handler)
            self._server.daemon_threads = True
            self.port = self._server.server_address[1]
            self._last_activity = time.time()
            threading.Thread(target=self._server.serve_forever, daemon=True).start()
            self._schedule_idle_stop()
            return self.info()

    def _schedule_idle_stop(self):
        def _watch():
            while self._server is not None:
                time.sleep(30)
                if self._server is not None and time.time() - self._last_activity > IDLE_TIMEOUT_SECONDS:
                    self.stop()
                    return

        self._stop_timer = threading.Thread(target=_watch, daemon=True)
        self._stop_timer.start()

    def info(self) -> dict:
        url = f"http://{self.ip}:{self.port}"
        code = f"{SYNC_SCHEME}?url={urllib.parse.quote(url, safe='')}&token={urllib.parse.quote(self.token, safe='')}"
        return {
            "ok": True,
            "url": url,
            "ip": self.ip,
            "port": self.port,
            "code": code,
            "qr_uri": _qr_data_uri(code),
        }

    def stop(self):
        with self._lock:
            srv = self._server
            self._server = None
        if srv is not None:
            try:
                srv.shutdown()
                srv.server_close()
            except OSError:
                pass

    @staticmethod
    def _send_json(req, status: int, data: dict):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        req.send_response(status)
        req.send_header("Content-Type", "application/json; charset=utf-8")
        req.send_header("Content-Length", str(len(body)))
        req.end_headers()
        req.wfile.write(body)

    def _handle_manifest(self, req):
        root = self._downloads_dir_getter()
        items = self._library.listing() or []
        tracks = []
        for t in items:
            p = t.get("path") or self._library.path_of(t.get("id"))
            if not p or not os.path.isfile(long_path(p)):
                continue
            try:
                size = os.path.getsize(long_path(p))
            except OSError:
                size = 0
            tracks.append({
                "id": t["id"],
                "relpath": _relpath_of(p, root),
                "filename": os.path.basename(p),
                "artist": t.get("artist") or "",
                "title": t.get("title") or "",
                "album": t.get("album") or "",
                "size": size,
            })
        profile = profile_backup.export_profile(
            self._library,
            self._collections,
            self._smart,
            self._stats,
            self._lyrics,
            self._settings_getter(),
            downloads_dir=root,
            playlist_covers_dir=self._playlist_covers_dir,
        )
        self._send_json(req, 200, {"ok": True, "app": "Burdamix", "schema": 1, "tracks": tracks, "profile": profile})

    def _handle_file(self, req, track_id: str):
        root = self._downloads_dir_getter()
        path = self._library.path_of(track_id) if track_id else None
        if not path or not os.path.isfile(long_path(path)):
            return self._send_json(req, 404, {"ok": False, "error": "Archivo no encontrado."})
        try:
            size = os.path.getsize(long_path(path))
        except OSError:
            return self._send_json(req, 404, {"ok": False, "error": "No accesible."})
        req.send_response(200)
        req.send_header("Content-Type", "application/octet-stream")
        req.send_header("Content-Length", str(size))
        req.end_headers()
        with open(long_path(path), "rb") as f:
            while True:
                buf = f.read(CHUNK)
                if not buf:
                    break
                req.wfile.write(buf)

    def _handle_upload(self, req):
        raw_rel = req.headers.get("X-Relpath") or ""
        try:
            raw_rel = urllib.parse.unquote(raw_rel)
        except Exception:
            pass
        rel = _safe_relpath(raw_rel)
        if not rel:
            return self._send_json(req, 400, {"ok": False, "error": "Ruta relativa no válida."})
        try:
            length = int(req.headers.get("Content-Length") or "0")
        except ValueError:
            length = -1
        if length <= 0 or length > MAX_FILE_BYTES:
            return self._send_json(req, 400, {"ok": False, "error": "Tamaño de archivo fuera de rango."})
        root = self._downloads_dir_getter()
        target = os.path.abspath(os.path.join(root, *rel.split("/")))
        if not _inside(root, target):
            return self._send_json(req, 403, {"ok": False, "error": "Ruta prohibida."})
        if os.path.exists(long_path(target)):
            # Non-destructive: drain stream cleanly and keep existing file
            rem = length
            while rem > 0:
                chunk = req.rfile.read(min(CHUNK, rem))
                if not chunk:
                    break
                rem -= len(chunk)
            return self._send_json(req, 200, {"ok": True, "saved": False, "existed": True})

        os.makedirs(os.path.dirname(target), exist_ok=True)
        part = target + ".syncpart"
        try:
            with open(long_path(part), "wb") as f:
                rem = length
                while rem > 0:
                    chunk = req.rfile.read(min(CHUNK, rem))
                    if not chunk:
                        raise OSError("Unexpected EOF")
                    f.write(chunk)
                    rem -= len(chunk)
            os.replace(long_path(part), long_path(target))
        except OSError:
            try:
                if os.path.exists(long_path(part)):
                    os.remove(long_path(part))
            except OSError:
                pass
            return self._send_json(req, 500, {"ok": False, "error": "Error guardando archivo."})

        if self._on_tracks_changed:
            try:
                self._on_tracks_changed()
            except Exception:
                pass
        return self._send_json(req, 200, {"ok": True, "saved": True, "relpath": rel})

    def _handle_profile(self, req):
        try:
            length = int(req.headers.get("Content-Length") or "0")
        except ValueError:
            length = -1
        if length <= 0 or length > MAX_JSON_BYTES:
            return self._send_json(req, 400, {"ok": False, "error": "Tamaño de perfil inválido."})
        raw = req.rfile.read(length)
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return self._send_json(req, 400, {"ok": False, "error": "JSON inválido."})
        try:
            summary = profile_backup.import_profile(
                payload,
                self._library,
                self._collections,
                self._smart,
                self._stats,
                self._lyrics,
                downloads_dir=self._downloads_dir_getter(),
                apply_settings_fn=self._apply_settings_fn,
                playlist_covers_dir=self._playlist_covers_dir,
            )
            return self._send_json(req, 200, summary)
        except ValueError as err:
            return self._send_json(req, 400, {"ok": False, "error": str(err)})


def _http_json(url: str, token: str, payload: dict | None = None, timeout: float = 30.0) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"X-Burdamix-Token": token}
    if data is not None:
        headers["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if data is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def sync_with_peer(
    qr_text: str,
    mode: str,
    library,
    collections,
    smart_store,
    stats,
    lyrics,
    settings: dict,
    downloads_dir: str,
    apply_settings_fn=None,
    progress_cb=None,
    cancel_event=None,
    playlist_covers_dir: str = "",
) -> dict:
    """Connect to peer `SyncServer`, deduplicate by relpath + (artist, title), transfer missing tracks, and merge profiles."""
    base_url, token = parse_sync_qr(qr_text)
    full_mode = mode != "profile"

    def report(stage: str, done: int = 0, total: int = 0):
        if progress_cb:
            progress_cb({"stage": stage, "done": done, "total": total})

    report("connecting", 0, 0)
    manifest = _http_json(f"{base_url}/sync/manifest", token)
    if not manifest.get("ok"):
        raise ValueError(manifest.get("error") or "El otro dispositivo rechazó la conexión.")

    peer_tracks = manifest.get("tracks") or []
    local_items = library.listing() or []

    local_rels = set()
    local_meta = set()
    for t in local_items:
        p = t.get("path") or library.path_of(t.get("id"))
        if p:
            local_rels.add(_relpath_of(p, downloads_dir).casefold())
        a, ti = normalize(t.get("artist")), normalize(t.get("title"))
        if a and ti:
            local_meta.add((a, ti))

    peer_rels = set()
    peer_meta = set()
    for pt in peer_tracks:
        rel = str(pt.get("relpath") or "").replace("\\", "/").strip().casefold()
        if rel:
            peer_rels.add(rel)
        a, ti = normalize(pt.get("artist")), normalize(pt.get("title"))
        if a and ti:
            peer_meta.add((a, ti))

    to_download = []
    skipped = 0
    for pt in peer_tracks:
        rel = _safe_relpath(str(pt.get("relpath") or ""))
        if not rel:
            skipped += 1
            continue
        meta_key = (normalize(pt.get("artist")), normalize(pt.get("title")))
        if rel.casefold() in local_rels or (meta_key[0] and meta_key[1] and meta_key in local_meta):
            skipped += 1
            continue
        to_download.append((pt, rel))

    to_upload = []
    for t in local_items:
        p = t.get("path") or library.path_of(t.get("id"))
        if not p or not os.path.isfile(long_path(p)):
            continue
        rel = _safe_relpath(_relpath_of(p, downloads_dir))
        if not rel:
            continue
        meta_key = (normalize(t.get("artist")), normalize(t.get("title")))
        if rel.casefold() in peer_rels or (meta_key[0] and meta_key[1] and meta_key in peer_meta):
            continue
        to_upload.append((t, p, rel))

    downloaded = 0
    uploaded = 0
    total_transfers = (len(to_download) + len(to_upload)) if full_mode else 0
    step = 0

    if full_mode:
        for pt, rel in to_download:
            if cancel_event and cancel_event.is_set():
                break
            report("downloading", step, total_transfers)
            target = os.path.abspath(os.path.join(downloads_dir, *rel.split("/")))
            if not _inside(downloads_dir, target) or os.path.exists(long_path(target)):
                step += 1
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            part = target + ".syncpart"
            req = urllib.request.Request(
                f"{base_url}/sync/file/{urllib.parse.quote(str(pt['id']), safe='')}",
                headers={"X-Burdamix-Token": token},
            )
            try:
                with urllib.request.urlopen(req, timeout=60) as resp, open(long_path(part), "wb") as out:
                    while True:
                        buf = resp.read(CHUNK)
                        if not buf:
                            break
                        out.write(buf)
                os.replace(long_path(part), long_path(target))
                downloaded += 1
            except Exception:
                try:
                    if os.path.exists(long_path(part)):
                        os.remove(long_path(part))
                except OSError:
                    pass
            step += 1

        if downloaded > 0:
            library.scan(downloads_dir)

        for _t, p, rel in to_upload:
            if cancel_event and cancel_event.is_set():
                break
            report("uploading", step, total_transfers)
            try:
                size = os.path.getsize(long_path(p))
                if size <= 0 or size > MAX_FILE_BYTES:
                    step += 1
                    continue
                with open(long_path(p), "rb") as f:
                    data = f.read()
                req = urllib.request.Request(
                    f"{base_url}/sync/upload",
                    data=data,
                    method="POST",
                    headers={
                        "X-Burdamix-Token": token,
                        "X-Relpath": urllib.parse.quote(rel, safe="/"),
                        "Content-Type": "application/octet-stream",
                        "Content-Length": str(len(data)),
                    },
                )
                with urllib.request.urlopen(req, timeout=60) as resp:
                    ans = json.loads(resp.read().decode("utf-8"))
                    if ans.get("saved"):
                        uploaded += 1
            except Exception:
                pass
            step += 1

    report("merging", total_transfers, total_transfers)
    peer_profile = manifest.get("profile")
    profile_local = (
        profile_backup.import_profile(
            peer_profile,
            library,
            collections,
            smart_store,
            stats,
            lyrics,
            downloads_dir=downloads_dir,
            apply_settings_fn=apply_settings_fn,
            playlist_covers_dir=playlist_covers_dir,
        )
        if isinstance(peer_profile, dict)
        else {"ok": True}
    )

    local_profile = profile_backup.export_profile(
        library, collections, smart_store, stats, lyrics, settings, downloads_dir=downloads_dir, playlist_covers_dir=playlist_covers_dir
    )
    profile_remote = _http_json(f"{base_url}/sync/profile", token, payload=local_profile, timeout=45.0)

    report("done", total_transfers, total_transfers)
    return {
        "ok": True,
        "downloaded": downloaded,
        "uploaded": uploaded,
        "skipped": skipped,
        "profile_local": profile_local,
        "profile_remote": profile_remote,
    }
