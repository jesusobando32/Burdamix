import os
import sys
import threading

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import downloader
from downloader import SpotifyDownloader
from exceptions import YoutubeBlocked


class _Track:
    def __init__(self, n):
        self.n = n
        self.resource_id = f"sp_{n}"

    def get_title(self):
        return f"Song {self.n}"

    def get_artist(self):
        return f"Artist {self.n}"

    def get_filename(self, style=None):
        return f"Artist {self.n} - Song {self.n}"

    def get_metadata(self):
        return {
            "title": self.get_title(),
            "artist": [self.get_artist()],
            "album": "Album",
            "duration_ms": 180000,
        }


def test_pipeline_overlaps_next_download_while_previous_track_is_converting(tmp_path, monkeypatch):
    """With workers=1, once track 0 finishes downloading and enters FFmpeg conversion,
    track 1 immediately starts and finishes downloading in parallel."""
    conv0_entered = threading.Event()
    dl1_done = threading.Event()
    conv0_release = threading.Event()

    class _YT:
        def search(self, title, artist, duration_s, max_length, min_views, asked=""):
            idx = title.split()[-1]
            return [f"https://yt/{idx}"]

        def download(self, link, quality):
            if link.endswith("/0"):
                return str(tmp_path / "tmp0.webm"), 128
            dl1_done.set()
            return str(tmp_path / "tmp1.webm"), 128

    def fake_resave(src, meta, dst, kbps, tag=True):
        if meta["title"] == "Song 0":
            conv0_entered.set()
            # Track 1 MUST finish downloading before track 0 conversion exits
            assert dl1_done.wait(timeout=3.0), "next download waited for FFmpeg conversion"
            conv0_release.set()
        else:
            conv0_release.wait(timeout=3.0)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(dst, "wb") as f:
            f.write(b"MP3")

    monkeypatch.setattr(downloader, "resave_audio_clip_with_metadata", fake_resave)
    d = SpotifyDownloader(None, _YT(), workers=1)
    skipped = d.download_tracks(str(tmp_path / "out") + os.sep, [_Track(0), _Track(1)])

    assert skipped == []
    assert conv0_entered.is_set() and dl1_done.is_set() and conv0_release.is_set()
    assert (tmp_path / "out" / "Artist 0 - Song 0.mp3").is_file()
    assert (tmp_path / "out" / "Artist 1 - Song 1.mp3").is_file()


@pytest.mark.parametrize("workers,expected_window", [(1, 3), (2, 6), (5, 15)])
def test_pipeline_search_window_scales_with_workers_3x(tmp_path, monkeypatch, workers, expected_window):
    """Search runs ahead up to 3 * workers tracks, without searching the whole playlist upfront."""
    total = 24
    dl0_entered = threading.Event()
    dl_release = threading.Event()
    search_lock = threading.Lock()
    searched = []

    class _YT:
        def search(self, title, artist, duration_s, max_length, min_views, asked=""):
            with search_lock:
                searched.append(title)
            return [f"https://yt/{title.split()[-1]}"]

        def download(self, link, quality):
            dl0_entered.set()
            dl_release.wait(timeout=5.0)
            return str(tmp_path / f"tmp_{link.split('/')[-1]}.webm"), 128

    def fake_resave(src, meta, dst, kbps, tag=True):
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(dst, "wb") as f:
            f.write(b"MP3")

    monkeypatch.setattr(downloader, "resave_audio_clip_with_metadata", fake_resave)
    d = SpotifyDownloader(None, _YT(), workers=workers)

    result_box = []
    th = threading.Thread(
        target=lambda: result_box.append(
            d.download_tracks(str(tmp_path / "out") + os.sep, [_Track(i) for i in range(total)])
        )
    )
    th.start()
    assert dl0_entered.wait(timeout=3.0)
    # Give search workers time to fill the lookahead window while downloads are blocked
    threading.Event().wait(0.2)
    with search_lock:
        ahead_count = len(searched)
    # Search window must stay bounded around 3 * workers (+ at most in-flight download slots) and well below total=24
    assert 1 <= ahead_count <= expected_window + workers
    assert ahead_count >= min(total, expected_window)

    dl_release.set()
    th.join(timeout=10.0)
    assert not th.is_alive()
    assert result_box == [[]]
    with search_lock:
        assert len(searched) == total


def test_pipeline_skips_already_downloaded_without_blocking_window(tmp_path, monkeypatch):
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    (_Track(0).get_filename())
    (out_dir / f"{_Track(0).get_filename()}.mp3").write_bytes(b"EXISTS")

    searched = []
    downloaded = []
    events = []

    class _YT:
        def search(self, title, artist, duration_s, max_length, min_views, asked=""):
            searched.append(title)
            return ["https://yt/1"]

        def download(self, link, quality):
            downloaded.append(link)
            return str(tmp_path / "tmp1.webm"), 128

    def fake_resave(src, meta, dst, kbps, tag=True):
        with open(dst, "wb") as f:
            f.write(b"MP3")

    monkeypatch.setattr(downloader, "resave_audio_clip_with_metadata", fake_resave)
    d = SpotifyDownloader(None, _YT(), workers=1, on_event=lambda kind, **data: events.append((kind, data)))
    skipped = d.download_tracks(str(out_dir) + os.sep, [_Track(0), _Track(1)])

    assert skipped == []
    assert searched == ["Song 1"]
    assert downloaded == ["https://yt/1"]
    assert any(k == "done" and data.get("existed") is True for k, data in events)
    assert any(k == "done" and data.get("existed") is False for k, data in events)


def test_pipeline_stops_search_and_downloads_on_block_streak(tmp_path, monkeypatch):
    searched = []

    class _YT:
        def search(self, title, artist, duration_s, max_length, min_views, asked=""):
            searched.append(title)
            return [f"https://yt/{title.split()[-1]}"]

        def download(self, link, quality):
            raise YoutubeBlocked("429 bot check")

    monkeypatch.setattr(downloader, "RETRY_PASS_DELAY_SECONDS", 0)
    d = SpotifyDownloader(None, _YT(), workers=1)
    skipped = d.download_tracks(str(tmp_path / "out") + os.sep, [_Track(i) for i in range(25)])

    assert d.blocked is True
    assert len(skipped) == 5
    # Once blocked at 5, remaining songs are not searched all the way to 25
    assert len(searched) < 12


def test_pipeline_android_caps_conversion_to_single_ffmpeg_worker(tmp_path, monkeypatch):
    monkeypatch.setenv("BURDAMIX_PLATFORM", "android")
    conv_lock = threading.Lock()
    conv_now = [0]
    conv_peak = [0]

    class _YT:
        def search(self, title, artist, duration_s, max_length, min_views, asked=""):
            return [f"https://yt/{title.split()[-1]}"]

        def download(self, link, quality):
            return str(tmp_path / f"tmp_{link.split('/')[-1]}.webm"), 128

    def fake_resave(src, meta, dst, kbps, tag=True):
        with conv_lock:
            conv_now[0] += 1
            conv_peak[0] = max(conv_peak[0], conv_now[0])
        threading.Event().wait(0.05)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(dst, "wb") as f:
            f.write(b"MP3")
        with conv_lock:
            conv_now[0] -= 1

    monkeypatch.setattr(downloader, "resave_audio_clip_with_metadata", fake_resave)
    d = SpotifyDownloader(None, _YT(), workers=3)
    skipped = d.download_tracks(str(tmp_path / "out") + os.sep, [_Track(i) for i in range(6)])

    assert skipped == []
    assert conv_peak[0] == 1
