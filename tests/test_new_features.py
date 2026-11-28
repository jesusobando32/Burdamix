"""Tests for updates checker, playlist sources, smart mix, integrity scanner, wrapped card, previews, and Wi-Fi pause."""
import io
import os
import sys
import threading
import time
from types import SimpleNamespace

from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app_updates  # noqa: E402
import downloader  # noqa: E402
import integrity  # noqa: E402
import playlist_sources  # noqa: E402
import smart_mix  # noqa: E402
import wrapped_card  # noqa: E402
from apis import deezer, itunes  # noqa: E402
from apis.song_info import SongInfo  # noqa: E402


def test_app_updates_platform_filtering_24h_throttle_and_dismiss(tmp_path):
    assert app_updates.ENABLE_GITHUB_UPDATER is True
    assert app_updates.parse_version_tuple("movil-v10") == (10,)
    assert app_updates.is_newer("movil-v9", "movil-v8") is True
    assert app_updates.is_newer("movil-v8", "movil-v8") is False

    now = [1000.0]
    calls = [0]

    def fake_fetch(_url):
        calls[0] += 1
        return [
            {"tag_name": "v2.5.0", "name": "Desktop 2.5", "html_url": "https://github.com/d/2.5", "draft": False},
            {"tag_name": "movil-v9", "name": "Movil 9", "html_url": "https://github.com/m/9", "draft": False},
        ]

    mob = app_updates.UpdateChecker(str(tmp_path / "mob.json"), "movil-v8", platform="android", fetcher=fake_fetch, clock=lambda: now[0])
    r1 = mob.check()
    assert r1["has_update"] is True
    assert r1["latest_tag"] == "movil-v9"
    assert r1["checked"] is True
    assert calls[0] == 1

    # Within 24h -> cached without fetching again
    now[0] += 3600
    r2 = mob.check()
    assert r2["checked"] is False
    assert r2["has_update"] is True
    assert calls[0] == 1

    # Dismiss hides banner until force=True
    mob.dismiss("movil-v9")
    assert mob.check()["dismissed"] is True
    assert mob.check(force=True)["dismissed"] is False
    assert calls[0] == 2

    # Desktop picks v2.5.0, not movil-v9
    desk = app_updates.UpdateChecker(str(tmp_path / "desk.json"), "2.4.0", platform="desktop", fetcher=fake_fetch, clock=lambda: now[0])
    rd = desk.check()
    assert rd["has_update"] is True
    assert rd["latest_tag"] == "v2.5.0"


def test_playlist_sources_remember_get_and_remove(tmp_path):
    ps = playlist_sources.PlaylistSources(str(tmp_path / "sources.json"))
    ps.remember("Mi Gym", "https://open.spotify.com/playlist/abc", kind="playlist", title="Mi Gym")
    got = ps.get("  mi gym ")
    assert got is not None
    assert got["url"] == "https://open.spotify.com/playlist/abc"
    assert got["kind"] == "playlist"
    assert len(ps.all_map()) == 1
    assert ps.remove("MI GYM") is True
    assert ps.get("Mi Gym") is None


def test_smart_mix_prioritizes_artist_coplay_and_avoids_dups():
    seed = {"id": "s0", "artist": "Feid", "title": "Luna", "album": "Ferxxocalipsis", "genre": "Reggaeton", "year": "2023"}
    tracks = [
        seed,
        {"id": "s_dup", "artist": "Feid", "title": "Luna", "album": "Ferxxocalipsis"},
        {"id": "a1", "artist": "Feid", "title": "Normal", "album": "Feliz", "genre": "Reggaeton", "year": "2022"},
        {"id": "a2", "artist": "Mora, Feid", "title": "La Inocente", "album": "Microdosis", "genre": "Reggaeton", "year": "2022"},
        {"id": "c1", "artist": "Rauw Alejandro", "title": "Todo De Ti", "album": "Vice Versa", "genre": "Pop", "year": "2021"},
        {"id": "o1", "artist": "Mozart", "title": "Requiem", "album": "Classical", "genre": "Classical", "year": "1791"},
    ]
    events = [
        (1000.0, "Feid", "Luna"),
        (1100.0, "Rauw Alejandro", "Todo De Ti"),
    ]
    ids = smart_mix.build_mix(seed, tracks, stats_events=events, limit=10)
    assert ids[0] == "s0"
    assert "s_dup" not in ids
    assert set(ids) <= {"s0", "a1", "a2", "c1", "o1"}
    assert ids.index("a1") < ids.index("o1")
    assert ids.index("c1") < ids.index("o1")


def test_integrity_scan_corrupt_fast_and_deep(tmp_path, monkeypatch):
    missing = str(tmp_path / "missing.mp3")
    tiny = str(tmp_path / "tiny.mp3")
    with open(tiny, "wb") as f:
        f.write(b"123")
    bad_dur = str(tmp_path / "baddur.mp3")
    good = str(tmp_path / "good.mp3")
    for p in (bad_dur, good):
        with open(p, "wb") as f:
            f.write(b"ID3" + b"\x00" * 4096)

    def fake_read_tags(path):
        return SimpleNamespace(duration=0.2 if path == bad_dur else 180.0)

    monkeypatch.setattr(integrity.tagwriter, "read_tags", fake_read_tags)
    monkeypatch.setattr(integrity, "_deep_ffmpeg_error", lambda p: "Truncated frame" if p == good else None)

    tracks = [
        {"id": "t_miss", "title": "Missing", "path": missing},
        {"id": "t_tiny", "title": "Tiny", "path": tiny},
        {"id": "t_dur", "title": "Short", "path": bad_dur},
        {"id": "t_good", "title": "Good", "path": good},
    ]
    fast = integrity.scan_corrupt(tracks, lambda _tid: None, deep=False)
    assert fast["scanned"] == 4
    assert {item["id"] for item in fast["items"]} == {"t_miss", "t_tiny", "t_dur"}

    deep = integrity.scan_corrupt([{"id": "t_good", "title": "Good", "path": good}], lambda _tid: None, deep=True)
    assert [item["id"] for item in deep["items"]] == ["t_good"]
    assert "Truncated frame" in deep["items"][0]["reason"]


def test_wrapped_card_renders_valid_1080x1350_png():
    cover_buf = io.BytesIO()
    Image.new("RGB", (64, 64), (180, 90, 40)).save(cover_buf, format="PNG")
    summary = {
        "plays": 42,
        "seconds": 7500,
        "streak": 7,
        "artists": [{"artist": "Feid", "plays": 18, "seconds": 3600}],
        "songs": [{"title": "Normal", "artist": "Feid", "plays": 12}],
    }
    for period, cover in [("month", cover_buf.getvalue()), ("year", None)]:
        png = wrapped_card.render_wrapped_card(summary, period=period, accent_hex="#b5ef4a", cover_bytes=cover)
        assert png.startswith(b"\x89PNG\r\n\x1a\n")
        im = Image.open(io.BytesIO(png))
        assert im.size == (1080, 1350)


def test_catalog_preview_url_deezer_itunes_and_song_info():
    clean = SongInfo.from_dict({"title": "A", "preview_url": "https://cdn.example/clip.mp3"})
    assert clean.preview_url == "https://cdn.example/clip.mp3"
    unsafe = SongInfo.from_dict({"title": "A", "preview_url": "javascript:alert(1)"})
    assert unsafe.preview_url == ""

    dz_client = SimpleNamespace(
        get_json=lambda url, _params=None: (
            {
                "data": [{
                    "id": 99,
                    "title": "Luna",
                    "duration": 200,
                    "preview": "https://cdns-preview.dzcdn.net/luna.mp3",
                    "artist": {"name": "Feid"},
                    "album": {"id": 10, "title": "Ferxxo", "cover_xl": "https://cdn.dzcdn.net/c.jpg"},
                }]
            }
            if "search/track" in url
            else {}
        )
    )
    dz = deezer.Deezer(client=dz_client).search("Luna", "Feid")
    assert dz and dz[0].preview_url == "https://cdns-preview.dzcdn.net/luna.mp3"

    it_client = SimpleNamespace(
        get_json=lambda _url, _params=None: {
            "results": [{
                "wrapperType": "track",
                "kind": "song",
                "trackId": 55,
                "trackName": "Luna",
                "artistName": "Feid",
                "collectionName": "Ferxxo",
                "trackTimeMillis": 200000,
                "previewUrl": "https://audio-ssl.itunes.apple.com/luna.m4a",
                "artworkUrl100": "https://is1-ssl.mzstatic.com/image/thumb/100x100bb.jpg",
            }]
        }
    )
    it = itunes.ITunes(client=it_client).search("Luna", "Feid")
    assert it and it[0].preview_url == "https://audio-ssl.itunes.apple.com/luna.m4a"


def test_downloader_wait_for_wifi_emits_and_resumes():
    state = {"wifi": False}
    events = []
    dl = downloader.SpotifyDownloader(
        spotify=SimpleNamespace(),
        youtube=SimpleNamespace(),
        on_event=lambda kind, **data: events.append((kind, data)),
        wifi_check=lambda: state["wifi"],
    )

    def flip():
        time.sleep(0.15)
        state["wifi"] = True

    t = threading.Thread(target=flip, daemon=True)
    t.start()
    dl._wait_for_wifi()
    t.join(timeout=2)
    assert any(k == "wifi_wait" and d.get("waiting") is True for k, d in events)
    assert any(k == "wifi_wait" and d.get("waiting") is False for k, d in events)
