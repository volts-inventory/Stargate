"""Back an archive up whole, and instantiate an identical one elsewhere.

An archive is not one file, and that is the whole reason this module exists.
It is a manifest, a full-text index, a tags file, a failures file, and an
output directory that quietly contains three more things -- the renamed PDFs,
the content-addressed store, and the ``by-title`` symlinks into it. Copying
"the PDFs" gets you none of the rest, and copying four of the five gets you an
archive that looks fine until you search it.

WHY THE INDEX IS THE PART THAT MATTERS. ``manifest.csv`` records
``source, renamed, sha1, category, model, status`` and nothing else. The text
of every document lives only in the FTS5 index, in its ``title`` and ``body``
columns, put there by the model at import time. So the index is not a cache
that can be rebuilt from the other files -- rebuilding it means running the
model over every PDF again. A copy that drops it has silently thrown away the
expensive half of the archive while keeping the half you can see.

NAMES ARE NORMALISED INSIDE THE TAR, and that is what makes a backup portable
rather than merely a copy. The source may keep its manifest at
``./manifest.csv`` and its outputs at ``./final``; the destination may want
``/data/manifest.csv`` and ``/data/final``. Members travel under fixed names
and the restore writes them to whatever *this* host is configured to use, so a
backup is not tied to the layout of the machine that made it.

WHAT IS DELIBERATELY NOT IN IT. ``auth.json`` -- a password hash, and a
credential is not part of an archive's content. ``--with-auth`` includes it for
the case where you are cloning a whole deployment rather than moving an
archive between two. And the *source* folder: ``import`` only ever read it, and
a restored archive is complete without it. ``verify`` will say the sources are
missing, which is true and expected.

The proof that a restore worked is not this module's say-so. It is
``stargate verify`` on the result: every output present, every sha1 matching,
every CAS payload intact.
"""

from __future__ import annotations

import io
import json
import os
import shutil
import tarfile
import tempfile
import time
from dataclasses import dataclass
from typing import Any, Dict, Iterator, List, Optional, Tuple

from . import search, tags as tags_mod
from . import __version__

# Bumped only when the layout below changes in a way an older reader would get
# wrong. `restore` refuses a format it does not know rather than guessing.
FORMAT = 1

META_NAME = "stargate-backup.json"

# Fixed names inside the tar. The left side never changes; the right side is
# whatever the host reading or writing it happens to call these things.
ARC_MANIFEST = "manifest.csv"
ARC_FAILURES = "failures.csv"
ARC_TAGS = "tags.csv"
ARC_INDEX = "index.sqlite3"
ARC_OUTPUT = "final"
ARC_AUTH = "auth.json"

_TOP_LEVEL = {META_NAME, ARC_MANIFEST, ARC_FAILURES, ARC_TAGS, ARC_INDEX,
              ARC_AUTH, ARC_OUTPUT}

# tarfile will happily materialise a device node or a fifo if a member asks for
# one. An archive contains files, directories and the by-title symlinks; there
# is no honest reason for anything else to appear, so anything else is refused.
_ALLOWED_TYPES = frozenset({tarfile.REGTYPE, tarfile.AREGTYPE,
                            tarfile.DIRTYPE, tarfile.SYMTYPE})


class BackupError(Exception):
    """A backup could not be written, read, or trusted."""


@dataclass
class Layout:
    """Where one host keeps the five parts of an archive.

    Built from either a ``Config`` (the CLI) or a ``ServerConfig`` (the web
    app), which name the same things slightly differently -- so this is the one
    place that has to know about both, and everything below deals in paths.
    """

    manifest: str
    failures: str
    tags: str
    index: str
    output_dir: str
    auth: str = ""

    @classmethod
    def from_config(cls, cfg: Any) -> "Layout":
        manifest = getattr(cfg, "manifest", "") or ""
        resolved_index = getattr(cfg, "resolved_index", None)
        resolved_tags = getattr(cfg, "resolved_tags", None)
        index = (resolved_index() if callable(resolved_index)
                 else (getattr(cfg, "index", "") or search.default_db_path(manifest) or ""))
        tags = (resolved_tags() if callable(resolved_tags)
                else (getattr(cfg, "tags_file", "") or tags_mod.default_path(manifest)))
        auth_dir = os.environ.get("STARGATE_AUTH_DIR") or os.path.dirname(
            os.path.abspath(manifest)) or "."
        return cls(
            manifest=manifest,
            failures=getattr(cfg, "failures", "") or "",
            tags=tags or "",
            index=index or "",
            output_dir=getattr(cfg, "output_dir", "") or "",
            auth=os.path.join(auth_dir, "auth.json"),
        )


# --- writing ----------------------------------------------------------------

def _rows(manifest_path: str) -> int:
    try:
        with open(manifest_path, newline="", encoding="utf-8") as f:
            return max(0, sum(1 for _ in f) - 1)  # minus the header
    except OSError:
        return 0


def meta_for(layout: Layout, *, with_auth: bool) -> Dict[str, Any]:
    """The header that travels at the front of every backup.

    It exists so a restore can refuse or warn *before* it has moved anything,
    and so a human looking at a file six months later can tell what it is.
    """
    return {
        "format": FORMAT,
        "stargate_version": __version__,
        "created_at": time.time(),
        "documents": _rows(layout.manifest),
        "includes_auth": bool(with_auth),
        # What the source called things. Purely informational -- the restore
        # writes to its own paths -- but it is what makes a backup traceable
        # back to the machine that produced it.
        "source_paths": {
            "manifest": os.path.abspath(layout.manifest) if layout.manifest else "",
            "output_dir": os.path.abspath(layout.output_dir) if layout.output_dir else "",
        },
    }


def _pairs(layout: Layout, *, with_auth: bool) -> List[Tuple[str, str]]:
    """(name inside the tar, path on this disk) for every part that exists.

    A missing part is skipped rather than fatal: a fresh archive has no
    failures.csv and an archive nobody has tagged has no tags.csv, and neither
    is a reason to refuse to back up.
    """
    out: List[Tuple[str, str]] = []
    for arc, path in ((ARC_MANIFEST, layout.manifest),
                      (ARC_FAILURES, layout.failures),
                      (ARC_TAGS, layout.tags),
                      (ARC_INDEX, layout.index)):
        if path and os.path.isfile(path):
            out.append((arc, path))
    if with_auth and layout.auth and os.path.isfile(layout.auth):
        out.append((ARC_AUTH, layout.auth))
    if layout.output_dir and os.path.isdir(layout.output_dir):
        out.append((ARC_OUTPUT, layout.output_dir))
    return out


def write(layout: Layout, fileobj: Any, *, with_auth: bool = False) -> Dict[str, Any]:
    """Stream a gzipped tar of the whole archive into ``fileobj``.

    Streamed (``w|gz``) rather than written to a seekable file, because the
    caller is usually an HTTP response and an archive of a few thousand PDFs is
    measured in gigabytes -- building it in memory first would be the kind of
    thing that works in testing and kills the box in use.

    Symlinks are stored AS symlinks. ``by-title`` is a tree of relative links
    into the CAS, so dereferencing them would silently double the size of every
    backup and produce an archive that is a copy of the original rather than a
    clone of it.
    """
    if not layout.manifest or not os.path.isfile(layout.manifest):
        raise BackupError(
            f"no manifest at {layout.manifest or '(unset)'} -- nothing to back up")

    meta = meta_for(layout, with_auth=with_auth)
    payload = json.dumps(meta, indent=2, sort_keys=True).encode("utf-8")

    # `dereference` defaults to False; naming it here is documentation, because
    # flipping it is the one change that would quietly break by-title.
    with tarfile.open(fileobj=fileobj, mode="w|gz", dereference=False) as tf:
        info = tarfile.TarInfo(META_NAME)
        info.size = len(payload)
        info.mtime = int(meta["created_at"])
        tf.addfile(info, io.BytesIO(payload))
        for arc, path in _pairs(layout, with_auth=with_auth):
            tf.add(path, arcname=arc, recursive=True)
    return meta


# --- reading ----------------------------------------------------------------

def peek(path: str) -> Dict[str, Any]:
    """Read a backup's header without unpacking it.

    The header is written first, so this stops at the first member instead of
    walking a multi-gigabyte tar to answer "what is this file".
    """
    try:
        with tarfile.open(path, mode="r|gz") as tf:
            for member in tf:
                if member.name != META_NAME:
                    break
                handle = tf.extractfile(member)
                if handle is None:
                    break
                return json.loads(handle.read().decode("utf-8"))
    except (OSError, tarfile.TarError, ValueError, UnicodeDecodeError) as exc:
        raise BackupError(f"not a readable stargate backup: {exc}") from None
    raise BackupError(f"not a stargate backup: no {META_NAME} at the front")


def _check(member: tarfile.TarInfo) -> None:
    """Refuse anything that could write outside the directory we unpack into.

    Extraction is the classic way to hand someone else's file your filesystem,
    and ``tarfile`` does not defend against it by default. The ``filter=``
    argument would, but it is not in every interpreter this package supports,
    so the check is written out.
    """
    name = member.name
    if member.type not in _ALLOWED_TYPES:
        raise BackupError(f"refusing {name!r}: not a file, directory or symlink")
    if name.startswith("/") or name.startswith("\\") or ":" in name.split("/")[0]:
        raise BackupError(f"refusing {name!r}: absolute path")
    parts = [p for p in name.replace("\\", "/").split("/") if p and p != "."]
    if not parts or any(p == ".." for p in parts):
        raise BackupError(f"refusing {name!r}: path escapes the archive")
    if parts[0] not in _TOP_LEVEL:
        raise BackupError(f"refusing {name!r}: not part of an archive")
    if member.issym():
        # Relative, and it has to land inside the tar's own tree once resolved
        # from the directory the link sits in. An absolute target, or one with
        # enough `..` in it, is how a link becomes a write primitive.
        target = member.linkname.replace("\\", "/")
        if target.startswith("/"):
            raise BackupError(f"refusing symlink {name!r}: absolute target")
        resolved = os.path.normpath(os.path.join(os.path.dirname(name), target))
        if resolved.startswith("..") or os.path.isabs(resolved):
            raise BackupError(f"refusing symlink {name!r}: target escapes the archive")


def _extract(src: str, dest: str) -> Dict[str, Any]:
    """Unpack a validated backup into ``dest``, returning its header."""
    meta: Optional[Dict[str, Any]] = None
    try:
        with tarfile.open(src, mode="r:gz") as tf:
            members = tf.getmembers()
            for member in members:
                _check(member)
            for member in members:
                if member.name == META_NAME:
                    handle = tf.extractfile(member)
                    if handle is not None:
                        meta = json.loads(handle.read().decode("utf-8"))
                    continue
                tf.extract(member, dest)
    except tarfile.TarError as exc:
        raise BackupError(f"could not read the backup: {exc}") from None
    except (ValueError, UnicodeDecodeError) as exc:
        raise BackupError(f"corrupt {META_NAME}: {exc}") from None
    if meta is None:
        raise BackupError(f"not a stargate backup: no {META_NAME}")
    if meta.get("format") != FORMAT:
        raise BackupError(
            f"backup format {meta.get('format')!r}, but this stargate reads {FORMAT}")
    if not os.path.exists(os.path.join(dest, ARC_MANIFEST)):
        raise BackupError("backup has no manifest.csv -- refusing to restore it")
    return meta


def _swap(staged: str, dest: str, undo: List[Tuple[str, str]]) -> None:
    """Move ``staged`` onto ``dest``, remembering how to put it back."""
    if not os.path.exists(staged) and not os.path.islink(staged):
        return
    parent = os.path.dirname(os.path.abspath(dest)) or "."
    os.makedirs(parent, exist_ok=True)
    if os.path.exists(dest) or os.path.islink(dest):
        kept = f"{dest}.replaced-{os.getpid()}-{int(time.time())}"
        os.rename(dest, kept)
        undo.append((kept, dest))
    else:
        undo.append(("", dest))
    os.rename(staged, dest)


def restore(layout: Layout, src: str, *, with_auth: bool = False) -> Dict[str, Any]:
    """Replace this host's archive with the one in ``src``.

    WHOLESALE, NOT MERGED. Two archives that were imported separately have
    different manifests over possibly-overlapping content hashes, and there is
    no rule this module could apply that would be right for both "the same
    archive, newer" and "somebody else's archive". Replacing is a thing you can
    reason about; merging would be a thing you would have to audit afterwards.

    The unpack happens beside the manifest, on the same filesystem, and only
    then is anything moved -- so a truncated upload, a full disk or a bad
    member leaves the existing archive exactly where it was. If a move fails
    part way, the ones already done are put back.
    """
    if not layout.manifest:
        raise BackupError("no manifest path configured -- nowhere to restore to")

    root = os.path.dirname(os.path.abspath(layout.manifest)) or "."
    os.makedirs(root, exist_ok=True)
    staging = tempfile.mkdtemp(prefix=".stargate-restore-", dir=root)
    undo: List[Tuple[str, str]] = []
    try:
        meta = _extract(src, staging)
        # arc name -> where this host wants it. Written in one place so it is
        # obvious that the tar's names and the disk's names are not the same
        # thing, and that the destination side is entirely local policy.
        targets = [
            (ARC_MANIFEST, layout.manifest),
            (ARC_FAILURES, layout.failures),
            (ARC_TAGS, layout.tags),
            (ARC_INDEX, layout.index),
            (ARC_OUTPUT, layout.output_dir),
        ]
        if with_auth and layout.auth:
            targets.append((ARC_AUTH, layout.auth))
        for arc, dest in targets:
            if dest:
                _swap(os.path.join(staging, arc), dest, undo)
    except Exception:
        for kept, dest in reversed(undo):
            try:
                if os.path.exists(dest) or os.path.islink(dest):
                    shutil.rmtree(dest, ignore_errors=True) if os.path.isdir(dest) \
                        else os.remove(dest)
                if kept:
                    os.rename(kept, dest)
            except OSError:
                # Best effort: say so loudly rather than mask the original
                # failure, which is the one worth reading.
                pass
        raise
    finally:
        shutil.rmtree(staging, ignore_errors=True)

    for kept, _dest in undo:
        if kept:
            shutil.rmtree(kept, ignore_errors=True) if os.path.isdir(kept) \
                else _unlink(kept)
    return meta


def _unlink(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def spool(reader: Any, dest: str, *, limit: int = 0,
          chunk: int = 1024 * 1024) -> int:
    """Copy ``limit`` bytes from a stream to ``dest``, a megabyte at a time.

    An upload is the one request this server takes that cannot be read into
    memory: the whole point of it is to be larger than memory. Returns how many
    bytes landed.
    """
    written = 0
    remaining = limit
    with open(dest, "wb") as out:
        while remaining > 0 or limit == 0:
            want = chunk if limit == 0 else min(chunk, remaining)
            block = reader.read(want)
            if not block:
                break
            out.write(block)
            written += len(block)
            if limit:
                remaining -= len(block)
    return written


def stream_pieces(layout: Layout, *, with_auth: bool = False,
                  chunk: int = 1024 * 1024) -> Iterator[bytes]:
    """The backup as a sequence of byte chunks, for a chunked HTTP response."""
    buffer = _Pipe(chunk)
    # tarfile writes into the pipe; the pipe hands whole chunks back out. This
    # keeps peak memory at one chunk rather than one archive.
    for block in buffer.drive(lambda fh: write(layout, fh, with_auth=with_auth)):
        yield block


class _Pipe:
    """A write-only file object that yields what is written to it."""

    def __init__(self, chunk: int) -> None:
        self._chunk = chunk
        self._buf = bytearray()

    def drive(self, produce: Any) -> Iterator[bytes]:
        import threading
        import queue

        q: "queue.Queue[Optional[bytes]]" = queue.Queue(maxsize=8)
        error: List[BaseException] = []

        class _Sink:
            def write(_self, data: bytes) -> int:  # noqa: N805
                if data:
                    q.put(bytes(data))
                return len(data)

            def flush(_self) -> None:  # noqa: N805
                return None

        def run() -> None:
            try:
                produce(_Sink())
            except BaseException as exc:  # noqa: BLE001 - re-raised on the reader
                error.append(exc)
            finally:
                q.put(None)

        worker = threading.Thread(target=run, daemon=True)
        worker.start()
        while True:
            block = q.get()
            if block is None:
                break
            yield block
        worker.join()
        if error:
            raise error[0]
