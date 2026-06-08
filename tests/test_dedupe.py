"""Tests for the dedupe subcommand and module."""
import json
import os
from contextlib import redirect_stdout
from io import StringIO

from stargate import cli, dedupe


def _write(path, payload):
    with open(path, "wb") as f:
        f.write(payload)


def test_scan_groups_identical_files(tmp_path):
    a = tmp_path / "a.pdf"
    b = tmp_path / "b.pdf"
    c = tmp_path / "c.pdf"
    _write(a, b"same")
    _write(b, b"same")
    _write(c, b"different")
    buckets = dedupe.scan(str(tmp_path))
    assert len(buckets) == 1
    [(sha, paths)] = buckets.items()
    assert sorted(os.path.basename(p) for p in paths) == ["a.pdf", "b.pdf"]


def test_scan_skips_unique_files(tmp_path):
    _write(tmp_path / "a.pdf", b"x")
    _write(tmp_path / "b.pdf", b"y")
    assert dedupe.scan(str(tmp_path)) == {}


def test_plan_removals_keeps_first(tmp_path):
    a = tmp_path / "a.pdf"; b = tmp_path / "b.pdf"
    _write(a, b"same"); _write(b, b"same")
    buckets = dedupe.scan(str(tmp_path))
    plan = dedupe.plan_removals(buckets)
    # 'a.pdf' is alphabetically first so it survives.
    assert [os.path.basename(p) for p in plan] == ["b.pdf"]


def test_apply_removals_deletes_files(tmp_path):
    a = tmp_path / "a.pdf"; b = tmp_path / "b.pdf"
    _write(a, b"same"); _write(b, b"same")
    counts = dedupe.apply_removals([str(b)])
    assert counts == {"removed": 1, "missing": 0}
    assert not b.exists()
    assert a.exists()


def test_render_text_handles_empty():
    assert dedupe.render_text({}) == "no duplicates"


def test_dedupe_cli_dry_run(tmp_path):
    _write(tmp_path / "a.pdf", b"same"); _write(tmp_path / "b.pdf", b"same")
    buf = StringIO()
    with redirect_stdout(buf):
        rc = cli.main(["dedupe", str(tmp_path)])
    assert rc == 1  # duplicates found => exit 1
    assert "would remove" in buf.getvalue()
    assert (tmp_path / "b.pdf").exists()  # dry run, file still there


def test_dedupe_cli_apply_deletes(tmp_path):
    _write(tmp_path / "a.pdf", b"same"); _write(tmp_path / "b.pdf", b"same")
    rc = cli.main(["dedupe", str(tmp_path), "--apply"])
    assert rc == 1  # duplicates found => exit 1
    assert (tmp_path / "a.pdf").exists()
    assert not (tmp_path / "b.pdf").exists()


def test_dedupe_cli_no_duplicates(tmp_path):
    _write(tmp_path / "a.pdf", b"x"); _write(tmp_path / "b.pdf", b"y")
    rc = cli.main(["dedupe", str(tmp_path)])
    assert rc == 0  # no duplicates => exit 0


def test_dedupe_cli_json_output(tmp_path):
    _write(tmp_path / "a.pdf", b"same"); _write(tmp_path / "b.pdf", b"same")
    buf = StringIO()
    with redirect_stdout(buf):
        rc = cli.main(["dedupe", str(tmp_path), "--json"])
    assert rc == 1  # duplicates found => exit 1
    payload = json.loads(buf.getvalue())
    assert payload["applied"] is False
    assert len(payload["duplicates"]) == 1
