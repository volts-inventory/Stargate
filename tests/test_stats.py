import json

from stargate import cli, manifest, stats


def _populate(path, rows):
    for r in rows:
        manifest.append(path, r)


def test_compute_buckets_status_model_category(tmp_path):
    mpath = str(tmp_path / "m.csv")
    fpath = str(tmp_path / "f.csv")
    _populate(mpath, [
        {"source": "a.pdf", "renamed": "A.pdf", "sha1": "h1",
         "category": "Memo", "model": "flash", "status": "ok"},
        {"source": "b.pdf", "renamed": "B.pdf", "sha1": "h2",
         "category": "Report", "model": "flash", "status": "ok"},
        {"source": "c.pdf", "renamed": "C.pdf", "sha1": "h3",
         "category": "Memo", "model": "pro", "status": "ok"},
    ])
    _populate(fpath, [
        {"source": "d.pdf", "renamed": "", "sha1": "h4",
         "category": "", "model": "flash", "status": "error: Boom"},
        {"source": "e.pdf", "renamed": "", "sha1": "h5",
         "category": "", "model": "flash", "status": "error: Boom"},
    ])

    report = stats.compute(mpath, fpath)

    assert report["total"] == 5
    assert report["status"] == {"ok": 3, "failed": 2}
    assert report["model"] == {"flash": 4, "pro": 1}
    assert report["category"]["Memo"] == 2
    assert report["category"]["(none)"] == 2
    assert report["errors"] == {"Boom": 2}


def test_compute_missing_manifest_is_empty(tmp_path):
    assert stats.compute(str(tmp_path / "nope.csv"))["total"] == 0


def test_render_text_includes_headers():
    txt = stats.render_text({
        "total": 1,
        "status": {"ok": 1},
        "model": {"flash": 1},
        "category": {"Memo": 1},
        "errors": {},
    })
    assert "total processed: 1" in txt
    assert "by model" in txt
    assert "top errors" in txt


def test_stats_subcommand_emits_json(tmp_path, capsys):
    mpath = str(tmp_path / "m.csv")
    _populate(mpath, [
        {"source": "a.pdf", "renamed": "A.pdf", "sha1": "h1",
         "category": "Memo", "model": "flash", "status": "ok"},
    ])
    args = cli._build_dispatcher(cli.HANDLERS, []).parse_args([
        "stats", "--manifest", mpath, "--failures", "", "--json",
    ])
    cli._stats(args)
    out = capsys.readouterr().out
    payload = json.loads(out)
    assert payload["total"] == 1
    assert payload["status"] == {"ok": 1}
