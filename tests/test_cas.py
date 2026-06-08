"""Tests for the content-addressed output layout (--cas)."""
import os
from unittest import mock

import pytest

from stargate import cas, cli


def _write(path, payload=b"hello"):
    with open(path, "wb") as f:
        f.write(payload)


def test_cas_rel_uses_first_two_sha_chars():
    sha = "abc123def456"
    assert cas.cas_rel(sha) == os.path.join("ab", f"{sha}.pdf")


def test_cas_rel_raises_on_short_sha():
    # A sha shorter than the prefix would collapse distinct files into one
    # bucket -- callers must supply a real hash.
    with pytest.raises(ValueError):
        cas.cas_rel("")
    with pytest.raises(ValueError):
        cas.cas_rel("ab")


def test_place_copies_to_cas_and_links_friendly(tmp_path):
    src = tmp_path / "src.pdf"
    _write(src, b"bytes")
    out = tmp_path / "out"
    out.mkdir()
    rel, friendly = cas.place(str(src), str(out), "deadbeef" * 5, "My-Title")
    assert os.path.isfile(out / rel)
    assert os.path.lexists(out / friendly)
    # the friendly pointer points back at the CAS file
    resolved = os.path.realpath(out / friendly)
    assert resolved == os.path.realpath(out / rel)


def test_place_is_idempotent_for_same_sha(tmp_path):
    src = tmp_path / "src.pdf"
    _write(src, b"bytes")
    out = tmp_path / "out"
    out.mkdir()
    sha = "feedface" * 5
    rel1, _ = cas.place(str(src), str(out), sha, "Title-One")
    rel2, friendly2 = cas.place(str(src), str(out), sha, "Title-Two")
    assert rel1 == rel2
    # second call should not clobber the first friendly link
    listing = sorted(os.listdir(out / cas.BY_TITLE_DIR))
    assert "Title-One.pdf" in listing
    assert "Title-Two.pdf" in listing


def test_place_collision_gets_numeric_suffix(tmp_path):
    src = tmp_path / "src.pdf"
    _write(src, b"bytes")
    out = tmp_path / "out"
    out.mkdir()
    cas.place(str(src), str(out), "a" * 40, "Same")
    _, friendly = cas.place(str(src), str(out), "b" * 40, "Same")
    assert "(2)" in friendly


def test_place_respects_dry_run(tmp_path):
    src = tmp_path / "src.pdf"
    _write(src, b"bytes")
    out = tmp_path / "out"
    out.mkdir()
    rel, friendly = cas.place(str(src), str(out), "c" * 40, "T", dry_run=True)
    assert not os.path.exists(out / rel)
    assert not os.path.lexists(out / friendly)


def test_place_copy_failure_leaves_no_partial_blob(tmp_path):
    # A crash mid-copy must never leave a partial file at the canonical CAS
    # path, and the temp sibling must be cleaned up.
    src = tmp_path / "src.pdf"
    _write(src, b"bytes")
    out = tmp_path / "out"
    out.mkdir()
    sha = "d" * 40
    rel = cas.cas_rel(sha)

    with mock.patch("stargate.cas.os.replace", side_effect=RuntimeError("crash")):
        with pytest.raises(RuntimeError):
            cas.place(str(src), str(out), sha, "Title")

    # No blob visible at the canonical path.
    assert not os.path.exists(out / rel)
    # No leftover temp sibling.
    bucket = out / sha[:2]
    leftovers = [p for p in (os.listdir(bucket) if bucket.exists() else [])
                 if ".tmp" in p]
    assert leftovers == []


def test_place_writes_via_temp_then_replace(tmp_path):
    # The blob must be written through a temp sibling and atomically renamed,
    # never copied straight to the canonical path.
    src = tmp_path / "src.pdf"
    _write(src, b"bytes")
    out = tmp_path / "out"
    out.mkdir()
    sha = "e" * 40
    rel = cas.cas_rel(sha)
    seen = {}
    real_replace = os.replace

    def spy(a, b):
        seen["src"] = a
        seen["dst"] = b
        return real_replace(a, b)

    with mock.patch("stargate.cas.os.replace", side_effect=spy):
        cas.place(str(src), str(out), sha, "Title")

    assert ".tmp" in os.path.basename(seen["src"])
    assert seen["dst"] == str(out / rel)
    assert os.path.isfile(out / rel)


def test_place_copy_fallback_does_not_clobber_existing_candidate(tmp_path):
    # When symlinks are unsupported, the copy fallback must not overwrite an
    # existing by-title candidate (a concurrent worker's slot) -- it should
    # advance to the next numeric suffix instead.
    src = tmp_path / "src.pdf"
    _write(src, b"bytes")
    out = tmp_path / "out"
    out.mkdir()

    # Pre-seed the slot a worker would want, with distinct contents.
    by_title = out / cas.BY_TITLE_DIR
    by_title.mkdir()
    incumbent = by_title / "Same.pdf"
    incumbent.write_bytes(b"incumbent-do-not-clobber")

    # Force the symlink-unsupported fallback path.
    with mock.patch("stargate.cas.os.symlink", side_effect=OSError("nosymlink")):
        rel, friendly = cas.place(str(src), str(out), "f" * 40, "Same")

    # The incumbent file is untouched.
    assert incumbent.read_bytes() == b"incumbent-do-not-clobber"
    # The new copy landed at the next suffix.
    assert "(2)" in friendly
    assert (out / friendly).read_bytes() == b"bytes"
    assert os.path.isfile(out / friendly)


def test_place_copy_fallback_copies_payload(tmp_path):
    # The plain (non-collision) copy fallback still produces a real copy of
    # the CAS blob at the friendly slot.
    src = tmp_path / "src.pdf"
    _write(src, b"payload-bytes")
    out = tmp_path / "out"
    out.mkdir()

    with mock.patch("stargate.cas.os.symlink", side_effect=OSError("nosymlink")):
        rel, friendly = cas.place(str(src), str(out), "9" * 40, "Title")

    assert (out / friendly).read_bytes() == b"payload-bytes"
    # It is a real file, not a symlink.
    assert not os.path.islink(out / friendly)


def test_copy_fallback_no_fd_leak_when_source_open_fails(tmp_path):
    # Regression test: when the symlink fallback path is taken and opening
    # cas_path raises, the raw fd returned by os.open must not leak.
    src = tmp_path / "src.pdf"
    _write(src, b"leak-test")
    out = tmp_path / "out"
    out.mkdir()
    sha = "a1b2c3d4e5" * 4
    # Place the file into the CAS first so cas_path exists on disk.
    cas.place(str(src), str(out), sha, "LeakTitle")

    by_title = out / cas.BY_TITLE_DIR
    candidate = str(by_title / "LeakTitle (2).pdf")
    cas_path = str(out / cas.cas_rel(sha))

    # Count open fds before the failing call (Linux-only; skip gracefully).
    try:
        fd_dir = "/proc/self/fd"
        before = set(os.listdir(fd_dir))
    except OSError:
        before = None

    # Force the symlink path to raise OSError so the copy fallback runs,
    # then make open(cas_path) raise so the fd would have leaked without the fix.
    real_open = open
    def patched_open(path, mode="r", **kw):
        if "rb" in mode and path == cas_path:
            raise PermissionError("injected: cannot open cas_path")
        return real_open(path, mode, **kw)

    with mock.patch("stargate.cas.os.symlink", side_effect=OSError("nosymlink")), \
         mock.patch("builtins.open", side_effect=patched_open):
        with pytest.raises(PermissionError, match="injected"):
            cas.place(str(src), str(out), sha, "LeakTitle")

    # The partial candidate reservation must have been cleaned up.
    assert not os.path.lexists(candidate), "partial candidate file was not removed"

    # On Linux, verify no fd was leaked.
    if before is not None:
        after = set(os.listdir(fd_dir))
        leaked = after - before
        assert not leaked, f"fd(s) leaked: {leaked}"


def test_cli_exposes_cas_flag():
    args = cli._build_dispatcher(cli.HANDLERS, []).parse_args(
        ["import", ".", "--cas"])
    assert args.cas is True
