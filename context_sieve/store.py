"""SQLite-backed storage and search for text records.

Uses SQLite FTS5 for ranked full-text search when the linked SQLite library
supports it, and falls back to a literal, case-insensitive substring search
otherwise. All data stays in a single local database file.
"""

from __future__ import annotations

import os
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

DEFAULT_SNIPPET_CHARS = 160
_FTS_SNIPPET_TOKENS = 24


class StoreError(Exception):
    """Raised for database problems that should be reported to the user."""


@dataclass(frozen=True)
class Record:
    id: int
    name: str | None
    created_at: float
    body: str


@dataclass(frozen=True)
class SearchHit:
    id: int
    name: str | None
    snippet: str


def fts5_available() -> bool:
    """Return True if the linked SQLite library supports FTS5."""
    try:
        conn = sqlite3.connect(":memory:")
        try:
            conn.execute("CREATE VIRTUAL TABLE t USING fts5(x)")
        finally:
            conn.close()
    except sqlite3.Error:
        return False
    return True


def _fts_phrase_query(query: str) -> str:
    """Turn free text into a safe FTS5 query.

    Every whitespace-separated term is wrapped in double quotes (with embedded
    quotes doubled) so FTS5 operators and punctuation in user input are treated
    as literal text. Terms are implicitly AND-ed.
    """
    terms = query.split()
    return " ".join('"' + t.replace('"', '""') + '"' for t in terms)


def _one_line(text: str) -> str:
    return " ".join(text.split())


def substring_snippet(body: str, query: str, width: int = DEFAULT_SNIPPET_CHARS) -> str:
    """Build a compact, single-line snippet centred on the first match."""
    idx = body.lower().find(query.lower())
    if idx < 0:
        idx = 0
    half = max((width - len(query)) // 2, 0)
    start = max(idx - half, 0)
    end = min(idx + len(query) + half, len(body))
    snippet = _one_line(body[start:end])
    if start > 0:
        snippet = "..." + snippet
    if end < len(body):
        snippet = snippet + "..."
    return snippet


class Store:
    """A context-sieve database.

    ``use_fts`` may be set to False to force the substring fallback (useful for
    testing or for SQLite builds with a broken FTS5 module). When None, FTS5 is
    used if available.
    """

    def __init__(self, path: str | os.PathLike[str], use_fts: bool | None = None):
        self.path = Path(path).expanduser()
        if use_fts is None:
            use_fts = fts5_available()
        self.use_fts = use_fts
        try:
            if self.path.parent and not self.path.parent.exists():
                raise StoreError(f"database directory does not exist: {self.path.parent}")
            self.conn = sqlite3.connect(str(self.path))
            self._init_schema()
        except sqlite3.Error as exc:
            raise StoreError(f"cannot open database {self.path}: {exc}") from exc

    # -- lifecycle -----------------------------------------------------------

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    # -- schema --------------------------------------------------------------

    def _init_schema(self) -> None:
        with self.conn:
            self.conn.execute(
                """
                CREATE TABLE IF NOT EXISTS records (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT,
                    created_at REAL NOT NULL,
                    body TEXT NOT NULL
                )
                """
            )
        if not self.use_fts:
            return
        try:
            with self.conn:
                self.conn.execute(
                    """
                    CREATE VIRTUAL TABLE IF NOT EXISTS records_fts USING fts5(
                        name, body, content='records', content_rowid='id'
                    )
                    """
                )
                # Keep the index in sync if records were added while FTS5 was
                # unavailable (or before the index existed).
                indexed = self.conn.execute(
                    "SELECT count(*) FROM records_fts_docsize"
                ).fetchone()[0]
                total = self.conn.execute("SELECT count(*) FROM records").fetchone()[0]
                if indexed != total:
                    self.conn.execute(
                        "INSERT INTO records_fts(records_fts) VALUES ('rebuild')"
                    )
        except sqlite3.OperationalError:
            # FTS5 missing or unusable in this SQLite build: fall back.
            self.use_fts = False

    # -- operations ----------------------------------------------------------

    def save(self, body: str, name: str | None = None) -> int:
        if not body.strip():
            raise ValueError("refusing to save empty text")
        try:
            with self.conn:
                cur = self.conn.execute(
                    "INSERT INTO records (name, created_at, body) VALUES (?, ?, ?)",
                    (name, time.time(), body),
                )
                record_id = cur.lastrowid
                if self.use_fts:
                    self.conn.execute(
                        "INSERT INTO records_fts (rowid, name, body) VALUES (?, ?, ?)",
                        (record_id, name or "", body),
                    )
        except sqlite3.Error as exc:
            raise StoreError(f"failed to save record: {exc}") from exc
        assert record_id is not None
        return record_id

    def get(self, record_id: int) -> Record | None:
        try:
            row = self.conn.execute(
                "SELECT id, name, created_at, body FROM records WHERE id = ?",
                (record_id,),
            ).fetchone()
        except sqlite3.Error as exc:
            raise StoreError(f"failed to read record: {exc}") from exc
        return Record(*row) if row else None

    def search(self, query: str, limit: int = 10) -> list[SearchHit]:
        query = query.strip()
        if not query:
            raise ValueError("search query must not be empty")
        if self.use_fts:
            try:
                return self._search_fts(query, limit)
            except sqlite3.OperationalError:
                # Unusual input the FTS5 tokenizer rejects: use the safe path.
                pass
        return self._search_substring(query, limit)

    def _search_fts(self, query: str, limit: int) -> list[SearchHit]:
        rows = self.conn.execute(
            """
            SELECT r.id, r.name,
                   snippet(records_fts, 1, '[', ']', '...', ?)
            FROM records_fts
            JOIN records AS r ON r.id = records_fts.rowid
            WHERE records_fts MATCH ?
            ORDER BY bm25(records_fts), r.id
            LIMIT ?
            """,
            (_FTS_SNIPPET_TOKENS, _fts_phrase_query(query), limit),
        ).fetchall()
        hits = [SearchHit(rid, name, _one_line(snip)) for rid, name, snip in rows]
        # FTS5 matches whole tokens only; fall back so partial words still hit.
        return hits or self._search_substring(query, limit)

    def _search_substring(self, query: str, limit: int) -> list[SearchHit]:
        # instr() treats the query literally: no LIKE wildcards, no injection.
        try:
            rows = self.conn.execute(
                """
                SELECT id, name, body FROM records
                WHERE instr(lower(body), lower(?)) > 0
                   OR instr(lower(coalesce(name, '')), lower(?)) > 0
                ORDER BY id
                LIMIT ?
                """,
                (query, query, limit),
            ).fetchall()
        except sqlite3.Error as exc:
            raise StoreError(f"search failed: {exc}") from exc
        return [SearchHit(rid, name, substring_snippet(body, query)) for rid, name, body in rows]
