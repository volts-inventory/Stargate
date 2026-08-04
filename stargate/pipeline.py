"""Orchestrates extraction, model calls, naming, and file placement."""
import fnmatch
import glob
import json
import logging
import multiprocessing
import os
from collections import Counter
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import (
    cas as cas_mod,
    cost,
    events as events_mod,
    extract,
    fields,
    manifest,
    naming,
    progress as progress_mod,
    prompts,
    providers,
    search,
    sidecar,
)
from .config import Config

log = logging.getLogger(__name__)

PathHash = Tuple[str, str]  # (absolute path, sha1)
Row = Dict[str, str]

# Per-worker mutable state. Populated lazily in each subprocess.
_WORKER: Dict[str, Any] = {}


def _init_worker(cfg: Config) -> None:
    """Pool initializer: stash config and build the configured AI provider."""
    _WORKER["cfg"] = cfg
    _WORKER["provider"] = providers.build(cfg)


def _process(task: PathHash) -> Row:
    path, sha = task
    cfg = _WORKER["cfg"]
    provider = _WORKER["provider"]
    source = os.path.basename(path)
    try:
        if not sha:
            sha = extract.content_hash(path)
        text = extract.read_text(path, cfg.max_pages, provider)
        prompt = cfg.prompt_template or prompts.DEFAULT_PROMPT
        raw = provider.title_for(text, prompt)
        parsed = fields.parse(raw)
        stem = naming.apply_style(
            naming.sanitize(fields.render(cfg.template, parsed)),
            cfg.naming_style,
        )
        category = (parsed["type"] or "Uncategorized") if cfg.categorize else ""
        if cfg.cas:
            renamed_rel, _ = cas_mod.place(
                path, cfg.output_dir, sha, stem, dry_run=cfg.dry_run,
            )
        else:
            target_dir = os.path.join(cfg.output_dir, category) if category else cfg.output_dir
            if cfg.dry_run:
                dest = naming.unique_path(target_dir, stem)
            else:
                dest = naming.copy_unique(path, target_dir, stem)
            renamed_rel = os.path.relpath(dest, cfg.output_dir)
        if cfg.sidecars and not cfg.dry_run:
            sidecar.write(
                sidecar.path_for(cfg.output_dir, renamed_rel),
                sidecar.build(
                    {"sha1": sha, "source": source, "renamed": renamed_rel,
                     "category": category, "model": cfg.model},
                    parsed,
                    prompt_template=prompt,
                    provider=cfg.provider,
                ),
            )
        prompt_chars = len(prompt) + len(text)
        return {
            "source": source,
            "renamed": renamed_rel,
            "sha1": sha,
            "category": category,
            "model": cfg.model,
            "status": "dry-run" if cfg.dry_run else "ok",
            "title": parsed["title"],
            "body": text[:8000],
            "input_chars": prompt_chars,
            "output_chars": len(raw or ""),
        }
    except Exception as e:  # noqa: BLE001 - any failure should land in failures.csv
        log.exception("failed: %s", source)
        if not sha:
            try:
                sha = extract.content_hash(path)
            except OSError:
                sha = ""
        return {
            "source": source,
            "renamed": "",
            "sha1": sha,
            "category": "",
            "model": cfg.model,
            "status": f"error: {e.__class__.__name__}",
        }


def _open_index(cfg: Config):
    """Return a sqlite connection for the run's index, or ``None`` if disabled."""
    if cfg.dry_run:
        return None
    path = cfg.index
    if path == "off":
        return None
    if not path:
        path = search.default_db_path(cfg.manifest)
    return search.connect(path)


def _worker_count(cfg: Config) -> int:
    if cfg.workers > 0:
        return cfg.workers
    return max(1, multiprocessing.cpu_count() // 4)


def _select_inputs(cfg: Config) -> List[PathHash]:
    """Pick PDFs to process, deduping identical files and resuming when asked.

    Returns a list of ``(path, sha1)`` pairs so downstream workers do not
    repeat the (potentially expensive) content-hash on large files. The sha
    is the empty string if it could not be computed.

    When ``cfg.retry_failed`` is true the input scan is replaced by the rows
    listed in ``cfg.failures``; ``cfg.limit`` then caps the survivors.
    """
    if cfg.retry_failed:
        keep = _select_retry(cfg)
    else:
        keep = _select_scan(cfg)
    if cfg.limit and len(keep) > cfg.limit:
        log.info("limit: trimming %d -> %d file(s)", len(keep), cfg.limit)
        keep = keep[: cfg.limit]
    return keep


def _select_scan(cfg: Config) -> List[PathHash]:
    pattern = cfg.include or "*.pdf"
    paths = sorted(
        glob.glob(os.path.join(cfg.input_dir, pattern)),
        key=os.path.getsize,
        reverse=True,
    )
    paths = _apply_filters(paths, cfg)
    done = manifest.load(cfg.manifest) if cfg.resume else {}
    seen = set()
    keep: List[PathHash] = []
    skipped_resume = 0
    skipped_dup = 0
    for p in paths:
        try:
            sha = extract.content_hash(p)
        except OSError:
            keep.append((p, ""))
            continue
        if sha in seen:
            skipped_dup += 1
            continue
        seen.add(sha)
        prev = done.get(sha)
        if prev and prev.get("status", "").startswith("ok"):
            skipped_resume += 1
            continue
        keep.append((p, sha))
    if skipped_resume:
        log.info("resume: skipping %d already-processed file(s)", skipped_resume)
    if skipped_dup:
        log.info("dedup: skipping %d duplicate file(s)", skipped_dup)
    return keep


def _apply_filters(paths: List[str], cfg: Config) -> List[str]:
    """Drop paths matched by ``cfg.exclude`` or exceeding ``cfg.max_file_size``."""
    exclude = (cfg.exclude or "").strip()
    cap = max(0, int(cfg.max_file_size or 0))
    if not exclude and not cap:
        return paths
    kept: List[str] = []
    skipped_exclude = 0
    skipped_size = 0
    for p in paths:
        if exclude and fnmatch.fnmatch(os.path.basename(p), exclude):
            skipped_exclude += 1
            continue
        if cap:
            try:
                size = os.path.getsize(p)
            except OSError:
                size = 0
            if size and size > cap:
                skipped_size += 1
                continue
        kept.append(p)
    if skipped_exclude:
        log.info("exclude: skipping %d file(s) matching %r", skipped_exclude, exclude)
    if skipped_size:
        log.info("max-file-size: skipping %d file(s) over %d bytes", skipped_size, cap)
    return kept


def _select_retry(cfg: Config) -> List[PathHash]:
    """Resurface every failed row from ``cfg.failures`` as a fresh task.

    The failures file is left intact here: ``run`` rewrites it only after the
    processing loop completes, so an interrupt mid-run cannot lose not-yet-retried
    rows. Rows whose source file is no longer present in ``input_dir`` are dropped
    with a warning rather than crashing the run.
    """
    failed = manifest.load(cfg.failures)
    if not failed:
        log.info("retry-failed: %s empty or missing", cfg.failures)
        return []
    keep: List[PathHash] = []
    missing = 0
    for sha, row in failed.items():
        path = os.path.join(cfg.input_dir, row.get("source", ""))
        if not os.path.isfile(path):
            missing += 1
            continue
        keep.append((path, sha))
    if missing:
        log.warning("retry-failed: %d source file(s) no longer in %s", missing, cfg.input_dir)
    log.info("retry-failed: queued %d row(s)", len(keep))
    return keep


def _rewrite_failures(cfg: Config, succeeded: set) -> None:
    """Drop ``succeeded`` shas from ``cfg.failures``, writing survivors atomically.

    Called only at the end of a retry-failed run. Because in-loop appends to
    ``cfg.failures`` are suppressed in that mode, the file still holds exactly the
    original failure rows, so we reload, filter, and replace via a temp file.
    """
    if cfg.dry_run or not cfg.failures:
        return
    failed = manifest.load(cfg.failures)
    if not failed:
        return
    survivors = [row for sha, row in failed.items() if sha not in succeeded]
    if not survivors:
        if os.path.exists(cfg.failures):
            os.remove(cfg.failures)
        return
    tmp = f"{cfg.failures}.tmp"
    if os.path.exists(tmp):
        os.remove(tmp)
    for row in survivors:
        manifest.append(tmp, row)
    os.replace(tmp, cfg.failures)


def _summarize(rows: List[Row]) -> Dict[str, int]:
    """Bucket rows by status for the end-of-run summary."""
    buckets: Counter = Counter()
    for r in rows:
        s = r.get("status", "")
        if s.startswith("error"):
            buckets["failed"] += 1
        elif s == "dry-run":
            buckets["dry_run"] += 1
        else:
            buckets["ok"] += 1
    return dict(buckets)


EventHook = Callable[[Dict[str, Any]], None]


def _notify(on_event: Optional[EventHook], event: Dict[str, Any]) -> None:
    """Deliver ``event`` to ``on_event``, never letting a listener kill the run.

    The hook is caller-supplied (a file writer, an HTTP fan-out, a test spy).
    A broken listener is a reporting problem, not a reason to abandon files
    that have already been renamed, so failures are logged and swallowed.
    """
    if on_event is None:
        return
    try:
        on_event(event)
    except Exception:  # noqa: BLE001 - reporting must never fail the run
        log.exception("run event listener raised; continuing")


def run(cfg: Config, on_event: Optional[EventHook] = None) -> List[Row]:
    """Entry point used by the CLI and by tests.

    ``on_event`` receives one dict per run milestone (see :mod:`stargate.events`):
    a ``start``, one ``row`` per completed file, and a final ``end``. It is how
    a supervising process -- the web UI, a CI wrapper -- follows a run live
    without parsing log lines. Passing ``None`` (the default) keeps the
    historical behaviour exactly.
    """
    if not cfg.dry_run:
        os.makedirs(cfg.output_dir, exist_ok=True)
    tasks = _select_inputs(cfg)
    if not tasks:
        log.info("nothing to do")
        if cfg.summary:
            log.info("summary: 0 processed")
        if cfg.json_out:
            with open(cfg.json_out, "w", encoding="utf-8") as f:
                json.dump([], f)
        # Still bracket the empty run with start/end so a listener can always
        # wait for `end` instead of guessing whether the stream stalled.
        _notify(on_event, events_mod.start(0, **_run_meta(cfg, 0)))
        _notify(on_event, events_mod.end({}, 0))
        return []
    workers = _worker_count(cfg)
    log.info("processing %d file(s) on %d worker(s)", len(tasks), workers)
    _notify(on_event, events_mod.start(len(tasks), **_run_meta(cfg, workers)))
    # Pre-flight the provider in the parent so a broken provider/model raises a
    # clear error immediately. If left to the pool initializer, a raising
    # _init_worker makes the Pool silently respawn dying workers and
    # imap_unordered hangs forever (CONC-1).
    providers.build(cfg)
    rows: List[Row] = []
    reporter = progress_mod.Reporter(len(tasks)) if cfg.progress else None
    index_conn = _open_index(cfg)
    # In retry-failed mode we suppress in-loop appends to cfg.failures and rewrite
    # it once at the end, so an interrupt cannot lose not-yet-retried rows (CONC-3).
    succeeded: set = set()
    try:
        with multiprocessing.Pool(workers, initializer=_init_worker, initargs=(cfg,)) as pool:
            for row in pool.imap_unordered(_process, tasks):
                rows.append(row)
                log.info("%s -> %s [%s]", row["source"], row["renamed"] or "-", row["status"])
                if reporter is not None:
                    reporter.tick(row["status"])
                _notify(on_event, events_mod.row(len(rows), len(tasks), row))
                if cfg.dry_run:
                    continue
                if row["status"].startswith("error"):
                    if not cfg.retry_failed:
                        manifest.append(cfg.failures, row)
                else:
                    if cfg.retry_failed and row.get("sha1"):
                        succeeded.add(row["sha1"])
                    manifest.append(cfg.manifest, row)
                    if index_conn is not None:
                        search.upsert(index_conn, row)
    finally:
        if index_conn is not None:
            index_conn.close()
    if cfg.retry_failed and not cfg.dry_run:
        _rewrite_failures(cfg, succeeded)
    if reporter is not None:
        reporter.close()
    buckets = _summarize(rows)
    if cfg.summary:
        log.info(
            "summary: %d ok, %d failed, %d dry-run (total %d)",
            buckets.get("ok", 0),
            buckets.get("failed", 0),
            buckets.get("dry_run", 0),
            len(rows),
        )
        if buckets.get("ok"):
            log.info(cost.render_line(cost.estimate(rows, cfg.model)))
    _notify(on_event, events_mod.end(buckets, len(rows)))
    if cfg.json_out:
        with open(cfg.json_out, "w", encoding="utf-8") as f:
            json.dump([_public_row(r) for r in rows], f, indent=2)
    return rows


def _run_meta(cfg: Config, workers: int) -> Dict[str, Any]:
    """Describe the run's shape for the ``start`` event.

    Only settings a viewer needs to interpret the results are included; the
    prompt template and other bulky fields are left out.
    """
    return {
        "workers": workers,
        "input_dir": cfg.input_dir,
        "output_dir": cfg.output_dir,
        "provider": cfg.provider,
        "model": cfg.model,
        "dry_run": cfg.dry_run,
    }


def _public_row(row: Row) -> Dict[str, str]:
    """Strip indexer/cost fields so --json keeps its historical shape."""
    return {k: row.get(k, "") for k in manifest.FIELDS}
