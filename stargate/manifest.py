"""CSV manifest of original -> renamed files.

Writes are performed from the main process (workers return rows via the pool),
so no cross-process locking is needed.
"""
import csv
import os
from typing import Dict, Mapping

FIELDS = ["source", "renamed", "sha1", "category", "model", "status"]
Row = Dict[str, str]


def load(path: str) -> Dict[str, Row]:
    """Return a dict keyed by sha1 of previous manifest rows, or {} if absent."""
    if not path or not os.path.exists(path):
        return {}
    out: Dict[str, Row] = {}
    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            sha = row.get("sha1") or ""
            if sha:
                out[sha] = row
    return out


def append(path: str, row: Mapping[str, str]) -> None:
    """Append a single row, creating the file with a header if needed."""
    if not path:
        return
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        # Decide the header from the post-open file position rather than a
        # prior existence check: two concurrent starters could both see the
        # file as absent and each write a header, producing a double header
        # that breaks parsing. tell() == 0 means we are the first writer.
        if f.tell() == 0:
            w.writeheader()
        w.writerow({k: row.get(k, "") for k in FIELDS})
