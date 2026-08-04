"""Coverage for the supervised-run manager behind the web UI.

The manager's whole job is to drive a child process, so these tests give it a
real one -- a short ``python -c`` script that prints the same NDJSON a real
``stargate import`` would. That exercises the actual pipe reading, exit-code
handling, and signal escalation instead of a mock of them.
"""
import json
import subprocess
import sys
import time

import pytest

from stargate import runs


def _wait_for(predicate, timeout=15.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


def _script_spawn(script):
    """Return a ``spawn`` callable that runs ``script`` instead of stargate."""
    def spawn(_argv, cwd):
        return subprocess.Popen(
            [sys.executable, "-u", "-c", script],
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            start_new_session=True,
        )
    return spawn


EMITS_TWO_ROWS = """
import json, sys
def emit(obj): print(json.dumps(obj), flush=True)
emit({"event": "start", "total": 2, "workers": 1})
print("a log line from the child", file=sys.stderr, flush=True)
emit({"event": "row", "done": 1, "total": 2, "source": "a.pdf",
      "renamed": "A.pdf", "sha1": "aa", "status": "ok"})
emit({"event": "row", "done": 2, "total": 2, "source": "b.pdf",
      "renamed": "", "sha1": "bb", "status": "error: ValueError"})
emit({"event": "end", "ok": 1, "failed": 1, "dry_run": 0, "total": 2})
"""

SLEEPS_UNTIL_SIGNALLED = """
import time
print('{"event": "start", "total": 100}', flush=True)
time.sleep(120)
"""

EXITS_NONZERO = """
import sys
print("something went wrong", file=sys.stderr, flush=True)
sys.exit(3)
"""


# --- build_argv -------------------------------------------------------------

def test_build_argv_maps_options_onto_flags():
    argv = runs.build_argv("/pdfs", {
        "output_dir": "out", "workers": 4, "categorize": True, "dry_run": False,
    })
    assert argv[1:5] == ["-m", "stargate", "import", "/pdfs"]
    assert "-o" in argv and argv[argv.index("-o") + 1] == "out"
    assert argv[argv.index("--workers") + 1] == "4"
    assert "--categorize" in argv
    assert "--dry-run" not in argv          # a false flag is simply absent
    assert argv[-2:] == ["--events", "-"]   # always supervised


def test_build_argv_emits_negated_flag_only_when_false():
    assert "--no-resume" in runs.build_argv("/pdfs", {"resume": False})
    assert "--no-resume" not in runs.build_argv("/pdfs", {"resume": True})


def test_build_argv_skips_none_and_empty_values():
    argv = runs.build_argv("/pdfs", {"template": None, "exclude": ""})
    assert "--template" not in argv and "--exclude" not in argv


def test_build_argv_refuses_unknown_options():
    # The whole point: a client cannot smuggle an arbitrary flag through.
    with pytest.raises(ValueError, match="unknown run option"):
        runs.build_argv("/pdfs", {"prompt_file": "/etc/passwd"})
    with pytest.raises(ValueError, match="unknown run option"):
        runs.build_argv("/pdfs", {"--events": "/tmp/x"})


def test_build_argv_validates_types_and_command():
    with pytest.raises(ValueError, match="integer"):
        runs.build_argv("/pdfs", {"workers": "lots"})
    with pytest.raises(ValueError, match="boolean"):
        runs.build_argv("/pdfs", {"categorize": "maybe"})
    with pytest.raises(ValueError, match="input_dir is required"):
        runs.build_argv("  ")
    with pytest.raises(ValueError, match="unsupported run command"):
        runs.build_argv("/pdfs", command="undo")


def test_build_argv_accepts_watch():
    assert runs.build_argv("/pdfs", command="watch")[3] == "watch"


# --- supervision ------------------------------------------------------------

def test_manager_records_a_completed_run(tmp_path):
    manager = runs.RunManager(spawn=_script_spawn(EMITS_TWO_ROWS))
    run = manager.start(str(tmp_path))
    assert _wait_for(lambda: not run.active), run.snapshot()

    snap = run.snapshot(with_rows=True)
    assert snap["status"] == runs.DONE
    assert snap["returncode"] == 0
    assert (snap["total"], snap["done"], snap["ok"], snap["failed"]) == (2, 2, 1, 1)
    assert [r["source"] for r in snap["rows"]] == ["a.pdf", "b.pdf"]
    assert any("a log line from the child" in line for line in snap["log"])


def test_manager_marks_a_nonzero_exit_as_failed(tmp_path):
    manager = runs.RunManager(spawn=_script_spawn(EXITS_NONZERO))
    run = manager.start(str(tmp_path))
    assert _wait_for(lambda: not run.active)
    snap = run.snapshot()
    assert snap["status"] == runs.FAILED
    assert snap["returncode"] == 3
    assert "something went wrong" in snap["error"]


def test_only_one_run_may_be_active(tmp_path):
    manager = runs.RunManager(spawn=_script_spawn(SLEEPS_UNTIL_SIGNALLED))
    first = manager.start(str(tmp_path))
    try:
        assert _wait_for(lambda: first.status == runs.RUNNING)
        # Concurrent runs would interleave appends to manifest.csv.
        with pytest.raises(runs.RunBusy):
            manager.start(str(tmp_path))
    finally:
        manager.shutdown()
    assert _wait_for(lambda: not first.active)


def test_cancel_interrupts_the_child(tmp_path):
    manager = runs.RunManager(spawn=_script_spawn(SLEEPS_UNTIL_SIGNALLED))
    run = manager.start(str(tmp_path))
    assert _wait_for(lambda: run.status == runs.RUNNING)

    manager.cancel(run.id)
    assert _wait_for(lambda: not run.active), run.snapshot()
    assert run.snapshot()["status"] == runs.CANCELLED


def test_cancel_is_a_no_op_for_a_finished_run(tmp_path):
    manager = runs.RunManager(spawn=_script_spawn(EMITS_TWO_ROWS))
    run = manager.start(str(tmp_path))
    assert _wait_for(lambda: not run.active)
    assert manager.cancel(run.id).snapshot()["status"] == runs.DONE


def test_unknown_run_id_raises(tmp_path):
    manager = runs.RunManager(spawn=_script_spawn(EMITS_TWO_ROWS))
    with pytest.raises(runs.RunNotFound):
        manager.get("run-9999")


# --- streaming --------------------------------------------------------------

def test_stream_replays_history_to_a_late_subscriber(tmp_path):
    manager = runs.RunManager(spawn=_script_spawn(EMITS_TWO_ROWS))
    run = manager.start(str(tmp_path))
    assert _wait_for(lambda: not run.active)

    # Subscribing after the run finished must still yield the whole story,
    # which is what lets the UI render a run it opened late.
    seen = list(manager.stream(run.id, poll=0.05))
    kinds = [e["event"] for e in seen]
    assert "start" in kinds and kinds.count("row") == 2 and "end" in kinds
    assert seen[-1] == {"event": "status", "status": runs.DONE, "returncode": 0}


def test_stream_delivers_live_events_then_terminates(tmp_path):
    manager = runs.RunManager(spawn=_script_spawn(EMITS_TWO_ROWS))
    run = manager.start(str(tmp_path))
    # No wait: this subscribes while the child is still starting up.
    kinds = [e["event"] for e in manager.stream(run.id, poll=0.05)]
    assert kinds.count("row") == 2
    assert kinds[-1] == "status"


def test_subscriber_registered_mid_run_sees_no_gap(tmp_path):
    run = runs.Run("run-x", ["argv"], "/pdfs", {})
    run.publish({"event": "row", "done": 1, "total": 2, "status": "ok"})
    queue = run.subscribe()
    run.publish({"event": "row", "done": 2, "total": 2, "status": "ok"})
    assert [queue.get_nowait()["done"], queue.get_nowait()["done"]] == [1, 2]


def test_history_is_capped(monkeypatch):
    monkeypatch.setattr(runs, "MAX_HISTORY", 3)
    run = runs.Run("run-x", ["argv"], "/pdfs", {})
    for i in range(6):
        run.publish({"event": "log", "line": str(i)})
    assert run.snapshot()["events_dropped"] == 3
    assert [json.loads(json.dumps(e))["line"] for e in run._history] == ["3", "4", "5"]


def test_a_second_start_event_resets_the_scan_counters():
    # `watch` reruns the pipeline per scan; counters are per-scan, not cumulative.
    run = runs.Run("run-x", ["argv"], "/pdfs", {})
    run.publish({"event": "start", "total": 2})
    run.publish({"event": "row", "done": 1, "total": 2, "status": "ok"})
    run.publish({"event": "start", "total": 5})
    snap = run.snapshot()
    assert snap["total"] == 5 and snap["done"] == 0
    assert snap["ok"] == 1  # lifetime results are kept
