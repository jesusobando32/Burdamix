"""Persistent SQLite + FTS5 index for Burdamix music library.

Allows instant startup (<1s) for libraries with 10,000-25,000+ songs by caching file metadata,
only re-reading audio tags when (mtime_ns, size) changes, and enabling indexed search and pagination.
"""
import os
import sqlite3
import threading


def _fts5_supported(conn: sqlite3.Connection) -> bool:
    try:
        conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS _fts_probe USING fts5(x)")
        conn.execute("DROP TABLE IF EXISTS _fts_probe")
        return True
    except sqlite3.OperationalError:
        return False


def _fts_query(query: str) -> str:
    tokens = [t.strip() for t in query.replace('"', " ").split() if t.strip()]
    if not tokens:
        return ""
    return " AND ".join(f'"{tok}"*' for tok in tokens)


class LibraryIndex:
    """Thread-safe SQLite index backing `library.Library`."""

    def __init__(self, db_path: str):
        self.db_path = db_path
        self._lock = threading.RLock()
        self._fts5 = False
        self._conn = None

    def _ensure_conn(self) -> sqlite3.Connection:
        with self._lock:
            if self._conn is None:
                self._conn = self._open()
            return self._conn

    def _open(self) -> sqlite3.Connection:
        os.makedirs(os.path.dirname(self.db_path) or ".", exist_ok=True)
        conn = sqlite3.connect(self.db_path, check_same_thread=False, timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA temp_store=MEMORY")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS tracks (
                id TEXT PRIMARY KEY,
                root TEXT NOT NULL,
                path TEXT NOT NULL UNIQUE,
                mtime_ns INTEGER NOT NULL,
                size INTEGER NOT NULL,
                title TEXT NOT NULL,
                artist TEXT NOT NULL,
                album TEXT NOT NULL,
                duration INTEGER NOT NULL,
                cover INTEGER NOT NULL,
                complete INTEGER NOT NULL,
                number INTEGER NOT NULL,
                disc INTEGER NOT NULL,
                added REAL NOT NULL,
                kind TEXT NOT NULL,
                group_name TEXT NOT NULL,
                search_text TEXT NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tracks_root ON tracks(root)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tracks_artist_title ON tracks(artist COLLATE NOCASE, title COLLATE NOCASE)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tracks_title ON tracks(title COLLATE NOCASE)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tracks_added ON tracks(added DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tracks_kind_group ON tracks(kind, group_name)")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS loudness_cache (
                path TEXT PRIMARY KEY,
                mtime_ns INTEGER NOT NULL,
                size INTEGER NOT NULL,
                gain_db REAL NOT NULL
            )
            """
        )

        self._fts5 = _fts5_supported(conn)
        if self._fts5:
            conn.execute(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS tracks_fts USING fts5(
                    id UNINDEXED,
                    title,
                    artist,
                    album,
                    tokenize='unicode61 remove_diacritics 2'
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

    @staticmethod
    def _rows_to_known(rows) -> dict[str, tuple[tuple[int, int], dict]]:
        known = {}
        for row in rows:
            track = {
                "id": row["id"],
                "path": row["path"],
                "title": row["title"],
                "artist": row["artist"],
                "album": row["album"],
                "duration": row["duration"],
                "cover": bool(row["cover"]),
                "complete": bool(row["complete"]),
                "number": row["number"],
                "disc": row["disc"],
                "added": row["added"],
                "kind": row["kind"],
                "group": row["group_name"],
            }
            known[row["path"]] = ((row["mtime_ns"], row["size"]), track)
        return known

    def load_known(self, root: str) -> dict[str, tuple[tuple[int, int], dict]]:
        """Load cached tracks for `root` as {path: ((mtime_ns, size), track_dict)}."""
        norm_root = os.path.normcase(os.path.abspath(root))
        with self._lock:
            conn = self._ensure_conn()
            rows = conn.execute(
                "SELECT * FROM tracks WHERE root = ?",
                (norm_root,),
            ).fetchall()
        return self._rows_to_known(rows)

    def load_known_all(self) -> dict[str, tuple[tuple[int, int], dict]]:
        """Load cached tracks across all roots so primary folder promotion preserves cached metadata."""
        with self._lock:
            conn = self._ensure_conn()
            rows = conn.execute("SELECT * FROM tracks").fetchall()
        return self._rows_to_known(rows)

    def sync(self, root: str, entries: list[tuple[tuple[int, int], dict]], deleted_paths: set[str] | None = None):
        """Persist current snapshot for `root`: upsert changed/new entries and prune removed ones."""
        norm_root = os.path.normcase(os.path.abspath(root))
        deleted_paths = deleted_paths or set()
        with self._lock:
            conn = self._ensure_conn()
            existing_rows = conn.execute(
                "SELECT path, mtime_ns, size, id, kind, group_name FROM tracks WHERE root = ?",
                (norm_root,),
            ).fetchall()
            existing = {r["path"]: (r["mtime_ns"], r["size"], r["id"], r["kind"], r["group_name"]) for r in existing_rows}

            current_paths = {track["path"] for _, track in entries}
            to_delete = [p for p in existing if p not in current_paths]
            if deleted_paths:
                to_delete.extend(p for p in deleted_paths if p in existing and p not in to_delete)

            to_upsert = []
            for stamp, track in entries:
                prev = existing.get(track["path"])
                kind = track.get("kind", "other")
                group_name = track.get("group", "")
                if prev and prev[0] == stamp[0] and prev[1] == stamp[1] and prev[3] == kind and prev[4] == group_name:
                    continue
                search_text = f"{track.get('title', '')} {track.get('artist', '')} {track.get('album', '')}".lower()
                to_upsert.append(
                    (
                        track["id"],
                        norm_root,
                        track["path"],
                        int(stamp[0]),
                        int(stamp[1]),
                        track.get("title", ""),
                        track.get("artist", ""),
                        track.get("album", ""),
                        int(track.get("duration", 0) or 0),
                        1 if track.get("cover") else 0,
                        1 if track.get("complete") else 0,
                        int(track.get("number", 0) or 0),
                        int(track.get("disc", 0) or 0),
                        float(track.get("added", 0.0) or 0.0),
                        kind,
                        group_name,
                        search_text,
                    )
                )

            if not to_delete and not to_upsert:
                return

            with conn:
                if to_delete:
                    chunk = 500
                    for i in range(0, len(to_delete), chunk):
                        batch = to_delete[i : i + chunk]
                        marks = ",".join("?" * len(batch))
                        if self._fts5:
                            conn.execute(
                                f"DELETE FROM tracks_fts WHERE id IN (SELECT id FROM tracks WHERE path IN ({marks}))",
                                batch,
                            )
                        conn.execute(f"DELETE FROM tracks WHERE path IN ({marks})", batch)
                if to_upsert:
                    conn.executemany(
                        """
                        INSERT INTO tracks (
                            id, root, path, mtime_ns, size, title, artist, album,
                            duration, cover, complete, number, disc, added, kind, group_name, search_text
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(path) DO UPDATE SET
                            id=excluded.id,
                            root=excluded.root,
                            mtime_ns=excluded.mtime_ns,
                            size=excluded.size,
                            title=excluded.title,
                            artist=excluded.artist,
                            album=excluded.album,
                            duration=excluded.duration,
                            cover=excluded.cover,
                            complete=excluded.complete,
                            number=excluded.number,
                            disc=excluded.disc,
                            added=excluded.added,
                            kind=excluded.kind,
                            group_name=excluded.group_name,
                            search_text=excluded.search_text
                        """,
                        to_upsert,
                    )
                    if self._fts5:
                        ids = [(row[0],) for row in to_upsert]
                        conn.executemany("DELETE FROM tracks_fts WHERE id = ?", ids)
                        conn.executemany(
                            "INSERT INTO tracks_fts (id, title, artist, album) VALUES (?, ?, ?, ?)",
                            [(row[0], row[5], row[6], row[7]) for row in to_upsert],
                        )

    def remove_path(self, path: str):
        with self._lock:
            conn = self._ensure_conn()
            with conn:
                if self._fts5:
                    conn.execute("DELETE FROM tracks_fts WHERE id IN (SELECT id FROM tracks WHERE path = ?)", (path,))
                conn.execute("DELETE FROM tracks WHERE path = ?", (path,))

    def query(
        self,
        root: str,
        q: str = "",
        kind: str = "",
        group_name: str = "",
        sort: str = "artist",
        offset: int = 0,
        limit: int = 200,
    ) -> tuple[int, list[dict]]:
        """Indexed search + sort + pagination. Returns (total_matching, rows)."""
        norm_root = os.path.normcase(os.path.abspath(root))
        order_sql = {
            "artist": "(CASE WHEN t.artist = '' THEN 1 ELSE 0 END), t.artist COLLATE NOCASE ASC, t.title COLLATE NOCASE ASC",
            "title": "t.title COLLATE NOCASE ASC, t.artist COLLATE NOCASE ASC",
            "recent": "t.added DESC, t.title COLLATE NOCASE ASC",
            "tracks": "t.disc ASC, (CASE WHEN t.number <= 0 THEN 9999 ELSE t.number END) ASC, t.title COLLATE NOCASE ASC",
            "added": "t.added ASC",
        }.get(sort, "t.artist COLLATE NOCASE ASC, t.title COLLATE NOCASE ASC")

        where = ["t.root = ?"]
        params: list = [norm_root]
        if kind:
            where.append("t.kind = ?")
            params.append(kind)
        if group_name:
            where.append("t.group_name = ?")
            params.append(group_name)

        q_clean = (q or "").strip()
        join_sql = ""
        where_sql_prefix = ""
        with self._lock:
            conn = self._ensure_conn()
            if q_clean:
                fts_expr = _fts_query(q_clean) if self._fts5 else ""
                if fts_expr:
                    join_sql = "JOIN tracks_fts f ON f.id = t.id"
                    where.append("tracks_fts MATCH ?")
                    params.append(fts_expr)
                else:
                    where.append("t.search_text LIKE ?")
                    params.append(f"%{q_clean.lower()}%")

            where_sql = " AND ".join(where)
            total = conn.execute(
                f"SELECT COUNT(*) FROM tracks t {join_sql} WHERE {where_sql}",
                params,
            ).fetchone()[0]
            rows = conn.execute(
                f"""
                SELECT t.id, t.title, t.artist, t.album, t.duration, t.cover, t.complete,
                       t.number, t.disc, t.added, t.kind, t.group_name
                FROM tracks t {join_sql}
                WHERE {where_sql}
                ORDER BY {order_sql}
                LIMIT ? OFFSET ?
                """,
                [*params, max(1, int(limit)), max(0, int(offset))],
            ).fetchall()

        items = [
            {
                "id": r["id"],
                "title": r["title"],
                "artist": r["artist"],
                "album": r["album"],
                "duration": r["duration"],
                "cover": bool(r["cover"]),
                "complete": bool(r["complete"]),
                "number": r["number"],
                "disc": r["disc"],
                "added": r["added"],
                "kind": r["kind"],
                "group": r["group_name"],
            }
            for r in rows
        ]
        return total, items

    def get_loudness(self, path: str, mtime_ns: int, size: int) -> float | None:
        with self._lock:
            conn = self._ensure_conn()
            row = conn.execute(
                "SELECT gain_db FROM loudness_cache WHERE path = ? AND mtime_ns = ? AND size = ?",
                (path, int(mtime_ns), int(size)),
            ).fetchone()
            return float(row["gain_db"]) if row is not None else None

    def set_loudness(self, path: str, mtime_ns: int, size: int, gain_db: float):
        with self._lock:
            conn = self._ensure_conn()
            with conn:
                conn.execute(
                    """
                    INSERT INTO loudness_cache (path, mtime_ns, size, gain_db)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(path) DO UPDATE SET
                        mtime_ns=excluded.mtime_ns,
                        size=excluded.size,
                        gain_db=excluded.gain_db
                    """,
                    (path, int(mtime_ns), int(size), float(gain_db)),
                )
