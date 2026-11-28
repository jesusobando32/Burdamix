"""Spotify Connect-style LAN discovery, one-time PIN/QR pairing, remote playback control, and audio streaming."""
import base64
import hmac
import io
import json
import os
import re
import secrets
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import segno

from pathutils import long_path
import tagwriter

DISCOVERY_PORT = 47621
DISCOVERY_APP = "BurdamixConnect"
DISCOVERY_TTL_SECONDS = 22.0
PAIR_PIN_TTL_SECONDS = 120.0
PAIR_MAX_ATTEMPTS = 5
CONNECT_SCHEME = "burdamix-connect://1"
RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")
CHUNK = 65536


def local_lan_ip() -> str:
    """Return the active LAN IPv4 address for this device without sending traffic."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("10.255.255.255", 1))
        ip = sock.getsockname()[0]
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        pass
    finally:
        sock.close()
    try:
        ip = socket.gethostbyname(socket.gethostname())
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        pass
    return "127.0.0.1"


def parse_connect_qr(raw: str) -> tuple[str, str, str]:
    """Parse `burdamix-connect://1?url=...&id=...&pin=...` or `http://ip:port` into `(url, peer_id, pin)`."""
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("Código de emparejamiento vacío.")
    text = raw.strip()
    if text.startswith("http://") or text.startswith("https://"):
        u = urllib.parse.urlparse(text.rstrip("/"))
        if u.scheme not in ("http", "https") or not u.hostname or not u.port:
            raise ValueError("Dirección no válida. Usa http://IP:PUERTO.")
        return text.rstrip("/"), "", ""
    parsed = urllib.parse.urlparse(text)
    if parsed.scheme != "burdamix-connect":
        raise ValueError("Código QR no reconocido para Burdamix Connect.")
    qs = urllib.parse.parse_qs(parsed.query)
    url = (qs.get("url") or [""])[0].strip().rstrip("/")
    peer_id = (qs.get("id") or [""])[0].strip()
    pin = (qs.get("pin") or [""])[0].strip()
    u = urllib.parse.urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname or not u.port or not pin:
        raise ValueError("Código QR incompleto o vencido.")
    return url, peer_id, pin


def _qr_data_uri(payload: str) -> str:
    buf = io.BytesIO()
    segno.make(payload, error="m").save(buf, kind="svg", scale=5, border=2, dark="#0b0f0c", light="#ffffff", xmldecl=False)
    return "data:image/svg+xml;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def _http_json(url: str, headers: dict | None = None, payload: dict | None = None, timeout: float = 8.0) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    req_headers = dict(headers or {})
    if data is not None:
        req_headers["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(url, data=data, headers=req_headers, method="POST" if data is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


class ConnectService:
    """Manages local device identity, trusted peers, LAN discovery, pairing, remote playback commands, and audio streaming."""

    def __init__(
        self,
        store_path: str,
        library,
        device_name: str | None = None,
        platform: str | None = None,
        host_ip: str | None = None,
        enable_discovery: bool = True,
        discovery_port: int = DISCOVERY_PORT,
    ):
        self.store_path = store_path
        self._library = library
        self._host_ip = host_ip
        self._enable_discovery = bool(enable_discovery)
        self._discovery_port = int(discovery_port)
        self._lock = threading.RLock()
        self._store = self._load_store(device_name, platform)
        self._server = None
        self._port = 0
        self._active = False
        self._stop_event = threading.Event()
        self._udp_sock = None
        self._discovered: dict[str, dict] = {}
        self._pair_pin = ""
        self._pair_expires = 0.0
        self._pair_attempts = 0
        self._commands: list[dict] = []
        self._local_state: dict = {
            "playing": False,
            "pos": 0.0,
            "duration": 0.0,
            "volume": 0.8,
            "track": None,
            "queue_count": 0,
            "updated_at": 0.0,
        }

    def _default_name(self) -> str:
        env = (os.environ.get("BURDAMIX_DEVICE_NAME") or "").strip()
        if env:
            return env[:40]
        try:
            host = socket.gethostname().strip()
            if host:
                return host[:40]
        except OSError:
            pass
        return "Android" if os.environ.get("BURDAMIX_PLATFORM") == "android" else "PC"

    def _load_store(self, device_name: str | None, platform: str | None) -> dict:
        plat = platform or ("android" if os.environ.get("BURDAMIX_PLATFORM") == "android" else "desktop")
        default = {
            "device_id": secrets.token_hex(6),
            "device_name": (device_name or self._default_name())[:40],
            "platform": plat,
            "trusted": {},
        }
        try:
            with open(self.store_path, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                if isinstance(data.get("device_id"), str) and data["device_id"]:
                    default["device_id"] = data["device_id"][:32]
                if device_name:
                    default["device_name"] = device_name[:40]
                elif isinstance(data.get("device_name"), str) and data["device_name"].strip():
                    default["device_name"] = data["device_name"].strip()[:40]
                if isinstance(data.get("trusted"), dict):
                    clean = {}
                    for pid, entry in data["trusted"].items():
                        if isinstance(pid, str) and isinstance(entry, dict) and isinstance(entry.get("token"), str):
                            clean[pid] = {
                                "id": pid,
                                "name": str(entry.get("name") or pid)[:40],
                                "platform": str(entry.get("platform") or "desktop")[:16],
                                "token": entry["token"],
                                "added_at": float(entry.get("added_at") or 0),
                            }
                    default["trusted"] = clean
        except (OSError, ValueError):
            pass
        return default

    def _save_store(self, data: dict | None = None):
        payload = data if data is not None else self._store
        try:
            os.makedirs(os.path.dirname(self.store_path) or ".", exist_ok=True)
            part = self.store_path + ".part"
            with open(part, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
            os.replace(part, self.store_path)
        except OSError:
            pass

    @property
    def device_id(self) -> str:
        return self._store["device_id"]

    @property
    def device_name(self) -> str:
        return self._store["device_name"]

    @property
    def platform(self) -> str:
        return self._store["platform"]

    @property
    def ip(self) -> str:
        return self._host_ip or local_lan_ip()

    @property
    def port(self) -> int:
        return self._port

    def base_url(self) -> str:
        return f"http://{self.ip}:{self._port}" if self._port else ""

    def start(self) -> dict:
        with self._lock:
            if self._server is not None:
                self._active = True
                return self.status()
            owner = self

            class Handler(BaseHTTPRequestHandler):
                protocol_version = "HTTP/1.1"

                def log_message(self, *args):
                    pass

                def _headers_auth(self, allow_query: bool = False) -> dict | None:
                    parsed = urllib.parse.urlparse(self.path)
                    qs = urllib.parse.parse_qs(parsed.query) if allow_query else {}
                    peer = (self.headers.get("X-Burdamix-Peer") or (qs.get("peer") or [""])[0] or "").strip()
                    tok = (self.headers.get("X-Burdamix-Token") or (qs.get("token") or [""])[0] or "").strip()
                    return owner._check_trusted(peer, tok)

                def do_GET(self):
                    parsed = urllib.parse.urlparse(self.path)
                    route = parsed.path
                    if route == "/connect/info":
                        return owner._send_json(self, 200, {
                            "ok": True,
                            "id": owner.device_id,
                            "name": owner.device_name,
                            "platform": owner.platform,
                        })
                    if route == "/connect/state":
                        if not self._headers_auth():
                            return owner._send_json(self, 401, {"ok": False, "error": "Dispositivo no emparejado."})
                        return owner._send_json(self, 200, {"ok": True, **owner.local_state()})
                    if route.startswith("/connect/stream/"):
                        if not self._headers_auth(allow_query=True):
                            return owner._send_json(self, 401, {"ok": False, "error": "No autorizado."})
                        track_id = urllib.parse.unquote(route[len("/connect/stream/"):])
                        return owner._handle_stream(self, track_id, head=False)
                    if route.startswith("/connect/cover/"):
                        if not self._headers_auth(allow_query=True):
                            return owner._send_json(self, 401, {"ok": False, "error": "No autorizado."})
                        track_id = urllib.parse.unquote(route[len("/connect/cover/"):])
                        return owner._handle_cover(self, track_id)
                    return owner._send_json(self, 404, {"ok": False, "error": "Ruta no encontrada."})

                def do_HEAD(self):
                    parsed = urllib.parse.urlparse(self.path)
                    route = parsed.path
                    if route.startswith("/connect/stream/"):
                        if not self._headers_auth(allow_query=True):
                            return owner._send_json(self, 401, {"ok": False})
                        track_id = urllib.parse.unquote(route[len("/connect/stream/"):])
                        return owner._handle_stream(self, track_id, head=True)
                    return owner._send_json(self, 404, {"ok": False})

                def do_POST(self):
                    parsed = urllib.parse.urlparse(self.path)
                    route = parsed.path
                    if route == "/connect/pair":
                        return owner._handle_pair_request(self)
                    if route == "/connect/command":
                        peer_info = self._headers_auth()
                        if not peer_info:
                            return owner._send_json(self, 401, {"ok": False, "error": "Dispositivo no emparejado."})
                        return owner._handle_command(self, peer_info)
                    return owner._send_json(self, 404, {"ok": False, "error": "Ruta no encontrada."})

            srv = ThreadingHTTPServer(("0.0.0.0", 0), Handler)
            srv.daemon_threads = True
            self._server = srv
            self._port = int(srv.server_address[1])
            self._active = True
            self._stop_event.clear()
            threading.Thread(target=srv.serve_forever, daemon=True, name="lan-connect-http").start()
            if self._enable_discovery:
                self._start_discovery_threads()
            return self.status()

    def stop(self):
        with self._lock:
            self._active = False
            self._stop_event.set()
            srv = self._server
            self._server = None
            self._port = 0
            udp = self._udp_sock
            self._udp_sock = None
        if udp is not None:
            try:
                udp.close()
            except OSError:
                pass
        if srv is not None:
            try:
                srv.shutdown()
                srv.server_close()
            except OSError:
                pass

    def _start_discovery_threads(self):
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sock.bind(("", self._discovery_port))
            sock.settimeout(1.0)
            self._udp_sock = sock
        except OSError:
            self._udp_sock = None
            return

        def _announce_loop():
            while not self._stop_event.is_set():
                self._broadcast_presence(sock)
                self._stop_event.wait(6.0)

        def _listen_loop():
            while not self._stop_event.is_set():
                try:
                    raw, addr = sock.recvfrom(2048)
                except OSError:
                    continue
                self._on_udp_packet(raw, addr, sock)

        threading.Thread(target=_announce_loop, daemon=True, name="lan-connect-bcast").start()
        threading.Thread(target=_listen_loop, daemon=True, name="lan-connect-listen").start()
        self._send_probe(sock)

    def _announce_payload(self) -> bytes:
        return json.dumps({
            "app": DISCOVERY_APP,
            "v": 1,
            "type": "announce",
            "id": self.device_id,
            "name": self.device_name,
            "platform": self.platform,
            "port": self._port,
        }, ensure_ascii=False).encode("utf-8")

    def _broadcast_presence(self, sock):
        if not self._port:
            return
        try:
            sock.sendto(self._announce_payload(), ("255.255.255.255", self._discovery_port))
        except OSError:
            pass

    def _send_probe(self, sock):
        try:
            probe = json.dumps({"app": DISCOVERY_APP, "v": 1, "type": "discover", "id": self.device_id}).encode("utf-8")
            sock.sendto(probe, ("255.255.255.255", self._discovery_port))
        except OSError:
            pass

    def _on_udp_packet(self, raw: bytes, addr, sock):
        try:
            msg = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return
        if not isinstance(msg, dict) or msg.get("app") != DISCOVERY_APP:
            return
        pid = str(msg.get("id") or "").strip()
        if not pid or pid == self.device_id:
            return
        if msg.get("type") == "discover":
            if self._port:
                try:
                    sock.sendto(self._announce_payload(), (addr[0], self._discovery_port))
                except OSError:
                    pass
            return
        port = int(msg.get("port") or 0)
        if port <= 0 or port > 65535:
            return
        ip = addr[0]
        if ip.startswith("127.") and self.ip != "127.0.0.1":
            return
        with self._lock:
            self._discovered[pid] = {
                "id": pid,
                "name": str(msg.get("name") or pid)[:40],
                "platform": str(msg.get("platform") or "desktop")[:16],
                "url": f"http://{ip}:{port}",
                "last_seen": time.time(),
            }

    def register_discovered_peer(self, peer_id: str, name: str, platform: str, url: str):
        """Register or refresh a peer entry explicitly (useful in tests or manual resolution)."""
        with self._lock:
            self._discovered[peer_id] = {
                "id": peer_id,
                "name": str(name or peer_id)[:40],
                "platform": str(platform or "desktop")[:16],
                "url": url.rstrip("/"),
                "last_seen": time.time(),
            }

    def _check_trusted(self, peer_id: str, token: str) -> dict | None:
        if not peer_id or not token:
            return None
        with self._lock:
            entry = self._store["trusted"].get(peer_id)
            if not entry or not hmac.compare_digest(entry.get("token", ""), token):
                return None
            return dict(entry)

    def _read_json(self, req, limit: int = 256_000) -> dict | None:
        try:
            length = int(req.headers.get("Content-Length") or "0")
        except ValueError:
            return None
        if length <= 0 or length > limit:
            return None
        try:
            return json.loads(req.rfile.read(length).decode("utf-8"))
        except (OSError, UnicodeDecodeError, ValueError):
            return None

    @staticmethod
    def _send_json(req, status: int, data: dict):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        req.send_response(status)
        req.send_header("Content-Type", "application/json; charset=utf-8")
        req.send_header("Content-Length", str(len(body)))
        req.end_headers()
        req.wfile.write(body)

    def begin_pairing(self) -> dict:
        self.start()
        with self._lock:
            pin = f"{secrets.randbelow(10000):04d}"
            self._pair_pin = pin
            self._pair_expires = time.time() + PAIR_PIN_TTL_SECONDS
            self._pair_attempts = 0
        url = self.base_url()
        code = (
            f"{CONNECT_SCHEME}?url={urllib.parse.quote(url, safe='')}"
            f"&id={urllib.parse.quote(self.device_id, safe='')}"
            f"&pin={urllib.parse.quote(pin, safe='')}"
        )
        return {
            "ok": True,
            "pin": pin,
            "expires_in": int(PAIR_PIN_TTL_SECONDS),
            "url": url,
            "code": code,
            "qr_uri": _qr_data_uri(code),
        }

    def _handle_pair_request(self, req):
        data = self._read_json(req, 16_000)
        if not isinstance(data, dict):
            return self._send_json(req, 400, {"ok": False, "error": "Solicitud inválida."})
        pin = str(data.get("pin") or "").strip()
        peer_id = str(data.get("id") or "").strip()[:32]
        peer_name = str(data.get("name") or peer_id or "Dispositivo")[:40]
        peer_platform = str(data.get("platform") or "desktop")[:16]
        peer_url = str(data.get("url") or "").strip().rstrip("/")
        if not peer_id:
            return self._send_json(req, 400, {"ok": False, "error": "Falta identificador del dispositivo."})

        with self._lock:
            now = time.time()
            if not self._pair_pin or now > self._pair_expires:
                return self._send_json(req, 403, {"ok": False, "error": "El PIN caducó. Genera uno nuevo."})
            if self._pair_attempts >= PAIR_MAX_ATTEMPTS:
                self._pair_pin = ""
                return self._send_json(req, 429, {"ok": False, "error": "Demasiados intentos. Genera un PIN nuevo."})
            self._pair_attempts += 1
            if not hmac.compare_digest(pin, self._pair_pin):
                return self._send_json(req, 403, {"ok": False, "error": "PIN incorrecto."})
            token = secrets.token_urlsafe(24)
            self._pair_pin = ""
            self._store["trusted"][peer_id] = {
                "id": peer_id,
                "name": peer_name,
                "platform": peer_platform,
                "token": token,
                "added_at": now,
            }
            self._save_store()
            if peer_url.startswith("http"):
                self._discovered[peer_id] = {
                    "id": peer_id,
                    "name": peer_name,
                    "platform": peer_platform,
                    "url": peer_url,
                    "last_seen": now,
                }
        return self._send_json(req, 200, {
            "ok": True,
            "id": self.device_id,
            "name": self.device_name,
            "platform": self.platform,
            "token": token,
        })

    def _handle_command(self, req, peer_info: dict):
        data = self._read_json(req, 512_000)
        if not isinstance(data, dict) or not isinstance(data.get("action"), str):
            return self._send_json(req, 400, {"ok": False, "error": "Comando inválido."})
        cmd = {
            "id": secrets.token_hex(6),
            "from_id": peer_info["id"],
            "from_name": peer_info["name"],
            "action": data["action"][:32],
            "payload": data.get("payload") if isinstance(data.get("payload"), dict) else {},
            "ts": time.time(),
        }
        with self._lock:
            self._commands.append(cmd)
            if len(self._commands) > 40:
                self._commands = self._commands[-40:]
        return self._send_json(req, 200, {"ok": True})

    def _handle_stream(self, req, track_id: str, head: bool = False):
        path = self._library.path_of(track_id) if self._library and track_id else None
        if not path or not os.path.isfile(long_path(path)):
            return self._send_json(req, 404, {"ok": False, "error": "Canción no encontrada."})
        try:
            size = os.path.getsize(long_path(path))
        except OSError:
            return self._send_json(req, 404, {"ok": False})
        start, end, status = 0, max(0, size - 1), 200
        wanted = RANGE_RE.match((req.headers.get("Range") or "").strip())
        if wanted and size > 0:
            first, last = wanted.groups()
            if first == "" and last == "":
                req.send_response(416)
                req.send_header("Content-Range", f"bytes */{size}")
                req.end_headers()
                return
            if first == "":
                start, end = max(0, size - int(last)), size - 1
            else:
                start, end = int(first), min(int(last), size - 1) if last else size - 1
            if start >= size or start > end:
                req.send_response(416)
                req.send_header("Content-Range", f"bytes */{size}")
                req.end_headers()
                return
            status = 206
        req.send_response(status)
        req.send_header("Content-Type", "audio/mpeg")
        req.send_header("Accept-Ranges", "bytes")
        req.send_header("Access-Control-Allow-Origin", "*")
        req.send_header("Content-Length", str(max(0, end - start + 1) if size else 0))
        if status == 206:
            req.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        req.end_headers()
        if head or size == 0:
            return
        try:
            with open(long_path(path), "rb") as f:
                f.seek(start)
                left = end - start + 1
                while left > 0:
                    buf = f.read(min(CHUNK, left))
                    if not buf:
                        break
                    req.wfile.write(buf)
                    left -= len(buf)
        except OSError:
            pass

    def _handle_cover(self, req, track_id: str):
        path = self._library.path_of(track_id) if self._library and track_id else None
        data = tagwriter.read_cover(path) if path and os.path.isfile(long_path(path)) else None
        if not data:
            return self._send_json(req, 404, {"ok": False})
        req.send_response(200)
        req.send_header("Content-Type", "image/jpeg")
        req.send_header("Access-Control-Allow-Origin", "*")
        req.send_header("Cache-Control", "max-age=3600")
        req.send_header("Content-Length", str(len(data)))
        req.end_headers()
        try:
            req.wfile.write(data)
        except OSError:
            pass

    def report_local_state(self, snapshot: dict):
        if not isinstance(snapshot, dict):
            return
        with self._lock:
            self._local_state = {
                "playing": bool(snapshot.get("playing")),
                "pos": float(snapshot.get("pos") or 0),
                "duration": float(snapshot.get("duration") or 0),
                "volume": float(snapshot.get("volume") if snapshot.get("volume") is not None else 0.8),
                "track": snapshot.get("track") if isinstance(snapshot.get("track"), dict) else None,
                "queue_count": int(snapshot.get("queue_count") or 0),
                "updated_at": time.time(),
            }

    def local_state(self) -> dict:
        with self._lock:
            return dict(self._local_state)

    def poll_commands(self) -> list[dict]:
        with self._lock:
            out = list(self._commands)
            self._commands.clear()
            return out

    def discovered_peers(self) -> list[dict]:
        now = time.time()
        with self._lock:
            out = []
            for pid, info in list(self._discovered.items()):
                if now - float(info.get("last_seen") or 0) > DISCOVERY_TTL_SECONDS:
                    del self._discovered[pid]
                    continue
                trusted = pid in self._store["trusted"]
                out.append({**info, "paired": trusted})
            out.sort(key=lambda p: (not p["paired"], p["name"].casefold()))
            return out

    def trusted_peers(self) -> list[dict]:
        with self._lock:
            return [
                {"id": e["id"], "name": e["name"], "platform": e["platform"], "online": e["id"] in self._discovered}
                for e in self._store["trusted"].values()
            ]

    def forget_peer(self, peer_id: str) -> dict:
        with self._lock:
            removed = self._store["trusted"].pop(peer_id, None) is not None
            if removed:
                self._save_store()
        return {"ok": True, "removed": removed}

    def peer_target(self, peer_id: str) -> tuple[str, str]:
        with self._lock:
            entry = self._store["trusted"].get(peer_id)
            disc = self._discovered.get(peer_id)
        if not entry:
            raise ValueError("Ese dispositivo no está emparejado.")
        if not disc or not disc.get("url"):
            raise ValueError("Ese dispositivo no está conectado en este Wi‑Fi ahora mismo.")
        return disc["url"].rstrip("/"), entry["token"]

    def status(self) -> dict:
        return {
            "ok": True,
            "active": self._active,
            "device_id": self.device_id,
            "device_name": self.device_name,
            "platform": self.platform,
            "url": self.base_url(),
            "peers": self.discovered_peers(),
            "trusted": self.trusted_peers(),
        }


def pair_with_peer(service: ConnectService, url_or_qr: str, pin: str = "") -> dict:
    """Pair with a peer via scanned QR code or `http://ip:port` + 4-digit PIN."""
    service.start()
    parsed_url, _qr_peer_id, qr_pin = parse_connect_qr(url_or_qr)
    final_pin = (pin or qr_pin).strip()
    if not final_pin:
        raise ValueError("Escribe el PIN de 4 dígitos que muestra el otro dispositivo.")
    res = _http_json(
        f"{parsed_url}/connect/pair",
        payload={
            "id": service.device_id,
            "name": service.device_name,
            "platform": service.platform,
            "url": service.base_url(),
            "pin": final_pin,
        },
        timeout=10.0,
    )
    if not res.get("ok") or not res.get("id") or not res.get("token"):
        raise ValueError(res.get("error") or "No se pudo emparejar.")
    with service._lock:
        service._store["trusted"][res["id"]] = {
            "id": res["id"],
            "name": str(res.get("name") or res["id"])[:40],
            "platform": str(res.get("platform") or "desktop")[:16],
            "token": res["token"],
            "added_at": time.time(),
        }
        service._save_store()
        service.register_discovered_peer(res["id"], res.get("name") or res["id"], res.get("platform") or "desktop", parsed_url)
    return {"ok": True, "peer": {"id": res["id"], "name": res.get("name"), "platform": res.get("platform"), "url": parsed_url}}


def send_handoff(service: ConnectService, peer_id: str, playback_snapshot: dict) -> dict:
    """Transfer playback state + queue + LAN streaming fallback URLs to a trusted peer."""
    service.start()
    peer_url, token = service.peer_target(peer_id)
    local_base = service.base_url()

    def enrich(item: dict | None) -> dict | None:
        if not isinstance(item, dict):
            return None
        tid = str(item.get("id") or "")
        q = urllib.parse.urlencode({"peer": peer_id, "token": token})
        return {
            "id": tid,
            "title": str(item.get("title") or ""),
            "artist": str(item.get("artist") or ""),
            "album": str(item.get("album") or ""),
            "duration": float(item.get("duration") or 0),
            "stream_url": f"{local_base}/connect/stream/{urllib.parse.quote(tid, safe='')}?{q}" if tid and local_base else "",
            "cover_url": f"{local_base}/connect/cover/{urllib.parse.quote(tid, safe='')}?{q}" if tid and local_base else "",
        }

    queue = []
    for it in (playback_snapshot.get("queue") or [])[:30]:
        en = enrich(it)
        if en:
            queue.append(en)
    payload = {
        "track": enrich(playback_snapshot.get("track")),
        "queue": queue,
        "queue_index": int(playback_snapshot.get("queue_index") or 0),
        "pos": float(playback_snapshot.get("pos") or 0),
        "playing": bool(playback_snapshot.get("playing", True)),
        "volume": float(playback_snapshot.get("volume") if playback_snapshot.get("volume") is not None else 0.8),
    }
    return _http_json(
        f"{peer_url}/connect/command",
        headers={"X-Burdamix-Peer": service.device_id, "X-Burdamix-Token": token},
        payload={"action": "handoff", "payload": payload},
        timeout=10.0,
    )


def send_command(service: ConnectService, peer_id: str, action: str, payload: dict | None = None) -> dict:
    peer_url, token = service.peer_target(peer_id)
    return _http_json(
        f"{peer_url}/connect/command",
        headers={"X-Burdamix-Peer": service.device_id, "X-Burdamix-Token": token},
        payload={"action": str(action), "payload": payload or {}},
        timeout=8.0,
    )


def fetch_remote_state(service: ConnectService, peer_id: str) -> dict:
    peer_url, token = service.peer_target(peer_id)
    return _http_json(
        f"{peer_url}/connect/state",
        headers={"X-Burdamix-Peer": service.device_id, "X-Burdamix-Token": token},
        timeout=6.0,
    )
