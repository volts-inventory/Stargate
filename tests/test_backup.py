"""Coverage for whole-archive backup and restore.

The claim this feature makes is a strong one -- that a backup carries
everything needed to stand the same archive up on another machine -- so most of
what is below checks that claim rather than the plumbing under it. The
load-bearing test is ``test_restore_is_a_faithful_clone``: it walks both trees
and compares them entry by entry, symlinks included, and then runs the real
``verify`` audit over the result. Anything weaker would pass while quietly
dropping the search index, which is the one part of an archive that cannot be
rebuilt without running the model again.
"""
import hashlib
import io
import json
import os
import tarfile
from http import HTTPStatus

import pytest

from stargate import backup, manifest, search, server, tags, verify


PDFS = {
    "Remote-Viewing-Report.pdf": b"%PDF-1.4 one\n",
    "Funding-Memo.pdf": b"%PDF-1.4 two\n",
    "Field-Cable.pdf": b"%PDF-1.4 three\n",
}


@pytest.fixture
def archive(tmp_path):
    """A finished archive with every part a real one has.

    Including the awkward ones: a CAS directory and a relative ``by-title``
    symlink into it, because those are what a naive copy gets wrong.
    """
    root = tmp_path / "src"
    out = root / "final"
    (out / "ab").mkdir(parents=True)
    (out / "by-title").mkdir(parents=True)

    rows = []
    for name, body in PDFS.items():
        sha = hashlib.sha1(body).hexdigest()
        (out / name).write_bytes(body)
        row = {"source": f"{sha[:6]}.pdf", "renamed": name, "sha1": sha,
               "category": "Report", "model": "gemma4:e4b", "status": "ok"}
        rows.append(row)
        manifest.append(str(root / "m.csv"), row)

    (out / "ab" / "ab12.pdf").write_bytes(b"%PDF-1.4 cas\n")
    os.symlink(os.path.join("..", "ab", "ab12.pdf"), out / "by-title" / "A.pdf")

    manifest.append(str(root / "f.csv"), {
        "source": "bad.pdf", "renamed": "", "sha1": "d" * 40,
        "category": "", "model": "gemma4:e4b", "status": "error: ValueError"})

    conn = search.connect(str(root / "m.index.sqlite3"))
    for row in rows:
        search.upsert(conn, {**row, "title": row["renamed"],
                             "body": f"body text for {row['renamed']}"})
    conn.close()
    tags.add(str(root / "tags.csv"), rows[0]["sha1"], ["starred"])
    return root


def _layout(root):
    return backup.Layout(
        manifest=str(root / "m.csv"),
        failures=str(root / "f.csv"),
        tags=str(root / "tags.csv"),
        index=str(root / "m.index.sqlite3"),
        output_dir=str(root / "final"),
    )


def _tree(root):
    """Every entry under ``root``, with symlinks kept as links.

    ``os.walk`` plus an explicit islink check rather than anything that follows
    links: the whole point is to notice if a link came back as a copy.
    """
    seen = {}
    for base, dirs, files in os.walk(root):
        for name in dirs + files:
            full = os.path.join(base, name)
            rel = os.path.relpath(full, root)
            if os.path.islink(full):
                seen[rel] = ("link", os.readlink(full))
            elif os.path.isdir(full):
                seen[rel] = ("dir", "")
            else:
                with open(full, "rb") as fh:
                    seen[rel] = ("file", hashlib.sha1(fh.read()).hexdigest())
    return seen


def _write(root, tmp_path, **kw):
    path = tmp_path / "backup.tar.gz"
    with open(path, "wb") as fh:
        meta = backup.write(_layout(root), fh, **kw)
    return str(path), meta


# --- the claim --------------------------------------------------------------

def test_restore_is_a_faithful_clone(archive, tmp_path):
    """A restored archive is the same archive, byte for byte, and verify agrees."""
    path, meta = _write(archive, tmp_path)
    assert meta["documents"] == len(PDFS)

    dest = tmp_path / "dst"
    backup.restore(_layout(dest), path)

    assert _tree(archive) == _tree(dest)

    # And the audit the CLI points you at afterwards: outputs only, because the
    # sources never travel.
    report = verify.audit(str(dest / "m.csv"), "", str(dest / "final"))
    assert report["output_missing"] == []
    assert report["sha_mismatch"] == []
    assert report.get("cas_mismatch", []) == []
    assert report.get("read_error", []) == []


def test_restore_onto_a_differently_laid_out_host(archive, tmp_path):
    """Names inside the tar are fixed, so the destination may call things anything.

    This is what separates a backup from a copy: the machine that authors an
    archive at ./m.csv and ./final can hand it to one that keeps /data/manifest.csv
    and /data/final.
    """
    path, _ = _write(archive, tmp_path)
    dest = tmp_path / "elsewhere" / "data"
    other = backup.Layout(
        manifest=str(dest / "manifest.csv"),
        failures=str(dest / "failures.csv"),
        tags=str(dest / "tags.csv"),
        index=str(dest / "manifest.index.sqlite3"),
        output_dir=str(dest / "documents"),
    )
    backup.restore(other, path)

    assert os.path.isfile(other.manifest)
    assert os.path.isfile(other.index)
    hits = search.query(other.index, "body text")
    assert len(hits) == len(PDFS)
    assert tags.load(other.tags)


def test_search_index_survives(archive, tmp_path):
    """The index is the part that cannot be rebuilt, so it is the part to check.

    manifest.csv carries no document text at all -- only source, renamed, sha1,
    category, model and status -- so a backup that dropped the index would look
    complete and answer every search with nothing.
    """
    path, _ = _write(archive, tmp_path)
    dest = tmp_path / "dst"
    backup.restore(_layout(dest), path)
    hits = search.query(str(dest / "m.index.sqlite3"), "Funding")
    assert [h["renamed"] for h in hits] == ["Funding-Memo.pdf"]


def test_by_title_stays_a_relative_symlink(archive, tmp_path):
    """Dereferencing would double the size and make the clone a copy."""
    path, _ = _write(archive, tmp_path)
    dest = tmp_path / "dst"
    backup.restore(_layout(dest), path)
    link = dest / "final" / "by-title" / "A.pdf"
    assert os.path.islink(link)
    assert os.readlink(link) == os.path.join("..", "ab", "ab12.pdf")
    assert link.read_bytes() == b"%PDF-1.4 cas\n"


# --- what it deliberately leaves out ----------------------------------------

def test_auth_is_excluded_by_default(archive, tmp_path, monkeypatch):
    auth_dir = tmp_path / "auth"
    auth_dir.mkdir()
    (auth_dir / "auth.json").write_text('{"hash": "secret"}')
    monkeypatch.setenv("STARGATE_AUTH_DIR", str(auth_dir))

    layout = _layout(archive)
    layout.auth = str(auth_dir / "auth.json")
    path = tmp_path / "b.tar.gz"
    with open(path, "wb") as fh:
        meta = backup.write(layout, fh)
    assert meta["includes_auth"] is False
    with tarfile.open(path) as tf:
        assert backup.ARC_AUTH not in tf.getnames()


def test_auth_travels_when_asked(archive, tmp_path):
    auth = tmp_path / "auth.json"
    auth.write_text('{"hash": "secret"}')
    layout = _layout(archive)
    layout.auth = str(auth)
    path = tmp_path / "b.tar.gz"
    with open(path, "wb") as fh:
        meta = backup.write(layout, fh, with_auth=True)
    assert meta["includes_auth"] is True
    with tarfile.open(path) as tf:
        assert backup.ARC_AUTH in tf.getnames()


# --- refusing to trust a tar ------------------------------------------------

def _hostile(tmp_path, name, *, linkname=None, typ=tarfile.REGTYPE):
    path = tmp_path / "evil.tar.gz"
    with tarfile.open(path, "w:gz") as tf:
        head = tarfile.TarInfo(backup.META_NAME)
        payload = json.dumps({"format": backup.FORMAT}).encode()
        head.size = len(payload)
        tf.addfile(head, io.BytesIO(payload))
        member = tarfile.TarInfo(name)
        if linkname is not None:
            member.type = tarfile.SYMTYPE
            member.linkname = linkname
            tf.addfile(member)
        else:
            member.type = typ
            member.size = 3
            tf.addfile(member, io.BytesIO(b"xxx") if typ == tarfile.REGTYPE else None)
    return str(path)


@pytest.mark.parametrize("name,linkname,typ", [
    ("/etc/passwd", None, tarfile.REGTYPE),
    ("final/../../../etc/cron.d/x", None, tarfile.REGTYPE),
    ("somewhere-else/thing.sh", None, tarfile.REGTYPE),
    ("final/link", "/etc/passwd", None),
    ("final/link", "../../../../etc/passwd", None),
    ("final/pipe", None, tarfile.FIFOTYPE),
])
def test_refuses_members_that_escape(tmp_path, name, linkname, typ):
    """Extraction is the classic way to hand someone your filesystem."""
    src = _hostile(tmp_path, name, linkname=linkname, typ=typ or tarfile.REGTYPE)
    with pytest.raises(backup.BackupError):
        backup._extract(src, str(tmp_path / "into"))


def test_rejects_an_unknown_format(archive, tmp_path):
    path = tmp_path / "future.tar.gz"
    with tarfile.open(path, "w:gz") as tf:
        head = tarfile.TarInfo(backup.META_NAME)
        payload = json.dumps({"format": backup.FORMAT + 99}).encode()
        head.size = len(payload)
        tf.addfile(head, io.BytesIO(payload))
    with pytest.raises(backup.BackupError, match="format"):
        backup._extract(str(path), str(tmp_path / "into"))


def test_rejects_a_file_that_is_not_a_backup(tmp_path):
    junk = tmp_path / "notes.tar.gz"
    junk.write_bytes(b"this is not a tarball at all")
    with pytest.raises(backup.BackupError):
        backup.peek(str(junk))


def test_a_failed_restore_leaves_the_archive_alone(archive, tmp_path):
    """The unpack happens beside the archive; nothing moves until it succeeds."""
    before = _tree(archive)
    bad = _hostile(tmp_path, "final/../../escape.sh")
    with pytest.raises(backup.BackupError):
        backup.restore(_layout(archive), bad)
    assert _tree(archive) == before


# --- through the API --------------------------------------------------------

def _api(archive, **kw):
    return server.Api(server.ServerConfig(
        port=0,
        manifest=str(archive / "m.csv"),
        failures=str(archive / "f.csv"),
        output_dir=str(archive / "final"),
        tags_file=str(archive / "tags.csv"),
        index=str(archive / "m.index.sqlite3"),
        **kw,
    ))


def test_config_advertises_both_switches(archive):
    plain = _api(archive).config()
    assert plain["read_only"] is False
    assert plain["allow_restore"] is False
    both = _api(archive, read_only=True, allow_restore=True).config()
    assert both["read_only"] is True
    assert both["allow_restore"] is True


def test_backup_meta_counts_documents(archive):
    meta = _api(archive).backup_meta()
    assert meta["documents"] == len(PDFS)
    assert meta["format"] == backup.FORMAT


def test_restore_is_refused_without_the_flag(archive, tmp_path):
    path, _ = _write(archive, tmp_path)
    with pytest.raises(server.ApiError) as caught:
        _api(archive).restore(path)
    assert caught.value.status == HTTPStatus.FORBIDDEN


def test_read_only_still_accepts_a_restore(archive, tmp_path):
    """The pair that makes serve-an-archive-authored-elsewhere work.

    Read-only refuses every edit, because the next restore would destroy one
    anyway; allow_restore accepts the new archive from the machine that does
    the authoring. They are independent on purpose.
    """
    path, _ = _write(archive, tmp_path)
    dest = tmp_path / "dst"
    api = server.Api(server.ServerConfig(
        port=0,
        manifest=str(dest / "m.csv"),
        failures=str(dest / "f.csv"),
        output_dir=str(dest / "final"),
        tags_file=str(dest / "tags.csv"),
        index=str(dest / "m.index.sqlite3"),
        read_only=True,
        allow_restore=True,
    ))
    result = api.restore(path)
    assert result["restored"] is True
    assert result["backup"]["documents"] == len(PDFS)

    # ...and editing is still refused, which is the half that keeps the two
    # copies from diverging.
    with pytest.raises(server.ApiError) as caught:
        api.add_tag("a" * 40, {"tag": "nope"})
    assert caught.value.status == HTTPStatus.FORBIDDEN


def test_backup_meta_without_an_archive(tmp_path):
    api = server.Api(server.ServerConfig(
        port=0, manifest=str(tmp_path / "nothing.csv"),
        output_dir=str(tmp_path / "final")))
    with pytest.raises(server.ApiError) as caught:
        api.backup_meta()
    assert caught.value.status == HTTPStatus.NOT_FOUND


def test_stream_pieces_matches_the_written_file(archive, tmp_path):
    """The chunked HTTP path and the file path produce the same archive."""
    path, _ = _write(archive, tmp_path)
    streamed = b"".join(backup.stream_pieces(_layout(archive)))
    # gzip embeds a timestamp, so the bytes differ; the contents must not.
    with tarfile.open(path) as a, tarfile.open(fileobj=io.BytesIO(streamed)) as b:
        assert sorted(a.getnames()) == sorted(b.getnames())


def test_spool_writes_exactly_the_promised_length(tmp_path):
    src = io.BytesIO(b"x" * 5000)
    dest = tmp_path / "spooled"
    assert backup.spool(src, str(dest), limit=5000) == 5000
    assert dest.stat().st_size == 5000


# --- imports off, everything else on ----------------------------------------

def test_no_imports_refuses_runs_but_not_tags(archive):
    """The narrow switch: no model here, but the archive is still yours to edit.

    --read-only would also freeze tagging, and nothing about a missing GPU
    requires that. This is the flag for a box that serves an archive it cannot
    add to.
    """
    api = _api(archive, imports_enabled=False)
    assert api.config()["imports_enabled"] is False

    with pytest.raises(server.ApiError) as caught:
        api.start_run({"input_dir": str(archive)})
    assert caught.value.status == HTTPStatus.FORBIDDEN
    assert "model" in caught.value.message

    # ...and everything that does not need a model still works.
    sha = next(iter(api.documents({})["items"]))["sha1"]
    api.add_tag(sha, {"tag": "readable"})
    assert "readable" in api.document(sha)["tags"]
    # Query params arrive from parse_qs, so the values are lists.
    assert api.search({"q": ["body"]})["total"] == len(PDFS)
    assert len(api.documents({})["items"]) == len(PDFS)


def test_imports_are_on_by_default(archive):
    assert _api(archive).config()["imports_enabled"] is True
