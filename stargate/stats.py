"""Analytics over a previously written manifest.

Produces a small dict summarising counts by status, model, category, and
error class. The CLI ``stats`` subcommand renders it either as plain text or
as JSON.
"""
import csv
import os
from collections import Counter
from typing import Dict, Iterable, List


def _read(path: str) -> List[Dict[str, str]]:
    if not path or not os.path.exists(path):
        return []
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _bucket_status(status: str) -> str:
    if status.startswith("error"):
        return "failed"
    if status == "dry-run":
        return "dry_run"
    return "ok"


def compute(manifest_path: str, failures_path: str = "") -> Dict[str, object]:
    rows = _read(manifest_path) + _read(failures_path)
    by_status: Counter = Counter()
    by_model: Counter = Counter()
    by_category: Counter = Counter()
    by_error: Counter = Counter()
    for r in rows:
        bucket = _bucket_status(r.get("status", ""))
        by_status[bucket] += 1
        if r.get("model"):
            by_model[r["model"]] += 1
        cat = r.get("category") or "(none)"
        by_category[cat] += 1
        if bucket == "failed":
            by_error[r.get("status", "").removeprefix("error:").strip() or "Unknown"] += 1
    return {
        "total": len(rows),
        "status": dict(by_status),
        "model": dict(by_model),
        "category": dict(by_category),
        "errors": dict(by_error),
    }


def _fmt_counter(name: str, counts: Dict[str, int], limit: int = 0) -> Iterable[str]:
    items = sorted(counts.items(), key=lambda kv: kv[1], reverse=True)
    if limit:
        items = items[:limit]
    yield f"{name}:"
    if not items:
        yield "  (none)"
        return
    width = max(len(k) for k, _ in items)
    for key, count in items:
        yield f"  {key.ljust(width)}  {count}"


def render_text(report: Dict[str, object]) -> str:
    out = [f"total processed: {report['total']}"]
    out.extend(_fmt_counter("status", report["status"]))  # type: ignore[arg-type]
    out.extend(_fmt_counter("by model", report["model"]))  # type: ignore[arg-type]
    out.extend(_fmt_counter("by category", report["category"]))  # type: ignore[arg-type]
    out.extend(_fmt_counter("top errors", report["errors"], limit=5))  # type: ignore[arg-type]
    return "\n".join(out)
