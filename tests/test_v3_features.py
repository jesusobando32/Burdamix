"""Tests for v3 features: custom playlist covers, M3U8 export/import, external folders, queue pause/reorder/retry, batch list, incomplete tags."""
import base64
import io
import os
import sys
import threading
import time
from types import SimpleNamespace

from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import collections_store  # noqa: E402
import const  # noqa: E402
import download_manager  # noqa: E402
import downloader  # noqa: E402
import library  # noqa: E402
import profile_backup  # noqa: E402
import share  # noqa: E402
from gui import backend  # noqa: E402


def _make_png_b64(w=120, h=80, color=(40, 140, 210)):
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def test_custom_playlist_cover_set_serve_backup_and_clear(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    dl_dir = tmp_path / "music"
    dl_dir.mkdir(parents=True)
    data_dir.mkdir(parents=True)
    monkeypatch.setattr(const, "data_dir", lambda: str(data_dir))
    monkeypatch.setattr(const, "DOWNLOADS_DIR", str(dl_dir))

    api = backend.Api()
    try:
        created = api.playlist_create("Gym Hits")
        pid = created["id"]

        res = api.playlist_set_cover(pid, _make_png_b64())
        assert res["ok"] is True
        assert "/plcover/" in res["cover_url"]

        col = api.collections_get()
        assert col["playlists"][0]["cover_url"].startswith("http://127.0.0.1:")

        # Backup preserves cover JPEG for cross-device sync
        exported = profile_backup.export_profile(
            api._library, api._collections, api._smart, api._stats, api._lyrics, api._settings, str(dl_dir),
            playlist_covers_dir=api._pl_covers_dir,
        )
        assert "gym hits" in exported.get("playlist_covers", {})

        dst_col = collections_store.Collections(str(tmp_path / "dst_col.json"))
        dst_covers = str(tmp_path / "dst_covers")
        profile_backup.import_profile(
            exported, api._library, dst_col, None, None, None,
            downloads_dir=str(dl_dir), playlist_covers_dir=dst_covers,
        )
        assert dst_col.playlists[0].get("cover")
        assert os.path.isfile(os.path.join(dst_covers, dst_col.playlists[0]["cover"]))

        cleared = api.playlist_clear_cover(pid)
        assert cleared["ok"] is True
        assert not cleared["collections"]["playlists"][0].get("cover_url")
    finally:
        api._media.stop()
        api._library.close()
        api._download_manager.close()


def test_m3u8_relative_export_and_smart_import_matching(tmp_path):
    base = tmp_path / "Burdamix"
    song1 = base / "tracks" / "Feid - Normal.mp3"
    song2 = tmp_path / "External" / "Mora - Tuyo.mp3"
    song1.parent.mkdir(parents=True)
    song2.parent.mkdir(parents=True)
    song1.write_bytes(b"ID3" + b"\x00" * 100)
    song2.write_bytes(b"ID3" + b"\x00" * 100)

    lib_items = [
        {"id": "id1", "path": str(song1), "artist": "Feid", "title": "Normal", "duration": 180, "kind": "track"},
        {"id": "id2", "path": str(song2), "artist": "Mora", "title": "Tuyo", "duration": 200, "kind": "other"},
    ]
    text = share.m3u8([lib_items[0]], base_dir=str(base))
    assert "tracks/Feid - Normal.mp3" in text

    imported_text = (
        "#EXTM3U\n"
        "#EXTINF:180,Feid - Normal\n"
        "tracks/Feid - Normal.mp3\n"
        "#EXTINF:200,Mora - Tuyo\n"
        "D:/OtraPC/Mora - Tuyo.mp3\n"
        "#EXTINF:190,Rauw Alejandro - Saturno\n"
        "C:/Falta/Saturno.mp3\n"
    )
    entries = share.parse_m3u(imported_text)
    ids, missing = share.match_m3u(entries, lib_items, base_dir=str(base))
    assert ids == ["id1", "id2"]
    assert missing == [["Rauw Alejandro", "Saturno"]]


def test_external_folders_tagged_without_exposing_paths_and_protected_from_delete(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    main_dir = tmp_path / "Burdamix"
    ext_dir = tmp_path / "MiUSB"
    (data_dir).mkdir()
    (main_dir).mkdir()
    (ext_dir).mkdir()
    (main_dir / "main.mp3").write_bytes(b"ID3" + b"\x00" * 3000)
    (ext_dir / "ext.mp3").write_bytes(b"ID3" + b"\x00" * 3000)

    monkeypatch.setattr(const, "data_dir", lambda: str(data_dir))
    monkeypatch.setattr(const, "DOWNLOADS_DIR", str(main_dir))

    api = backend.Api()
    try:
        added = api.extra_folder_add(str(ext_dir))
        assert added["ok"] is True
        listing = api.library_list()["tracks"]
        by_src = {t["source_folder"]: t for t in listing}
        assert "Burdamix" in by_src and by_src["Burdamix"]["external"] is False
        assert "MiUSB" in by_src and by_src["MiUSB"]["external"] is True
        assert "path" not in by_src["MiUSB"]

        # External files are protected by library_delete
        del_res = api.library_delete([by_src["MiUSB"]["id"]])
        assert del_res["deleted"] == 0
        assert (ext_dir / "ext.mp3").is_file()

        rem = api.extra_folder_remove(str(ext_dir))
        assert rem["folders"] == []
    finally:
        api._media.stop()
        api._library.close()
        api._download_manager.close()


def test_download_queue_pause_reorder_list_failed_and_batch(tmp_path, monkeypatch):
    dm = download_manager.DownloadManager(str(tmp_path / "dq.db"))
    try:
        tids = dm.enqueue_batch(
            [
                {"key": "k1", "title": "One", "artist": "A"},
                {"key": "k2", "title": "Two", "artist": "B"},
            ],
            str(tmp_path),
        )
        assert dm.reorder_pending([tids[1], tids[0]]) == 2
        dm.pause_all("Manual pause")
        assert dm.is_paused() is True

        events = []
        dl = downloader.SpotifyDownloader(
            spotify=SimpleNamespace(),
            youtube=SimpleNamespace(),
            on_event=lambda k, **d: events.append((k, d)),
            download_manager=dm,
        )
        threading.Thread(target=lambda: (time.sleep(0.15), dm.resume_all()), daemon=True).start()
        dl._wait_if_paused()
        assert any(k == "queue_pause" and d.get("paused") is True for k, d in events)
        assert any(k == "queue_pause" and d.get("paused") is False for k, d in events)

        dm.record_failure(tids[0], "One", RuntimeError("network error"))
        assert len(dm.list_failed()) == 1
    finally:
        dm.close()


def test_preview_text_batch_and_tags_incomplete_library(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    dl_dir = tmp_path / "music"
    data_dir.mkdir()
    dl_dir.mkdir()
    (dl_dir / "incomplete.mp3").write_bytes(b"ID3" + b"\x00" * 3000)

    monkeypatch.setattr(const, "data_dir", lambda: str(data_dir))
    monkeypatch.setattr(const, "DOWNLOADS_DIR", str(dl_dir))

    from apis.song_info import SongInfo
    monkeypatch.setattr(
        backend,
        "search_songs",
        lambda q, _n=1: ([SongInfo(source="deezer", title=q, artist="Demo", album="Alb", duration=180, track_id=f"id_{q}")], []),
    )

    api = backend.Api()
    try:
        api.library_list()
        inc = api.tags_incomplete_library()
        assert any(p.endswith("incomplete.mp3") for p in inc)

        batch = api.preview_text_batch("1. Feid - Normal\n- Mora - Tuyo\n")
        assert batch["kind"] == "batch"
        assert batch["total"] == 2
        assert len(batch["preselect"]) == 2
    finally:
        api._media.stop()
        api._library.close()
        api._download_manager.close()
