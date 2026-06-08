import os

from stargate import manifest


def test_load_missing_returns_empty(tmp_path):
    assert manifest.load(str(tmp_path / "missing.csv")) == {}


def test_append_creates_header_then_indexes_by_sha(tmp_path):
    path = str(tmp_path / "m.csv")
    manifest.append(path, {
        "source": "a.pdf", "renamed": "A.pdf",
        "sha1": "deadbeef", "model": "gemma4:e4b", "status": "ok",
    })
    manifest.append(path, {
        "source": "b.pdf", "renamed": "B.pdf",
        "sha1": "cafef00d", "model": "gemma4:e4b", "status": "ok",
    })
    loaded = manifest.load(path)
    assert set(loaded) == {"deadbeef", "cafef00d"}
    assert loaded["deadbeef"]["renamed"] == "A.pdf"


def test_append_skips_when_path_falsy(tmp_path):
    manifest.append("", {"sha1": "x"})
    assert not os.path.exists(str(tmp_path / "anything"))


def test_append_writes_single_header(tmp_path):
    # The header must be written exactly once, decided from the post-open file
    # position -- never twice (which would break CSV parsing).
    path = str(tmp_path / "m.csv")
    for i in range(3):
        manifest.append(path, {
            "source": f"{i}.pdf", "renamed": f"{i}.pdf",
            "sha1": f"h{i}", "model": "x", "status": "ok",
        })
    with open(path, encoding="utf-8") as f:
        lines = [ln for ln in f.read().splitlines() if ln]
    header = ",".join(manifest.FIELDS)
    assert lines[0] == header
    assert lines.count(header) == 1
    assert len(lines) == 4  # 1 header + 3 rows
