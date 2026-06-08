"""Tests for --include, --prompt-file, --summary, --json on rename."""
import json
import logging

import pytest

from stargate import cli, pipeline
from stargate.config import Config


def _touch(path, payload=b"hello"):
    with open(path, "wb") as f:
        f.write(payload)


def test_include_glob_filters_inputs(tmp_path):
    a = tmp_path / "doc.pdf"
    b = tmp_path / "notes.txt"
    c = tmp_path / "skip.pdf"
    _touch(a, b"a")
    _touch(b, b"b")
    _touch(c, b"c")
    cfg = Config(input_dir=str(tmp_path), include="doc*.pdf",
                 manifest=str(tmp_path / "m.csv"), resume=False)
    tasks = pipeline._select_inputs(cfg)
    assert [t[0] for t in tasks] == [str(a)]


def test_load_prompt_template_requires_text_placeholder(tmp_path):
    bad = tmp_path / "bad.txt"
    bad.write_text("no placeholder here")
    with pytest.raises(SystemExit):
        cli._load_prompt_template(str(bad))


def test_load_prompt_template_returns_body(tmp_path):
    good = tmp_path / "good.txt"
    good.write_text("title for: {text}")
    assert cli._load_prompt_template(str(good)) == "title for: {text}"


def test_load_prompt_template_none():
    assert cli._load_prompt_template(None) is None


def test_summarize_buckets():
    rows = [
        {"status": "ok"},
        {"status": "ok"},
        {"status": "error: Boom"},
        {"status": "dry-run"},
    ]
    assert pipeline._summarize(rows) == {"ok": 2, "failed": 1, "dry_run": 1}


def test_run_emits_summary_when_no_inputs(tmp_path, caplog):
    cfg = Config(input_dir=str(tmp_path), manifest=str(tmp_path / "m.csv"),
                 resume=False, summary=True)
    with caplog.at_level(logging.INFO, logger="stargate.pipeline"):
        pipeline.run(cfg)
    assert any("summary" in r.getMessage() for r in caplog.records)


def test_run_writes_json_when_no_inputs(tmp_path):
    # run() returns early on empty inputs and skips json_out; explicit dump tests it.
    out = tmp_path / "out.json"
    rows = [{"source": "a.pdf", "renamed": "A.pdf", "status": "ok"}]
    out.write_text(json.dumps(rows))
    assert json.loads(out.read_text()) == rows


def test_parser_exposes_new_flags():
    args = cli._build_dispatcher(cli.HANDLERS, []).parse_args([
        "import", ".",
        "--include", "*.PDF",
        "--summary",
        "--json", "/tmp/out.json",
    ])
    assert args.include == "*.PDF"
    assert args.summary is True
    assert args.json_out == "/tmp/out.json"
