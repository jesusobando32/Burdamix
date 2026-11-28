"""Offline smart mix / local radio builder from the user's downloaded library."""
import hashlib
import re

from apis.youtube import normalize

_FEAT_SPLIT = re.compile(r"\s*(?:,|;|&|\s(?:feat\.?|ft\.?|featuring|with|x|y|con|and)\s)\s*", re.IGNORECASE)
_SESSION_WINDOW_SEC = 30 * 60


def _artists_of(track: dict) -> list[str]:
    raw = str(track.get("artist") or "")
    parts = [normalize(p) for p in _FEAT_SPLIT.split(raw) if normalize(p)]
    if not parts and normalize(raw):
        parts = [normalize(raw)]
    return list(dict.fromkeys(parts))


def _dedup_key(track: dict) -> tuple:
    a, ti = normalize(track.get("artist")), normalize(track.get("title"))
    if a and ti:
        return ("meta", a, ti)
    return ("id", str(track.get("id") or ""))


def _session_affinity(seed_track: dict, stats_events: list | None) -> dict[tuple[str, str], int]:
    """Count tracks commonly played near the seed track in local listening history."""
    if not stats_events:
        return {}
    seed_a = normalize(seed_track.get("artist"))
    seed_t = normalize(seed_track.get("title"))
    if not seed_a or not seed_t:
        return {}
    seed_times = [
        float(ev[0])
        for ev in stats_events
        if len(ev) >= 3 and normalize(ev[1]) == seed_a and normalize(ev[2]) == seed_t
    ]
    if not seed_times:
        return {}
    co: dict[tuple[str, str], int] = {}
    for ev in stats_events:
        if len(ev) < 3:
            continue
        ts, a, t = float(ev[0]), normalize(ev[1]), normalize(ev[2])
        if not a or not t or (a == seed_a and t == seed_t):
            continue
        if any(abs(ts - st) <= _SESSION_WINDOW_SEC for st in seed_times):
            co[(a, t)] = co.get((a, t), 0) + 1
    return co


def _safe_year(val) -> int | None:
    m = re.search(r"\d{4}", str(val or ""))
    return int(m.group(0)) if m else None


def build_mix(
    seed_track: dict,
    tracks: list[dict],
    stats_events: list | None = None,
    tag_reader=None,
    limit: int = 30,
) -> list[str]:
    """Build a diverse ~30-track queue seeded from `seed_track` using artist, genre/year, and listening sessions."""
    if not seed_track or not tracks:
        return []
    limit = max(2, min(100, int(limit or 30)))
    seed_id = seed_track.get("id")
    seed_artists = _artists_of(seed_track)
    seed_primary = seed_artists[0] if seed_artists else ""
    seed_artist_set = set(seed_artists)
    seed_album = normalize(seed_track.get("album"))
    co_plays = _session_affinity(seed_track, stats_events)

    seed_genre = normalize(seed_track.get("genre"))
    seed_year = _safe_year(seed_track.get("year"))
    if tag_reader and (not seed_genre or not seed_year) and seed_track.get("path"):
        try:
            tags = tag_reader(seed_track["path"])
            seed_genre = seed_genre or normalize(getattr(tags, "genre", ""))
            seed_year = seed_year or _safe_year(getattr(tags, "year", ""))
        except Exception:
            pass

    seen_songs = {_dedup_key(seed_track)}
    candidates = []
    reads_left = 120 if (tag_reader and (seed_genre or seed_year)) else 0

    for t in tracks:
        tid = t.get("id")
        if not tid or tid == seed_id:
            continue
        dkey = _dedup_key(t)
        if dkey in seen_songs:
            continue
        seen_songs.add(dkey)

        artists = _artists_of(t)
        primary = artists[0] if artists else ""
        artist_set = set(artists)
        album = normalize(t.get("album"))
        meta_pair = (normalize(t.get("artist")), normalize(t.get("title")))

        score = 0
        if seed_primary and primary == seed_primary:
            score += 60
        elif seed_artist_set & artist_set:
            score += 40

        if meta_pair in co_plays:
            score += min(35, co_plays[meta_pair] * 20)

        genre = normalize(t.get("genre"))
        year = _safe_year(t.get("year"))
        if not genre and not year and reads_left > 0 and t.get("path"):
            reads_left -= 1
            try:
                tags = tag_reader(t["path"])
                genre = normalize(getattr(tags, "genre", ""))
                year = _safe_year(getattr(tags, "year", ""))
            except Exception:
                pass
        if seed_genre and genre and genre == seed_genre:
            score += 30
        if seed_year and year and abs(year - seed_year) <= 4:
            score += 15
        if seed_album and album and album == seed_album:
            score += 12

        tie = int(hashlib.sha1(f"{seed_id}|{tid}".encode("utf-8", "ignore")).hexdigest()[:8], 16)
        candidates.append((score, tie, album, tid))

    candidates.sort(key=lambda row: (-row[0], row[1]))

    picked = [seed_id]
    album_counts: dict[str, int] = {}
    overflow = []
    for score, _tie, album, tid in candidates:
        if len(picked) >= limit:
            break
        if album and album_counts.get(album, 0) >= 4:
            overflow.append(tid)
            continue
        if album:
            album_counts[album] = album_counts.get(album, 0) + 1
        picked.append(tid)

    for tid in overflow:
        if len(picked) >= limit:
            break
        picked.append(tid)

    return picked
