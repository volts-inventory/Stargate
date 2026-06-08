"""Tests for the info subcommand."""
import json
import os
from contextlib import redirect_stdout
from io import StringIO

import pytest

from stargate import cli, manifest, sidecar, tags as tags_mod


def _seed(mp, sha="a" * 40):
    manifest.append(mp, {
        "source": "doc.pdf", "renamed": "Renamed.pdf", "sha1": sha,
        "category": "memo", "model": "test-model", "status": "ok",
    })
    return sha


def test_info_cli_finds_by_sha_prefix(tmp_path):
    mp = str(tmp_path / "m.csv")
    sha = _seed(mp)
    buf = StringIO()
    with redirect_stdout(buf):
        rc = cli.main(["info", sha[:10], "--manifest", mp, "--json"])
    assert rc == 0
    record = json.loads(buf.getvalue())
    assert record["sha1"] == sha
    assert record["source"] == "doc.pdf"


def test_info_cli_finds_by_source_filename(tmp_path):
    mp = str(tmp_path / "m.csv")
    sha = _seed(mp)
    buf = StringIO()
    with redirect_stdout(buf):
        rc = cli.main(["info", "doc.pdf", "--manifest", mp, "--json"])
    assert rc == 0
    assert json.loads(buf.getvalue())["sha1"] == sha


def test_info_cli_includes_tags(tmp_path):
    mp = str(tmp_path / "m.csv")
    sha = _seed(mp)
    tags_file = str(tmp_path / "tags.csv")
    tags_mod.add(tags_file, sha, ["redacted", "vietnam"])
    buf = StringIO()
    with redirect_stdout(buf):
        rc = cli.main(["info", sha[:10], "--manifest", mp,
                       "--tags-file", tags_file, "--json"])
    assert rc == 0
    record = json.loads(buf.getvalue())
    assert record["tags"] == ["redacted", "vietnam"]


def test_info_cli_includes_sidecar_when_present(tmp_path):
    mp = str(tmp_path / "m.csv")
    sha = _seed(mp)
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    side_path = sidecar.path_for(str(out_dir), "Renamed.pdf")
    sidecar.write(side_path, sidecar.build(
        {"sha1": sha, "source": "doc.pdf", "renamed": "Renamed.pdf",
         "category": "memo", "model": "test-model"},
        {"title": "T", "name": "N", "summary": "S", "date": "24_05", "type": "Memo"},
        prompt_template="x{text}", provider="ollama", timestamp=1700000000,
    ))
    buf = StringIO()
    with redirect_stdout(buf):
        rc = cli.main(["info", sha[:10], "--manifest", mp,
                       "--output-dir", str(out_dir), "--json"])
    assert rc == 0
    record = json.loads(buf.getvalue())
    assert record["sidecar"]["title"] == "T"


def test_info_cli_errors_on_unknown_token(tmp_path):
    mp = str(tmp_path / "m.csv")
    _seed(mp)
    with pytest.raises(SystemExit):
        cli.main(["info", "missing.pdf", "--manifest", mp])
