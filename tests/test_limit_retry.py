"""Tests for the --limit and --retry-failed flags on rename."""
import os

from stargate import cli, manifest, pipeline
from stargate.config import Config


def _write(path, payload=b"x"):
    with open(path, "wb") as f:
        f.write(payload)


def test_limit_trims_to_n_files(tmp_path):
    for i in range(5):
        _write(tmp_path / f"f{i}.pdf", f"body-{i}".encode())
    cfg = Config(input_dir=str(tmp_path), manifest=str(tmp_path / "m.csv"),
                 resume=False, limit=2)
    tasks = pipeline._select_inputs(cfg)
    assert len(tasks) == 2


def test_limit_zero_means_no_cap(tmp_path):
    for i in range(3):
        _write(tmp_path / f"f{i}.pdf", f"body-{i}".encode())
    cfg = Config(input_dir=str(tmp_path), manifest=str(tmp_path / "m.csv"),
                 resume=False, limit=0)
    assert len(pipeline._select_inputs(cfg)) == 3


def test_retry_failed_loads_failures_csv(tmp_path):
    a = tmp_path / "a.pdf"
    _write(a, b"hello-a")
    from stargate import extract
    sha = extract.content_hash(str(a))
    failures = str(tmp_path / "failures.csv")
    manifest.append(failures, {
        "source": "a.pdf", "renamed": "", "sha1": sha,
        "model": "x", "status": "error: Boom",
    })
    cfg = Config(input_dir=str(tmp_path), manifest=str(tmp_path / "m.csv"),
                 failures=failures, resume=False, retry_failed=True,
                 dry_run=True)
    tasks = pipeline._select_inputs(cfg)
    assert tasks == [(str(a), sha)]


def test_retry_failed_leaves_failures_file_intact_during_selection(tmp_path):
    """Selection must not delete failures.csv; an interrupt mid-run keeps rows."""
    a = tmp_path / "a.pdf"
    _write(a, b"hello-a")
    from stargate import extract
    sha = extract.content_hash(str(a))
    failures = str(tmp_path / "failures.csv")
    manifest.append(failures, {
        "source": "a.pdf", "renamed": "", "sha1": sha,
        "model": "x", "status": "error: Boom",
    })
    cfg = Config(input_dir=str(tmp_path), manifest=str(tmp_path / "m.csv"),
                 failures=failures, resume=False, retry_failed=True)
    pipeline._select_inputs(cfg)
    # The file is untouched until run() rewrites it at the end of the loop.
    assert os.path.exists(failures)
    assert sha in manifest.load(failures)


def test_retry_failed_drops_succeeded_keeps_failing(tmp_path, monkeypatch):
    """A succeeded retry removes its row; a still-missing row remains."""
    from stargate import extract

    a = tmp_path / "a.pdf"
    _write(a, b"hello-a")
    sha_a = extract.content_hash(str(a))
    failures = str(tmp_path / "failures.csv")
    manifest.append(failures, {
        "source": "a.pdf", "renamed": "", "sha1": sha_a,
        "model": "x", "status": "error: Boom",
    })
    # A second failure whose source no longer exists -> not retried, must survive.
    manifest.append(failures, {
        "source": "gone.pdf", "renamed": "", "sha1": "deadbeef",
        "model": "x", "status": "error: Boom",
    })
    monkeypatch.setattr(
        pipeline.extract, "read_text",
        lambda path, max_pages, provider: "the text",
    )
    cfg = Config(input_dir=str(tmp_path), output_dir=str(tmp_path / "out"),
                 manifest=str(tmp_path / "m.csv"), failures=failures,
                 provider="tests.fake_provider:build", workers=1,
                 resume=False, retry_failed=True, index="off")
    pipeline.run(cfg)
    survivors = manifest.load(failures)
    assert sha_a not in survivors
    assert "deadbeef" in survivors


def test_retry_failed_skips_missing_sources(tmp_path):
    failures = str(tmp_path / "failures.csv")
    manifest.append(failures, {
        "source": "gone.pdf", "renamed": "", "sha1": "deadbeef",
        "model": "x", "status": "error: Boom",
    })
    cfg = Config(input_dir=str(tmp_path), manifest=str(tmp_path / "m.csv"),
                 failures=failures, resume=False, retry_failed=True)
    assert pipeline._select_inputs(cfg) == []


def test_cli_parses_limit_and_retry_failed():
    args = cli._build_dispatcher(cli.HANDLERS, []).parse_args(
        ["import", ".", "--limit", "3", "--retry-failed"])
    assert args.limit == 3
    assert args.retry_failed is True
