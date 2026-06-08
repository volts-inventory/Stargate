import os

from stargate import pipeline
from stargate.config import Config


def _write(path, payload):
    with open(path, "wb") as f:
        f.write(payload)


def test_select_inputs_drops_duplicates_by_content(tmp_path):
    a = tmp_path / "a.pdf"
    b = tmp_path / "b.pdf"
    _write(a, b"same-bytes")
    _write(b, b"same-bytes")
    cfg = Config(input_dir=str(tmp_path), manifest=str(tmp_path / "m.csv"),
                 resume=False)
    tasks = pipeline._select_inputs(cfg)
    assert len(tasks) == 1


def test_select_inputs_keeps_distinct_content(tmp_path):
    a = tmp_path / "a.pdf"
    b = tmp_path / "b.pdf"
    _write(a, b"first")
    _write(b, b"second")
    cfg = Config(input_dir=str(tmp_path), manifest=str(tmp_path / "m.csv"),
                 resume=False)
    assert len(pipeline._select_inputs(cfg)) == 2
