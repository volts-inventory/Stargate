"""Tests for the per-PDF JSON sidecar."""
import json
import os

from stargate import cli, sidecar


def test_prompt_hash_is_stable_and_short():
    a = sidecar.prompt_hash("hello {text}")
    b = sidecar.prompt_hash("hello {text}")
    assert a == b
    assert len(a) == 12
    assert a != sidecar.prompt_hash("other {text}")


def test_build_collects_provenance():
    payload = sidecar.build(
        {"sha1": "abc", "source": "doc.pdf", "renamed": "Doc.pdf",
         "category": "Memo", "model": "gemma4:e4b"},
        {"title": "Doc - body - 23_05", "name": "Doc",
         "summary": "body", "date": "23_05", "type": "Memo"},
        prompt_template="x {text} y",
        provider="ollama",
        timestamp=1700000000,
    )
    assert payload["sha1"] == "abc"
    assert payload["title"] == "Doc - body - 23_05"
    assert payload["type"] == "Memo"
    assert payload["provider"] == "ollama"
    assert payload["model"] == "gemma4:e4b"
    assert payload["prompt_sha1"] == sidecar.prompt_hash("x {text} y")
    assert payload["ingested_at"] == 1700000000
    assert payload["schema_version"] == sidecar.SCHEMA_VERSION


def test_path_for_swaps_extension(tmp_path):
    p = sidecar.path_for(str(tmp_path), "Memo.pdf")
    assert p.endswith("Memo.json")


def test_path_for_keeps_subfolders(tmp_path):
    p = sidecar.path_for(str(tmp_path), os.path.join("Memo", "x.pdf"))
    assert p.endswith(os.path.join("Memo", "x.json"))


def test_write_and_load_roundtrip(tmp_path):
    payload = {"sha1": "a", "title": "T"}
    target = tmp_path / "sub" / "f.json"
    sidecar.write(str(target), payload)
    assert sidecar.load(str(target)) == payload


def test_cli_exposes_sidecars_flag():
    args = cli._build_dispatcher(cli.HANDLERS, []).parse_args(
        ["import", ".", "--sidecars"])
    assert args.sidecars is True
