from stargate import cli


def test_watch_subcommand_is_registered():
    parser = cli._build_dispatcher(cli.HANDLERS, [])
    args = parser.parse_args(["watch", "--once", "in"])
    assert args.command == "watch"
    assert args.once is True
    assert args.interval == 10.0
    assert args.input_dir == "in"


def test_watch_runs_once(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(cli, "run", lambda cfg, **kw: calls.append(cfg))
    args = cli._build_dispatcher(cli.HANDLERS, []).parse_args([
        "watch", "--once",
        str(tmp_path),
        "--manifest", str(tmp_path / "m.csv"),
        "--provider", "tests.fake_provider:build",
    ])
    rc = cli._watch(args)
    assert rc == 0
    assert len(calls) == 1
    assert calls[0].input_dir == str(tmp_path)


def test_watch_honours_iterations(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(cli, "run", lambda cfg, **kw: calls.append(cfg))
    monkeypatch.setattr(cli.time, "sleep", lambda _s: None)
    args = cli._build_dispatcher(cli.HANDLERS, []).parse_args([
        "watch",
        "--iterations", "3",
        "--interval", "0",
        str(tmp_path),
        "--manifest", str(tmp_path / "m.csv"),
        "--provider", "tests.fake_provider:build",
    ])
    cli._watch(args)
    assert len(calls) == 3
