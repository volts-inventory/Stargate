"""Content-addressed output layout.

When ``--cas`` is set the pipeline routes every successful rename into

    {output_dir}/{sha1[:2]}/{sha1}.pdf

and drops a friendly pointer at

    {output_dir}/by-title/{stem}.pdf

so the archive is browsable both by content (immutable) and by title (human).
The pointer is a relative symlink; on filesystems that disallow symlinks
(rare on the macOS/Linux platforms Stargate supports) it falls back to a
plain copy.

The CAS file is the canonical record -- it is what the manifest stores, what
``verify`` checks, and what ``undo`` removes. The by-title pointer is
supplementary; it may dangle after an undo and that is fine.
"""
import os
import shutil
from typing import Tuple

BY_TITLE_DIR = "by-title"


def cas_rel(sha1: str) -> str:
    """Return the manifest-relative path for a given sha (always two-segment)."""
    if len(sha1) < 3:
        # A sha shorter than the prefix cannot produce a distinct path -- every
        # such value would collapse into the same bucket and silently overwrite
        # unrelated blobs. Refuse it so callers must supply a real hash.
        raise ValueError(f"sha1 too short for CAS layout: {sha1!r}")
    return os.path.join(sha1[:2], f"{sha1}.pdf")


def place(
    source_path: str,
    output_dir: str,
    sha1: str,
    friendly_stem: str,
    *,
    dry_run: bool = False,
) -> Tuple[str, str]:
    """Copy ``source_path`` into the CAS, link a friendly pointer, return both.

    Returns ``(cas_rel_path, friendly_rel_path)`` -- both relative to
    ``output_dir`` so they can be stored in the manifest verbatim. The CAS
    write is idempotent; re-running on the same sha is a no-op.
    """
    rel = cas_rel(sha1)
    cas_path = os.path.join(output_dir, rel)
    if not dry_run:
        os.makedirs(os.path.dirname(cas_path), exist_ok=True)
        # Fast-path skip if the blob is already present, but never write
        # directly to cas_path: a crash mid-copy would leave a partial file
        # that the existence check would then trust forever. Copy to a temp
        # sibling and atomically rename it into place.
        if not os.path.exists(cas_path):
            tmp_path = f"{cas_path}.tmp-{os.getpid()}"
            try:
                shutil.copy(source_path, tmp_path)
                os.replace(tmp_path, cas_path)
            except BaseException:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
                raise
    friendly_rel = _link_by_title(output_dir, cas_path, friendly_stem, dry_run=dry_run)
    return rel, friendly_rel


def _link_by_title(output_dir: str, cas_path: str, stem: str, *, dry_run: bool) -> str:
    by_title = os.path.join(output_dir, BY_TITLE_DIR)
    if dry_run:
        candidate = os.path.join(by_title, f"{stem}.pdf")
        i = 2
        while os.path.lexists(candidate):
            candidate = os.path.join(by_title, f"{stem} ({i}).pdf")
            i += 1
        return os.path.relpath(candidate, output_dir)
    os.makedirs(by_title, exist_ok=True)
    i = 2
    candidate = os.path.join(by_title, f"{stem}.pdf")
    while True:
        if os.path.lexists(candidate):
            candidate = os.path.join(by_title, f"{stem} ({i}).pdf")
            i += 1
            continue
        target = os.path.relpath(cas_path, by_title)
        try:
            os.symlink(target, candidate)
        except FileExistsError:
            # A concurrent worker won this slot between our lexists check and
            # the symlink. Don't fall through to copy (that would clobber it) --
            # advance to the next suffix and retry.
            candidate = os.path.join(by_title, f"{stem} ({i}).pdf")
            i += 1
            continue
        except OSError:
            # Filesystem disallows symlinks (e.g. some network mounts).
            # Fall back to a copy, but do it collision-safely: a plain
            # shutil.copy is non-atomic and non-exclusive, so two concurrent
            # workers could clobber each other at the same by-title slot.
            # Exclusively create the candidate first; if it already exists
            # (a concurrent worker won the slot), advance the suffix and retry.
            try:
                fd = os.open(candidate, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
            except FileExistsError:
                candidate = os.path.join(by_title, f"{stem} ({i}).pdf")
                i += 1
                continue
            # Wrap fd in os.fdopen immediately so the raw fd is always owned
            # by a context manager, then open the source inside that block.
            # This guarantees the fd is closed even if opening the source
            # raises (which would leave the fd leaked in the old code).
            try:
                with os.fdopen(fd, "wb") as fdst:
                    with open(cas_path, "rb") as fsrc:
                        shutil.copyfileobj(fsrc, fdst)
            except BaseException:
                # Don't leave an empty/partial reservation behind on failure.
                # Guard the cleanup so a failed removal can't mask (replace)
                # the original exception that triggered it.
                if os.path.lexists(candidate):
                    try:
                        os.remove(candidate)
                    except OSError:
                        pass
                raise
        return os.path.relpath(candidate, output_dir)
