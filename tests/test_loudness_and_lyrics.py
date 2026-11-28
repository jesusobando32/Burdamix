"""Tests for optional EBU R128 loudness measurement/caching, default settings, and auto-lyrics hook."""
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import library  # noqa: E402
import library_index  # noqa: E402
import loudness  # noqa: E402
from gui import backend  # noqa: E402


def test_measure_gain_db_parses_ffmpeg_ebur128_and_clamps(tmp_path, monkeypatch):
    audio = tmp_path / "song.mp3"
    audio.write_bytes(b"NOT_REAL_MP3" * 20)

    monkeypatch.setattr(loudness, "read_gain_db", lambda p: None)
    monkeypatch.setattr(loudness.utils, "ffmpeg_command", lambda: "ffmpeg")

    def fake_run(*args, **kwargs):
        return subprocess.CompletedProcess(
            args[0],
            0,
            stdout="",
            stderr="[Parsed_ebur128_0 @ 0x1] Summary:\n  Integrated loudness:\n    I:         -10.5 LUFS\n",
        )

    monkeypatch.setattr(loudness.subprocess, "run", fake_run)
    # Target is -14.0 LUFS; -14.0 - (-10.5) = -3.5 dB
    assert loudness.measure_gain_db(str(audio)) == -3.5

    def fake_too_quiet(*args, **kwargs):
        return subprocess.CompletedProcess(args[0], 0, stdout="", stderr="I: -32.0 LUFS\n")

    monkeypatch.setattr(loudness.subprocess, "run", fake_too_quiet)
    assert loudness.measure_gain_db(str(audio)) == loudness.MAX_GAIN_DB


def test_library_index_persists_loudness_cache(tmp_path):
    idx = library_index.LibraryIndex(str(tmp_path / "idx.sqlite"))
    p = str(tmp_path / "a.mp3")
    idx.set_loudness(p, 123456789, 4096, -2.75)
    assert idx.get_loudness(p, 123456789, 4096) == -2.75
    assert idx.get_loudness(p, 999999999, 4096) is None


def test_default_settings_keep_normalization_and_auto_lyrics_off_and_haptics_on(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    api = backend.Api()
    s = api.get_settings()
    assert s["normalize_volume"] is False
    assert s["auto_lyrics"] is False
    assert s["haptics"] is True


def test_track_loudness_uses_sqlite_cache_after_first_measurement(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    music_dir = tmp_path / "music"
    music_dir.mkdir()
    song = music_dir / "track.mp3"
    song.write_bytes(b"DATA" * 64)

    api = backend.Api()
    api._library = library.Library(str(tmp_path / "idx.sqlite"))
    tid = api._library._id(str(song))
    api._library._paths[tid] = str(song)

    calls = []
    monkeypatch.setattr(loudness, "measure_gain_db", lambda p: calls.append(p) or -4.25)

    first = api.track_loudness(tid)
    second = api.track_loudness(tid)
    assert first == {"ok": True, "id": tid, "gain_db": -4.25}
    assert second == {"ok": True, "id": tid, "gain_db": -4.25}
    assert len(calls) == 1


def test_auto_lyrics_hook_respects_toggle_and_never_raises(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    api = backend.Api()
    fetched = []

    class _FakeLyrics:
        def get(self, artist, title, album, duration):
            fetched.append((artist, title, album, duration))
            raise RuntimeError("transient error")

    class _FakeTrack:
        def get_metadata(self):
            return {"artist": "Feid", "title": "Luna", "album": "Ferxxo", "duration_ms": 195000}

    api._lyrics = _FakeLyrics()
    api._settings["auto_lyrics"] = False
    api._on_track_saved_auto_lyrics(_FakeTrack(), str(tmp_path / "x.mp3"))
    assert fetched == []

    api._settings["auto_lyrics"] = True
    api._on_track_saved_auto_lyrics(_FakeTrack(), str(tmp_path / "x.mp3"))
    assert fetched == [("Feid", "Luna", "Ferxxo", 195)]
