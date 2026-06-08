"""Tests for the verify subcommand and the audit module."""
import csv
import json
import os
from io import StringIO
from contextlib import redirect_stdout
from unittest import mock

from stargate import cli, manifest, verify
from stargate.config import Config


def _seed(input_dir, output_dir, manifest_path, source_bytes=b"hello"):
    src = os.path.join(input_dir, "doc.pdf")
    out = os.path.join(output_dir, "Renamed.pdf")
    with open(src, "wb") as f:
        f.write(source_bytes)
    with open(out, "wb") as f:
        f.write(source_bytes)
    from stargate import extract
    sha = extract.content_hash(src)
    manifest.append(manifest_path, {
        "source": "doc.pdf", "renamed": "Renamed.pdf", "sha1": sha,
        "model": "x", "status": "ok",
    })
    return sha


def test_audit_clean_run_reports_ok(tmp_path):
    inp = tmp_path / "in"; out = tmp_path / "out"
    inp.mkdir(); out.mkdir()
    mpath = str(tmp_path / "m.csv")
    _seed(str(inp), str(out), mpath)
    report = verify.audit(mpath, str(inp), str(out))
    assert report["total"] == 1
    assert report["ok"] == 1
    assert report["source_missing"] == []
    assert report["output_missing"] == []
    assert report["sha_mismatch"] == []


def test_audit_detects_missing_source(tmp_path):
    inp = tmp_path / "in"; out = tmp_path / "out"
    inp.mkdir(); out.mkdir()
    mpath = str(tmp_path / "m.csv")
    _seed(str(inp), str(out), mpath)
    os.remove(inp / "doc.pdf")
    report = verify.audit(mpath, str(inp), str(out))
    assert len(report["source_missing"]) == 1
    assert report["ok"] == 0


def test_audit_detects_missing_output(tmp_path):
    inp = tmp_path / "in"; out = tmp_path / "out"
    inp.mkdir(); out.mkdir()
    mpath = str(tmp_path / "m.csv")
    _seed(str(inp), str(out), mpath)
    os.remove(out / "Renamed.pdf")
    report = verify.audit(mpath, str(inp), str(out))
    assert len(report["output_missing"]) == 1
    assert report["ok"] == 0


def test_audit_detects_sha_drift(tmp_path):
    inp = tmp_path / "in"; out = tmp_path / "out"
    inp.mkdir(); out.mkdir()
    mpath = str(tmp_path / "m.csv")
    _seed(str(inp), str(out), mpath)
    with open(inp / "doc.pdf", "wb") as f:
        f.write(b"different")
    report = verify.audit(mpath, str(inp), str(out))
    assert len(report["sha_mismatch"]) == 1
    assert report["sha_mismatch"][0]["live_sha1"]


def test_audit_skips_non_ok_rows(tmp_path):
    inp = tmp_path / "in"; out = tmp_path / "out"
    inp.mkdir(); out.mkdir()
    mpath = str(tmp_path / "m.csv")
    manifest.append(mpath, {
        "source": "gone.pdf", "renamed": "", "sha1": "deadbeef",
        "model": "x", "status": "error: Boom",
    })
    assert verify.audit(mpath, str(inp), str(out))["total"] == 0


def test_verify_cli_returns_zero_on_clean_run(tmp_path):
    inp = tmp_path / "in"; out = tmp_path / "out"
    inp.mkdir(); out.mkdir()
    mpath = str(tmp_path / "m.csv")
    _seed(str(inp), str(out), mpath)
    buf = StringIO()
    with redirect_stdout(buf):
        rc = cli.main(["verify", str(inp), "-o", str(out),
                       "--manifest", mpath])
    assert rc == 0
    assert "verified" in buf.getvalue()


def test_audit_detects_cas_payload_drift(tmp_path):
    inp = tmp_path / "in"; out = tmp_path / "out"
    inp.mkdir(); out.mkdir()
    mpath = str(tmp_path / "m.csv")
    src = inp / "doc.pdf"
    src.write_bytes(b"payload")
    from stargate import extract
    sha = extract.content_hash(str(src))
    cas_rel = os.path.join(sha[:2], f"{sha}.pdf")
    cas_abs = out / cas_rel
    cas_abs.parent.mkdir(parents=True, exist_ok=True)
    cas_abs.write_bytes(b"tampered")
    manifest.append(mpath, {
        "source": "doc.pdf", "renamed": cas_rel, "sha1": sha,
        "model": "x", "status": "ok",
    })
    report = verify.audit(mpath, str(inp), str(out))
    assert len(report["cas_mismatch"]) == 1
    assert report["cas_mismatch"][0]["live_sha1"]


def test_audit_cas_payload_passes_when_intact(tmp_path):
    inp = tmp_path / "in"; out = tmp_path / "out"
    inp.mkdir(); out.mkdir()
    mpath = str(tmp_path / "m.csv")
    src = inp / "doc.pdf"
    src.write_bytes(b"payload")
    from stargate import extract
    sha = extract.content_hash(str(src))
    cas_rel = os.path.join(sha[:2], f"{sha}.pdf")
    cas_abs = out / cas_rel
    cas_abs.parent.mkdir(parents=True, exist_ok=True)
    cas_abs.write_bytes(b"payload")
    manifest.append(mpath, {
        "source": "doc.pdf", "renamed": cas_rel, "sha1": sha,
        "model": "x", "status": "ok",
    })
    report = verify.audit(mpath, str(inp), str(out))
    assert report["cas_mismatch"] == []
    assert report["ok"] == 1


def test_audit_flags_unreadable_source_as_read_error(tmp_path):
    inp = tmp_path / "in"; out = tmp_path / "out"
    inp.mkdir(); out.mkdir()
    mpath = str(tmp_path / "m.csv")
    _seed(str(inp), str(out), mpath)
    # The source file exists but cannot be hashed (simulate corrupt/unreadable).
    with mock.patch("stargate.verify.extract.content_hash",
                    side_effect=OSError("unreadable")):
        report = verify.audit(mpath, str(inp), str(out))
    # An unreadable file is drift, not a silent pass.
    assert len(report["read_error"]) == 1
    assert report["ok"] == 0


def test_audit_flags_output_escaping_dir_as_read_error(tmp_path):
    inp = tmp_path / "in"; out = tmp_path / "out"
    inp.mkdir(); out.mkdir()
    # A file outside output_dir that a crafted renamed column points to.
    victim = tmp_path / "victim.pdf"
    victim.write_bytes(b"hello")
    src = inp / "doc.pdf"
    src.write_bytes(b"hello")
    from stargate import extract
    sha = extract.content_hash(str(src))
    mpath = str(tmp_path / "m.csv")
    manifest.append(mpath, {
        "source": "doc.pdf", "renamed": "../victim.pdf", "sha1": sha,
        "model": "x", "status": "ok",
    })
    report = verify.audit(mpath, str(inp), str(out))
    assert len(report["read_error"]) == 1
    assert report["ok"] == 0


def test_audit_flags_source_escaping_dir_as_read_error(tmp_path):
    inp = tmp_path / "in"; out = tmp_path / "out"
    inp.mkdir(); out.mkdir()
    # A secret file outside input_dir that a crafted source column points at.
    secret = tmp_path / "secret.pdf"
    secret.write_bytes(b"top-secret")
    from stargate import extract
    secret_sha = extract.content_hash(str(secret))
    # The legit renamed output exists and is in-tree, so the only thing that
    # should flag this row is the escaping source.
    out_file = out / "Renamed.pdf"
    out_file.write_bytes(b"top-secret")
    mpath = str(tmp_path / "m.csv")
    manifest.append(mpath, {
        "source": "../secret.pdf", "renamed": "Renamed.pdf", "sha1": secret_sha,
        "model": "x", "status": "ok",
    })
    # If the source were hashed, sha_mismatch would be empty and ok would be 1.
    with mock.patch("stargate.verify.extract.content_hash") as ch:
        report = verify.audit(mpath, str(inp), str(out))
        # The escaping source must never reach content_hash.
        for call in ch.call_args_list:
            assert os.path.realpath(str(secret)) != os.path.realpath(call.args[0])
    assert len(report["read_error"]) == 1
    assert report["sha_mismatch"] == []
    assert report["ok"] == 0


def test_render_text_shows_read_errors():
    report = {
        "total": 1, "ok": 0,
        "source_missing": [], "output_missing": [],
        "sha_mismatch": [], "cas_mismatch": [],
        "read_error": [{"source": "doc.pdf", "renamed": "R.pdf", "sha1": "h"}],
    }
    text = verify.render_text(report)
    assert "read errors:    1" in text
    assert "doc.pdf -> R.pdf" in text


def test_verify_cli_returns_nonzero_on_drift(tmp_path):
    inp = tmp_path / "in"; out = tmp_path / "out"
    inp.mkdir(); out.mkdir()
    mpath = str(tmp_path / "m.csv")
    _seed(str(inp), str(out), mpath)
    os.remove(out / "Renamed.pdf")
    buf = StringIO()
    with redirect_stdout(buf):
        rc = cli.main(["verify", str(inp), "-o", str(out),
                       "--manifest", mpath, "--json"])
    assert rc == 1
    parsed = json.loads(buf.getvalue())
    assert parsed["output_missing"]
