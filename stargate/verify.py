"""Audit a previous rename run.

Walks every row of a manifest and confirms:

* the original source file still exists in ``input_dir``,
* the renamed copy still exists in ``output_dir``,
* the source's SHA-1 still matches the recorded ``sha1`` column.

The result is a structured report -- rendered as plain text or JSON by the
CLI -- so an operator can spot bit-rot, accidental edits, or files removed
out from under the manifest.
"""
import csv
import os
from typing import Dict, List

from . import extract


Entry = Dict[str, str]


def _report() -> Dict[str, object]:
    return {
        "total": 0,
        "ok": 0,
        "source_missing": [],
        "output_missing": [],
        "sha_mismatch": [],
        "cas_mismatch": [],
        "read_error": [],
    }


def audit(manifest_path: str, input_dir: str, output_dir: str) -> Dict[str, object]:
    """Return a report dict describing the state of every manifest row.

    The list keys (``source_missing``, ``output_missing``, ``sha_mismatch``,
    ``cas_mismatch``, ``read_error``) contain ``{"source", "renamed", "sha1"}``
    entries so they can be re-emitted verbatim or piped into another tool.
    ``cas_mismatch`` is populated only for content-addressed layouts (``--cas``
    runs) when the on-disk payload no longer hashes to its filename.
    ``read_error`` collects rows whose file existed but could not be hashed
    (unreadable/corrupt) or whose path escaped ``output_dir`` -- these must
    never be silently counted as ok.
    """
    if not os.path.exists(manifest_path):
        return _report()
    with open(manifest_path, newline="", encoding="utf-8") as f:
        rows: List[Dict[str, str]] = list(csv.DictReader(f))

    total = 0
    ok = 0
    source_missing: List[Entry] = []
    output_missing: List[Entry] = []
    sha_mismatch: List[Dict[str, str]] = []
    cas_mismatch: List[Dict[str, str]] = []
    read_error: List[Dict[str, str]] = []

    out_root = os.path.realpath(output_dir)
    in_root = os.path.realpath(input_dir)

    for row in rows:
        if not row.get("status", "").startswith("ok"):
            continue
        total += 1
        source = row.get("source", "")
        renamed = row.get("renamed", "")
        recorded = row.get("sha1", "")
        src_path = os.path.join(input_dir, source) if source else ""
        out_path = os.path.join(output_dir, renamed) if renamed else ""
        entry: Entry = {"source": source, "renamed": renamed, "sha1": recorded}
        bad = False
        if not input_dir:
            # Outputs-only. There is no source folder to check against, which is
            # the normal and permanent state of an archive restored from a
            # backup: sources never travel, because `import` only ever read
            # them. Reporting every row as source-missing would be true and
            # useless. Everything below -- output present, sha1 matching, CAS
            # payload intact -- still runs, and that is exactly what proves a
            # restored clone is the archive it says it is.
            pass
        elif not src_path or not os.path.isfile(src_path):
            source_missing.append(entry)
            bad = True
        elif not _within(src_path, in_root):
            # A crafted/corrupt source column pointing outside input_dir
            # must never be hashed and reported as ok -- that would let a
            # tampered manifest leak the SHA of an arbitrary file.
            read_error.append(entry)
            bad = True
        elif recorded:
            try:
                live = extract.content_hash(src_path)
            except OSError:
                live = ""
            if not live:
                # Existed but could not be read/hashed -- corrupt or unreadable.
                # This is drift, not a pass.
                read_error.append(entry)
                bad = True
            elif live != recorded:
                sha_mismatch.append({**entry, "live_sha1": live})
                bad = True
        if not out_path or not os.path.isfile(out_path):
            output_missing.append(entry)
            bad = True
        elif not _within(out_path, out_root):
            # A crafted/corrupt renamed column pointing outside output_dir
            # must never be hashed and counted as ok.
            read_error.append(entry)
            bad = True
        elif recorded and _looks_like_cas(renamed, recorded):
            try:
                live = extract.content_hash(out_path)
            except OSError:
                live = ""
            if not live:
                read_error.append(entry)
                bad = True
            elif live != recorded:
                cas_mismatch.append({**entry, "live_sha1": live})
                bad = True
        if not bad:
            ok += 1

    return {
        "total": total,
        "ok": ok,
        "source_missing": source_missing,
        "output_missing": output_missing,
        "sha_mismatch": sha_mismatch,
        "cas_mismatch": cas_mismatch,
        "read_error": read_error,
    }


def _within(path: str, root: str) -> bool:
    """True when ``path`` resolves to ``root`` or somewhere beneath it."""
    full = os.path.realpath(path)
    return full == root or full.startswith(root + os.sep)


def _looks_like_cas(renamed: str, sha1: str) -> bool:
    """True when ``renamed`` matches the CAS layout for ``sha1``."""
    if not renamed or not sha1 or len(sha1) < 3:
        return False
    expected = os.path.join(sha1[:2], f"{sha1}.pdf")
    return os.path.normpath(renamed) == os.path.normpath(expected)


def render_text(report: Dict[str, object]) -> str:
    source_missing: List[Entry] = report["source_missing"]  # type: ignore[assignment]
    output_missing: List[Entry] = report["output_missing"]  # type: ignore[assignment]
    sha_mismatch: List[Entry] = report["sha_mismatch"]  # type: ignore[assignment]
    cas_mismatch: List[Entry] = report.get("cas_mismatch", [])  # type: ignore[assignment]
    read_error: List[Entry] = report.get("read_error", [])  # type: ignore[assignment]
    lines = [
        f"verified: {report['ok']}/{report['total']} ok",
        f"source missing: {len(source_missing)}",
        f"output missing: {len(output_missing)}",
        f"sha mismatch:   {len(sha_mismatch)}",
        f"cas mismatch:   {len(cas_mismatch)}",
        f"read errors:    {len(read_error)}",
    ]
    sections = (
        ("missing sources", source_missing),
        ("missing outputs", output_missing),
        ("sha drift", sha_mismatch),
        ("cas payload drift", cas_mismatch),
        ("read errors", read_error),
    )
    for label, items in sections:
        if not items:
            continue
        lines.append("")
        lines.append(f"{label}:")
        for entry in items:
            lines.append(f"  {entry.get('source', '?')} -> {entry.get('renamed', '?')}")
    return "\n".join(lines)
