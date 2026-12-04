import io
import os
import sys

import pytest
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import library
import library_index
from tagwriter import TagInfo


def _make_file(folder, rel_path, content=b"mp3data"):
    path = os.path.join(str(folder), rel_path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(content)
    return path


def test_library_index_opens_lazily_and_persists_across_restarts(tmp_path, monkeypatch):
    db_path = tmp_path / "datos" / "library.db"
    idx = library_index.LibraryIndex(str(db_path))
    assert not db_path.exists()  # no side effect before first operation

    songs_dir = tmp_path / "music"
    _make_file(songs_dir, "albums/Disco Uno/Mora - Canción Ñandú.mp3")
    _make_file(songs_dir, "tracks/The Weeknd - Blinding Lights.mp3")

    monkeypatch.setattr(
        library.tagwriter,
        "read_tags",
        lambda p: TagInfo(
            path=p,
            title="Canción Ñandú" if "Canción" in p else "Blinding Lights",
            artist="Mora" if "Canción" in p else "The Weeknd",
            album="Disco Uno" if "Canción" in p else "After Hours",
            year="2023",
            track=1,
            duration=190.0,
            has_cover=False,
        ),
    )

    lib1 = library.Library(index_path=str(db_path))
    first = lib1.scan(str(songs_dir))
    assert len(first) == 2
    assert db_path.exists()
    lib1.close()

    # Fresh instance: instant quick_listing without walking filesystem or reading tags
    def fail_if_read(p):
        raise AssertionError("No debería releer etiquetas en quick_listing")

    monkeypatch.setattr(library.tagwriter, "read_tags", fail_if_read)
    lib2 = library.Library(index_path=str(db_path))
    quick = lib2.quick_listing(str(songs_dir))
    assert len(quick) == 2
    assert {t["title"] for t in quick} == {"Canción Ñandú", "Blinding Lights"}

    # Diacritic-insensitive indexed query + pagination
    total, rows = lib2.query(q="Cancion Nandu", offset=0, limit=10)
    assert total == 1 and rows[0]["title"] == "Canción Ñandú"

    # Incremental second scan skips tag reads when files are unchanged
    lib2.scan(str(songs_dir))
    lib2.close()


def test_library_index_detects_modifications_and_deletions(tmp_path, monkeypatch):
    db_path = tmp_path / "library.db"
    songs_dir = tmp_path / "music"
    p1 = _make_file(songs_dir, "tracks/Uno.mp3", b"aaaa")
    p2 = _make_file(songs_dir, "tracks/Dos.mp3", b"bbbb")

    reads = []

    def fake_read(p):
        reads.append(os.path.basename(p))
        return TagInfo(path=p, title=os.path.splitext(os.path.basename(p))[0], artist="Art", duration=120.0)

    monkeypatch.setattr(library.tagwriter, "read_tags", fake_read)
    lib = library.Library(index_path=str(db_path))
    assert len(lib.scan(str(songs_dir))) == 2
    assert len(reads) == 2

    # Unchanged rescan triggers 0 tag reads
    lib.scan(str(songs_dir))
    assert len(reads) == 2

    # Modify p1 -> re-read only p1; delete p2 -> pruned from index
    _make_file(songs_dir, "tracks/Uno.mp3", b"aaaa_modified")
    os.remove(p2)
    remaining = lib.scan(str(songs_dir))
    assert len(remaining) == 1 and remaining[0]["title"] == "Uno"
    assert reads.count("Uno.mp3") == 2 and reads.count("Dos.mp3") == 1
    lib.close()


def test_cover_disk_cache_persists_across_media_server_instances(tmp_path, monkeypatch):
    songs_dir = tmp_path / "music"
    cover_dir = tmp_path / "cache" / "covers"
    path = _make_file(songs_dir, "tracks/Cover.mp3")

    buf = io.BytesIO()
    Image.new("RGB", (600, 600), (40, 200, 90)).save(buf, "JPEG")
    raw_img = buf.getvalue()

    calls = 0

    def read_cov(p):
        nonlocal calls
        calls += 1
        return raw_img

    monkeypatch.setattr(library.tagwriter, "read_tags", lambda p: TagInfo(path=p, title="Cover", artist="Art", duration=10.0, has_cover=True))
    monkeypatch.setattr(library.tagwriter, "read_cover", read_cov)

    lib = library.Library()
    lib.scan(str(songs_dir))
    s1 = library.MediaServer(lib, cover_cache_dir=str(cover_dir))
    jpg1 = s1._small_cover(path)
    assert jpg1 is not None and calls == 1
    assert len(os.listdir(cover_dir)) == 1

    # Fresh MediaServer reads cover from disk cache without invoking tagwriter.read_cover
    s2 = library.MediaServer(lib, cover_cache_dir=str(cover_dir))
    jpg2 = s2._small_cover(path)
    assert jpg2 == jpg1 and calls == 1


def test_quick_listing_preserves_extra_folder_meta_and_survives_primary_promotion(tmp_path, monkeypatch):
    db_path = tmp_path / "library.db"
    priv_dir = tmp_path / "private_music"
    pub_dir = tmp_path / "Music" / "Burdamix"
    extra_dir = tmp_path / "BurdaMusic"
    priv_dir.mkdir(parents=True)
    _make_file(pub_dir, "tracks/PubSong.mp3")
    _make_file(extra_dir, "ExtraSong.mp3")

    monkeypatch.setattr(
        library.tagwriter,
        "read_tags",
        lambda p: TagInfo(path=p, title=os.path.splitext(os.path.basename(p))[0], artist="Art", duration=120.0),
    )

    lib1 = library.Library(index_path=str(db_path))
    scanned = lib1.scan(str(priv_dir), extra_folders=(str(pub_dir), str(extra_dir)))
    assert len(scanned) == 2
    lib1.close()

    # App restarts after storage permission is granted and promotes pub_dir to primary
    lib2 = library.Library(index_path=str(db_path))
    quick = lib2.quick_listing(str(pub_dir), extra_folders=(str(extra_dir),))
    by_title = {t["title"]: t for t in quick}
    assert set(by_title) == {"PubSong", "ExtraSong"}
    assert by_title["PubSong"]["external"] is False and by_title["PubSong"]["source_folder"] == "Burdamix"
    assert by_title["ExtraSong"]["external"] is True and by_title["ExtraSong"]["source_folder"] == "BurdaMusic"
    lib2.close()


def test_scan_preserves_cached_extra_folder_on_permission_error_while_pruning_deleted_and_removed(tmp_path, monkeypatch):
    db_path = tmp_path / "library.db"
    main_dir = tmp_path / "Music" / "Burdamix"
    extra_dir = tmp_path / "BurdaMusic"
    _make_file(main_dir, "tracks/Keep.mp3")
    gone_file = _make_file(main_dir, "tracks/Gone.mp3")
    _make_file(extra_dir, "ExtOne.mp3")
    _make_file(extra_dir, "ExtTwo.mp3")

    monkeypatch.setattr(
        library.tagwriter,
        "read_tags",
        lambda p: TagInfo(path=p, title=os.path.splitext(os.path.basename(p))[0], artist="Art", duration=90.0),
    )

    lib = library.Library(index_path=str(db_path))
    first = lib.scan(str(main_dir), extra_folders=(str(extra_dir),))
    assert len(first) == 4

    os.remove(gone_file)
    real_scandir = library.os.scandir

    def fake_scandir(path):
        if os.path.normcase(os.path.abspath(path)) == os.path.normcase(os.path.abspath(str(extra_dir))):
            raise PermissionError("Permission denied")
        return real_scandir(path)

    monkeypatch.setattr(library.os, "scandir", fake_scandir)
    after_perm_hiccup = lib.scan(str(main_dir), extra_folders=(str(extra_dir),))
    assert {t["title"] for t in after_perm_hiccup} == {"Keep", "ExtOne", "ExtTwo"}

    # Removing extra_dir from extra_folders prunes its songs cleanly
    after_removed = lib.scan(str(main_dir), extra_folders=())
    assert {t["title"] for t in after_removed} == {"Keep"}
    lib.close()


def test_extra_folder_add_reports_needs_storage_permission_when_unreadable(tmp_path, monkeypatch):
    from gui import backend

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    api = backend.Api()
    target = tmp_path / "BlockedFolder"
    target.mkdir()

    real_listdir = os.listdir

    def fake_listdir(p):
        if os.path.normcase(os.path.abspath(str(p))) == os.path.normcase(os.path.abspath(str(target))):
            raise PermissionError("EACCES")
        return real_listdir(p)

    monkeypatch.setattr(backend.os, "listdir", fake_listdir)
    res = api.extra_folder_add(str(target))
    assert res["ok"] is False and res.get("needs_storage_permission") is True

