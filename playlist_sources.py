"""Stores original Spotify playlist links automatically when downloaded so playlists can be updated in 1 click."""
import json
import os
import threading
import time


def _key(group_name: str) -> str:
    return " ".join(str(group_name or "").split()).casefold()


class PlaylistSources:
    """Thread-safe persistent map of downloaded playlist folder names -> Spotify playlist URL."""

    def __init__(self, path: str):
        self._path = path
        self._lock = threading.RLock()
        self._data: dict[str, dict] = {}
        self._load()

    def _load(self):
        try:
            with open(self._path, encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict):
                self._data = {k: v for k, v in raw.items() if isinstance(k, str) and isinstance(v, dict) and v.get("url")}
        except (OSError, ValueError):
            self._data = {}

    def _save(self):
        try:
            os.makedirs(os.path.dirname(self._path) or ".", exist_ok=True)
            part = self._path + ".part"
            with open(part, "w", encoding="utf-8") as f:
                json.dump(self._data, f, ensure_ascii=False, indent=2)
            os.replace(part, self._path)
        except OSError:
            pass

    def remember(self, group_name: str, url: str, kind: str = "playlist", title: str = ""):
        k = _key(group_name)
        if not k or not isinstance(url, str) or not url.strip():
            return False
        with self._lock:
            self._data[k] = {
                "url": url.strip(),
                "kind": str(kind or "playlist"),
                "title": str(title or group_name).strip(),
                "updated_at": int(time.time()),
            }
            self._save()
            return True

    def get(self, group_name: str) -> dict | None:
        with self._lock:
            entry = self._data.get(_key(group_name))
            return dict(entry) if entry else None

    def all_map(self) -> dict[str, dict]:
        with self._lock:
            return {k: dict(v) for k, v in self._data.items()}

    def remove(self, group_name: str) -> bool:
        k = _key(group_name)
        with self._lock:
            if k not in self._data:
                return False
            self._data.pop(k, None)
            self._save()
            return True
