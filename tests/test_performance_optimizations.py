"""Tests for performance, battery, and RAM optimizations across Stats, MediaServer, and Api."""
import io
import os
import sys

from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import library  # noqa: E402
import stats_store  # noqa: E402
import tagwriter  # noqa: E402
from gui import backend  # noqa: E402


def _jpeg_bytes(color=(180, 60, 40), size=(640, 640)):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="JPEG", quality=90)
    return buf.getvalue()


def test_stats_events_and_counts_use_file_sig_cache_and_invalidate_on_write(tmp_path, monkeypatch):
    stats_path = tmp_path / "plays.jsonl"
    st = stats_store.Stats(str(stats_path), clock=lambda: 1700000100.0)
    assert st.record("Feid", "Normal", "Feliz", 120.0, ts=1700000000.0)

    parse_loads = 0
    real_loads = stats_store.json.loads

    def counting_loads(s, *a, **kw):
        nonlocal parse_loads
        parse_loads += 1
        return real_loads(s, *a, **kw)

    monkeypatch.setattr(stats_store.json, "loads", counting_loads)

    first = st.counts()
    second = st.counts()
    ev1 = st._events()
    ev2 = st._events()
    assert first == second == {("feid", "normal"): (1, 1700000000.0)}
    assert len(ev1) == len(ev2) == 1
    assert parse_loads == 1

    # Appending via record() invalidates cache cleanly
    assert st.record("Mora", "Tuyo", "", 95.0, ts=1700000050.0)
    third = st.counts()
    assert len(third) == 2
    assert parse_loads == 3

    # External edit (size/mtime change) also invalidates cache
    with open(stats_path, "a", encoding="utf-8") as f:
        f.write('[1700000090.0, "Rauw", "Todo", "", 80.0]\n')
    fourth = st.counts()
    assert len(fourth) == 3


def test_media_server_spaces_disk_prune_and_caps_android_ram_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("BURDAMIX_PLATFORM", "android")
    lib = library.Library()
    cache_dir = tmp_path / "covers"
    server = library.MediaServer(lib, cover_cache_dir=str(cache_dir))
    assert server._max_covers == 80

    monkeypatch.setattr(tagwriter, "read_cover", lambda _p: _jpeg_bytes())
    prune_calls = 0

    def fake_prune():
        nonlocal prune_calls
        prune_calls += 1

    monkeypatch.setattr(server, "_prune_disk_cache", fake_prune)

    for i in range(26):
        song = tmp_path / f"song_{i}.mp3"
        song.write_bytes(b"ID3" + b"\x00" * 32)
        thumb = server._small_cover(str(song))
        assert thumb is not None and len(thumb) > 100

    # Disk prune runs only once every 25 newly written thumbnails, not 26 times
    assert prune_calls == 1
    assert len(server._covers) == 26

    server.clear_memory_cache()
    assert len(server._covers) == 0


def test_api_trim_memory_and_library_quick(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    api = backend.Api()
    api._media._covers[("x", 1.0)] = b"123"
    res = api.trim_memory()
    assert res == {"ok": True}
    assert len(api._media._covers) == 0
    quick = api.library_quick()
    assert isinstance(quick, dict) and "tracks" in quick
