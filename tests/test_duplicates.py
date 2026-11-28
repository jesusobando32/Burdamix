"""Tests for duplicate song detection and trash-safe resolution preserving collections."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import collections_store  # noqa: E402
import duplicates  # noqa: E402


def _make_audio(path, size_bytes: int):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(b"ID3" + b"\x00" * size_bytes)
    return path


def test_find_duplicates_ranks_complete_album_copy_first_and_separates_remixes(tmp_path):
    p_album = _make_audio(str(tmp_path / "albums" / "Un Verano" / "01 - Moscow Mule.mp3"), 512000)
    p_track = _make_audio(str(tmp_path / "tracks" / "Bad Bunny - Moscow Mule.mp3"), 128000)
    p_remix = _make_audio(str(tmp_path / "tracks" / "Bad Bunny - Moscow Mule (Live).mp3"), 256000)

    tracks = [
        {"id": "dup_track", "path": p_track, "artist": "Bad Bunny", "title": "Moscow Mule", "album": "", "duration": 245, "complete": False, "cover": False, "kind": "track", "added": 10},
        {"id": "keep_album", "path": p_album, "artist": "Bad Bunny", "title": "Moscow Mule", "album": "Un Verano", "duration": 246, "complete": True, "cover": True, "kind": "album", "added": 20},
        # Different song title or very different duration should NOT be grouped together
        {"id": "remix_track", "path": p_remix, "artist": "Bad Bunny", "title": "Moscow Mule", "album": "", "duration": 340, "complete": True, "cover": True, "kind": "track", "added": 30},
    ]
    paths = {t["id"]: t["path"] for t in tracks}

    res = duplicates.find_duplicates(tracks, lambda tid: paths.get(tid))
    assert res["ok"] is True
    assert len(res["groups"]) == 1
    items = res["groups"][0]["items"]
    assert [it["id"] for it in items] == ["keep_album", "dup_track"]
    assert items[0]["keep"] is True
    assert items[1]["keep"] is False
    assert res["total_extra"] == 1
    assert res["reclaim_bytes"] > 100000


def test_resolve_duplicates_moves_extra_to_trash_and_preserves_likes_and_playlists(tmp_path):
    p_keep = _make_audio(str(tmp_path / "albums" / "A" / "song.mp3"), 4096)
    p_drop = _make_audio(str(tmp_path / "tracks" / "song.mp3"), 4096)
    paths = {"keep": p_keep, "drop": p_drop}

    col = collections_store.Collections(str(tmp_path / "col.json"))
    col.like(p_drop)
    pl_id = col.playlist_create("Favoritas", [p_drop])

    trashed = []
    forgotten = []

    def fake_trash(p):
        trashed.append(p)
        os.remove(p)

    res = duplicates.resolve_duplicates(
        [{"keep": "keep", "remove": ["drop"]}],
        lambda tid: paths.get(tid),
        col,
        fake_trash,
        on_removed=forgotten.append,
    )

    assert res["ok"] is True
    assert res["removed"] == 1
    assert res["failed"] == 0
    assert trashed == [p_drop]
    assert forgotten == [p_drop]
    assert not os.path.exists(p_drop) and os.path.exists(p_keep)
    assert collections_store.key(p_keep) in col.liked
    assert collections_store.key(p_keep) in col._playlist(pl_id)["paths"]
