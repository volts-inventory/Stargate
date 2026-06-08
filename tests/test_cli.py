import logging

import pytest

from stargate import cli


def test_configure_logging_sets_level(tmp_path):
    log_file = tmp_path / "log.txt"
    cli._configure_logging("WARNING", str(log_file))
    assert logging.getLogger().level == logging.WARNING


def test_dispatcher_routes_to_import():
    parser = cli._build_dispatcher(cli.HANDLERS, [])
    args = parser.parse_args(["import", "in"])
    assert args.command == "import"
    assert args.input_dir == "in"


def test_dispatcher_accepts_import_overrides():
    parser = cli._build_dispatcher(cli.HANDLERS, [])
    args = parser.parse_args([
        "import", "in", "-o", "out",
        "--provider", "ollama",
        "--model", "gemma4:e4b",
        "--log-level", "DEBUG",
    ])
    assert args.input_dir == "in"
    assert args.output_dir == "out"
    assert args.provider == "ollama"
    assert args.model == "gemma4:e4b"
    assert args.log_level == "DEBUG"


def test_import_requires_a_folder():
    parser = cli._build_dispatcher(cli.HANDLERS, [])
    with pytest.raises(SystemExit):
        parser.parse_args(["import"])  # missing FOLDER positional


def test_a_subcommand_is_required():
    parser = cli._build_dispatcher(cli.HANDLERS, [])
    with pytest.raises(SystemExit):
        parser.parse_args([])  # no implicit default command
