"""Lightweight GitHub Release update checker (easily disabled via ENABLE_GITHUB_UPDATER)."""
import json
import os
import re
import time
import urllib.error
import urllib.request

# Toggle off (or set BURDAMIX_DISABLE_UPDATER=1) before shipping on app stores like Google Play.
ENABLE_GITHUB_UPDATER = True
GITHUB_RELEASES_API = "https://api.github.com/repos/jesusobando32/Burdamix/releases?per_page=10"
CHECK_INTERVAL_SECONDS = 24 * 3600

_VER_NUMS_RE = re.compile(r"\d+")


def parse_version_tuple(tag_or_version: str) -> tuple[int, ...]:
    nums = _VER_NUMS_RE.findall(str(tag_or_version or ""))
    return tuple(int(n) for n in nums[:4]) if nums else (0,)


def is_newer(candidate_tag: str, current_version: str) -> bool:
    cand = parse_version_tuple(candidate_tag)
    cur = parse_version_tuple(current_version)
    width = max(len(cand), len(cur))
    cand_pad = cand + (0,) * (width - len(cand))
    cur_pad = cur + (0,) * (width - len(cur))
    return cand_pad > cur_pad


def _default_fetch(url: str) -> list[dict]:
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "Burdamix-UpdateChecker/1.0",
        },
    )
    with urllib.request.urlopen(req, timeout=8) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return data if isinstance(data, list) else []


class UpdateChecker:
    """Checks GitHub releases at most once every 24h (unless forced) without interrupting the user."""

    def __init__(self, state_path: str, current_version: str, platform: str = "desktop", fetcher=None, clock=time.time):
        self.state_path = state_path
        self.current_version = current_version or "0.0.0"
        self.platform = platform
        self.fetcher = fetcher or _default_fetch
        self.clock = clock

    def enabled(self) -> bool:
        return bool(ENABLE_GITHUB_UPDATER and os.environ.get("BURDAMIX_DISABLE_UPDATER") != "1")

    def _load_state(self) -> dict:
        try:
            with open(self.state_path, encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_state(self, state: dict):
        try:
            os.makedirs(os.path.dirname(self.state_path) or ".", exist_ok=True)
            tmp = self.state_path + ".part"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(state, f, ensure_ascii=False)
            os.replace(tmp, self.state_path)
        except OSError:
            pass

    def _pick_release(self, releases: list[dict]) -> dict | None:
        is_android = self.platform == "android"
        best = None
        best_ver = (0,)
        for rel in releases:
            if not isinstance(rel, dict) or rel.get("draft"):
                continue
            tag = str(rel.get("tag_name") or "")
            if not tag:
                continue
            tag_is_mobile = tag.lower().startswith("movil-v")
            if is_android != tag_is_mobile:
                continue
            ver = parse_version_tuple(tag)
            if ver > best_ver:
                best = rel
                best_ver = ver
        return best

    def dismiss(self, tag: str) -> dict:
        state = self._load_state()
        state["dismissed_tag"] = str(tag or "")
        self._save_state(state)
        return {"ok": True}

    def check(self, force: bool = False) -> dict:
        if not self.enabled():
            return {"ok": True, "enabled": False, "has_update": False, "current": self.current_version}

        state = self._load_state()
        now = float(self.clock())
        last_at = float(state.get("checked_at") or 0)
        cached_rel = state.get("latest") if isinstance(state.get("latest"), dict) else None
        checked_now = False

        if force or not cached_rel or (now - last_at) >= CHECK_INTERVAL_SECONDS:
            try:
                releases = self.fetcher(GITHUB_RELEASES_API)
                picked = self._pick_release(releases)
                checked_now = True
                if picked:
                    cached_rel = {
                        "tag": str(picked.get("tag_name") or ""),
                        "title": str(picked.get("name") or picked.get("tag_name") or ""),
                        "url": str(picked.get("html_url") or ""),
                    }
                    state["latest"] = cached_rel
                state["checked_at"] = now
                self._save_state(state)
            except Exception:
                if not cached_rel:
                    return {
                        "ok": True,
                        "enabled": True,
                        "checked": False,
                        "has_update": False,
                        "current": self.current_version,
                    }

        latest_tag = str((cached_rel or {}).get("tag") or "")
        has_update = bool(latest_tag and is_newer(latest_tag, self.current_version))
        dismissed = bool(latest_tag and state.get("dismissed_tag") == latest_tag)
        return {
            "ok": True,
            "enabled": True,
            "checked": checked_now,
            "current": self.current_version,
            "has_update": has_update,
            "dismissed": dismissed if not force else False,
            "latest_tag": latest_tag,
            "title": str((cached_rel or {}).get("title") or latest_tag),
            "url": str((cached_rel or {}).get("url") or ""),
        }
