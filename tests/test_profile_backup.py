"""Tests for portable profile export and cross-device migration (Windows <-> Android)."""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import collections_store  # noqa: E402
import lyrics  # noqa: E402
import profile_backup  # noqa: E402
import smart_playlists  # noqa: E402
import stats_store  # noqa: E402


class _FakeLibrary:
    def __init__(self, items):
        self._items = items

    def listing(self):
        return list(self._items)


def _song(root, rel, artist="Feid", title="Normal", album="Feliz"):
    full = os.path.join(root, *rel.split("/"))
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "wb") as f:
        f.write(b"ID3" + b"\x00" * 64)
    return {"id": os.path.basename(full), "path": full, "artist": artist, "title": title, "album": album}


def test_export_excludes_secrets_and_machine_paths_and_imports_across_different_roots(tmp_path):
    win_root = str(tmp_path / "win_music")
    and_root = str(tmp_path / "android_music")

    t1 = _song(win_root, "albums/Feliz/01 - Normal.mp3", "Feid", "Normal", "Feliz")
    t2 = _song(win_root, "tracks/Mora - Tuyo.mp3", "Mora", "Tuyo", "")
    t3 = _song(win_root, "liked/Rauw - Todo De Ti.mp3", "Rauw Alejandro", "Todo De Ti", "Vice Versa")

    col_src = collections_store.Collections(str(tmp_path / "src_col.json"))
    col_src.like(t1["path"])
    col_src.unlike(t3["path"], remember=True)
    pid = col_src.playlist_create("Gym", [t1["path"], t2["path"]])
    assert pid

    smart_src = smart_playlists.SmartStore(str(tmp_path / "src_smart.json"))
    smart_src.save({
        "name": "Mora Club",
        "match": "all",
        "rules": [{"field": "artist", "op": "contains", "value": "Mora"}],
        "sort": "recent",
        "limit": 25,
    })

    stats_src = stats_store.Stats(str(tmp_path / "src_stats.jsonl"))
    stats_src.record("Feid", "Normal", "Feliz", 120.0, ts=1700000000.0)

    lyr_src = lyrics.Lyrics(str(tmp_path / "src_lyrics.json"))
    lyr_src.set_manual("Feid", "Normal", "[00:05.00]Normal")

    settings_src = {
        "workers": 3,
        "skip_interludes": True,
        "name_style": "both",
        "auto_lyrics": True,
        "normalize_volume": False,
        "haptics": False,
        "downloads_dir": win_root,
        "client_secret": "TOP_SECRET",
    }

    exported = profile_backup.export_profile(
        _FakeLibrary([t1, t2, t3]),
        col_src,
        smart_src,
        stats_src,
        lyr_src,
        settings_src,
        downloads_dir=win_root,
    )
    dumped = json.dumps(exported, ensure_ascii=False)
    assert "TOP_SECRET" not in dumped
    assert "win_music" not in dumped
    assert exported["schema"] == profile_backup.SCHEMA_VERSION
    assert set(exported["settings"].keys()) <= set(profile_backup.PORTABLE_SETTINGS)

    # Simulate target Android device with completely different root + subfolder layout for t2
    a1 = _song(and_root, "albums/Feliz/01 - Normal.mp3", "Feid", "Normal", "Feliz")
    a2 = _song(and_root, "misc/Mora - Tuyo.mp3", "Mora", "Tuyo", "")
    a3 = _song(and_root, "tracks/Todo De Ti.mp3", "Rauw Alejandro", "Todo De Ti", "Vice Versa")

    col_dst = collections_store.Collections(str(tmp_path / "dst_col.json"))
    smart_dst = smart_playlists.SmartStore(str(tmp_path / "dst_smart.json"))
    stats_dst = stats_store.Stats(str(tmp_path / "dst_stats.jsonl"))
    lyr_dst = lyrics.Lyrics(str(tmp_path / "dst_lyrics.json"))
    # Pre-seed an existing non-manual lyrics entry that should be upgraded by incoming manual lyrics,
    # while an existing manual entry for another key must NOT be overwritten by auto lyrics.
    lyr_dst._save({
        "feid|normal": {"versions": [{"synced": [], "plain": "auto"}], "manual": False, "at": 1},
        "mora|tuyo": {"synced": [[1.0, "Manual Mia"]], "plain": "Manual Mia", "manual": True, "at": 1},
    })
    exported["lyrics"]["mora|tuyo"] = {"versions": [{"synced": [], "plain": "Auto"}], "manual": False, "at": 2}

    applied_settings = {}
    summary = profile_backup.import_profile(
        exported,
        _FakeLibrary([a1, a2, a3]),
        col_dst,
        smart_dst,
        stats_dst,
        lyr_dst,
        downloads_dir=and_root,
        apply_settings_fn=applied_settings.update,
    )

    assert summary["ok"] is True
    assert summary["likes_added"] == 1
    assert summary["playlists_merged"] == 1
    assert summary["smart_added"] == 1
    assert summary["stats_added"] == 1
    assert summary["lyrics_added"] == 1
    assert summary["unmatched"] == 0

    assert collections_store.key(a1["path"]) in col_dst.liked
    assert collections_store.key(a3["path"]) in col_dst.unliked
    assert len(col_dst.playlists) == 1
    assert col_dst.playlists[0]["name"] == "Gym"
    assert set(col_dst.playlists[0]["paths"]) == {collections_store.key(a1["path"]), collections_store.key(a2["path"])}
    assert any(s["name"] == "Mora Club" for s in smart_dst.all())
    assert len(stats_dst._events()) == 1
    assert lyr_dst.get("Mora", "Tuyo", "", 180)["synced"] == [[1.0, "Manual Mia"]]
    assert lyr_dst.get("Feid", "Normal", "", 180)["manual"] is True
    assert applied_settings["auto_lyrics"] is True
    assert applied_settings["haptics"] is False

    # Re-importing the exact same backup must deduplicate smart playlists and stats events
    again = profile_backup.import_profile(
        exported,
        _FakeLibrary([a1, a2, a3]),
        col_dst,
        smart_dst,
        stats_dst,
        lyr_dst,
        downloads_dir=and_root,
    )
    assert again["smart_added"] == 0
    assert again["stats_added"] == 0
    assert len(stats_dst._events()) == 1


def test_import_rejects_invalid_schema(tmp_path):
    with pytest.raises(ValueError):
        profile_backup.import_profile(
            {"schema": 999},
            _FakeLibrary([]),
            collections_store.Collections(str(tmp_path / "c.json")),
            None,
            None,
            None,
        )
