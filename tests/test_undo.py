import os
from unittest import mock

import pytest

from stargate import manifest, sidecar, undo


def _write_manifest(path, rows):
    for row in rows:
        manifest.append(path, row)


def test_revert_removes_ok_files_and_prunes_manifest(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "A.pdf").write_bytes(b"data")
    (out / "B.pdf").write_bytes(b"data")
    mpath = str(tmp_path / "m.csv")
    _write_manifest(mpath, [
        {"source": "a.pdf", "renamed": "A.pdf", "sha1": "h1",
         "category": "", "model": "x", "status": "ok"},
        {"source": "b.pdf", "renamed": "B.pdf", "sha1": "h2",
         "category": "", "model": "x", "status": "ok"},
        {"source": "c.pdf", "renamed": "",      "sha1": "h3",
         "category": "", "model": "x", "status": "error: Boom"},
    ])

    stats = undo.revert(mpath, str(out))

    assert stats == {"removed": 2, "missing": 0, "kept": 1, "skipped": 0}
    assert not (out / "A.pdf").exists()
    assert not (out / "B.pdf").exists()
    surviving = manifest.load(mpath)
    assert set(surviving) == {"h3"}


def test_revert_dry_run_leaves_files(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "A.pdf").write_bytes(b"data")
    mpath = str(tmp_path / "m.csv")
    _write_manifest(mpath, [
        {"source": "a.pdf", "renamed": "A.pdf", "sha1": "h1",
         "category": "", "model": "x", "status": "ok"},
    ])

    stats = undo.revert(mpath, str(out), dry_run=True)

    assert stats == {"removed": 1, "missing": 0, "kept": 0, "skipped": 0}
    assert (out / "A.pdf").exists()
    assert os.path.exists(mpath)  # untouched


def test_revert_handles_missing_files(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    mpath = str(tmp_path / "m.csv")
    _write_manifest(mpath, [
        {"source": "a.pdf", "renamed": "ghost.pdf", "sha1": "h1",
         "category": "", "model": "x", "status": "ok"},
    ])

    stats = undo.revert(mpath, str(out))

    assert stats["missing"] == 1
    assert stats["removed"] == 0


def test_revert_handles_missing_manifest(tmp_path):
    stats = undo.revert(str(tmp_path / "missing.csv"), str(tmp_path))
    assert stats == {"removed": 0, "missing": 0, "kept": 0, "skipped": 0}


def test_revert_removes_sidecar_alongside_pdf(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "A.pdf").write_bytes(b"data")
    side = sidecar.path_for(str(out), "A.pdf")
    with open(side, "w", encoding="utf-8") as f:
        f.write("{}")
    mpath = str(tmp_path / "m.csv")
    _write_manifest(mpath, [
        {"source": "a.pdf", "renamed": "A.pdf", "sha1": "h1",
         "category": "", "model": "x", "status": "ok"},
    ])

    stats = undo.revert(mpath, str(out))

    assert stats["removed"] == 1
    assert not (out / "A.pdf").exists()
    assert not os.path.exists(side)


def test_revert_removes_orphan_sidecar_when_pdf_already_gone(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    # The PDF is already gone, but its .json sidecar lingers.
    side = sidecar.path_for(str(out), "ghost.pdf")
    with open(side, "w", encoding="utf-8") as f:
        f.write("{}")
    mpath = str(tmp_path / "m.csv")
    _write_manifest(mpath, [
        {"source": "g.pdf", "renamed": "ghost.pdf", "sha1": "h1",
         "category": "", "model": "x", "status": "ok"},
    ])

    stats = undo.revert(mpath, str(out))

    assert stats["missing"] == 1
    assert stats["removed"] == 0
    # The orphan sidecar must be cleaned up too.
    assert not os.path.exists(side)


def test_revert_dry_run_keeps_orphan_sidecar_when_pdf_gone(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    side = sidecar.path_for(str(out), "ghost.pdf")
    with open(side, "w", encoding="utf-8") as f:
        f.write("{}")
    mpath = str(tmp_path / "m.csv")
    _write_manifest(mpath, [
        {"source": "g.pdf", "renamed": "ghost.pdf", "sha1": "h1",
         "category": "", "model": "x", "status": "ok"},
    ])

    undo.revert(mpath, str(out), dry_run=True)

    # Dry run touches nothing.
    assert os.path.exists(side)


def test_revert_skips_path_traversal_row(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    # A file outside output_dir that a crafted row tries to delete.
    victim = tmp_path / "victim.pdf"
    victim.write_bytes(b"keepme")
    mpath = str(tmp_path / "m.csv")
    _write_manifest(mpath, [
        {"source": "a.pdf", "renamed": "../victim.pdf", "sha1": "h1",
         "category": "", "model": "x", "status": "ok"},
    ])

    stats = undo.revert(mpath, str(out))

    assert stats["skipped"] == 1
    assert stats["removed"] == 0
    # The out-of-tree file must survive, and the row is kept for a future run.
    assert victim.exists()
    assert set(manifest.load(mpath)) == {"h1"}


def test_revert_manifest_rewrite_is_atomic(tmp_path):
    # If the rewrite blows up mid-stream, the original manifest must remain
    # intact (temp+replace), and no temp file should be left behind.
    out = tmp_path / "out"
    out.mkdir()
    (out / "A.pdf").write_bytes(b"data")
    mpath = str(tmp_path / "m.csv")
    _write_manifest(mpath, [
        {"source": "a.pdf", "renamed": "A.pdf", "sha1": "h1",
         "category": "", "model": "x", "status": "ok"},
        {"source": "c.pdf", "renamed": "",      "sha1": "h3",
         "category": "", "model": "x", "status": "error: Boom"},
    ])
    original = open(mpath, encoding="utf-8").read()

    with mock.patch("stargate.undo.os.replace", side_effect=RuntimeError("crash")):
        with pytest.raises(RuntimeError):
            undo.revert(mpath, str(out))

    # Old manifest survives untouched; temp file cleaned up.
    assert open(mpath, encoding="utf-8").read() == original
    assert not os.path.exists(mpath + ".tmp")
