"""End-to-end and unit coverage for pipeline.run and its helpers.

These tests drive the real :func:`pipeline.run` against a temp input dir and the
``tests.fake_provider:build`` plug-in, patching ``extract.read_text`` so no real
PDF parsing is required (see tests/test_providers.py for the pattern).
"""
import json
import os

from stargate import cost, manifest, pipeline, search
from stargate.config import Config


def _patch_read_text(monkeypatch, text="the document text"):
    monkeypatch.setattr(
        pipeline.extract, "read_text",
        lambda path, max_pages, provider: text,
    )


def _make_input(tmp_path, name="doc.pdf", payload=b"%PDF-1.4 fake bytes"):
    src = tmp_path / name
    src.write_bytes(payload)
    return src


def test_run_end_to_end_writes_manifest_output_and_index(tmp_path, monkeypatch):
    """QUAL-7: run() writes a manifest row, the renamed file, and a query-able index."""
    _patch_read_text(monkeypatch)
    _make_input(tmp_path)
    out_dir = tmp_path / "out"
    man = tmp_path / "m.csv"
    cfg = Config(
        input_dir=str(tmp_path),
        output_dir=str(out_dir),
        manifest=str(man),
        provider="tests.fake_provider:build",
        workers=1,
        resume=False,
    )
    rows = pipeline.run(cfg)
    assert len(rows) == 1

    # Manifest CSV written with a row.
    loaded = manifest.load(str(man))
    assert len(loaded) == 1
    (row,) = loaded.values()
    assert row["status"] == "ok"
    assert row["renamed"]

    # The renamed output file exists on disk.
    dest = out_dir / row["renamed"]
    assert dest.is_file()

    # The search index is query-able for the produced title.
    db_path = search.default_db_path(str(man))
    hits = search.query(db_path, "Fake")
    assert hits
    assert any("Fake" in (h.get("title") or "") for h in hits)


def test_run_json_out_exposes_only_manifest_fields(tmp_path, monkeypatch):
    """QUAL-6: --json output contains only the 6 manifest fields."""
    _patch_read_text(monkeypatch)
    _make_input(tmp_path)
    json_out = tmp_path / "out.json"
    cfg = Config(
        input_dir=str(tmp_path),
        output_dir=str(tmp_path / "out"),
        manifest=str(tmp_path / "m.csv"),
        json_out=str(json_out),
        provider="tests.fake_provider:build",
        workers=1,
        resume=False,
    )
    pipeline.run(cfg)
    data = json.loads(json_out.read_text())
    assert len(data) == 1
    keys = set(data[0].keys())
    assert keys == set(manifest.FIELDS)
    for leaked in ("title", "body", "input_chars", "output_chars"):
        assert leaked not in keys


class _BoomProvider:
    def __init__(self, cfg):
        self.cfg = cfg

    def title_for(self, text, prompt_template):
        raise RuntimeError("boom")


def _build_boom(cfg):
    return _BoomProvider(cfg)


def test_process_records_error_row(tmp_path, monkeypatch):
    """QUAL-8: a provider that raises yields an error row with sha but no rename."""
    _patch_read_text(monkeypatch)
    src = _make_input(tmp_path)
    cfg = Config(
        input_dir=str(tmp_path),
        output_dir=str(tmp_path / "out"),
        manifest=str(tmp_path / "m.csv"),
        provider=f"{__name__}:_build_boom",
        workers=1,
        resume=False,
    )
    pipeline._init_worker(cfg)
    row = pipeline._process((str(src), ""))
    assert row["status"].startswith("error:")
    assert row["renamed"] == ""
    assert row["sha1"]


def test_process_cas_layout(tmp_path, monkeypatch):
    """QUAL-9: with cas=True the renamed path follows sha[:2]/sha.pdf."""
    _patch_read_text(monkeypatch)
    src = _make_input(tmp_path)
    from stargate import extract

    sha = extract.content_hash(str(src))
    cfg = Config(
        input_dir=str(tmp_path),
        output_dir=str(tmp_path / "out"),
        manifest=str(tmp_path / "m.csv"),
        provider="tests.fake_provider:build",
        workers=1,
        resume=False,
        cas=True,
    )
    pipeline._init_worker(cfg)
    row = pipeline._process((str(src), sha))
    assert row["status"] == "ok"
    expected = os.path.join(sha[:2], f"{sha}.pdf")
    assert row["renamed"] == expected


def test_summarize_and_cost(tmp_path):
    """QUAL-10: _summarize buckets rows and cost.estimate/render_line agree."""
    rows = [
        {"status": "ok", "input_chars": 400, "output_chars": 40},
        {"status": "ok", "input_chars": 600, "output_chars": 60},
        {"status": "error: Boom"},
        {"status": "dry-run"},
    ]
    buckets = pipeline._summarize(rows)
    assert buckets == {"ok": 2, "failed": 1, "dry_run": 1}

    report = cost.estimate(rows, "gpt-test-model")
    # Only the two "ok" rows are counted.
    assert report["rows"] == 2
    assert report["input_tokens"] == cost.tokens_for(1000)
    assert report["output_tokens"] == cost.tokens_for(100)

    line = cost.render_line(report)
    assert "input" in line and "output" in line
    assert f"{report['input_tokens']:,}" in line
