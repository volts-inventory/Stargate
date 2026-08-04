"""Machine-readable run events for supervising processes.

``import`` and ``watch`` normally report progress to a human -- a log line per
file on stderr, optionally a carriage-return progress bar. That is unparseable
by design. When something *else* is driving the run (the web UI in
:mod:`stargate.server`, a CI job, an editor plug-in) it needs the same
information as data, so ``--events PATH`` writes one JSON object per line
("NDJSON") describing each milestone of the run.

Three event kinds are emitted, always in this order::

    {"event": "start", "total": 3, "workers": 2, "input_dir": "in", ...}
    {"event": "row",   "done": 1, "total": 3, "source": "a.pdf", ...}
    {"event": "end",   "ok": 2, "failed": 1, "dry_run": 0, "total": 3}

``start`` always precedes any ``row``, and exactly one ``end`` closes the
stream -- including when the run processes nothing, so a reader can always
wait for ``end`` rather than for EOF.

The writer is deliberately dumb: it holds a text stream, serialises a dict,
and flushes. Flushing every line is what makes the stream *live* for a reader
on the other end of a pipe; without it the events would arrive in 8 KiB
gulps long after the files they describe were processed.
"""
import json
import sys
from typing import Any, Dict, IO, Optional

# Every event carries this key; readers dispatch on it.
KIND = "event"
START = "start"
ROW = "row"
END = "end"

# Row fields forwarded to listeners. The pipeline's internal row also carries
# ``body`` (up to 8 KB of transcribed document text) and the cost-accounting
# character counts; those are deliberately not streamed -- a progress feed
# should not spray document contents into a log file or an HTTP response.
ROW_FIELDS = ("source", "renamed", "sha1", "category", "model", "status", "title")


def public_row(row: Dict[str, Any]) -> Dict[str, str]:
    """Project a pipeline row down to the fields that are safe to stream."""
    return {k: str(row.get(k, "") or "") for k in ROW_FIELDS}


class Writer:
    """Serialise run events as NDJSON to a text stream.

    ``close()`` closes the underlying stream only when :class:`Writer` opened
    it (i.e. it was constructed from a path). A caller-supplied stream --
    notably ``sys.stdout`` -- is left open, because closing it would take the
    rest of the process down with it.
    """

    def __init__(self, stream: IO[str], *, owns_stream: bool = False) -> None:
        self._stream = stream
        self._owns_stream = owns_stream

    @classmethod
    def open(cls, path: str) -> "Writer":
        """Return a writer for ``path``; ``"-"`` means stdout."""
        if path == "-":
            return cls(sys.stdout)
        # Line buffering is not enough on its own (a crash could still lose the
        # tail), but combined with the explicit flush in emit() it keeps the
        # file readable by `tail -f` while the run is in flight.
        return cls(open(path, "w", encoding="utf-8", buffering=1), owns_stream=True)

    def emit(self, event: Dict[str, Any]) -> None:
        self._stream.write(json.dumps(event, sort_keys=True) + "\n")
        self._stream.flush()

    def close(self) -> None:
        if self._owns_stream:
            self._stream.close()

    def __enter__(self) -> "Writer":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


def start(total: int, **extra: Any) -> Dict[str, Any]:
    return {KIND: START, "total": total, **extra}


def row(index: int, total: int, payload: Dict[str, Any]) -> Dict[str, Any]:
    """Build a ``row`` event. ``index`` is 1-based (files completed so far)."""
    return {KIND: ROW, "done": index, "total": total, **public_row(payload)}


def end(counts: Dict[str, int], total: int, **extra: Any) -> Dict[str, Any]:
    return {
        KIND: END,
        "ok": counts.get("ok", 0),
        "failed": counts.get("failed", 0),
        "dry_run": counts.get("dry_run", 0),
        "total": total,
        **extra,
    }


def parse(line: str) -> Optional[Dict[str, Any]]:
    """Return the event encoded in ``line``, or ``None`` if it isn't one.

    A child process may interleave stray output on the same stream (a warning
    from an imported library, say), so a reader must be able to tell an event
    from noise instead of crashing on it.
    """
    line = line.strip()
    if not line:
        return None
    try:
        obj = json.loads(line)
    except ValueError:
        return None
    if isinstance(obj, dict) and isinstance(obj.get(KIND), str):
        return obj
    return None
