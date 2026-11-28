"""The window's "Completar etiquetas" jobs: looking songs up and writing their tags without freezing the window.

Controlled batch engine:
- Persistent queue (`tags_queue.json`) for recovery after interruptions.
- Configurable batch size (default 25 on Android, 40 on Windows) and bounded concurrency (1-2 on Android, 2-3 on Windows).
- Per-file locks preventing simultaneous writes to the same audio file.
- Pause / Resume / Cancel controls, exponential backoff on rate limits, cooperative yielding so audio playback
  and UI stay responsive, and throttled progress summaries.
"""
import base64
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
import threading
import time

import autotag
import const
import tagwriter
from apis.song_info import SongInfo
from exceptions import MetadataError, MetadataNetworkError, MetadataRateLimited
from pathutils import long_path, song_filename

IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp", ".bmp")
MAX_IMAGE_BYTES = 15 * 1024 * 1024


def _default_batch_size():
    return 25 if os.environ.get("BURDAMIX_PLATFORM") == "android" else 40


def _default_workers():
    return 2 if os.environ.get("BURDAMIX_PLATFORM") == "android" else 3


class TagJobs:
    def __init__(self, tagger=None, on_renamed=None, queue_path=None, batch_size=None, workers=None):
        self._tagger = tagger
        self._on_renamed = on_renamed        # called (old path, new path) when writing tags renames a file, so likes and playlists follow it
        self._queue_path = queue_path
        self.batch_size = max(1, int(batch_size or _default_batch_size()))
        self.workers = max(1, min(3, int(workers or _default_workers())))
        self._lock = threading.Lock()
        self._file_locks_guard = threading.Lock()
        self._file_locks = {}
        self._events = []
        self._busy = False
        self._cancel = threading.Event()
        self._pause = threading.Event()
        self._progress = {
            "total": 0, "processed": 0, "updated": 0, "skipped": 0, "failed": 0,
            "pending": 0, "batch": 0, "total_batches": 0, "paused": False, "cancelled": False, "job": "",
        }
        self._last_progress_push = 0.0

    # --- plumbing ---

    @property
    def tagger(self):
        if self._tagger is None:      # built on first use: creating the services costs nothing, but there is no reason to do it earlier
            self._tagger = autotag.AutoTagger()
        return self._tagger

    def _file_lock(self, path):
        key = os.path.normcase(os.path.abspath(path))
        with self._file_locks_guard:
            lock = self._file_locks.get(key)
            if lock is None:
                lock = threading.RLock()
                self._file_locks[key] = lock
            return lock

    def _save_queue(self, payload):
        if not self._queue_path:
            return
        try:
            os.makedirs(os.path.dirname(self._queue_path) or ".", exist_ok=True)
            part = self._queue_path + ".part"
            with open(part, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False)
            os.replace(part, self._queue_path)
        except OSError:
            pass

    def _clear_queue(self):
        if not self._queue_path:
            return
        try:
            if os.path.isfile(self._queue_path):
                os.remove(self._queue_path)
        except OSError:
            pass

    def pending_recovery(self):
        """Return saved queue metadata if a previous batch job was interrupted."""
        if not self._queue_path or not os.path.isfile(self._queue_path):
            return None
        try:
            with open(self._queue_path, encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else None
        except (OSError, ValueError):
            return None

    def push(self, kind, **data):
        with self._lock:
            self._events.append({"kind": kind, "t": time.time(), **data})

    def _push_progress(self, force=False):
        now = time.time()
        if not force and now - self._last_progress_push < 0.35:
            return
        self._last_progress_push = now
        self.push("progress", **self.status())

    def get_events(self):
        with self._lock:
            events, self._events = self._events, []
        return events

    def status(self):
        with self._lock:
            return {**self._progress, "busy": self._busy, "paused": self._pause.is_set(), "cancelled": self._cancel.is_set()}

    @property
    def busy(self):
        return self._busy

    def pause(self):
        if not self._busy:
            return False
        self._pause.set()
        self._push_progress(force=True)
        return True

    def resume(self):
        if not self._busy:
            return False
        self._pause.clear()
        self._push_progress(force=True)
        return True

    def cancel(self):
        self._cancel.set()
        self._pause.clear()
        return self._busy

    def _wait_if_paused(self):
        while self._pause.is_set() and not self._cancel.is_set():
            time.sleep(0.15)

    def _start(self, target, *args):
        if self._busy:
            return {"ok": False, "error": "Ya hay un proceso de etiquetas en marcha. Espera a que termine o cancélalo."}
        self._busy = True
        self._cancel.clear()
        self._pause.clear()
        threading.Thread(target=target, args=args, daemon=True).start()
        return {"ok": True}

    # --- looking at the files ---

    @staticmethod
    def scan(paths):
        """The audio files behind what the user picked (folders are searched), with the tags each has now."""
        files = []
        for path in autotag.collect_audio_files(paths):
            entry = {"path": path, "name": os.path.basename(path)}
            try:
                entry["tags"] = tagwriter.read_tags(path).to_dict()
            except MetadataError as error:
                entry["error"] = str(error)
            files.append(entry)
        return files

    # --- identifying ---

    def identify(self, paths, title=None, artist=None, skip_complete=True):
        seen = set()
        deduped = []
        for p in paths or []:
            if isinstance(p, str):
                norm = os.path.normcase(os.path.abspath(p))
                if norm not in seen:
                    seen.add(norm)
                    deduped.append(p)
        return self._start(self._run_identify, deduped, title, artist, bool(skip_complete))

    def _run_identify(self, paths, title, artist, skip_complete):
        counts = {"sure": 0, "review": 0, "notfound": 0, "complete": 0, "error": 0}
        stopped = None
        total = len(paths)
        total_batches = max(1, (total + self.batch_size - 1) // self.batch_size) if total else 0
        with self._lock:
            self._progress = {
                "total": total, "processed": 0, "updated": 0, "skipped": 0, "failed": 0,
                "pending": total, "batch": 0, "total_batches": total_batches,
                "paused": False, "cancelled": False, "job": "identify",
            }
        self._save_queue({"job": "identify", "paths": paths, "title": title, "artist": artist, "skip_complete": skip_complete})
        try:
            for b_idx in range(0, total, self.batch_size):
                if self._cancel.is_set() or stopped:
                    break
                self._wait_if_paused()
                batch_num = (b_idx // self.batch_size) + 1
                batch = paths[b_idx : b_idx + self.batch_size]
                with self._lock:
                    self._progress["batch"] = batch_num
                self._push_progress(force=True)
                self._save_queue({"job": "identify", "paths": paths[b_idx:], "title": title, "artist": artist, "skip_complete": skip_complete})

                workers_eff = 1 if (self.workers <= 1 or total <= 5) else self.workers
                if workers_eff == 1 or len(batch) == 1:
                    for path in batch:
                        if self._cancel.is_set() or stopped:
                            break
                        self._wait_if_paused()
                        if self._cancel.is_set():
                            break
                        self.push("identifying", path=path)
                        event = self._identify_one(path, title, artist, skip_complete)
                        counts[event["status"]] += 1
                        with self._lock:
                            self._progress["processed"] += 1
                            self._progress["pending"] = max(0, total - self._progress["processed"])
                            if event["status"] == "complete":
                                self._progress["skipped"] += 1
                            elif event["status"] in ("sure", "review"):
                                self._progress["updated"] += 1
                            else:
                                self._progress["failed"] += 1
                        self.push("identified", **event)
                        self._push_progress()
                        if event.get("fatal"):
                            stopped = event["error"]
                            break
                else:
                    from concurrent.futures import FIRST_COMPLETED, wait as wait_futures
                    with ThreadPoolExecutor(max_workers=workers_eff) as pool:
                        pending_iter = iter(batch)
                        in_flight = {}
                        while True:
                            while len(in_flight) < workers_eff and not self._cancel.is_set() and not stopped:
                                self._wait_if_paused()
                                if self._cancel.is_set() or stopped:
                                    break
                                try:
                                    path = next(pending_iter)
                                except StopIteration:
                                    break
                                self.push("identifying", path=path)
                                in_flight[pool.submit(self._identify_one, path, title, artist, skip_complete)] = path
                            if not in_flight:
                                break
                            done_futs, _ = wait_futures(in_flight.keys(), return_when=FIRST_COMPLETED)
                            for fut in done_futs:
                                in_flight.pop(fut, None)
                                event = fut.result()
                                counts[event["status"]] += 1
                                with self._lock:
                                    self._progress["processed"] += 1
                                    self._progress["pending"] = max(0, total - self._progress["processed"])
                                    if event["status"] == "complete":
                                        self._progress["skipped"] += 1
                                    elif event["status"] in ("sure", "review"):
                                        self._progress["updated"] += 1
                                    else:
                                        self._progress["failed"] += 1
                                self.push("identified", **event)
                                self._push_progress()
                                if event.get("fatal"):
                                    stopped = event["error"]
                # Cooperative yield between batches so audio playback and UI remain smooth
                if b_idx + self.batch_size < total and not self._cancel.is_set() and not stopped:
                    time.sleep(0.05)
        except Exception as error:
            stopped = f"Se detuvo la búsqueda ({type(error).__name__})."
        finally:
            self._busy = False
            if not stopped and not self._cancel.is_set():
                self._clear_queue()
            self._push_progress(force=True)
            self.push("finished", job="identify", total=total, counts=counts, cancelled=self._cancel.is_set(), error=stopped)

    def _identify_one(self, path, title, artist, skip_complete):
        try:
            current = tagwriter.read_tags(path)
        except MetadataError as error:
            return {"path": path, "status": "error", "error": str(error)}
        if skip_complete and tagwriter.is_complete(current) and not (title or artist):
            return {"path": path, "status": "complete", "tags": current.to_dict()}
        for attempt in range(2):
            try:
                found = self.tagger.identify(path, title, artist)
                break
            except MetadataRateLimited as error:
                if attempt == 0 and not self._cancel.is_set():
                    time.sleep(1.5)
                    continue
                return {"path": path, "status": "error", "error": str(error), "fatal": True}
            except MetadataNetworkError as error:
                return {"path": path, "status": "error", "error": str(error), "fatal": True}
            except MetadataError as error:
                return {"path": path, "status": "error", "error": str(error)}
        base = {"path": path, "tags": found.tags.to_dict() if found.tags else None}
        if found.error:
            return {**base, "status": "notfound" if not found.candidates else "error", "error": found.error}
        candidates = [c.to_dict() for c in found.candidates]
        return {**base, "status": "sure" if found.sure else "review", "candidates": candidates,
                "changes": self.tagger.changes(found.tags, found.candidates[0]) if found.sure else []}

    # --- what exactly will change (asked for before writing) ---

    def prepare(self, path, candidate, name_style=const.DEFAULT_NAME_STYLE):
        """The chosen candidate with its genre filled in, the list of changes it would make to this file, and the
        name the file would get if the user asks to rename it."""
        try:
            tags = tagwriter.read_tags(path)
            info = self.tagger.enrich(SongInfo.from_dict(candidate))
            new_name = song_filename(info.title, info.artist, name_style) + os.path.splitext(path)[1]
            preview, problem = self.tagger.preview_cover(info)
            return {"ok": True, "candidate": info.to_dict(), "changes": self.tagger.changes(tags, info), "file_name": new_name,
                    "cover_preview": preview, "cover_problem": problem}
        except MetadataError as error:
            return {"ok": False, "error": str(error)}

    def cover_preview(self, candidate):
        """A small picture of the cover that would be written for this candidate, for the list of options."""
        try:
            preview, problem = self.tagger.preview_cover(SongInfo.from_dict(candidate))
        except MetadataError as error:
            return {"ok": False, "error": str(error)}
        return {"ok": True, "preview": preview, "problem": problem}

    # --- a cover the user picked themselves ---

    def set_cover(self, path, image_path):
        """Put an image file the user chose as the cover of `path`, leaving every other tag as it is. Quick and local: no internet."""
        if self._busy:
            return {"ok": False, "error": "Espera a que termine el proceso de etiquetas."}
        if not isinstance(path, str) or not tagwriter.is_supported(path):
            return {"ok": False, "error": "Ese archivo de audio no es compatible."}
        if not isinstance(image_path, str) or os.path.splitext(image_path)[1].lower() not in IMAGE_EXTENSIONS:
            return {"ok": False, "error": "Elige una imagen JPG, PNG, WEBP o BMP."}
        try:
            if os.path.getsize(long_path(image_path)) > MAX_IMAGE_BYTES:
                return {"ok": False, "error": "La imagen es demasiado grande (más de 15 MB)."}
            with open(long_path(image_path), "rb") as f:
                data = f.read()
        except OSError:
            return {"ok": False, "error": "No pude abrir esa imagen."}
        return self._put_cover(path, data)

    def set_cover_data(self, path, data_b64):
        """The same as set_cover, for the phone: its picker hands over the picture itself (base64), not a path on disk."""
        if self._busy:
            return {"ok": False, "error": "Espera a que termine el proceso de etiquetas."}
        if not isinstance(path, str) or not tagwriter.is_supported(path):
            return {"ok": False, "error": "Ese archivo de audio no es compatible."}
        if not isinstance(data_b64, str) or len(data_b64) > MAX_IMAGE_BYTES * 4 // 3 + 8:
            return {"ok": False, "error": "La imagen es demasiado grande (más de 15 MB)." if isinstance(data_b64, str) else "No pude leer esa imagen."}
        try:
            data = base64.b64decode(data_b64, validate=True)
        except ValueError:
            return {"ok": False, "error": "No pude leer esa imagen."}
        return self._put_cover(path, data)

    def _put_cover(self, path, data):
        with self._file_lock(path):
            try:
                tagwriter.write_tags(path, SongInfo(), data)
            except MetadataError as error:
                return {"ok": False, "error": str(error)}
            return {"ok": True, "tags": self._safe_tags(path)}

    # --- writing ---

    def apply(self, items, rename=False, name_style=const.DEFAULT_NAME_STYLE):
        clean, seen = [], set()
        for item in items or []:
            path = (item or {}).get("path")
            if isinstance(path, str) and tagwriter.is_supported(path):
                norm = os.path.normcase(os.path.abspath(path))
                if norm not in seen:
                    seen.add(norm)
                    clean.append((path, SongInfo.from_dict(item.get("candidate"))))
        if not clean:
            return {"ok": False, "error": "No hay nada que escribir."}
        return self._start(self._run_apply, clean, bool(rename), name_style) | {"count": len(clean)}

    def _apply_one(self, path, info, rename, name_style):
        with self._file_lock(path):
            result = self.tagger.apply(path, info, rename=rename, style=name_style)
            if result["path"] != path and self._on_renamed:
                try:
                    self._on_renamed(path, result["path"])
                except Exception:
                    pass
            return result, self._safe_tags(result["path"])

    def _run_apply(self, items, rename, name_style):
        done = failed = 0
        stopped = None
        total = len(items)
        total_batches = max(1, (total + self.batch_size - 1) // self.batch_size) if total else 0
        with self._lock:
            self._progress = {
                "total": total, "processed": 0, "updated": 0, "skipped": 0, "failed": 0,
                "pending": total, "batch": 0, "total_batches": total_batches,
                "paused": False, "cancelled": False, "job": "apply",
            }
        try:
            for b_idx in range(0, total, self.batch_size):
                if self._cancel.is_set() or stopped:
                    break
                self._wait_if_paused()
                batch_num = (b_idx // self.batch_size) + 1
                batch = items[b_idx : b_idx + self.batch_size]
                with self._lock:
                    self._progress["batch"] = batch_num
                self._push_progress(force=True)
                self._save_queue({"job": "apply", "remaining": [{"path": p, "candidate": info.to_dict()} for p, info in items[b_idx:]], "rename": rename, "name_style": name_style})

                for path, info in batch:
                    if self._cancel.is_set():
                        break
                    self._wait_if_paused()
                    self.push("applying", path=path)
                    try:
                        result, safe_tags = self._apply_one(path, info, rename, name_style)
                    except (MetadataNetworkError, MetadataRateLimited) as error:
                        failed += 1
                        stopped = str(error)
                        with self._lock:
                            self._progress["processed"] += 1
                            self._progress["failed"] += 1
                            self._progress["pending"] = max(0, total - self._progress["processed"])
                        self.push("failed", path=path, error=str(error))
                        break
                    except MetadataError as error:
                        failed += 1
                        with self._lock:
                            self._progress["processed"] += 1
                            self._progress["failed"] += 1
                            self._progress["pending"] = max(0, total - self._progress["processed"])
                        self.push("failed", path=path, error=str(error))
                        self._push_progress()
                        continue
                    done += 1
                    with self._lock:
                        self._progress["processed"] += 1
                        self._progress["updated"] += 1
                        self._progress["pending"] = max(0, total - self._progress["processed"])
                    self.push(
                        "applied", path=path, new_path=result["path"], cover=result["cover"],
                        cover_problem=result.get("cover_problem"), cover_thumb=result.get("cover_thumb"),
                        genre=result["genre"], tags=safe_tags,
                    )
                    self._push_progress()
                if b_idx + self.batch_size < total and not self._cancel.is_set() and not stopped:
                    time.sleep(0.05)
        except Exception as error:
            stopped = f"Se detuvo la escritura ({type(error).__name__})."
        finally:
            self._busy = False
            if not stopped and not self._cancel.is_set():
                self._clear_queue()
            self._push_progress(force=True)
            self.push("finished", job="apply", total=total, done=done, failed=failed, cancelled=self._cancel.is_set(), error=stopped)

    @staticmethod
    def _safe_tags(path):
        try:
            return tagwriter.read_tags(path).to_dict()
        except MetadataError:
            return None
