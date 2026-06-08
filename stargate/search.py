"""Full-text search index over ingested PDFs.

Each successful rename appends a row to a SQLite database next to the
manifest. Documents are stored in an FTS5 virtual table when the host
SQLite build supports it (it almost always does on modern Pythons); a plain
LIKE-based table is used as a fallback so the index file still works on the
minority of stripped-down builds.

The schema is intentionally tiny: one row per ingested file, keyed by sha1
so re-ingestion of the same content updates rather than duplicates.
"""
import logging
import os
import sqlite3
from typing import Dict, List, Optional

log = logging.getLogger(__name__)

SCHEMA_FTS5 = """
CREATE VIRTUAL TABLE IF NOT EXISTS docs USING fts5(
    sha1 UNINDEXED,
    title,
    source UNINDEXED,
    renamed UNINDEXED,
    category UNINDEXED,
    model UNINDEXED,
    body,
    tokenize='porter'
)
"""

SCHEMA_LIKE = """
CREATE TABLE IF NOT EXISTS docs (
    sha1     TEXT PRIMARY KEY,
    title    TEXT,
    source   TEXT,
    renamed  TEXT,
    category TEXT,
    model    TEXT,
    body     TEXT
)
"""

_HAS_FTS5: Optional[bool] = None

# Sentinel used to distinguish "not yet computed" from False.
_UNSET = object()


class Connection(sqlite3.Connection):
    """Thin sqlite3.Connection subclass that supports arbitrary attribute
    assignment (the built-in C type does not have a __dict__).  Used
    exclusively so NEW-SQL-2 memoization can attach ``_stargate_has_fts5``
    directly to the connection object.
    """


def _fts5_supported() -> bool:
    """Return True if the current SQLite build has FTS5 support."""
    global _HAS_FTS5
    if _HAS_FTS5 is None:
        try:
            conn = sqlite3.connect(":memory:")
            conn.execute("CREATE VIRTUAL TABLE t USING fts5(x)")
            conn.close()
            _HAS_FTS5 = True
        except sqlite3.Error:
            _HAS_FTS5 = False
    return _HAS_FTS5


def _conn_has_fts5(conn: sqlite3.Connection) -> bool:
    """Inspect the actual schema of *conn* to determine whether the docs
    table is an FTS5 virtual table or a plain table.

    This guards against a DB created on a no-FTS5 build being opened on
    an FTS5 build (or vice-versa), which would cause ``OperationalError``
    if we blindly trusted the build-level ``_HAS_FTS5`` flag.

    The result is memoized on the connection object (NEW-SQL-2) because the
    schema cannot change on an open connection, so re-querying sqlite_master
    on every call is wasteful.  We store the cached value as a private
    attribute on the connection object itself (sqlite3.Connection supports
    arbitrary attribute assignment) rather than using WeakKeyDictionary,
    which is not supported on this type in Python 3.11+.
    """
    cached = getattr(conn, "_stargate_has_fts5", _UNSET)
    if cached is not _UNSET:
        return cached  # type: ignore[return-value]
    cur = conn.execute(
        "SELECT sql FROM sqlite_master WHERE name='docs'"
    )
    row = cur.fetchone()
    if row is None:
        # Table does not exist yet; fall back to build capability.
        result = _fts5_supported()
    else:
        sql = (row[0] or "").upper()
        result = "USING FTS5" in sql
    try:
        conn._stargate_has_fts5 = result  # type: ignore[attr-defined]
    except AttributeError:
        # conn is a raw sqlite3.Connection (not our Connection subclass) —
        # e.g. created directly in tests.  Skip caching; correctness is
        # unaffected, just the per-connection memoization benefit is lost.
        pass
    return result


def _escape_fts5_term(term: str) -> str:
    """Wrap *term* in double-quotes so FTS5 treats it as a literal phrase.

    Internal double-quote characters are escaped by doubling them, following
    the FTS5 string-literal convention.
    """
    return '"' + term.replace('"', '""') + '"'


def _escape_like_pattern(term: str) -> str:
    """Escape backslash, percent, and underscore so *term* is treated as a
    literal substring in a LIKE expression that uses ``ESCAPE '\\'``.
    """
    term = term.replace("\\", "\\\\")
    term = term.replace("%", "\\%")
    term = term.replace("_", "\\_")
    return f"%{term}%"


def connect(db_path: str) -> Connection:
    """Open ``db_path``, creating the schema on first use.

    Returns a :class:`Connection` (a thin subclass of ``sqlite3.Connection``
    that supports attribute assignment, required for NEW-SQL-2 memoization).
    """
    parent = os.path.dirname(db_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(db_path, factory=Connection)
    conn.execute(SCHEMA_FTS5 if _fts5_supported() else SCHEMA_LIKE)
    conn.commit()
    return conn


def upsert(conn: sqlite3.Connection, doc: Dict[str, str]) -> None:
    """Insert or replace a doc row, keyed by sha1."""
    sha = doc.get("sha1") or ""
    if not sha:
        return
    # SQL-3: use the schema actually present in *conn*, not the build flag.
    if _conn_has_fts5(conn):
        conn.execute("DELETE FROM docs WHERE sha1 = ?", (sha,))
        conn.execute(
            "INSERT INTO docs (sha1, title, source, renamed, category, model, body)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                sha,
                doc.get("title", ""),
                doc.get("source", ""),
                doc.get("renamed", ""),
                doc.get("category", ""),
                doc.get("model", ""),
                doc.get("body", ""),
            ),
        )
    else:
        conn.execute(
            "INSERT INTO docs (sha1, title, source, renamed, category, model, body)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(sha1) DO UPDATE SET"
            "  title=excluded.title, source=excluded.source, renamed=excluded.renamed,"
            "  category=excluded.category, model=excluded.model, body=excluded.body",
            (
                sha,
                doc.get("title", ""),
                doc.get("source", ""),
                doc.get("renamed", ""),
                doc.get("category", ""),
                doc.get("model", ""),
                doc.get("body", ""),
            ),
        )
    conn.commit()


def query(db_path: str, term: str, limit: int = 20) -> List[Dict[str, str]]:
    """Return up to ``limit`` rows matching ``term``.

    The FTS5 backend uses the MATCH operator and ranks by ``bm25``; the LIKE
    backend falls back to a substring search across title + body.

    Special characters in *term* are handled safely:
    - FTS5 path: term is wrapped as a quoted phrase so operators like
      hyphens, parentheses, and colons are treated literally.  The FTS5
      query is also wrapped in try/except so a malformed expression can
      never crash the caller.
    - LIKE path: ``%``, ``_``, and ``\\`` are escaped before substitution.
    """
    if not os.path.exists(db_path):
        return []
    conn = sqlite3.connect(db_path, factory=Connection)
    try:
        # NEW-SQL-1: wrap the entire read block (branch selection + execute +
        # fetch) in a single try/except so BOTH the FTS5 and LIKE paths are
        # protected symmetrically against OperationalError (e.g. missing docs
        # table, corrupt schema, etc.).
        try:
            # SQL-3: detect the schema actually in this DB file.
            use_fts5 = _conn_has_fts5(conn)
            if use_fts5:
                # SQL-1a: treat the user term as a literal phrase.
                match = _escape_fts5_term(term)
                cur = conn.execute(
                    "SELECT sha1, title, source, renamed, category, model"
                    " FROM docs WHERE docs MATCH ? ORDER BY bm25(docs) LIMIT ?",
                    (match, limit),
                )
            else:
                # SQL-2: escape LIKE wildcards so they match literally.
                like = _escape_like_pattern(term)
                cur = conn.execute(
                    "SELECT sha1, title, source, renamed, category, model"
                    " FROM docs WHERE title LIKE ? ESCAPE '\\' OR body LIKE ? ESCAPE '\\' LIMIT ?",
                    (like, like, limit),
                )
            cols = [d[0] for d in cur.description]
            return [dict(zip(cols, row)) for row in cur.fetchall()]
        except sqlite3.OperationalError as exc:
            log.warning("search query failed for term %r: %s", term, exc)
            return []
    finally:
        conn.close()


def render_text(hits: List[Dict[str, str]]) -> str:
    if not hits:
        return "no matches"
    out = [f"{len(hits)} match(es):"]
    for h in hits:
        title = h.get("title") or h.get("source") or h.get("sha1", "")
        cat = h.get("category") or "-"
        out.append(f"  [{cat}] {title} -> {h.get('renamed', '')}")
    return "\n".join(out)


def default_db_path(manifest_path: Optional[str]) -> Optional[str]:
    """Co-locate the index next to the manifest so they travel together.

    Returns ``None`` when *manifest_path* is ``None`` (SQL-5).
    """
    if manifest_path is None:
        return None
    # NEW-SQL-3: make the empty-string fallback explicit rather than relying
    # on the truthiness of `manifest_path or "manifest.csv"` which can look
    # like a second None-guard.
    if not manifest_path:
        manifest_path = "manifest.csv"
    root, _ = os.path.splitext(manifest_path)
    return f"{root}.index.sqlite3"
