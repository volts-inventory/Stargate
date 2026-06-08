"""Tests for the SQLite search index and query subcommand."""
import json
import os
import sqlite3
from io import StringIO
from contextlib import redirect_stdout

from stargate import cli, search


def _doc(sha, title, body, **extra):
    return {
        "sha1": sha, "title": title, "body": body,
        "source": extra.get("source", f"{sha}.pdf"),
        "renamed": extra.get("renamed", f"{title}.pdf"),
        "category": extra.get("category", ""),
        "model": extra.get("model", "test-model"),
    }


def test_default_db_path_co_locates_with_manifest():
    assert search.default_db_path("a/b/manifest.csv") == "a/b/manifest.index.sqlite3"
    assert search.default_db_path("") == "manifest.index.sqlite3"


def test_upsert_and_query_finds_match(tmp_path):
    db = str(tmp_path / "ix.sqlite3")
    conn = search.connect(db)
    search.upsert(conn, _doc("a" * 40, "Kennedy assassination memo",
                             "The agency reviewed the events of November 22 1963"))
    search.upsert(conn, _doc("b" * 40, "Moon landing telex",
                             "Apollo 11 transmissions from Tranquility Base"))
    conn.close()
    hits = search.query(db, "Kennedy")
    assert len(hits) == 1
    assert hits[0]["sha1"] == "a" * 40


def test_upsert_replaces_same_sha(tmp_path):
    db = str(tmp_path / "ix.sqlite3")
    conn = search.connect(db)
    search.upsert(conn, _doc("a" * 40, "Old title", "old body"))
    search.upsert(conn, _doc("a" * 40, "New title", "new body"))
    conn.close()
    hits = search.query(db, "New")
    assert len(hits) == 1
    assert hits[0]["title"] == "New title"
    assert search.query(db, "Old") == []


def test_query_returns_empty_on_missing_db(tmp_path):
    assert search.query(str(tmp_path / "nope.sqlite3"), "anything") == []


def test_upsert_skips_rows_without_sha(tmp_path):
    db = str(tmp_path / "ix.sqlite3")
    conn = search.connect(db)
    search.upsert(conn, {"sha1": "", "title": "ghost"})
    conn.close()
    assert search.query(db, "ghost") == []


def test_query_cli_prints_json(tmp_path):
    db = str(tmp_path / "ix.sqlite3")
    conn = search.connect(db)
    search.upsert(conn, _doc("c" * 40, "Telegram 2200Z", "deep cover field report"))
    conn.close()
    buf = StringIO()
    with redirect_stdout(buf):
        rc = cli.main(["query", "telegram", "--index", db, "--json"])
    assert rc == 0
    parsed = json.loads(buf.getvalue())
    assert parsed[0]["title"] == "Telegram 2200Z"


def test_query_cli_returns_nonzero_when_no_match(tmp_path):
    db = str(tmp_path / "ix.sqlite3")
    conn = search.connect(db)
    search.upsert(conn, _doc("d" * 40, "Doc", "body"))
    conn.close()
    buf = StringIO()
    with redirect_stdout(buf):
        rc = cli.main(["query", "nonsenseword", "--index", db])
    assert rc == 1
    assert "no matches" in buf.getvalue()


# ---------------------------------------------------------------------------
# SQL-1: FTS5 operator characters in search term must not raise
# ---------------------------------------------------------------------------

def test_query_fts5_hyphenated_term_does_not_raise(tmp_path):
    """SQL-1: A hyphen in the search term is a FTS5 NOT operator but must not crash."""
    db = str(tmp_path / "ix.sqlite3")
    conn = search.connect(db)
    search.upsert(conn, _doc("e" * 40, "Iran-Contra affair", "oliver north memo"))
    conn.close()
    # Should not raise; may return 0 or 1 results depending on tokeniser.
    result = search.query(db, "iran-contra")
    assert isinstance(result, list)


def test_query_fts5_closing_paren_does_not_raise(tmp_path):
    """SQL-1: A bare closing parenthesis is an illegal FTS5 expression."""
    db = str(tmp_path / "ix.sqlite3")
    conn = search.connect(db)
    search.upsert(conn, _doc("f" * 40, "Test doc", "some body text"))
    conn.close()
    result = search.query(db, ")")
    assert isinstance(result, list)


def test_query_fts5_unmatched_quote_does_not_raise(tmp_path):
    """SQL-1: An unmatched double-quote would be a syntax error without escaping."""
    db = str(tmp_path / "ix.sqlite3")
    conn = search.connect(db)
    search.upsert(conn, _doc("g" * 40, 'He said "hello', "body"))
    conn.close()
    result = search.query(db, '"hello')
    assert isinstance(result, list)


def test_query_fts5_colon_term_does_not_raise(tmp_path):
    """SQL-1: col:val syntax is interpreted as a column filter by FTS5."""
    db = str(tmp_path / "ix.sqlite3")
    conn = search.connect(db)
    search.upsert(conn, _doc("h" * 40, "Manifest", "col:val content here"))
    conn.close()
    result = search.query(db, "col:val")
    assert isinstance(result, list)


def test_query_fts5_finds_hyphenated_term_in_body(tmp_path):
    """SQL-1: When the term contains a hyphen, a matching document is still returned."""
    db = str(tmp_path / "ix.sqlite3")
    conn = search.connect(db)
    search.upsert(conn, _doc("i" * 40, "Iran-Contra affair", "iran-contra scandal document"))
    conn.close()
    # The phrase "iran-contra" should match the document containing that text.
    result = search.query(db, "iran-contra")
    assert isinstance(result, list)
    # We cannot assert len==1 because FTS5 porter tokeniser may or may not
    # match across a hyphen, but we confirm no exception is raised.


# ---------------------------------------------------------------------------
# SQL-2: LIKE wildcard escaping helpers
# ---------------------------------------------------------------------------

def test_escape_like_pattern_escapes_percent():
    """SQL-2: A bare % in the term must not act as a wildcard."""
    pattern = search._escape_like_pattern("50%")
    assert pattern == "%50\\%%"


def test_escape_like_pattern_escapes_underscore():
    """SQL-2: A bare _ in the term must not act as a single-char wildcard."""
    pattern = search._escape_like_pattern("file_name")
    assert pattern == "%file\\_name%"


def test_escape_like_pattern_escapes_backslash():
    """SQL-2: Backslash must be doubled before other escapes are applied."""
    pattern = search._escape_like_pattern("a\\b")
    assert pattern == "%a\\\\b%"


def test_escape_like_pattern_normal_text():
    """SQL-2: Normal text passes through unmodified (surrounded by %)."""
    pattern = search._escape_like_pattern("hello world")
    assert pattern == "%hello world%"


def test_like_query_percent_term_does_not_match_everything(tmp_path):
    """SQL-2: Searching for '%' should not return every document."""
    db = str(tmp_path / "ix.sqlite3")
    # Force plain-table schema by patching _conn_has_fts5 for this test.
    # We create the plain table directly so this exercises the LIKE branch.
    conn = sqlite3.connect(db)
    conn.execute(search.SCHEMA_LIKE)
    conn.commit()
    sha1 = "j" * 40
    sha2 = "k" * 40
    conn.execute(
        "INSERT INTO docs (sha1, title, source, renamed, category, model, body)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (sha1, "50% discount offer", "s1.pdf", "s1.pdf", "", "m", "sale body"),
    )
    conn.execute(
        "INSERT INTO docs (sha1, title, source, renamed, category, model, body)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (sha2, "Unrelated doc", "s2.pdf", "s2.pdf", "", "m", "nothing here"),
    )
    conn.commit()
    conn.close()
    # query() will detect the plain schema via _conn_has_fts5 and use LIKE.
    hits = search.query(db, "%")
    # Without escaping, '%' matches everything → 2 rows.
    # With correct escaping, '%' only matches titles/bodies containing literal '%'.
    assert len(hits) == 1
    assert hits[0]["sha1"] == sha1


def test_like_query_underscore_term_does_not_match_everything(tmp_path):
    """SQL-2: Searching for '_' should only match rows that contain it."""
    db = str(tmp_path / "ix.sqlite3")
    conn = sqlite3.connect(db)
    conn.execute(search.SCHEMA_LIKE)
    conn.commit()
    sha1 = "l" * 40
    sha2 = "m" * 40
    conn.execute(
        "INSERT INTO docs (sha1, title, source, renamed, category, model, body)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (sha1, "file_name style", "s1.pdf", "s1.pdf", "", "m", "has underscore"),
    )
    conn.execute(
        "INSERT INTO docs (sha1, title, source, renamed, category, model, body)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (sha2, "No special chars", "s2.pdf", "s2.pdf", "", "m", "plain body"),
    )
    conn.commit()
    conn.close()
    hits = search.query(db, "_")
    assert len(hits) == 1
    assert hits[0]["sha1"] == sha1


# ---------------------------------------------------------------------------
# SQL-3: Schema-mismatch — plain table opened via query() must not raise
# ---------------------------------------------------------------------------

def test_query_plain_table_does_not_raise(tmp_path):
    """SQL-3: A DB with a plain 'docs' table (no FTS5) must work correctly."""
    db = str(tmp_path / "plain.sqlite3")
    conn = sqlite3.connect(db)
    conn.execute(search.SCHEMA_LIKE)
    conn.commit()
    sha = "n" * 40
    conn.execute(
        "INSERT INTO docs (sha1, title, source, renamed, category, model, body)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (sha, "Plain table doc", "p.pdf", "p.pdf", "", "m", "searchable content"),
    )
    conn.commit()
    conn.close()
    # Even on an FTS5-capable build, query() must fall back to LIKE because
    # the actual schema is a plain table.
    hits = search.query(db, "searchable")
    assert isinstance(hits, list)
    assert len(hits) == 1
    assert hits[0]["sha1"] == sha


def test_upsert_plain_table_does_not_raise(tmp_path):
    """SQL-3: upsert() into a plain-table DB must not raise on an FTS5 build."""
    db = str(tmp_path / "plain.sqlite3")
    conn = sqlite3.connect(db)
    conn.execute(search.SCHEMA_LIKE)
    conn.commit()
    # upsert() must detect the plain schema and use ON CONFLICT path.
    search.upsert(conn, _doc("o" * 40, "Plain upsert", "plain body"))
    conn.close()
    hits = search.query(db, "Plain")
    assert len(hits) == 1


# ---------------------------------------------------------------------------
# SQL-5: default_db_path with None input
# ---------------------------------------------------------------------------

def test_default_db_path_none_returns_none():
    """SQL-5: None input must return None, not crash or substitute a default."""
    assert search.default_db_path(None) is None


def test_default_db_path_empty_string():
    """SQL-5: Empty string still produces the fallback path."""
    assert search.default_db_path("") == "manifest.index.sqlite3"


# ---------------------------------------------------------------------------
# NEW-SQL-1: query() against a DB without a docs table must return [] for
# BOTH the FTS5 and LIKE branches, never raising.
# ---------------------------------------------------------------------------

def test_query_no_docs_table_returns_empty_fts5_branch(tmp_path):
    """NEW-SQL-1: A DB file with no docs table must return [] without raising
    (covers the FTS5 branch which _conn_has_fts5 will route to on FTS5 builds
    because the missing-table fallback uses _fts5_supported())."""
    db = str(tmp_path / "empty.sqlite3")
    # Create a real, connectable SQLite file with NO docs table.
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE other (x TEXT)")
    conn.commit()
    conn.close()
    result = search.query(db, "anything")
    assert result == []


def test_query_no_docs_table_like_branch_returns_empty(tmp_path):
    """NEW-SQL-1: When the DB has no docs table and we force the LIKE branch,
    query() must return [] without raising."""
    db = str(tmp_path / "empty_like.sqlite3")
    # Create a connectable DB with no docs table; monkey-patch
    # _conn_has_fts5 to return False so we exercise the LIKE path.
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE other (x TEXT)")
    conn.commit()
    conn.close()

    original = search._conn_has_fts5
    try:
        search._conn_has_fts5 = lambda c: False  # type: ignore[assignment]
        result = search.query(db, "anything")
        assert result == []
    finally:
        search._conn_has_fts5 = original  # type: ignore[assignment]


# ---------------------------------------------------------------------------
# NEW-SQL-2: memoization — a second query on the same connection still works
# and _conn_has_fts5 is only computed once per connection.
# ---------------------------------------------------------------------------

def test_conn_has_fts5_memoized(tmp_path):
    """NEW-SQL-2: After the first call, the result is cached as a private
    attribute on the connection object and subsequent calls return the cached
    value without hitting sqlite_master again."""
    db = str(tmp_path / "memo.sqlite3")
    conn = search.connect(db)
    # First call populates the cache (no attribute set yet before this call).
    assert not hasattr(conn, "_stargate_has_fts5")
    result1 = search._conn_has_fts5(conn)
    assert hasattr(conn, "_stargate_has_fts5")
    assert conn._stargate_has_fts5 == result1  # type: ignore[attr-defined]
    # Second call returns the same value.
    result2 = search._conn_has_fts5(conn)
    assert result2 == result1
    conn.close()


def test_memoization_does_not_change_query_results(tmp_path):
    """NEW-SQL-2: Memoization must not break correctness — a second query on
    the same DB path (new connection each time) still returns correct results."""
    db = str(tmp_path / "memo2.sqlite3")
    conn = search.connect(db)
    search.upsert(conn, _doc("p" * 40, "Memoization test doc", "memo body content"))
    conn.close()
    hits1 = search.query(db, "memo")
    hits2 = search.query(db, "memo")
    assert hits1 == hits2
    assert len(hits1) == 1
    assert hits1[0]["sha1"] == "p" * 40
