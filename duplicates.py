"""Duplicate song detection and safe cleanup via the app's trash bin / Recycle Bin."""
import os

from apis.youtube import normalize

KIND_PRIORITY = {"album": 30, "playlist": 20, "liked": 15, "track": 10, "other": 0}


def _track_score(track: dict, size_bytes: int) -> int:
    score = 0
    if track.get("complete"):
        score += 100
    if track.get("cover"):
        score += 40
    score += KIND_PRIORITY.get(track.get("kind") or "other", 0)
    score += min(int(size_bytes // 102400), 60)
    return score


def find_duplicates(tracks: list[dict], path_of) -> dict:
    """Group probable duplicate files by normalized (artist, title) or filename stem."""
    buckets: dict[tuple, list[dict]] = {}
    for t in tracks:
        tid = t.get("id")
        if not tid:
            continue
        path = t.get("path") or path_of(tid)
        if not path or not os.path.isfile(path):
            continue
        a = normalize(t.get("artist"))
        title = normalize(t.get("title"))
        if a and title:
            key = ("meta", a, title)
        else:
            stem = os.path.splitext(os.path.basename(path))[0]
            key = ("stem", normalize(stem))
            if not key[1]:
                continue
        try:
            size_bytes = os.path.getsize(path)
        except OSError:
            size_bytes = 0
        buckets.setdefault(key, []).append({**t, "_size": size_bytes})

    groups = []
    total_extra = 0
    reclaim_bytes = 0
    for key, raw_items in buckets.items():
        if len(raw_items) < 2:
            continue
        # Only cluster metadata matches whose duration differs by <= 4 seconds (avoid conflating remixes/edits)
        base_dur = int(raw_items[0].get("duration") or 0)
        cluster = [
            it for it in raw_items
            if base_dur <= 0 or not it.get("duration") or abs(int(it["duration"]) - base_dur) <= 4
        ]
        if len(cluster) < 2:
            continue
        ranked = sorted(
            cluster,
            key=lambda it: (-_track_score(it, it["_size"]), float(it.get("added") or 0)),
        )
        entries = []
        for idx, it in enumerate(ranked):
            keep = idx == 0
            if not keep:
                total_extra += 1
                reclaim_bytes += it["_size"]
            entries.append({
                "id": it["id"],
                "title": it.get("title") or "",
                "artist": it.get("artist") or "",
                "album": it.get("album") or "",
                "kind": it.get("kind") or "other",
                "group": it.get("group") or "",
                "duration": int(it.get("duration") or 0),
                "complete": bool(it.get("complete")),
                "cover": bool(it.get("cover")),
                "size_kb": round(it["_size"] / 1024, 1),
                "keep": keep,
            })
        groups.append({
            "label": f"{ranked[0].get('artist') or 'Desconocido'} — {ranked[0].get('title') or key[1]}",
            "items": entries,
        })

    return {
        "ok": True,
        "groups": groups,
        "total_extra": total_extra,
        "reclaim_bytes": reclaim_bytes,
        "reclaim_mb": round(reclaim_bytes / (1024 * 1024), 2),
    }


def resolve_duplicates(pairs: list[dict], path_of, collections, trash_fn, on_removed=None) -> dict:
    """Move selected duplicate copies to trash while preserving likes and playlists on the kept copy."""
    removed = 0
    failed = 0
    reclaimed_bytes = 0
    for entry in pairs if isinstance(pairs, list) else []:
        if not isinstance(entry, dict):
            continue
        keep_id = entry.get("keep")
        remove_ids = entry.get("remove") or []
        keep_path = path_of(keep_id) if isinstance(keep_id, str) else None
        if not keep_path or not os.path.isfile(keep_path):
            failed += len(remove_ids)
            continue
        for rid in remove_ids:
            if not isinstance(rid, str) or rid == keep_id:
                continue
            old_path = path_of(rid)
            if not old_path or not os.path.isfile(old_path):
                failed += 1
                continue
            try:
                size_bytes = os.path.getsize(old_path)
            except OSError:
                size_bytes = 0
            try:
                collections.renamed(old_path, keep_path)
                trash_fn(old_path)
                if on_removed:
                    on_removed(old_path)
                removed += 1
                reclaimed_bytes += size_bytes
            except Exception:
                failed += 1
    return {
        "ok": True,
        "removed": removed,
        "failed": failed,
        "reclaimed_mb": round(reclaimed_bytes / (1024 * 1024), 2),
    }
