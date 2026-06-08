import os

from stargate import pipeline
from stargate.config import Config


def _touch(path, payload=b"%PDF-1.4\n"):
    with open(path, "wb") as f:
        f.write(payload)


def test_select_inputs_orders_by_size_descending(tmp_path):
    big = tmp_path / "big.pdf"
    small = tmp_path / "small.pdf"
    _touch(big, b"x" * 1024)
    _touch(small, b"x" * 16)
    cfg = Config(input_dir=str(tmp_path), manifest=str(tmp_path / "m.csv"),
                 resume=False)
    tasks = pipeline._select_inputs(cfg)
    assert [os.path.basename(p) for p, _ in tasks] == ["big.pdf", "small.pdf"]


def test_select_inputs_resume_skips_processed(tmp_path):
    a = tmp_path / "a.pdf"
    _touch(a, b"hello-a")
    from stargate import extract, manifest
    sha = extract.content_hash(str(a))
    mpath = str(tmp_path / "m.csv")
    manifest.append(mpath, {
        "source": "a.pdf", "renamed": "A.pdf",
        "sha1": sha, "model": "x", "status": "ok",
    })
    cfg = Config(input_dir=str(tmp_path), manifest=mpath, resume=True)
    assert pipeline._select_inputs(cfg) == []


def test_select_inputs_resume_keeps_failed(tmp_path):
    a = tmp_path / "a.pdf"
    _touch(a, b"hello-a")
    from stargate import extract, manifest
    sha = extract.content_hash(str(a))
    mpath = str(tmp_path / "m.csv")
    manifest.append(mpath, {
        "source": "a.pdf", "renamed": "",
        "sha1": sha, "model": "x", "status": "error: Boom",
    })
    cfg = Config(input_dir=str(tmp_path), manifest=mpath, resume=True)
    assert len(pipeline._select_inputs(cfg)) == 1


def test_select_inputs_pairs_path_with_sha(tmp_path):
    a = tmp_path / "a.pdf"
    _touch(a, b"hello-a")
    from stargate import extract
    expected = extract.content_hash(str(a))
    cfg = Config(input_dir=str(tmp_path), manifest=str(tmp_path / "m.csv"),
                 resume=False)
    tasks = pipeline._select_inputs(cfg)
    assert tasks == [(str(a), expected)]


def test_worker_count_respects_explicit_setting():
    assert pipeline._worker_count(Config(workers=7)) == 7


def test_worker_count_auto_when_zero():
    assert pipeline._worker_count(Config(workers=0)) >= 1


def test_select_inputs_honors_exclude_glob(tmp_path):
    keep = tmp_path / "keep.pdf"
    drop = tmp_path / "skip-me.pdf"
    _touch(keep, b"keep-bytes")
    _touch(drop, b"drop-bytes")
    cfg = Config(input_dir=str(tmp_path), manifest=str(tmp_path / "m.csv"),
                 resume=False, exclude="skip-*.pdf")
    tasks = pipeline._select_inputs(cfg)
    assert [os.path.basename(p) for p, _ in tasks] == ["keep.pdf"]


def test_select_inputs_skips_oversized_files(tmp_path):
    small = tmp_path / "small.pdf"
    big = tmp_path / "big.pdf"
    _touch(small, b"a")
    _touch(big, b"x" * 2048)
    cfg = Config(input_dir=str(tmp_path), manifest=str(tmp_path / "m.csv"),
                 resume=False, max_file_size=1024)
    tasks = pipeline._select_inputs(cfg)
    assert [os.path.basename(p) for p, _ in tasks] == ["small.pdf"]
