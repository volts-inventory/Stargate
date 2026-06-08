"""Find -- and optionally delete -- duplicate PDFs in an input directory.

A duplicate set is two or more files in ``input_dir`` that share a sha1.
The first member of each set (lexicographic order) is treated as the
keeper; the rest are flagged for removal. ``--apply`` actually deletes;
without it the scan is a dry run and prints a report.

This is operator-grade housekeeping, separate from the rename pipeline's
in-flight dedup: it does not touch the manifest and is safe to run on
inboxes Stargate has never seen.
"""
import glob
import os
from collections import defaultdict
from typing import Dict, List

from . import extract


def scan(input_dir: str, include: str = "*.pdf") -> Dict[str, List[str]]:
    """Return ``{sha1: [path, ...]}`` for every file matched by ``include``.

    Paths are sorted within each bucket so the first entry is a deterministic
    keeper. Files that fail to hash (read errors) are skipped silently --
    callers can re-run when the underlying issue is fixed.
    """
    pattern = include or "*.pdf"
    buckets: Dict[str, List[str]] = defaultdict(list)
    for path in glob.glob(os.path.join(input_dir, pattern)):
        if not os.path.isfile(path):
            continue
        try:
            sha = extract.content_hash(path)
        except OSError:
            continue
        buckets[sha].append(path)
    return {sha: sorted(paths) for sha, paths in buckets.items() if len(paths) > 1}


def plan_removals(buckets: Dict[str, List[str]]) -> List[str]:
    """Return every duplicate path that would be removed (keeps the first)."""
    out: List[str] = []
    for paths in buckets.values():
        out.extend(paths[1:])
    return out


def apply_removals(paths: List[str]) -> Dict[str, int]:
    """Delete each path; returns ``{"removed": n, "missing": n}`` counts."""
    removed = 0
    missing = 0
    for p in paths:
        if not os.path.isfile(p):
            missing += 1
            continue
        os.remove(p)
        removed += 1
    return {"removed": removed, "missing": missing}


def render_text(buckets: Dict[str, List[str]], apply: bool = False) -> str:
    if not buckets:
        return "no duplicates"
    lines = [f"found {len(buckets)} duplicate set(s):"]
    for sha, paths in sorted(buckets.items()):
        lines.append(f"  {sha[:12]} ({len(paths)} files)")
        for i, p in enumerate(paths):
            tag = "keep" if i == 0 else ("removed" if apply else "would remove")
            lines.append(f"    [{tag}] {os.path.basename(p)}")
    return "\n".join(lines)
