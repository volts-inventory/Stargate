"""Coverage for the NDJSON run-event stream and the pipeline hook that feeds it."""
import io
import json
import os

from stargate import cli, events, pipeline
from stargate.config import Config


def _patch_read_text(monkeypatch, text="the document text"):
    monkeypatch.setattr(
        pipeline.extract, "read_text",
        lambda path, max_pages, provider: text,
    )


def _cfg(tmp_path, **kw):
    return Config(
        input_dir=str(tmp_path / "in"),
        output_dir=str(tmp_path / "out"),
        manifest=str(tmp_path / "m.csv"),
        failures=str(tmp_path / "f.csv"),
        index="off",
        provider="tests.fake_provider:build",
        workers=1,
        **kw,
    )


def _make_pdfs(tmp_path, count=2):
    src = tmp_path / "in"
    src.mkdir(exist_ok=True)
    for i in range(count):
        (src / f"doc{i}.pdf").write_bytes(f"%PDF-1.4 {i}\n".encode())
    return src


# --- Writer -----------------------------------------------------------------

def test_writer_emits_one_json_object_per_line():
    buf = io.StringIO()
    writer = events.Writer(buf)
    writer.emit(events.start(2, workers=1))
    writer.emit(events.end({"ok": 2}, 2))
    lines = buf.getvalue().strip().split("\n")
    assert [json.loads(line)["event"] for line in lines] == ["start", "end"]
    assert json.loads(lines[0])["total"] == 2
    assert json.loads(lines[1])["ok"] == 2


def test_writer_open_path_round_trips(tmp_path):
    path = tmp_path / "events.ndjson"
    with events.Writer.open(str(path)) as writer:
        writer.emit(events.start(1))
    parsed = [events.parse(line) for line in path.read_text().splitlines()]
    assert [p["event"] for p in parsed] == ["start"]


def test_writer_does_not_close_a_borrowed_stream():
    buf = io.StringIO()
    events.Writer(buf).close()
    assert not buf.closed  # closing sys.stdout would take the process with it


def test_row_event_drops_document_text_and_cost_fields():
    row = {"source": "a.pdf", "renamed": "A.pdf", "sha1": "ab", "status": "ok",
           "title": "A", "body": "secret transcription", "input_chars": 10}
    event = events.row(1, 3, row)
    assert event["done"] == 1 and event["total"] == 3
    assert "body" not in event and "input_chars" not in event
    assert event["source"] == "a.pdf"


def test_parse_ignores_noise_on_the_stream():
    assert events.parse("") is None
    assert events.parse("Warning: something from a library\n") is None
    assert events.parse("[1, 2, 3]") is None
    assert events.parse('{"no_event_key": 1}') is None
    assert events.parse('{"event": "row"}') == {"event": "row"}


# --- pipeline hook ----------------------------------------------------------

def test_run_emits_start_rows_and_end(monkeypatch, tmp_path):
    _patch_read_text(monkeypatch)
    _make_pdfs(tmp_path, 2)
    seen = []
    pipeline.run(_cfg(tmp_path), on_event=seen.append)

    kinds = [e["event"] for e in seen]
    assert kinds[0] == "start" and kinds[-1] == "end"
    assert kinds.count("row") == 2
    assert seen[0]["total"] == 2
    assert seen[0]["provider"] == "tests.fake_provider:build"
    assert [e["done"] for e in seen if e["event"] == "row"] == [1, 2]
    assert seen[-1]["ok"] == 2


def test_run_brackets_an_empty_run_with_start_and_end(tmp_path):
    (tmp_path / "in").mkdir()
    seen = []
    assert pipeline.run(_cfg(tmp_path), on_event=seen.append) == []
    # A listener must be able to wait for `end` rather than guess at a stall.
    assert [e["event"] for e in seen] == ["start", "end"]
    assert seen[0]["total"] == 0 and seen[1]["total"] == 0


def test_run_survives_a_listener_that_raises(monkeypatch, tmp_path):
    _patch_read_text(monkeypatch)
    _make_pdfs(tmp_path, 1)

    def boom(_event):
        raise RuntimeError("listener is broken")

    rows = pipeline.run(_cfg(tmp_path), on_event=boom)
    assert len(rows) == 1 and rows[0]["status"] == "ok"


def test_run_without_a_listener_is_unchanged(monkeypatch, tmp_path):
    _patch_read_text(monkeypatch)
    _make_pdfs(tmp_path, 1)
    rows = pipeline.run(_cfg(tmp_path))
    assert len(rows) == 1 and rows[0]["status"] == "ok"


# --- CLI wiring -------------------------------------------------------------

def test_import_writes_events_when_asked(monkeypatch, tmp_path):
    _patch_read_text(monkeypatch)
    _make_pdfs(tmp_path, 1)
    out = tmp_path / "events.ndjson"
    args = cli._build_dispatcher(cli.HANDLERS, []).parse_args([
        "import", str(tmp_path / "in"),
        "-o", str(tmp_path / "out"),
        "--manifest", str(tmp_path / "m.csv"),
        "--failures", str(tmp_path / "f.csv"),
        "--index", "off",
        "--provider", "tests.fake_provider:build",
        "--events", str(out),
    ])
    assert cli._import_docs(args) == 0
    kinds = [events.parse(line)["event"] for line in out.read_text().splitlines()]
    assert kinds == ["start", "row", "end"]


def test_events_flag_defaults_to_off(monkeypatch, tmp_path):
    _patch_read_text(monkeypatch)
    _make_pdfs(tmp_path, 1)
    args = cli._build_dispatcher(cli.HANDLERS, []).parse_args([
        "import", str(tmp_path / "in"),
        "-o", str(tmp_path / "out"),
        "--manifest", str(tmp_path / "m.csv"),
        "--index", "off",
        "--provider", "tests.fake_provider:build",
    ])
    assert args.events is None
    assert cli._import_docs(args) == 0
    assert not [p for p in os.listdir(tmp_path) if p.endswith(".ndjson")]
