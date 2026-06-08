import io

from stargate.progress import Reporter


def test_reporter_writes_progress_to_stream():
    stream = io.StringIO()
    r = Reporter(3, stream=stream)
    r.tick()
    r.tick()
    r.tick()
    r.close()
    out = stream.getvalue()
    assert "[1/3]" in out
    assert "[2/3]" in out
    assert "[3/3]" in out
    assert out.endswith("\n")


def test_close_is_quiet_when_nothing_processed():
    stream = io.StringIO()
    Reporter(0, stream=stream).close()
    assert stream.getvalue() == ""


def test_fmt_renders_hours_when_needed():
    assert Reporter._fmt(0) == "00:00"
    assert Reporter._fmt(75) == "01:15"
    assert Reporter._fmt(3661) == "1:01:01"


def test_reporter_tracks_ok_and_failed_buckets():
    stream = io.StringIO()
    r = Reporter(3, stream=stream)
    r.tick("ok")
    r.tick("error: Boom")
    r.tick("dry-run")
    assert r.ok == 2
    assert r.failed == 1
    out = stream.getvalue()
    assert "ok=2 failed=1" in out
