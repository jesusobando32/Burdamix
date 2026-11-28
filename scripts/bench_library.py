"""Reproducible benchmark for Burdamix music library scanning, SQLite+FTS5 indexing, query and payload size.
Creates disposable synthetic MP3 files (minimal valid MPEG-1 Layer III frames + ID3v2.3 tags via mutagen)
in a temporary directory so real user libraries are never touched.
"""
import argparse
import json
import os
import shutil
import statistics
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from mutagen.id3 import ID3, TIT2, TPE1, TALB, TRCK

import library


# Minimal valid MPEG1 Layer3 128kbps 44100Hz stereo frame (417 bytes) repeated twice (~52 ms audio)
MPEG_FRAME = b"\xff\xfb\x90\x00" + b"\x00" * 413
MINIMAL_MP3 = MPEG_FRAME * 2


def generate_synthetic_library(base_dir: Path, count: int) -> None:
    """Create `count` valid tagged MP3 files spread across albums, playlists, liked and tracks."""
    folders = [
        base_dir / "albums" / "Artista Demo - Album Uno",
        base_dir / "albums" / "Otro Artista - Album Dos",
        base_dir / "playlists" / "Favoritas Gym",
        base_dir / "liked",
        base_dir / "tracks",
    ]
    for folder in folders:
        folder.mkdir(parents=True, exist_ok=True)

    for i in range(count):
        bucket = folders[i % len(folders)]
        artist = f"Artista {i % 120:03d}"
        album = f"Album {i % 40:02d}"
        title = f"Cancion Sintetica {i:05d}"
        path = bucket / f"{artist} - {title}.mp3"
        with open(path, "wb") as f:
            f.write(MINIMAL_MP3)
        tags = ID3()
        tags.add(TIT2(encoding=3, text=title))
        tags.add(TPE1(encoding=3, text=artist))
        tags.add(TALB(encoding=3, text=album))
        tags.add(TRCK(encoding=3, text=str((i % 15) + 1)))
        tags.save(path, v2_version=3)


def bench_size(count: int, repeats: int = 3, with_index: bool = True) -> dict:
    tmp = Path(tempfile.mkdtemp(prefix=f"burdamix_bench_{count}_"))
    db_file = tmp / "bench_library.db"
    music_dir = tmp / "music"
    music_dir.mkdir(parents=True, exist_ok=True)
    try:
        t0 = time.perf_counter()
        generate_synthetic_library(music_dir, count)
        gen_s = time.perf_counter() - t0

        # Baseline RAM-only Library scan
        tracemalloc.start()
        lib_mem = library.Library()
        t_cold0 = time.perf_counter()
        tracks = lib_mem.scan(str(music_dir))
        cold_s = time.perf_counter() - t_cold0
        _, peak_mem = tracemalloc.get_traced_memory()
        tracemalloc.stop()

        warm_times = []
        for _ in range(repeats):
            t_w0 = time.perf_counter()
            tracks = lib_mem.scan(str(music_dir))
            warm_times.append(time.perf_counter() - t_w0)

        search_times_ms = []
        queries = ["Artista 042", "Cancion Sintetica 00", "Album 1", "zzz_no_match"]
        for q in queries * 3:
            ts0 = time.perf_counter()
            ql = q.lower()
            _ = [t for t in lib_mem.listing() if ql in f"{t['title']} {t['artist']} {t['album']}".lower()]
            search_times_ms.append((time.perf_counter() - ts0) * 1000.0)

        payload_bytes = len(json.dumps({"tracks": [{k: v for k, v in t.items() if k != "path"} for t in tracks]}).encode("utf-8"))
        sorted_search = sorted(search_times_ms)
        p95_idx = min(len(sorted_search) - 1, int(0.95 * len(sorted_search)))

        out = {
            "count": len(tracks),
            "gen_s": round(gen_s, 3),
            "cold_scan_s": round(cold_s, 4),
            "warm_scan_median_s": round(statistics.median(warm_times), 4),
            "search_median_ms": round(statistics.median(search_times_ms), 2),
            "search_p95_ms": round(sorted_search[p95_idx], 2),
            "payload_kb": round(payload_bytes / 1024.0, 1),
            "peak_py_mb": round(peak_mem / (1024 * 1024), 2),
        }

        if with_index:
            # First scan writes persistent SQLite+FTS5 index
            lib_idx = library.Library(index_path=str(db_file))
            t_build0 = time.perf_counter()
            lib_idx.scan(str(music_dir))
            idx_build_s = time.perf_counter() - t_build0
            lib_idx.close()

            # Simulate app cold restart: quick_listing + FTS5 paginated search
            tracemalloc.start()
            lib_boot = library.Library(index_path=str(db_file))
            t_quick0 = time.perf_counter()
            quick_tracks = lib_boot.quick_listing(str(music_dir))
            quick_s = time.perf_counter() - t_quick0

            t_inc0 = time.perf_counter()
            lib_boot.scan(str(music_dir))
            inc_scan_s = time.perf_counter() - t_inc0

            fts_times_ms = []
            for q in queries * 3:
                tf0 = time.perf_counter()
                _, _page = lib_boot.query(q=q, offset=0, limit=100)
                fts_times_ms.append((time.perf_counter() - tf0) * 1000.0)
            _, paged_items = lib_boot.query(offset=0, limit=100)
            _, idx_peak = tracemalloc.get_traced_memory()
            tracemalloc.stop()
            lib_boot.close()

            paged_bytes = len(json.dumps({"total": len(quick_tracks), "tracks": [{k: v for k, v in t.items() if k != "path"} for t in paged_items]}).encode("utf-8"))
            sorted_fts = sorted(fts_times_ms)
            fts_p95_idx = min(len(sorted_fts) - 1, int(0.95 * len(sorted_fts)))

            out.update({
                "idx_build_s": round(idx_build_s, 4),
                "cold_quick_boot_s": round(quick_s, 4),
                "incremental_scan_s": round(inc_scan_s, 4),
                "fts5_search_p95_ms": round(sorted_fts[fts_p95_idx], 2),
                "paged_100_payload_kb": round(paged_bytes / 1024.0, 1),
                "idx_peak_py_mb": round(idx_peak / (1024 * 1024), 2),
            })

        return out
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sizes", default="100,1000,3000,5000,10000,25000", help="Comma separated counts")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--no-index", action="store_true")
    args = parser.parse_args()
    sizes = [int(x.strip()) for x in args.sizes.split(",") if x.strip()]
    for n in sizes:
        res = bench_size(n, repeats=args.repeats, with_index=not args.no_index)
        print(json.dumps(res), flush=True)


if __name__ == "__main__":
    main()
