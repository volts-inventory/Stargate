import os

from stargate import cli, configfile
from stargate.config import Config


def test_load_returns_typed_values(tmp_path):
    rc = tmp_path / ".stargaterc"
    rc.write_text(
        "[stargate]\n"
        "output_dir = ./final\n"
        "workers = 8\n"
        "dry_run = yes\n"
        "summary = true\n"
        "unknown_key = ignored\n"
    )
    out = configfile.load(str(rc))
    assert out == {
        "output_dir": "./final",
        "workers": 8,
        "dry_run": True,
        "summary": True,
    }


def test_load_ignores_input_dir(tmp_path):
    rc = tmp_path / ".stargaterc"
    rc.write_text("[stargate]\ninput_dir = ./pdfs\nworkers = 2\n")
    # input_dir is always a positional argument, never a config key.
    assert configfile.load(str(rc)) == {"workers": 2}


def test_load_no_section_returns_empty(tmp_path):
    rc = tmp_path / "rc"
    rc.write_text("[other]\nfoo = 1\n")
    assert configfile.load(str(rc)) == {}


def test_load_supports_hyphenated_keys(tmp_path):
    rc = tmp_path / "rc"
    rc.write_text("[stargate]\nmax-pages = 12\n")
    assert configfile.load(str(rc)) == {"max_pages": 12}


def test_find_default_picks_cwd_rc(tmp_path, monkeypatch):
    rc = tmp_path / ".stargaterc"
    rc.write_text("[stargate]\n")
    monkeypatch.chdir(tmp_path)
    assert configfile.find_default() == str(rc)


def test_dispatcher_applies_config_file_defaults(tmp_path):
    rc = tmp_path / "rc"
    rc.write_text("[stargate]\nworkers = 5\nmodel = gemma4:e4b\n")
    parser = cli._build_dispatcher(cli.HANDLERS, ["import", "--config", str(rc)])
    args = parser.parse_args(["import", ".", "--config", str(rc)])
    assert args.workers == 5
    assert args.model == "gemma4:e4b"


def test_dispatcher_cli_overrides_config_file(tmp_path):
    rc = tmp_path / "rc"
    rc.write_text("[stargate]\nworkers = 5\n")
    parser = cli._build_dispatcher(cli.HANDLERS, ["import", "--config", str(rc)])
    args = parser.parse_args(["import", ".", "--config", str(rc), "-w", "12"])
    assert args.workers == 12


def test_write_creates_section_when_missing(tmp_path):
    rc = tmp_path / ".stargaterc"
    configfile.write(str(rc), {"provider": "mlx", "model": "mlx-community/gemma-4-e4b-it-4bit"})
    out = configfile.load(str(rc))
    assert out == {"provider": "mlx", "model": "mlx-community/gemma-4-e4b-it-4bit"}


def test_write_preserves_other_keys(tmp_path):
    rc = tmp_path / ".stargaterc"
    rc.write_text("[stargate]\nworkers = 8\nsummary = true\n")
    configfile.write(str(rc), {"provider": "ollama", "model": "gemma4:e4b"})
    out = configfile.load(str(rc))
    assert out == {
        "workers": 8,
        "summary": True,
        "provider": "ollama",
        "model": "gemma4:e4b",
    }


def test_set_provider_writes_per_provider_default_model(tmp_path, capsys):
    rc = tmp_path / ".stargaterc"
    rc_path = str(rc)
    args = cli._build_dispatcher(cli.HANDLERS, ["set-provider"]).parse_args([
        "set-provider", "ollama", "--config", rc_path,
    ])
    assert cli._set_provider(args) == 0
    assert configfile.load(rc_path) == {
        "provider": "ollama",
        "model": "gemma4:e4b",
    }
    captured = capsys.readouterr().out
    assert "provider=ollama" in captured
    assert rc_path in captured


def test_set_provider_honours_explicit_model(tmp_path):
    rc = tmp_path / ".stargaterc"
    args = cli._build_dispatcher(cli.HANDLERS, ["set-provider"]).parse_args([
        "set-provider", "ollama",
        "--model", "gemma4:e4b-q4_K_M",
        "--config", str(rc),
    ])
    cli._set_provider(args)
    assert configfile.load(str(rc)) == {
        "provider": "ollama",
        "model": "gemma4:e4b-q4_K_M",
    }


def test_set_provider_rejects_unknown(tmp_path):
    rc = tmp_path / ".stargaterc"
    args = cli._build_dispatcher(cli.HANDLERS, ["set-provider"]).parse_args([
        "set-provider", "nope", "--config", str(rc),
    ])
    try:
        cli._set_provider(args)
    except SystemExit as e:
        assert "unknown provider" in str(e)
    else:
        raise AssertionError("expected SystemExit")
    assert not rc.exists()


def test_set_provider_accepts_module_attr(tmp_path):
    rc = tmp_path / ".stargaterc"
    args = cli._build_dispatcher(cli.HANDLERS, ["set-provider"]).parse_args([
        "set-provider", "my_pkg.local_llm:build",
        "--model", "llama-3",
        "--config", str(rc),
    ])
    cli._set_provider(args)
    assert configfile.load(str(rc)) == {
        "provider": "my_pkg.local_llm:build",
        "model": "llama-3",
    }


def test_load_excludes_json_out(tmp_path):
    """json_out is per-invocation; it must not be returned as a config default."""
    rc = tmp_path / ".stargaterc"
    rc.write_text("[stargate]\njson_out = /tmp/out.json\nworkers = 3\n")
    out = configfile.load(str(rc))
    assert "json_out" not in out
    assert out == {"workers": 3}


def test_load_missing_file_raises_system_exit():
    """A missing --config path must raise SystemExit, not a raw OSError traceback."""
    import pytest
    with pytest.raises(SystemExit, match="config file"):
        configfile.load("/nonexistent/path.rc")


def test_write_nonexistent_dir_raises_system_exit():
    """write() to a path whose directory doesn't exist must raise SystemExit, not OSError."""
    import pytest
    with pytest.raises(SystemExit, match="config file"):
        configfile.write("/nonexistent/dir/file.rc", {"provider": "ollama"})


def test_write_corrupt_existing_raises_system_exit(tmp_path):
    """A malformed existing file must surface as SystemExit, not a raw configparser.Error."""
    import pytest
    rc = tmp_path / ".stargaterc"
    rc.write_text("[bad section\nnot ini at all")
    with pytest.raises(SystemExit, match="config file"):
        configfile.write(str(rc), {"provider": "ollama"})
