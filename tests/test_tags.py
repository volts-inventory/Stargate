"""Tests for the tags module and the ``tag`` subcommand."""
import json
import os
from contextlib import redirect_stdout
from io import StringIO

import pytest

from stargate import cli, lookup, manifest, tags as tags_mod


def _seed_manifest(path: str) -> str:
    sha = "a" * 40
    manifest.append(path, {
        "source": "doc.pdf", "renamed": "Renamed.pdf", "sha1": sha,
        "model": "x", "status": "ok",
    })
    return sha


def test_add_and_load_roundtrip(tmp_path):
    p = str(tmp_path / "tags.csv")
    sha = "a" * 40
    tags_mod.add(p, sha, ["secret", "vietnam"])
    assert tags_mod.for_sha(p, sha) == {"secret", "vietnam"}


def test_remove_prunes_empty_rows(tmp_path):
    p = str(tmp_path / "tags.csv")
    sha = "b" * 40
    tags_mod.add(p, sha, ["x"])
    tags_mod.remove(p, sha, ["x"])
    assert tags_mod.load(p) == {}


def test_all_pairs_is_sorted_for_stable_output(tmp_path):
    p = str(tmp_path / "tags.csv")
    tags_mod.add(p, "b" * 40, ["zebra"])
    tags_mod.add(p, "a" * 40, ["alpha", "omega"])
    pairs = tags_mod.all_pairs(p)
    assert pairs == [
        ("a" * 40, "alpha"),
        ("a" * 40, "omega"),
        ("b" * 40, "zebra"),
    ]


def test_lookup_resolve_by_sha_prefix(tmp_path):
    mp = str(tmp_path / "m.csv")
    sha = _seed_manifest(mp)
    rows = lookup.load_rows(mp)
    assert lookup.resolve(rows, sha[:8])["sha1"] == sha


def test_lookup_resolve_by_source(tmp_path):
    mp = str(tmp_path / "m.csv")
    sha = _seed_manifest(mp)
    rows = lookup.load_rows(mp)
    assert lookup.resolve(rows, "doc.pdf")["sha1"] == sha


def test_lookup_resolve_rejects_unknown(tmp_path):
    mp = str(tmp_path / "m.csv")
    _seed_manifest(mp)
    rows = lookup.load_rows(mp)
    with pytest.raises(LookupError):
        lookup.resolve(rows, "nope")


def test_lookup_resolve_rejects_ambiguous(tmp_path):
    mp = str(tmp_path / "m.csv")
    for sha in ("abcd" + "0" * 36, "abcd" + "1" * 36):
        manifest.append(mp, {
            "source": f"{sha[:6]}.pdf", "renamed": "r.pdf", "sha1": sha,
            "model": "x", "status": "ok",
        })
    rows = lookup.load_rows(mp)
    with pytest.raises(LookupError):
        lookup.resolve(rows, "abcd")


def test_cli_tag_add_remove_list(tmp_path):
    mp = str(tmp_path / "m.csv")
    sha = _seed_manifest(mp)
    tags_file = str(tmp_path / "tags.csv")

    rc = cli.main(["tag", "add", "redacted", sha[:10],
                   "--manifest", mp, "--tags-file", tags_file])
    assert rc == 0
    assert tags_mod.for_sha(tags_file, sha) == {"redacted"}

    buf = StringIO()
    with redirect_stdout(buf):
        rc = cli.main(["tag", "list", sha[:10], "--manifest", mp,
                       "--tags-file", tags_file, "--json"])
    assert rc == 0
    assert json.loads(buf.getvalue())["tags"] == ["redacted"]

    rc = cli.main(["tag", "remove", "redacted", "doc.pdf",
                   "--manifest", mp, "--tags-file", tags_file])
    assert rc == 0
    assert tags_mod.for_sha(tags_file, sha) == set()


def test_cli_tag_list_all_when_no_token(tmp_path):
    mp = str(tmp_path / "m.csv")
    sha = _seed_manifest(mp)
    tags_file = str(tmp_path / "tags.csv")
    tags_mod.add(tags_file, sha, ["one", "two"])
    buf = StringIO()
    with redirect_stdout(buf):
        rc = cli.main(["tag", "list", "--manifest", mp,
                       "--tags-file", tags_file, "--json"])
    assert rc == 0
    pairs = json.loads(buf.getvalue())
    assert {(p["sha1"], p["tag"]) for p in pairs} == {(sha, "one"), (sha, "two")}


def test_cli_tag_default_path_co_locates(tmp_path):
    mp = str(tmp_path / "m.csv")
    sha = _seed_manifest(mp)
    rc = cli.main(["tag", "add", "x", sha[:10], "--manifest", mp])
    assert rc == 0
    assert os.path.isfile(str(tmp_path / "tags.csv"))
