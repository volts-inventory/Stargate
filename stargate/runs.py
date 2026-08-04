"""Supervise ``stargate import`` runs started from the web UI.

The web server needs to kick off an import, watch it progress, and stop it --
none of which it can do by calling :func:`stargate.pipeline.run` directly.
``run`` blocks for the length of the import, forks a ``multiprocessing.Pool``,
and brings a multi-gigabyte model server up and down. Forking a pool out of a
process that is already serving HTTP on background threads is the classic
fork-with-threads-holding-locks hazard, and there would be no way to interrupt
the run short of killing the server.

So a run is a **child process**: exactly the ``stargate import`` the user could
have typed, plus ``--events -`` so its progress arrives on stdout as NDJSON
(see :mod:`stargate.events`). The manager reads those events, keeps a snapshot
of every run, and fans events out to any number of live subscribers.

Three design points worth knowing:

* **One run at a time.** ``manifest.csv`` is appended by the run's main
  process; two concurrent imports would interleave their appends. The manager
  refuses to start a second run while one is active (:class:`RunBusy`), which
  is also what a single-operator local UI wants.
* **Cancel is Ctrl-C.** Cancellation sends ``SIGINT`` to the child's process
  group, exactly as a terminal would. Python turns that into
  ``KeyboardInterrupt``, which unwinds through the ``local_server`` context
  manager so the model daemon is stopped rather than orphaned -- a plain
  ``SIGTERM`` would skip those ``finally`` blocks. ``SIGTERM`` then ``SIGKILL``
  follow only if the child ignores the interrupt.
* **Arguments are built, never passed through.** The HTTP layer hands over a
  dict; :func:`build_argv` maps known keys onto known flags with typed
  coercion. An unrecognised key is an error, so no caller can smuggle an
  arbitrary flag (``--prompt-file /etc/passwd``) into the command line.
"""
import itertools
import logging
import os
import queue
import signal
import subprocess
import sys
import threading
import time
from typing import Any, Callable, Dict, Iterator, List, Optional

from . import events as events_mod

log = logging.getLogger(__name__)

# Terminal states. Anything else means the child is still alive.
DONE = "done"
FAILED = "failed"
CANCELLED = "cancelled"
RUNNING = "running"
STARTING = "starting"
TERMINAL = {DONE, FAILED, CANCELLED}

# Caps so a huge import cannot grow the server's memory without bound. The
# manifest and the search index remain the complete record of a run; these
# buffers only back the live view and its replay-on-connect.
MAX_ROWS = 5000
MAX_LOG_LINES = 500
MAX_HISTORY = 20000

# How long to wait at each escalation step when cancelling.
SIGINT_GRACE = 20.0
SIGTERM_GRACE = 10.0


class RunBusy(RuntimeError):
    """Raised when a run is requested while another is still active."""


class RunNotFound(LookupError):
    """Raised when a run id does not exist."""


# --- command construction ---------------------------------------------------

# option name -> (flag, kind). ``kind`` drives coercion and how the flag is
# rendered: "str"/"int" take a value, "flag" is present-or-absent, and
# "negated" emits its flag when the value is *false* (--no-resume).
OPTION_FLAGS: Dict[str, tuple] = {
    "output_dir": ("-o", "str"),
    "provider": ("--provider", "str"),
    "model": ("--model", "str"),
    "manifest": ("--manifest", "str"),
    "failures": ("--failures", "str"),
    "index": ("--index", "str"),
    "template": ("--template", "str"),
    "naming_style": ("--naming-style", "str"),
    "include": ("--include", "str"),
    "exclude": ("--exclude", "str"),
    "log_level": ("--log-level", "str"),
    "max_pages": ("--max-pages", "int"),
    "workers": ("--workers", "int"),
    "limit": ("--limit", "int"),
    "max_file_size": ("--max-file-size", "int"),
    "categorize": ("--categorize", "flag"),
    "dry_run": ("--dry-run", "flag"),
    "sidecars": ("--sidecars", "flag"),
    "cas": ("--cas", "flag"),
    "retry_failed": ("--retry-failed", "flag"),
    "resume": ("--no-resume", "negated"),
}

_TRUTHY = {"1", "true", "yes", "on"}
_FALSEY = {"0", "false", "no", "off", ""}


def _as_bool(name: str, value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in _TRUTHY:
            return True
        if lowered in _FALSEY:
            return False
    raise ValueError(f"option {name!r} expects a boolean, got {value!r}")


def _as_int(name: str, value: Any) -> int:
    if isinstance(value, bool):  # bool is an int subclass; reject it explicitly
        raise ValueError(f"option {name!r} expects an integer, got {value!r}")
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ValueError(f"option {name!r} expects an integer, got {value!r}") from None


def build_argv(input_dir: str, options: Optional[Dict[str, Any]] = None,
               *, command: str = "import") -> List[str]:
    """Return the argv for one import run.

    ``options`` keys must appear in :data:`OPTION_FLAGS`; anything else raises
    ``ValueError`` rather than being forwarded. A ``None`` value means "leave
    it at the CLI default", so a caller can send a sparse dict.
    """
    if not input_dir or not str(input_dir).strip():
        raise ValueError("input_dir is required")
    if command not in {"import", "watch"}:
        raise ValueError(f"unsupported run command {command!r}")
    argv = [sys.executable, "-m", "stargate", command, str(input_dir)]
    for name, value in (options or {}).items():
        if name not in OPTION_FLAGS:
            raise ValueError(f"unknown run option {name!r}")
        if value is None:
            continue
        flag, kind = OPTION_FLAGS[name]
        if kind == "flag":
            if _as_bool(name, value):
                argv.append(flag)
        elif kind == "negated":
            if not _as_bool(name, value):
                argv.append(flag)
        elif kind == "int":
            argv.extend([flag, str(_as_int(name, value))])
        else:
            text = str(value)
            if not text:
                continue
            argv.extend([flag, text])
    # Progress is the whole point of supervising the run; it is not caller-settable.
    argv.extend(["--events", "-"])
    return argv


# --- run state --------------------------------------------------------------

class Run:
    """Live state for one supervised import, safe to read from any thread."""

    def __init__(self, run_id: str, argv: List[str], input_dir: str,
                 options: Dict[str, Any]) -> None:
        self.id = run_id
        self.argv = argv
        self.input_dir = input_dir
        self.options = dict(options)
        self.status = STARTING
        self.created_at = time.time()
        self.finished_at: Optional[float] = None
        self.total = 0
        self.done = 0
        self.ok = 0
        self.failed = 0
        self.dry_run = 0
        self.returncode: Optional[int] = None
        self.error: str = ""
        self.rows: List[Dict[str, str]] = []
        self.log: List[str] = []
        self._history: List[Dict[str, Any]] = []
        self._history_dropped = 0
        self._subscribers: List["queue.Queue"] = []
        self._lock = threading.Lock()
        self._proc: Optional[subprocess.Popen] = None
        self._cancelling = False

    # -- publishing --

    def publish(self, event: Dict[str, Any]) -> None:
        """Record ``event`` and hand a copy to every live subscriber."""
        with self._lock:
            self._apply(event)
            if len(self._history) >= MAX_HISTORY:
                # Drop the oldest so a very long run cannot exhaust memory;
                # subscribers that connect later see a truncated replay, which
                # is flagged in the snapshot.
                self._history.pop(0)
                self._history_dropped += 1
            self._history.append(event)
            targets = list(self._subscribers)
        for q in targets:
            try:
                q.put_nowait(event)
            except queue.Full:  # pragma: no cover - unbounded queues in practice
                log.warning("run %s: subscriber queue full, dropping event", self.id)

    def _apply(self, event: Dict[str, Any]) -> None:
        """Fold an event into the snapshot. Caller holds ``self._lock``."""
        kind = event.get(events_mod.KIND)
        if kind == events_mod.START:
            # `watch` re-runs the pipeline on every scan, so a second start
            # resets the per-scan counters rather than accumulating them.
            self.total = int(event.get("total") or 0)
            self.done = 0
            self.status = RUNNING
        elif kind == events_mod.ROW:
            self.done = int(event.get("done") or self.done + 1)
            self.total = max(self.total, int(event.get("total") or 0))
            status = str(event.get("status") or "")
            if status.startswith("error"):
                self.failed += 1
            elif status == "dry-run":
                self.dry_run += 1
            else:
                self.ok += 1
            if len(self.rows) < MAX_ROWS:
                self.rows.append(events_mod.public_row(event))
        elif kind == "log":
            line = str(event.get("line") or "")
            self.log.append(line)
            if len(self.log) > MAX_LOG_LINES:
                del self.log[: len(self.log) - MAX_LOG_LINES]
        elif kind == "status":
            self.status = str(event.get("status") or self.status)
            if "returncode" in event:
                self.returncode = event.get("returncode")
            if event.get("error"):
                self.error = str(event["error"])

    # -- subscription --

    def subscribe(self) -> "queue.Queue":
        """Register a queue pre-loaded with the events published so far.

        Replaying history into the queue *while holding the lock* is what makes
        a late subscriber safe: no event can slip between the replay and the
        subscription, so the stream is complete and in order.
        """
        q: "queue.Queue" = queue.Queue()
        with self._lock:
            for event in self._history:
                q.put_nowait(event)
            self._subscribers.append(q)
        return q

    def unsubscribe(self, q: "queue.Queue") -> None:
        with self._lock:
            if q in self._subscribers:
                self._subscribers.remove(q)

    # -- snapshots --

    @property
    def active(self) -> bool:
        return self.status not in TERMINAL

    def snapshot(self, *, with_rows: bool = False) -> Dict[str, Any]:
        with self._lock:
            data: Dict[str, Any] = {
                "id": self.id,
                "status": self.status,
                "input_dir": self.input_dir,
                "options": self.options,
                # argv is [python, -m, stargate, <command>, <input_dir>, ...]
                "command": self.argv[3] if len(self.argv) > 3 else "import",
                "created_at": self.created_at,
                "finished_at": self.finished_at,
                "total": self.total,
                "done": self.done,
                "ok": self.ok,
                "failed": self.failed,
                "dry_run": self.dry_run,
                "returncode": self.returncode,
                "error": self.error,
                "log": list(self.log),
                "events_dropped": self._history_dropped,
            }
            if with_rows:
                data["rows"] = list(self.rows)
                data["rows_truncated"] = len(self.rows) >= MAX_ROWS
            return data


# --- manager ----------------------------------------------------------------

class RunManager:
    """Owns every supervised run for the lifetime of one server process."""

    def __init__(self, *, max_runs: int = 50,
                 spawn: Optional[Callable[..., subprocess.Popen]] = None) -> None:
        self._runs: Dict[str, Run] = {}
        self._order: List[str] = []
        self._lock = threading.Lock()
        self._ids = itertools.count(1)
        self._max_runs = max_runs
        # Injectable so tests can supervise a stub process instead of a real
        # import (which would need poppler, a model server, and real PDFs).
        self._spawn = spawn or self._popen

    # -- lifecycle --

    def start(self, input_dir: str, options: Optional[Dict[str, Any]] = None,
              *, command: str = "import", cwd: Optional[str] = None) -> Run:
        """Spawn a run, or raise :class:`RunBusy` if one is already active."""
        argv = build_argv(input_dir, options, command=command)
        with self._lock:
            active = [r for r in self._runs.values() if r.active]
            if active:
                raise RunBusy(f"run {active[0].id} is still {active[0].status}")
            run_id = f"run-{next(self._ids):04d}"
            run = Run(run_id, argv, str(input_dir), dict(options or {}))
            self._runs[run_id] = run
            self._order.append(run_id)
            self._prune()
        try:
            proc = self._spawn(argv, cwd)
        except OSError as e:
            run.publish({events_mod.KIND: "status", "status": FAILED,
                         "error": f"could not start run: {e}"})
            run.finished_at = time.time()
            raise
        run._proc = proc
        threading.Thread(target=self._supervise, args=(run, proc),
                         name=f"stargate-{run_id}", daemon=True).start()
        return run

    @staticmethod
    def _popen(argv: List[str], cwd: Optional[str]) -> subprocess.Popen:
        env = dict(os.environ)
        # Unbuffered child stdio; without it the NDJSON events would sit in the
        # child's pipe buffer and the UI would show nothing until the run ended.
        env["PYTHONUNBUFFERED"] = "1"
        return subprocess.Popen(
            argv,
            cwd=cwd or os.getcwd(),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            # Own process group: lets cancel() signal the run and its workers
            # together, and keeps a Ctrl-C in the server's terminal from
            # reaching the child by accident.
            start_new_session=True,
        )

    def _supervise(self, run: Run, proc: subprocess.Popen) -> None:
        """Pump the child's output until it exits, then record the outcome."""
        stderr_thread = threading.Thread(
            target=self._pump_stderr, args=(run, proc), daemon=True)
        stderr_thread.start()
        try:
            if proc.stdout is not None:
                for line in proc.stdout:
                    event = events_mod.parse(line)
                    if event is not None:
                        run.publish(event)
                    elif line.strip():
                        # Stray stdout from a library; keep it visible as a log
                        # line rather than discarding it.
                        run.publish({events_mod.KIND: "log", "line": line.rstrip()})
        except Exception:  # noqa: BLE001 - the run must still be finalised
            log.exception("run %s: error reading events", run.id)
        finally:
            returncode = proc.wait()
            stderr_thread.join(timeout=5)
            self._finish(run, returncode)

    def _pump_stderr(self, run: Run, proc: subprocess.Popen) -> None:
        if proc.stderr is None:
            return
        try:
            for line in proc.stderr:
                line = line.rstrip()
                if line:
                    run.publish({events_mod.KIND: "log", "line": line})
        except Exception:  # noqa: BLE001 - log pumping is best-effort
            log.exception("run %s: error reading logs", run.id)

    def _finish(self, run: Run, returncode: int) -> None:
        if run._cancelling:
            status = CANCELLED
        elif returncode == 0:
            status = DONE
        else:
            status = FAILED
        run.finished_at = time.time()
        event: Dict[str, Any] = {
            events_mod.KIND: "status", "status": status, "returncode": returncode,
        }
        if status == FAILED:
            # The tail of stderr is the most useful thing to show; the full log
            # is already in the snapshot.
            event["error"] = (run.log[-1] if run.log
                              else f"run exited with code {returncode}")
        run.publish(event)

    # -- control --

    def cancel(self, run_id: str) -> Run:
        """Interrupt a run the way Ctrl-C would, escalating if it hangs."""
        run = self.get(run_id)
        proc = run._proc
        if proc is None or not run.active:
            return run
        run._cancelling = True
        run.publish({events_mod.KIND: "log", "line": "cancelling run (SIGINT)"})
        threading.Thread(target=self._escalate, args=(run, proc), daemon=True).start()
        return run

    def _escalate(self, run: Run, proc: subprocess.Popen) -> None:
        for sig, grace in ((signal.SIGINT, SIGINT_GRACE),
                           (signal.SIGTERM, SIGTERM_GRACE)):
            if not self._signal(proc, sig):
                return
            try:
                proc.wait(timeout=grace)
                return
            except subprocess.TimeoutExpired:
                log.warning("run %s ignored %s; escalating", run.id, sig.name)
        run.publish({events_mod.KIND: "log", "line": "run ignored SIGTERM; sending SIGKILL"})
        self._signal(proc, signal.SIGKILL)

    @staticmethod
    def _signal(proc: subprocess.Popen, sig: "signal.Signals") -> bool:
        """Signal the child's whole process group; False if it is already gone."""
        if proc.poll() is not None:
            return False
        try:
            os.killpg(os.getpgid(proc.pid), sig)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                proc.send_signal(sig)
            except (ProcessLookupError, OSError):
                return False
        return True

    def shutdown(self) -> None:
        """Cancel every active run; used when the server is going down."""
        for run in self.list_runs():
            if run.active:
                try:
                    self.cancel(run.id)
                except RunNotFound:  # pragma: no cover - race with pruning
                    pass

    # -- queries --

    def get(self, run_id: str) -> Run:
        with self._lock:
            run = self._runs.get(run_id)
        if run is None:
            raise RunNotFound(f"no such run: {run_id}")
        return run

    def list_runs(self) -> List[Run]:
        """Newest first."""
        with self._lock:
            return [self._runs[i] for i in reversed(self._order) if i in self._runs]

    def active_run(self) -> Optional[Run]:
        for run in self.list_runs():
            if run.active:
                return run
        return None

    def _prune(self) -> None:
        """Forget the oldest finished runs. Caller holds ``self._lock``."""
        while len(self._order) > self._max_runs:
            for i, run_id in enumerate(self._order):
                run = self._runs.get(run_id)
                if run is not None and run.active:
                    continue
                del self._order[i]
                self._runs.pop(run_id, None)
                break
            else:  # pragma: no cover - every run active, nothing to prune
                return

    def stream(self, run_id: str, *, poll: float = 1.0) -> Iterator[Dict[str, Any]]:
        """Yield a run's events, past then live, ending after its terminal status.

        The ``poll`` timeout exists so the generator wakes periodically even
        when the run is quiet: that is what lets the HTTP layer notice a
        disconnected client instead of blocking forever on a dead socket.
        """
        run = self.get(run_id)
        q = run.subscribe()
        try:
            while True:
                try:
                    event = q.get(timeout=poll)
                except queue.Empty:
                    if not run.active:
                        return
                    yield {events_mod.KIND: "ping"}
                    continue
                yield event
                if event.get(events_mod.KIND) == "status" \
                        and event.get("status") in TERMINAL:
                    return
        finally:
            run.unsubscribe(q)
