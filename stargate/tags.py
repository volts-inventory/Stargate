"""User-defined tags for manifest rows.

Tags live in a CSV next to the manifest (``tags.csv`` by default). Each row
is a ``(sha1, tag)`` pair, which makes the relation many-to-many: one sha
may carry multiple tags and one tag may apply to many sha values. The file
is rewritten in full on every mutation -- the dataset is small (one row per
document) so atomic rewrites are cheaper than thinking about partial
appends.

Tags are intentionally a sidecar to the rename manifest: they do not change
``manifest.csv`` schema, so adding or revoking the feature never breaks an
existing archive.
"""
import csv
import os
from typing import Dict, Iterable, List, Set, Tuple

FIELDS = ["sha1", "tag"]


def default_path(manifest_path: str) -> str:
    """Co-locate tags with their manifest so they travel together."""
    parent = os.path.dirname(manifest_path) or "."
    return os.path.join(parent, "tags.csv")


def load(path: str) -> Dict[str, Set[str]]:
    """Return ``{sha1: {tag, ...}}``; missing file yields an empty dict."""
    out: Dict[str, Set[str]] = {}
    if not path or not os.path.exists(path):
        return out
    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            sha = (row.get("sha1") or "").strip()
            tag = (row.get("tag") or "").strip()
            if not sha or not tag:
                continue
            out.setdefault(sha, set()).add(tag)
    return out


def _write(path: str, data: Dict[str, Set[str]]) -> None:
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        for sha in sorted(data):
            for tag in sorted(data[sha]):
                w.writerow({"sha1": sha, "tag": tag})


def add(path: str, sha1: str, tags: Iterable[str]) -> Set[str]:
    """Attach ``tags`` to ``sha1``. Returns the row's tag set after the change."""
    data = load(path)
    bucket = data.setdefault(sha1, set())
    bucket.update(t.strip() for t in tags if t.strip())
    _write(path, data)
    return set(bucket)


def remove(path: str, sha1: str, tags: Iterable[str]) -> Set[str]:
    """Detach ``tags`` from ``sha1``. Empty rows are pruned."""
    data = load(path)
    if sha1 not in data:
        return set()
    bucket = data[sha1]
    for t in tags:
        bucket.discard(t.strip())
    if not bucket:
        del data[sha1]
    _write(path, data)
    return set(bucket)


def for_sha(path: str, sha1: str) -> Set[str]:
    return load(path).get(sha1, set())


def all_pairs(path: str) -> List[Tuple[str, str]]:
    """Flat ``[(sha1, tag), ...]`` list sorted for stable output."""
    data = load(path)
    out: List[Tuple[str, str]] = []
    for sha in sorted(data):
        for tag in sorted(data[sha]):
            out.append((sha, tag))
    return out
