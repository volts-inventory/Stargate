"""Tests for the export subcommand and exporters module."""
import json
from contextlib import redirect_stdout
from io import StringIO

import pytest

from stargate import cli, exporters, manifest


def _seed(path: str, count: int = 2) -> None:
    for i in range(count):
        manifest.append(path, {
            "source": f"doc-{i}.pdf",
            "renamed": f"Renamed-{i}.pdf",
            "sha1": f"{i:040x}",
            "category": "memo",
            "model": "test-model",
            "status": "ok",
        })


def test_render_json_returns_array(tmp_path):
    mp = str(tmp_path / "m.csv")
    _seed(mp)
    payload = json.loads(exporters.render(mp, "json"))
    assert [r["source"] for r in payload] == ["doc-0.pdf", "doc-1.pdf"]


def test_render_jsonl_one_per_line(tmp_path):
    mp = str(tmp_path / "m.csv")
    _seed(mp)
    body = exporters.render(mp, "jsonl")
    lines = [json.loads(line) for line in body.splitlines()]
    assert [r["renamed"] for r in lines] == ["Renamed-0.pdf", "Renamed-1.pdf"]


def test_render_markdown_has_header_and_rows(tmp_path):
    mp = str(tmp_path / "m.csv")
    _seed(mp, count=1)
    body = exporters.render(mp, "md")
    assert "| source | renamed |" in body
    assert "| doc-0.pdf | Renamed-0.pdf |" in body


def test_render_markdown_escapes_pipes(tmp_path):
    mp = str(tmp_path / "m.csv")
    manifest.append(mp, {
        "source": "a|b.pdf", "renamed": "x.pdf", "sha1": "0" * 40,
        "model": "m", "status": "ok",
    })
    body = exporters.render(mp, "md")
    assert "a\\|b.pdf" in body


def test_render_rejects_unknown_format(tmp_path):
    mp = str(tmp_path / "m.csv")
    _seed(mp, count=1)
    with pytest.raises(ValueError):
        exporters.render(mp, "xml")


def test_export_cli_writes_file(tmp_path):
    mp = str(tmp_path / "m.csv")
    _seed(mp)
    target = str(tmp_path / "out.jsonl")
    rc = cli.main(["export", "--manifest", mp, "--format", "jsonl",
                   "--output", target])
    assert rc == 0
    with open(target) as f:
        lines = [json.loads(line) for line in f if line.strip()]
    assert len(lines) == 2


def test_export_cli_prints_to_stdout(tmp_path):
    mp = str(tmp_path / "m.csv")
    _seed(mp, count=1)
    buf = StringIO()
    with redirect_stdout(buf):
        rc = cli.main(["export", "--manifest", mp, "--format", "json"])
    assert rc == 0
    payload = json.loads(buf.getvalue())
    assert payload[0]["source"] == "doc-0.pdf"
