import json
import os
import sys
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import const
import download_diagnostics
import download_errors
import download_manager
import tempdirs
from exceptions import (
    YoutubeBlocked,
    YoutubeNetworkError,
    YoutubeTransientError,
    YoutubeVideoUnavailable,
)


@pytest.mark.parametrize(
    "sample,expected_category",
    [
        (YoutubeNetworkError("Connection aborted / offline"), "no_connection"),
        (RuntimeError("HTTPSConnectionPool: Read timed out."), "timeout"),
        (RuntimeError("Failed to resolve 'www.youtube.com': getaddrinfo failed"), "dns"),
        (YoutubeTransientError("HTTP Error 403: Forbidden"), "http_403"),
        (RuntimeError("HTTP Error 429: Too Many Requests (Retry-After: 45)"), "http_429"),
        (YoutubeBlocked("Sign in to confirm you're not a bot"), "verification_required"),
        (YoutubeVideoUnavailable("Video unavailable in your country"), "unavailable"),
        (RuntimeError("Sign in to confirm your age (age-restricted)"), "access_restricted"),
        (RuntimeError("No module named 'yt_dlp_ejs'"), "missing_dependency"),
        (RuntimeError("Unable to extract nsig player response"), "extractor_incompatible"),
        (RuntimeError("corrupt cache jsondecodeerror while reading"), "corrupt_cache"),
        (RuntimeError("No supported JavaScript runtime / challenge solving failed"), "js_runtime_error"),
        (RuntimeError("ffmpeg salió con 1: encoder error"), "ffmpeg_error"),
        (OSError(28, "No space left on device"), "insufficient_storage"),
        (RuntimeError("IncompleteRead during stream download"), "corrupt_file"),
        (RuntimeError("Completely novel mystery failure XYZ"), "unknown"),
    ],
)
def test_all_16_error_categories_are_classified_cleanly(sample, expected_category):
    policy = download_errors.classify_error(sample)
    assert policy.category == expected_category
    assert isinstance(policy.user_message, str) and policy.user_message
    assert isinstance(policy.recovery_action, str) and policy.recovery_action


def test_all_16_categories_exist_in_policy_table():
    assert len(download_errors.ERROR_POLICIES) == 16
    assert download_errors.extract_retry_after("HTTP 429 Retry-After: 45") == 45
    assert download_errors.extract_retry_after("no header") is None


def test_download_manager_persistence_dedup_cache_and_circuit_breaker(tmp_path):
    db = tmp_path / "datos" / "downloads_queue.db"
    mgr = download_manager.DownloadManager(str(db))
    assert not db.exists()  # lazy until used

    out = str(tmp_path / "dl" / "albums" / "Test")
    items = [
        {"key": "k1", "title": "Song 1", "artist": "Artist A"},
        {"key": "k2", "title": "Song 2", "artist": "Artist B"},
        {"key": "k1", "title": "Song 1", "artist": "Artist A"},  # duplicate
    ]
    tids = mgr.enqueue_batch(items, out)
    assert len(set(tids)) == 2
    assert mgr.status_summary()["pending"] == 2

    # Simulate crash while downloading k1 -> recovery resets to pending on reopen
    mgr.update_stage(tids[0], "downloading")
    mgr.close()

    mgr2 = download_manager.DownloadManager(str(db))
    summary = mgr2.status_summary()
    assert summary["pending"] == 2 and summary["active"] == 0

    # Search cache TTL
    mgr2.put_cached_links("Song 1", ["Artist A"], 200, ["https://youtube.com/watch?v=abc"])
    assert mgr2.get_cached_links("Song 1", ["Artist A"], 200) == ["https://youtube.com/watch?v=abc"]

    # Backoff & Retry-After cap
    assert 2.0 <= mgr2.backoff_delay(0) <= 2.5
    assert mgr2.backoff_delay(0, retry_after=999) == mgr2.BACKOFF_CAP

    # Circuit breaker opens on verification_required and keeps tasks paused cleanly
    fail = mgr2.record_failure(tids[0], "Song 1", YoutubeBlocked("Sign in to confirm you're not a bot"))
    assert fail["category"] == "verification_required"
    assert fail["circuit_open"] is True
    assert mgr2.is_paused() is True

    mgr2.reset_circuit()
    assert mgr2.is_circuit_open() is False and mgr2.is_paused() is False
    assert mgr2.retry_failed() >= 1
    mgr2.close()


def test_repair_and_clear_cache_preserve_100_percent_of_user_data(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    cache_dir = tmp_path / "cache"
    dl_dir = tmp_path / "Musica" / "Burdamix"
    tmp_run = tmp_path / "temp_root"
    (dl_dir / "tracks").mkdir(parents=True)
    data_dir.mkdir(parents=True)
    (tmp_run / "run123").mkdir(parents=True)

    monkeypatch.setattr(const, "data_dir", lambda: str(data_dir))
    monkeypatch.setenv("BURDAMIX_CACHE_DIR", str(cache_dir))
    monkeypatch.setattr(tempdirs, "ROOT", str(tmp_run))

    # Populate precious user files + playlists + likes + stats + settings + EQ + lyrics
    song_file = dl_dir / "tracks" / "Artist - Song.mp3"
    song_file.write_bytes(b"PRECIOUS_USER_MP3_BYTES")
    user_files = {
        "collections.json": json.dumps({"liked": ["Artist - Song.mp3"], "playlists": [{"id": "p1", "name": "Gym", "paths": ["x"]}]}),
        "plays.jsonl": json.dumps({"artist": "Artist", "title": "Song", "seconds": 180}) + "\n",
        "settings.json": json.dumps({"workers": 3, "name_style": "title_artist"}),
        "player.json": json.dumps({"volume": 0.72, "eq": {"on": True, "bands": [4, 2, 0, 0, 0, 0, 0, 0, 2, 3]}}),
        "lyrics.json": json.dumps({"artist|song": {"plain": "la la la"}}),
    }
    for fname, content in user_files.items():
        (data_dir / fname).write_text(content, encoding="utf-8")

    # Populate disposable yt-dlp cache and temp junk
    ycache = download_manager.ytdlp_cache_dir()
    (tmp_path / "cache" / "ytdlp-cache" / "sig.bin").write_bytes(b"Z" * 4096)
    (tmp_run / "run123" / "stale.webm").write_bytes(b"T" * 2048)

    mgr = download_manager.DownloadManager(str(data_dir / "downloads_queue.db"))
    mgr.enqueue_batch([{"key": "q1", "title": "Queued", "artist": "Art"}], str(dl_dir))

    rep_before = download_diagnostics.diagnose(str(dl_dir), manager=mgr, busy=False)
    assert rep_before["ok"] and rep_before["cache"]["ytdlp_cache_kb"] >= 3.9

    repaired = download_diagnostics.repair(str(dl_dir), manager=mgr)
    assert repaired["ok"] is True
    assert not os.path.exists(os.path.join(ycache, "sig.bin"))

    # Verify 100% of user data + pending queue survived untouched
    assert song_file.read_bytes() == b"PRECIOUS_USER_MP3_BYTES"
    for fname, content in user_files.items():
        assert (data_dir / fname).read_text(encoding="utf-8") == content
    assert mgr.status_summary()["pending"] == 1
    mgr.close()
