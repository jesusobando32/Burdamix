"""Tests for non-destructive Wi-Fi LAN sync between desktop and Android."""
import os
import sys
import urllib.error
import urllib.request

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import collections_store  # noqa: E402
import lan_sync  # noqa: E402
import lyrics  # noqa: E402
import smart_playlists  # noqa: E402
import stats_store  # noqa: E402


class _TestLibrary:
    def __init__(self, root):
        self.root = root
        self._items = []
        self._by_id = {}
        self.scan_calls = 0

    def scan(self, root=None):
        self.scan_calls += 1
        base = root or self.root
        items = []
        by_id = {}
        for dirpath, _dirs, files in os.walk(base):
            for fn in sorted(files):
                if fn.endswith(".mp3"):
                    full = os.path.join(dirpath, fn)
                    rel = os.path.relpath(full, base).replace("\\", "/")
                    tid = rel
                    stem = os.path.splitext(fn)[0]
                    artist, _, title = stem.partition(" - ")
                    row = {
                        "id": tid,
                        "path": full,
                        "artist": artist or "Unknown",
                        "title": title or stem,
                        "album": "Album",
                    }
                    items.append(row)
                    by_id[tid] = row
        self._items = items
        self._by_id = by_id
        return list(items)

    def listing(self):
        return list(self._items)

    def path_of(self, track_id):
        row = self._by_id.get(track_id)
        return row["path"] if row else None


def _write_song(root, rel, payload=b"ID3" + b"\x11" * 3000):
    full = os.path.join(root, *rel.split("/"))
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "wb") as f:
        f.write(payload)
    return full


def test_parse_sync_qr_valid_and_rejects_malformed():
    qr = "burdamix-sync://1?url=http%3A%2F%2F192.168.1.50%3A54321&token=tok123&name=PC"
    url, token = lan_sync.parse_sync_qr(qr)
    assert url == "http://192.168.1.50:54321"
    assert token == "tok123"

    for bad in [
        "",
        "https://example.com/?url=http://a&token=b",
        "burdamix-sync://1?url=javascript%3Aalert(1)&token=b",
        "burdamix-sync://1?url=http%3A%2F%2F127.0.0.1%3A9999",
    ]:
        with pytest.raises(ValueError):
            lan_sync.parse_sync_qr(bad)


def test_sync_bidirectional_full_deduplicates_and_merges_without_overwriting(tmp_path):
    root_a = str(tmp_path / "peer_a_music")
    root_b = str(tmp_path / "peer_b_music")

    a_only = _write_song(root_a, "tracks/Feid - Normal.mp3", b"ID3-A" + b"\x22" * 2400)
    a_shared = _write_song(root_a, "albums/Feliz/Mora - Tuyo.mp3", b"ID3-SHARED-A" + b"\x33" * 2400)
    b_only = _write_song(root_b, "tracks/Rauw - Desesperados.mp3", b"ID3-B" + b"\x44" * 2400)
    b_shared = _write_song(root_b, "misc/Mora - Tuyo.mp3", b"ID3-SHARED-B" + b"\x55" * 2400)

    lib_a = _TestLibrary(root_a)
    lib_a.scan()
    col_a = collections_store.Collections(str(tmp_path / "a_col.json"))
    col_a.like(a_only)
    col_a.playlist_create("Gym A", [a_only, a_shared])
    smart_a = smart_playlists.SmartStore(str(tmp_path / "a_smart.json"))
    stats_a = stats_store.Stats(str(tmp_path / "a_stats.jsonl"))
    stats_a.record("Feid", "Normal", "Feliz", 95.0, ts=1700000100.0)
    lyr_a = lyrics.Lyrics(str(tmp_path / "a_lyrics.json"))
    lyr_a.set_manual("Feid", "Normal", "[00:01.00]Normal")

    lib_b = _TestLibrary(root_b)
    lib_b.scan()
    col_b = collections_store.Collections(str(tmp_path / "b_col.json"))
    col_b.like(b_only)
    col_b.playlist_create("Night B", [b_only, b_shared])
    smart_b = smart_playlists.SmartStore(str(tmp_path / "b_smart.json"))
    stats_b = stats_store.Stats(str(tmp_path / "b_stats.jsonl"))
    stats_b.record("Rauw", "Desesperados", "Saturno", 110.0, ts=1700000200.0)
    lyr_b = lyrics.Lyrics(str(tmp_path / "b_lyrics.json"))
    lyr_b.set_manual("Rauw", "Desesperados", "[00:02.00]Desesperados")

    srv = lan_sync.SyncServer(
        library=lib_a,
        collections=col_a,
        smart_store=smart_a,
        stats=stats_a,
        lyrics=lyr_a,
        settings_getter=lambda: {"workers": 2, "client_secret": "SECRET"},
        downloads_dir_getter=lambda: root_a,
        on_tracks_changed=lambda: lib_a.scan(),
        host_ip="127.0.0.1",
    )
    info = srv.start()
    try:
        assert info["qr_uri"].startswith("data:image/svg+xml;base64,")
        res = lan_sync.sync_with_peer(
            info["code"],
            "full",
            lib_b,
            col_b,
            smart_b,
            stats_b,
            lyr_b,
            {"workers": 3},
            root_b,
        )
        assert res["ok"] is True
        assert res["downloaded"] == 1
        assert res["uploaded"] == 1
        assert res["skipped"] >= 1

        # Existing shared file on B was kept intact (not overwritten, not duplicated into albums/Feliz/)
        with open(b_shared, "rb") as f:
            assert f.read().startswith(b"ID3-SHARED-B")
        assert not os.path.exists(os.path.join(root_b, "albums", "Feliz", "Mora - Tuyo.mp3"))

        # Missing track arrived on each side
        assert os.path.isfile(os.path.join(root_b, "tracks", "Feid - Normal.mp3"))
        assert os.path.isfile(os.path.join(root_a, "tracks", "Rauw - Desesperados.mp3"))

        # Playlists & likes merged bidirectionally
        names_a = {p["name"] for p in col_a.playlists}
        names_b = {p["name"] for p in col_b.playlists}
        assert {"Gym A", "Night B"} <= names_a
        assert {"Gym A", "Night B"} <= names_b
        assert collections_store.key(os.path.join(root_b, "tracks", "Feid - Normal.mp3")) in col_b.liked
        assert collections_store.key(os.path.join(root_a, "tracks", "Rauw - Desesperados.mp3")) in col_a.liked
    finally:
        srv.stop()


def test_sync_profile_only_mode_transfers_no_audio_files(tmp_path):
    root_a = str(tmp_path / "pa")
    root_b = str(tmp_path / "pb")
    a_song = _write_song(root_a, "Feid - Classy.mp3")
    _write_song(root_b, "Quevedo - Columbia.mp3")

    lib_a = _TestLibrary(root_a)
    lib_a.scan()
    col_a = collections_store.Collections(str(tmp_path / "pa_col.json"))
    col_a.like(a_song)

    lib_b = _TestLibrary(root_b)
    lib_b.scan()
    col_b = collections_store.Collections(str(tmp_path / "pb_col.json"))

    srv = lan_sync.SyncServer(
        library=lib_a,
        collections=col_a,
        smart_store=smart_playlists.SmartStore(str(tmp_path / "pa_s.json")),
        stats=stats_store.Stats(str(tmp_path / "pa_st.jsonl")),
        lyrics=lyrics.Lyrics(str(tmp_path / "pa_l.json")),
        settings_getter=lambda: {},
        downloads_dir_getter=lambda: root_a,
        host_ip="127.0.0.1",
    )
    info = srv.start()
    try:
        res = lan_sync.sync_with_peer(
            info["code"],
            "profile",
            lib_b,
            col_b,
            smart_playlists.SmartStore(str(tmp_path / "pb_s.json")),
            stats_store.Stats(str(tmp_path / "pb_st.jsonl")),
            lyrics.Lyrics(str(tmp_path / "pb_l.json")),
            {},
            root_b,
        )
        assert res["downloaded"] == 0
        assert res["uploaded"] == 0
        assert not os.path.exists(os.path.join(root_b, "Feid - Classy.mp3"))
    finally:
        srv.stop()


def test_sync_server_rejects_bad_token_and_path_traversal(tmp_path):
    root_a = str(tmp_path / "sec_a")
    os.makedirs(root_a, exist_ok=True)
    lib_a = _TestLibrary(root_a)
    srv = lan_sync.SyncServer(
        library=lib_a,
        collections=collections_store.Collections(str(tmp_path / "sec_c.json")),
        smart_store=smart_playlists.SmartStore(str(tmp_path / "sec_s.json")),
        stats=stats_store.Stats(str(tmp_path / "sec_st.jsonl")),
        lyrics=lyrics.Lyrics(str(tmp_path / "sec_l.json")),
        settings_getter=lambda: {},
        downloads_dir_getter=lambda: root_a,
        host_ip="127.0.0.1",
    )
    info = srv.start()
    try:
        req = urllib.request.Request(f"{info['url']}/sync/manifest", headers={"X-Burdamix-Token": "wrong"})
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(req, timeout=5)
        assert exc.value.code in (401, 403)

        _u, token = lan_sync.parse_sync_qr(info["code"])
        bad_req = urllib.request.Request(
            f"{info['url']}/sync/upload",
            data=b"evil",
            method="POST",
            headers={
                "X-Burdamix-Token": token,
                "X-Relpath": "../escaped.mp3",
                "Content-Length": "4",
            },
        )
        with pytest.raises(urllib.error.HTTPError) as exc2:
            urllib.request.urlopen(bad_req, timeout=5)
        assert exc2.value.code == 400
        assert not os.path.exists(str(tmp_path / "escaped.mp3"))
    finally:
        srv.stop()
