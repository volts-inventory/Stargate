"""Reverse a renaming run by removing copied files and pruning the manifest.

Given a manifest produced by ``stargate rename``, this:

* deletes each successfully-renamed file under ``output_dir`` (rows whose
  ``status`` starts with ``ok``); silently skips ones already missing
* rewrites the manifest with the surviving rows
* leaves originals in ``input_dir`` untouched -- the rename pipeline only
  copies, so there is nothing to restore there
"""
import csv
import logging
import os
from typing import Dict, List

from . import manifest, sidecar

log = logging.getLogger(__name__)


def revert(manifest_path: str, output_dir: str, dry_run: bool = False) -> Dict[str, int]:
    """Remove every ok row's renamed file. Returns counts of removed/missing/kept."""
    if not os.path.exists(manifest_path):
        log.info("no manifest at %s; nothing to undo", manifest_path)
        return {"removed": 0, "missing": 0, "kept": 0, "skipped": 0}

    with open(manifest_path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    root = os.path.realpath(output_dir)
    removed = 0
    missing = 0
    skipped = 0
    kept_rows: List[Dict[str, str]] = []
    for row in rows:
        status = row.get("status", "")
        rel = row.get("renamed", "")
        if status.startswith("ok") and rel:
            full = os.path.realpath(os.path.join(output_dir, rel))
            # A crafted/corrupt manifest row (e.g. renamed = "../../etc/x")
            # must never let us delete outside output_dir. Keep the row so a
            # later, fixed run still sees it, and don't touch the filesystem.
            if not (full == root or full.startswith(root + os.sep)):
                log.warning(
                    "skipping row escaping output dir: %r -> %s", rel, full
                )
                skipped += 1
                kept_rows.append(row)
                continue
            if os.path.exists(full):
                if not dry_run:
                    os.remove(full)
                    side = sidecar.path_for(output_dir, rel)
                    if os.path.exists(side):
                        os.remove(side)
                        log.info("removed sidecar %s", side)
                removed += 1
                log.info("removed %s", full)
            else:
                # The renamed PDF is already gone, but an orphan .json sidecar
                # may linger; remove it too so it doesn't accumulate. The row
                # already passed the containment guard above.
                if not dry_run:
                    side = sidecar.path_for(output_dir, rel)
                    if os.path.exists(side):
                        os.remove(side)
                        log.info("removed sidecar %s", side)
                missing += 1
                log.info("missing (already gone): %s", full)
        else:
            kept_rows.append(row)

    if not dry_run:
        if kept_rows:
            # Write to a temp sibling and atomically replace, so a crash
            # mid-write cannot truncate/corrupt the manifest after files are
            # already deleted -- the old manifest survives until the new one
            # is complete on disk.
            tmp_path = manifest_path + ".tmp"
            try:
                with open(tmp_path, "w", newline="", encoding="utf-8") as f:
                    writer = csv.DictWriter(f, fieldnames=manifest.FIELDS)
                    writer.writeheader()
                    for row in kept_rows:
                        writer.writerow({k: row.get(k, "") for k in manifest.FIELDS})
                os.replace(tmp_path, manifest_path)
            except BaseException:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
                raise
        else:
            os.remove(manifest_path)

    return {
        "removed": removed,
        "missing": missing,
        "kept": len(kept_rows),
        "skipped": skipped,
    }
