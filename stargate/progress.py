"""Minimal progress reporter for long renaming runs.

Writes a single carriage-return line to ``stderr`` showing files completed,
throughput, and a coarse ETA. No third-party dependencies; safe to use when
output is a terminal or a plain log file (each tick still emits readable text).
"""
import sys
import time
from typing import IO, Optional


class Reporter:
    def __init__(self, total: int, stream: Optional[IO[str]] = None) -> None:
        self.total = total
        self.done = 0
        self.ok = 0
        self.failed = 0
        self.start = time.monotonic()
        self.stream = stream if stream is not None else sys.stderr

    def tick(self, status: str = "ok") -> None:
        self.done += 1
        if status.startswith("error"):
            self.failed += 1
        else:
            self.ok += 1
        elapsed = time.monotonic() - self.start
        rate = self.done / elapsed if elapsed else 0.0
        remaining = (self.total - self.done) / rate if rate else 0.0
        self.stream.write(
            f"\r[{self.done}/{self.total}] "
            f"ok={self.ok} failed={self.failed} "
            f"{rate:5.1f}/s eta {self._fmt(remaining)}"
        )
        self.stream.flush()

    def close(self) -> None:
        if self.done:
            self.stream.write("\n")
            self.stream.flush()

    @staticmethod
    def _fmt(seconds: float) -> str:
        seconds = max(0, int(seconds))
        m, s = divmod(seconds, 60)
        h, m = divmod(m, 60)
        if h:
            return f"{h:d}:{m:02d}:{s:02d}"
        return f"{m:02d}:{s:02d}"
