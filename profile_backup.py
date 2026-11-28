"""Portable profile backup and cross-device migration (Windows <-> Android).

Matches tracks by relative path first, then filename, and finally normalized (artist, title),
so likes, playlists, smart playlists, listening statistics, custom/cached lyrics, and portable
settings migrate cleanly even when folder layouts or platforms change.
"""
import os
import time

import smart_playlists
from apis.youtube import normalize

SCHEMA_VERSION = 1
MAX_BACKUP_BYTES = 25 * 1024 * 1024
PORTABLE_SETTINGS = (
    "workers",
    "skip_interludes",
    "name_style",
    "auto_lyrics",
    "normalize_volume",
    "haptics",
)


def track_fingerprint(path: str, track: dict | None = None, downloads_dir: str = "") -> dict:
    """Build a portable descriptor for a song without leaking machine-specific root paths."""
    rel = ""
    if downloads_dir and path:
        try:
            candidate = os.path.relpath(path, downloads_dir)
            if not candidate.startswith(".."):
                rel = candidate.replace("\\", "/")
        except ValueError:
            rel = ""
    t = track or {}
    return {
        "artist": str(t.get("artist") or ""),
        "title": str(t.get("title") or ""),
        "album": str(t.get("album") or ""),
        "filename": os.path.basename(path) if path else "",
        "relpath": rel,
    }


def _tracks_by_path(items: list[dict]) -> dict[str, dict]:
    return {os.path.normcase(os.path.abspath(t["path"])): t for t in items if t.get("path")}


def export_profile(library, collections, smart_store, stats, lyrics, settings: dict, downloads_dir: str = "", playlist_covers_dir: str = "") -> dict:
    """Export all user profile state into a portable JSON-serializable dictionary."""
    items = library.listing() if library else []
    by_path = _tracks_by_path(items)

    def fp(path_key: str) -> dict:
        return track_fingerprint(path_key, by_path.get(os.path.normcase(os.path.abspath(path_key))), downloads_dir)

    covers_b64 = {}
    import base64
    with collections._lock:
        likes = [fp(p) for p in sorted(collections.liked)]
        unliked = [fp(p) for p in sorted(collections.unliked)]
        playlists = []
        for pl in collections.playlists:
            row = {
                "name": pl["name"],
                "tracks": [fp(p) for p in pl.get("paths", [])],
            }
            cov = pl.get("cover")
            if isinstance(cov, str) and cov and playlist_covers_dir:
                cpath = os.path.join(playlist_covers_dir, os.path.basename(cov))
                try:
                    if os.path.isfile(cpath) and os.path.getsize(cpath) <= 524_288:
                        with open(cpath, "rb") as cf:
                            covers_b64[pl["name"].casefold()] = base64.b64encode(cf.read()).decode("ascii")
                            row["has_cover"] = True
                except OSError:
                    pass
            playlists.append(row)

    safe_settings = {k: settings[k] for k in PORTABLE_SETTINGS if k in settings}
    raw_lyrics = lyrics._load() if lyrics else {}
    events = [list(e) for e in stats._events()] if stats else []
    smart = smart_store.all() if smart_store else []

    out = {
        "schema": SCHEMA_VERSION,
        "app": "Burdamix",
        "exported_at": int(time.time()),
        "settings": safe_settings,
        "likes": likes,
        "unliked": unliked,
        "playlists": playlists,
        "smart_playlists": smart,
        "stats_events": events,
        "lyrics": raw_lyrics if isinstance(raw_lyrics, dict) else {},
    }
    if covers_b64:
        out["playlist_covers"] = covers_b64
    return out


def _build_matchers(items: list[dict], downloads_dir: str = ""):
    by_rel = {}
    by_name = {}
    by_meta = {}
    for item in items:
        path = item.get("path")
        if not path:
            continue
        if downloads_dir:
            try:
                rel = os.path.relpath(path, downloads_dir).replace("\\", "/").casefold()
                if not rel.startswith(".."):
                    by_rel.setdefault(rel, path)
            except ValueError:
                pass
        base = os.path.basename(path).casefold()
        if base:
            by_name.setdefault(base, path)
        a = normalize(item.get("artist"))
        t = normalize(item.get("title"))
        if a and t:
            by_meta.setdefault((a, t), path)
    return by_rel, by_name, by_meta


def _resolve_fp(fp, by_rel, by_name, by_meta) -> str | None:
    if not isinstance(fp, dict):
        return None
    rel = str(fp.get("relpath") or "").replace("\\", "/").strip().casefold()
    if rel and rel in by_rel:
        return by_rel[rel]
    fname = str(fp.get("filename") or "").strip().casefold()
    if fname and fname in by_name:
        return by_name[fname]
    a = normalize(fp.get("artist"))
    t = normalize(fp.get("title"))
    if a and t and (a, t) in by_meta:
        return by_meta[(a, t)]
    return None


def import_profile(
    payload: dict,
    library,
    collections,
    smart_store,
    stats,
    lyrics,
    downloads_dir: str = "",
    apply_settings_fn=None,
    playlist_covers_dir: str = "",
) -> dict:
    """Merge an exported Burdamix profile into the current installation without overwriting user data."""
    if not isinstance(payload, dict) or payload.get("schema") != SCHEMA_VERSION:
        raise ValueError("Ese archivo no es una copia de seguridad válida de Burdamix.")

    items = library.listing() if library else []
    by_rel, by_name, by_meta = _build_matchers(items, downloads_dir)
    unmatched = 0
    likes_added = 0
    playlists_merged = 0
    smart_added = 0
    stats_added = 0
    lyrics_added = 0

    for fp in payload.get("likes") or []:
        path = _resolve_fp(fp, by_rel, by_name, by_meta)
        if path:
            collections.like(path)
            likes_added += 1
        else:
            unmatched += 1

    for fp in payload.get("unliked") or []:
        path = _resolve_fp(fp, by_rel, by_name, by_meta)
        if path:
            collections.unlike(path, remember=True)

    existing_pl = {pl["name"].casefold(): pl["id"] for pl in collections.playlists}
    for pl in payload.get("playlists") or []:
        if not isinstance(pl, dict) or not isinstance(pl.get("name"), str):
            continue
        name = " ".join(pl["name"].split())
        if not name:
            continue
        matched_paths = []
        for fp in pl.get("tracks") or []:
            path = _resolve_fp(fp, by_rel, by_name, by_meta)
            if path:
                matched_paths.append(path)
            else:
                unmatched += 1
        pl_id = existing_pl.get(name.casefold())
        if pl_id:
            if matched_paths:
                collections.playlist_add(pl_id, matched_paths)
            playlists_merged += 1
        else:
            try:
                pl_id = collections.playlist_create(name, matched_paths)
                existing_pl[name.casefold()] = pl_id
                playlists_merged += 1
            except Exception:
                continue
        covers_map = payload.get("playlist_covers") if isinstance(payload.get("playlist_covers"), dict) else {}
        cov_b64 = covers_map.get(name.casefold())
        if pl_id and isinstance(cov_b64, str) and cov_b64 and playlist_covers_dir and hasattr(collections, "playlist_set_cover"):
            existing_cover = next((p.get("cover") for p in collections.playlists if p["id"] == pl_id), "")
            if not existing_cover:
                try:
                    import base64
                    raw_cov = base64.b64decode(cov_b64, validate=False)
                    if 0 < len(raw_cov) <= 524_288:
                        os.makedirs(playlist_covers_dir, exist_ok=True)
                        fname = f"{pl_id}.jpg"
                        with open(os.path.join(playlist_covers_dir, fname), "wb") as cf:
                            cf.write(raw_cov)
                        collections.playlist_set_cover(pl_id, fname)
                except Exception:
                    pass

    if smart_store is not None:
        existing_smart = {d["name"].casefold() for d in smart_store.all()}
        for sdef in payload.get("smart_playlists") or []:
            if not isinstance(sdef, dict):
                continue
            name = str(sdef.get("name") or "").strip().casefold()
            if not name or name in existing_smart:
                continue
            try:
                smart_store.save(smart_playlists.clean(sdef))
                existing_smart.add(name)
                smart_added += 1
            except Exception:
                continue

    if stats is not None and isinstance(payload.get("stats_events"), list):
        existing_events = {
            (round(ts, 1), artist, title, round(sec, 1))
            for ts, artist, title, _album, sec in stats._events()
        }
        for ev in payload["stats_events"]:
            if not isinstance(ev, (list, tuple)) or len(ev) < 5:
                continue
            try:
                ts, artist, title, album, sec = float(ev[0]), str(ev[1]), str(ev[2]), str(ev[3]), float(ev[4])
            except (TypeError, ValueError):
                continue
            sig = (round(ts, 1), artist, title, round(sec, 1))
            if sig in existing_events:
                continue
            if stats.record(artist, title, album, sec, ts=ts):
                existing_events.add(sig)
                stats_added += 1

    if lyrics is not None and isinstance(payload.get("lyrics"), dict):
        with lyrics._lock:
            cur_lyrics = lyrics._load()
            changed = False
            for k, val in payload["lyrics"].items():
                if not isinstance(k, str) or not isinstance(val, dict):
                    continue
                if k not in cur_lyrics or ((val.get("manual") or val.get("own")) and not (cur_lyrics[k].get("manual") or cur_lyrics[k].get("own"))):
                    cur_lyrics[k] = val
                    lyrics_added += 1
                    changed = True
            if changed:
                lyrics._save(cur_lyrics)

    if apply_settings_fn and isinstance(payload.get("settings"), dict):
        safe = {k: payload["settings"][k] for k in PORTABLE_SETTINGS if k in payload["settings"]}
        if safe:
            apply_settings_fn(safe)

    return {
        "ok": True,
        "likes_added": likes_added,
        "playlists_merged": playlists_merged,
        "smart_added": smart_added,
        "stats_added": stats_added,
        "lyrics_added": lyrics_added,
        "unmatched": unmatched,
    }
