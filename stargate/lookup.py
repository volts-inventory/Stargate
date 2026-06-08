"""Resolve user-facing identifiers (sha1 prefix, source filename) to a row.

Several read-only subcommands (``info``, ``tag``) accept either a sha1
prefix or the original source filename. This module owns the resolution so
those commands stay tiny and the matching rules stay consistent.
"""
import csv
import os
from typing import Dict, List, Optional


def load_rows(manifest_path: str) -> List[Dict[str, str]]:
    if not manifest_path or not os.path.exists(manifest_path):
        return []
    with open(manifest_path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def resolve(rows: List[Dict[str, str]], token: str) -> Dict[str, str]:
    """Return the single row matching ``token``.

    A token is a sha1 prefix when it parses as hex of length 4-40; otherwise
    it is matched against the ``source`` column exactly. Ambiguous prefixes
    and zero-match tokens raise ``LookupError`` so the CLI can surface a
    clean error message rather than a Python traceback.
    """
    token = (token or "").strip()
    if not token:
        raise LookupError("empty identifier")
    candidates: List[Dict[str, str]] = []
    if _looks_hex(token):
        candidates = [r for r in rows if r.get("sha1", "").startswith(token)]
    if not candidates:
        candidates = [r for r in rows if r.get("source", "") == token]
    if not candidates:
        raise LookupError(f"no manifest row matches {token!r}")
    if len(candidates) > 1:
        shas = ", ".join(sorted({c.get("sha1", "")[:12] for c in candidates}))
        raise LookupError(f"{token!r} is ambiguous; matched: {shas}")
    return candidates[0]


def resolve_sha(manifest_path: str, token: str) -> str:
    """Convenience wrapper returning just the sha for ``token``."""
    row = resolve(load_rows(manifest_path), token)
    return row.get("sha1", "")


def _looks_hex(token: str) -> bool:
    if len(token) < 4 or len(token) > 40:
        return False
    try:
        int(token, 16)
        return True
    except ValueError:
        return False


def find_by_sha(manifest_path: str, sha1: str) -> Optional[Dict[str, str]]:
    for row in load_rows(manifest_path):
        if row.get("sha1", "") == sha1:
            return row
    return None
