"""Centralized persistent Download Manager for Burdamix (Android & Windows).

Provides:
- Persistent SQLite queue (`downloads_queue.db`) with deduplication, priorities, pause/resume/cancel and crash recovery.
- YouTube search result cache with TTL (`search_cache` table) to avoid redundant queries on large playlists/retries.
- Isolated yt-dlp cache directory (`ytdlp-cache`) separated from user library and settings.
- Granular error classification (`download_errors.py`), exponential backoff, Retry-After compliance, and a circuit breaker
  that pauses the queue cleanly on provider blocks/verification requests without attempting anti-bot bypasses.
"""
import hashlib
import json
import os
import random
import sqlite3
import threading
import time

import const
from download_errors import classify_error, extract_retry_after


def default_workers_for_platform() -> int:
    if os.environ.get("BURDAMIX_PLATFORM") == "android":
        return 1
    return 5


def ytdlp_cache_dir(base_cache: str | None = None) -> str:
    root = base_cache or os.environ.get("BURDAMIX_CACHE_DIR") or os.path.join(const.data_dir(), "cache")
    path = os.path.join(root, "ytdlp-cache")
    os.makedirs(path, exist_ok=True)
    return path


class DownloadManager:
    """Thread-safe persistent queue, YouTube search cache, circuit breaker, and diagnostics history."""

    SEARCH_CACHE_TTL = 24 * 3600
    BACKOFF_BASE = 2.0
    BACKOFF_CAP = 60.0
    CIRCUIT_BREAKER_THRESHOLD = 3
    CIRCUIT_COOLDOWN_SECONDS = 180.0

    def __init__(self, db_path: str | None = None):
        self.db_path = db_path or os.path.join(const.data_dir(), "downloads_queue.db")
        self._lock = threading.RLock()
        self._conn = None
        self._recovered = False
        self._paused = threading.Event()
        self._circuit_open_until = 0.0
        self._circuit_reason = ""
        self._consecutive_provider_blocks = 0

    def _ensure_conn(self) -> sqlite3.Connection:
        with self._lock:
            if self._conn is None:
                self._conn = self._open()
                if not self._recovered:
                    self._recovered = True
                    self._recover_interrupted(self._conn)
            return self._conn

    def _open(self) -> sqlite3.Connection:
        os.makedirs(os.path.dirname(self.db_path) or ".", exist_ok=True)
        conn = sqlite3.connect(self.db_path, check_same_thread=False, timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS tasks (
                task_id TEXT PRIMARY KEY,
                track_key TEXT NOT NULL,
                title TEXT NOT NULL,
                artist TEXT NOT NULL,
                output_path TEXT NOT NULL,
                priority INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0,
                error_category TEXT NOT NULL DEFAULT '',
                error_message TEXT NOT NULL DEFAULT '',
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status, priority DESC, created_at ASC)")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS search_cache (
                cache_key TEXT PRIMARY KEY,
                links_json TEXT NOT NULL,
                created_at REAL NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS error_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL NOT NULL,
                category TEXT NOT NULL,
                title TEXT NOT NULL,
                message TEXT NOT NULL,
                recoverable INTEGER NOT NULL
            )
            """
        )
        conn.commit()
        return conn

    def close(self):
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    def _recover_interrupted(self, conn: sqlite3.Connection | None = None):
        """On startup, reset any tasks left in active states back to `pending` so they resume safely."""
        now = time.time()
        c = conn or self._ensure_conn()
        with self._lock, c:
            c.execute(
                "UPDATE tasks SET status = 'pending', updated_at = ? WHERE status IN ('searching', 'downloading', 'converting')",
                (now,),
            )

    @staticmethod
    def task_id_for(track_key: str, output_path: str) -> str:
        raw = f"{track_key}|{os.path.normcase(os.path.abspath(output_path))}"
        return hashlib.sha1(raw.encode("utf-8", "surrogatepass")).hexdigest()[:16]

    def enqueue_batch(self, items: list[dict], output_path: str, priority: int = 0) -> list[str]:
        """Insert tasks deduplicating active/pending entries. Returns list of task_ids."""
        now = time.time()
        task_ids = []
        with self._lock:
            conn = self._ensure_conn()
            with conn:
                for item in items:
                    key = str(item.get("key") or item.get("resource_id") or "")
                    title = str(item.get("title") or "")
                    artist = str(item.get("artist") or "")
                    tid = self.task_id_for(key or f"{artist}-{title}", output_path)
                    task_ids.append(tid)
                    row = conn.execute("SELECT status FROM tasks WHERE task_id = ?", (tid,)).fetchone()
                    if row and row["status"] in ("pending", "searching", "downloading", "converting", "paused"):
                        continue
                    conn.execute(
                        """
                        INSERT INTO tasks (task_id, track_key, title, artist, output_path, priority, status, attempts, error_category, error_message, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, 'pending', 0, '', '', ?, ?)
                        ON CONFLICT(task_id) DO UPDATE SET
                            status='pending',
                            priority=excluded.priority,
                            error_category='',
                            error_message='',
                            updated_at=excluded.updated_at
                        """,
                        (tid, key, title, artist, output_path, int(priority), now, now),
                    )
        return task_ids

    def update_stage(self, task_id: str, stage: str):
        now = time.time()
        with self._lock:
            conn = self._ensure_conn()
            with conn:
                conn.execute("UPDATE tasks SET status = ?, updated_at = ? WHERE task_id = ?", (stage, now, task_id))

    def mark_done(self, task_id: str):
        now = time.time()
        with self._lock:
            self._consecutive_provider_blocks = 0
            conn = self._ensure_conn()
            with conn:
                conn.execute(
                    "UPDATE tasks SET status = 'done', error_category = '', error_message = '', updated_at = ? WHERE task_id = ?",
                    (now, task_id),
                )

    def mark_cancelled(self, task_id: str | None = None):
        now = time.time()
        with self._lock:
            conn = self._ensure_conn()
            with conn:
                if task_id:
                    conn.execute(
                        "UPDATE tasks SET status = 'cancelled', updated_at = ? WHERE task_id = ? AND status IN ('pending', 'searching', 'downloading', 'converting', 'paused')",
                        (now, task_id),
                    )
                else:
                    conn.execute(
                        "UPDATE tasks SET status = 'cancelled', updated_at = ? WHERE status IN ('pending', 'searching', 'downloading', 'converting', 'paused')",
                        (now,),
                    )

    def record_failure(self, task_id: str, title: str, error) -> dict:
        """Classify error, log it, update task state, and trip circuit breaker when appropriate."""
        policy = classify_error(error)
        now = time.time()
        retry_after = extract_retry_after(str(error))
        with self._lock:
            conn = self._ensure_conn()
            with conn:
                conn.execute(
                    """
                    UPDATE tasks
                    SET status = ?, attempts = attempts + 1, error_category = ?, error_message = ?, updated_at = ?
                    WHERE task_id = ?
                    """,
                    ("paused" if policy.should_pause_queue else "failed", policy.category, policy.user_message, now, task_id),
                )
                conn.execute(
                    "INSERT INTO error_log (ts, category, title, message, recoverable) VALUES (?, ?, ?, ?, ?)",
                    (now, policy.category, title[:140], str(error)[:400], 1 if policy.recoverable else 0),
                )
                conn.execute("DELETE FROM error_log WHERE id NOT IN (SELECT id FROM error_log ORDER BY id DESC LIMIT 100)")

            if policy.triggers_circuit_breaker:
                self._consecutive_provider_blocks += 1
                if policy.should_pause_queue or self._consecutive_provider_blocks >= self.CIRCUIT_BREAKER_THRESHOLD:
                    cooldown = float(retry_after or self.CIRCUIT_COOLDOWN_SECONDS)
                    self._circuit_open_until = max(self._circuit_open_until, now + cooldown)
                    self._circuit_reason = policy.user_message
                    self._paused.set()
            else:
                if not policy.should_pause_queue:
                    self._consecutive_provider_blocks = 0

        return {
            "category": policy.category,
            "legacy_category": policy.legacy_category,
            "recoverable": policy.recoverable,
            "max_retries": policy.max_retries,
            "should_pause_queue": policy.should_pause_queue,
            "user_message": policy.user_message,
            "recovery_action": policy.recovery_action,
            "retry_after": retry_after,
            "circuit_open": self.is_circuit_open(),
        }

    def backoff_delay(self, attempt: int, retry_after: int | None = None) -> float:
        if retry_after is not None:
            return float(min(retry_after, self.BACKOFF_CAP))
        base = min(self.BACKOFF_CAP, self.BACKOFF_BASE * (2 ** max(0, attempt)))
        jitter = random.uniform(0.0, 0.5)
        return base + jitter

    def pause_all(self, reason: str = ""):
        with self._lock:
            self._paused.set()
            if reason:
                self._circuit_reason = reason
            now = time.time()
            conn = self._ensure_conn()
            with conn:
                conn.execute("UPDATE tasks SET status = 'paused', updated_at = ? WHERE status = 'pending'", (now,))

    def resume_all(self):
        with self._lock:
            self._paused.clear()
            self._circuit_open_until = 0.0
            self._circuit_reason = ""
            self._consecutive_provider_blocks = 0
            now = time.time()
            conn = self._ensure_conn()
            with conn:
                conn.execute("UPDATE tasks SET status = 'pending', updated_at = ? WHERE status = 'paused'", (now,))

    def is_paused(self) -> bool:
        return self._paused.is_set()

    def is_circuit_open(self) -> bool:
        with self._lock:
            if self._circuit_open_until <= 0:
                return False
            if time.time() >= self._circuit_open_until:
                return False
            return True

    def reset_circuit(self):
        with self._lock:
            self._circuit_open_until = 0.0
            self._circuit_reason = ""
            self._consecutive_provider_blocks = 0
            self._paused.clear()

    def retry_failed(self) -> int:
        now = time.time()
        with self._lock:
            conn = self._ensure_conn()
            with conn:
                cur = conn.execute(
                    "UPDATE tasks SET status = 'pending', updated_at = ? WHERE status IN ('failed', 'paused')",
                    (now,),
                )
                return cur.rowcount

    def list_failed(self) -> list[dict]:
        with self._lock:
            conn = self._ensure_conn()
            rows = conn.execute(
                "SELECT task_id, track_key, title, artist, output_path, error_category, error_message FROM tasks WHERE status = 'failed' ORDER BY updated_at DESC"
            ).fetchall()
            return [dict(r) for r in rows]

    def reorder_pending(self, task_ids: list[str]) -> int:
        if not task_ids:
            return 0
        now = time.time()
        updated = 0
        with self._lock:
            conn = self._ensure_conn()
            with conn:
                total = len(task_ids)
                for idx, tid in enumerate(task_ids):
                    cur = conn.execute(
                        "UPDATE tasks SET priority = ?, updated_at = ? WHERE task_id = ? AND status IN ('pending', 'paused')",
                        (total - idx, now, str(tid)),
                    )
                    updated += cur.rowcount
        return updated

    def clear_finished(self) -> int:
        with self._lock:
            conn = self._ensure_conn()
            with conn:
                cur = conn.execute("DELETE FROM tasks WHERE status IN ('done', 'cancelled')")
                return cur.rowcount

    def status_summary(self) -> dict:
        with self._lock:
            conn = self._ensure_conn()
            rows = conn.execute("SELECT status, COUNT(*) as n FROM tasks GROUP BY status").fetchall()
            counts = {r["status"]: r["n"] for r in rows}
            recent_errors = [
                {
                    "ts": r["ts"],
                    "category": r["category"],
                    "title": r["title"],
                    "message": r["message"],
                    "recoverable": bool(r["recoverable"]),
                }
                for r in conn.execute(
                    "SELECT ts, category, title, message, recoverable FROM error_log ORDER BY id DESC LIMIT 10"
                ).fetchall()
            ]
        return {
            "counts": counts,
            "pending": counts.get("pending", 0) + counts.get("paused", 0),
            "active": counts.get("searching", 0) + counts.get("downloading", 0) + counts.get("converting", 0),
            "done": counts.get("done", 0),
            "failed": counts.get("failed", 0),
            "paused": self.is_paused(),
            "circuit_open": self.is_circuit_open(),
            "circuit_reason": self._circuit_reason,
            "circuit_retry_in": max(0, int(round(self._circuit_open_until - time.time()))) if self.is_circuit_open() else 0,
            "recent_errors": recent_errors,
        }

    # --- search cache ---

    @staticmethod
    def _search_key(title: str, artists: list[str], duration_s: int) -> str:
        raw = f"{title.strip().lower()}|{'|'.join(a.strip().lower() for a in artists)}|{int(duration_s or 0)}"
        return hashlib.sha1(raw.encode("utf-8", "surrogatepass")).hexdigest()

    def get_cached_links(self, title: str, artists: list[str], duration_s: int) -> list[str] | None:
        key = self._search_key(title, artists, duration_s)
        cutoff = time.time() - self.SEARCH_CACHE_TTL
        with self._lock:
            conn = self._ensure_conn()
            row = conn.execute(
                "SELECT links_json, created_at FROM search_cache WHERE cache_key = ?",
                (key,),
            ).fetchone()
            if not row:
                return None
            if row["created_at"] < cutoff:
                with conn:
                    conn.execute("DELETE FROM search_cache WHERE cache_key = ?", (key,))
                return None
            try:
                links = json.loads(row["links_json"])
                return links if isinstance(links, list) and links else None
            except ValueError:
                return None

    def put_cached_links(self, title: str, artists: list[str], duration_s: int, links: list[str]):
        if not links:
            return
        key = self._search_key(title, artists, duration_s)
        now = time.time()
        with self._lock:
            conn = self._ensure_conn()
            with conn:
                conn.execute(
                    """
                    INSERT INTO search_cache (cache_key, links_json, created_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(cache_key) DO UPDATE SET links_json=excluded.links_json, created_at=excluded.created_at
                    """,
                    (key, json.dumps(list(links)), now),
                )

    def clear_search_cache(self):
        with self._lock:
            conn = self._ensure_conn()
            with conn:
                conn.execute("DELETE FROM search_cache")
