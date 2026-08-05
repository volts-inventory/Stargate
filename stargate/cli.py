"""Command-line entry point.

The CLI is a thin dispatcher over a set of subcommands. A subcommand is always
required -- there is no implicit default -- and ``import`` is the one that
ingests PDFs. The source folder is a required positional argument, so a run
always points at an explicit folder rather than a magic default directory.
"""
import argparse
import contextlib
import json
import logging
import os
import sys
import tempfile
import time
from typing import Callable, Dict, List, Optional

from . import (
    __version__,
    backup,
    browse as browse_mod,
    configfile,
    dedupe as dedupe_mod,
    events,
    exporters,
    lookup,
    manifest as manifest_mod,
    providers,
    search,
    server as server_mod,
    stats as stats_mod,
    tags as tags_mod,
    undo,
    verify as verify_mod,
)
from .config import Config, default_model_for
from .naming import STYLES
from .pipeline import run


def _add_import_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("input_dir", metavar="FOLDER",
                   help="folder of PDFs to import")
    p.add_argument("-o", "--output-dir", default=Config.output_dir,
                   help="where renamed copies are written (default: %(default)s)")
    p.add_argument("--provider", default=Config.provider,
                   help="AI backend: 'mlx' (macOS default), 'ollama' "
                        "(Linux default), or 'module.path:factory' for a "
                        "custom provider (default: %(default)s)")
    p.add_argument("--model", default=Config.model,
                   help="model id passed through to the active provider "
                        "(default: %(default)s)")
    p.add_argument("--max-pages", type=int, default=Config.max_pages,
                   help="number of PDF pages sent to the model (default: %(default)s)")
    p.add_argument("-w", "--workers", type=int, default=Config.workers,
                   help="parallel workers; 0 = auto (cpu_count // 4)")
    p.add_argument("--manifest", default=Config.manifest,
                   help="CSV file recording every rename (default: %(default)s)")
    p.add_argument("--failures", default=Config.failures,
                   help="CSV file recording failed renames (default: %(default)s)")
    p.add_argument("--template", default=Config.template,
                   help=("output name template; placeholders: {title} {name} "
                         "{summary} {date} {type} (default: %(default)s)"))
    p.add_argument("--categorize", action="store_true",
                   help="place files in subfolders by detected document type")
    p.add_argument("--dry-run", action="store_true",
                   help="show proposed names without copying any files")
    p.add_argument("--no-resume", dest="resume", action="store_false",
                   help="reprocess every PDF even if it appears in the manifest")
    p.add_argument("--log-level", default=Config.log_level,
                   choices=["DEBUG", "INFO", "WARNING", "ERROR"],
                   help="console log level (default: %(default)s)")
    p.add_argument("--log-file", default=None, help="also write logs to this file")
    p.add_argument("--include", default=Config.include,
                   help="filename glob applied to the input folder (default: %(default)s)")
    p.add_argument("--exclude", default=Config.exclude,
                   help="filename glob whose matches are skipped after --include")
    p.add_argument("--max-file-size", type=int, default=Config.max_file_size,
                   metavar="BYTES",
                   help="skip PDFs larger than this many bytes; 0 = no cap")
    p.add_argument("--prompt-file", default=None,
                   help="path to a text file whose contents replace the default prompt "
                        "template; must contain the {text} placeholder")
    p.add_argument("--summary", action="store_true",
                   help="log a one-line ok/failed/dry-run tally at the end of the run")
    p.add_argument("--json-out", dest="json_out", default=None, metavar="PATH",
                   help="also write rows to PATH as a JSON array at the end of the run")
    p.add_argument("--naming-style", default=Config.naming_style, choices=list(STYLES),
                   help="casing applied to the final filename (default: %(default)s)")
    p.add_argument("--progress", action="store_true",
                   help="stream a single-line progress indicator to stderr while running")
    p.add_argument("--config", default=None, metavar="PATH",
                   help="INI file under [stargate] whose values become defaults; "
                        "explicit flags still win (default: ./.stargaterc or ~/.stargaterc)")
    p.add_argument("--limit", type=int, default=Config.limit,
                   help="process at most N files this run; 0 = no cap (default: %(default)s)")
    p.add_argument("--retry-failed", dest="retry_failed", action="store_true",
                   help="ignore the input scan and reprocess every row in --failures")
    p.add_argument("--index", default=Config.index, metavar="PATH",
                   help="SQLite FTS5 search index path; empty = derive from --manifest, "
                        "'off' = disable (default: derived)")
    p.add_argument("--sidecars", action="store_true",
                   help="write a {stem}.json metadata sidecar next to each renamed PDF")
    p.add_argument("--cas", action="store_true",
                   help="store renamed copies under {sha[:2]}/{sha}.pdf with a "
                        "friendly symlink under by-title/")
    p.add_argument("--events", default=None, metavar="PATH",
                   help="stream machine-readable NDJSON run events to PATH "
                        "('-' for stdout); one start, one row per file, one end")


def _build_dispatcher(handlers: Dict[str, Callable[[argparse.Namespace], int]],
                      argv: Optional[List[str]] = None) -> argparse.ArgumentParser:
    """Build the top-level parser with a subparser per registered handler.

    ``argv`` is consulted to honour an explicit ``--config`` flag *before*
    parsing, so config-file values become the parser's defaults.
    """
    p = argparse.ArgumentParser(
        prog="stargate",
        description="Import a folder of PDFs into a searchable archive using a local LLM.",
    )
    p.add_argument("--version", action="version", version=f"stargate {__version__}")
    sub = p.add_subparsers(dest="command", required=True, metavar="COMMAND")
    if "import" in handlers:
        im = sub.add_parser("import", help="import a folder of PDFs into the archive")
        _add_import_args(im)
        _apply_config_file(im, argv or [])
    if "watch" in handlers:
        wt = sub.add_parser("watch", help="poll a folder and import new PDFs as they land")
        _add_import_args(wt)
        wt.add_argument("--interval", type=float, default=10.0,
                        help="seconds between scans (default: %(default)s)")
        wt.add_argument("--once", action="store_true",
                        help="run a single scan and exit (useful in tests)")
        wt.add_argument("--iterations", type=int, default=0,
                        help="stop after N iterations; 0 means run forever")
        _apply_config_file(wt, argv or [])
    if "stats" in handlers:
        st = sub.add_parser("stats", help="summarise a manifest by status, model, category, and error")
        st.add_argument("--manifest", default=Config.manifest,
                        help="import manifest CSV (default: %(default)s)")
        st.add_argument("--failures", default=Config.failures,
                        help="failures CSV (default: %(default)s); pass '' to skip")
        st.add_argument("--json", dest="json_out", action="store_true",
                        help="emit the report as JSON instead of plain text")
        st.add_argument("--config", default=None, metavar="PATH",
                        help="INI file under [stargate] whose values become defaults")
        _apply_config_file(st, argv or [])
    if "query" in handlers:
        qy = sub.add_parser("query",
                            help="full-text search the SQLite index built during import")
        qy.add_argument("term", help="search expression (FTS5 syntax when supported, "
                                     "substring otherwise)")
        qy.add_argument("--index", default=Config.index, metavar="PATH",
                        help="SQLite index path (default: derived from --manifest)")
        qy.add_argument("--manifest", default=Config.manifest,
                        help="manifest used to derive the default index path")
        qy.add_argument("--limit", type=int, default=20,
                        help="cap result rows (default: %(default)s)")
        qy.add_argument("--json", dest="json_out", action="store_true",
                        help="emit matches as JSON instead of plain text")
        qy.add_argument("--config", default=None, metavar="PATH",
                        help="INI file under [stargate] whose values become defaults")
        _apply_config_file(qy, argv or [])
    if "verify" in handlers:
        vf = sub.add_parser("verify",
                            help="audit a previous run: source missing, output missing, sha drift")
        vf.add_argument("input_dir", metavar="FOLDER", nargs="?", default="",
                        help="folder the import run read from. OMIT IT to audit "
                             "the outputs alone -- which is how you check an "
                             "archive restored from a backup, where the sources "
                             "were never copied and never should be")
        vf.add_argument("-o", "--output-dir", default=Config.output_dir,
                        help="directory the import run wrote to (default: %(default)s)")
        vf.add_argument("--manifest", default=Config.manifest,
                        help="manifest produced by the import run (default: %(default)s)")
        vf.add_argument("--json", dest="json_out", action="store_true",
                        help="emit the audit as JSON instead of plain text")
        vf.add_argument("--config", default=None, metavar="PATH",
                        help="INI file under [stargate] whose values become defaults")
        _apply_config_file(vf, argv or [])
    if "set-provider" in handlers:
        sp = sub.add_parser("set-provider",
                            help="persist a provider/model choice into .stargaterc")
        sp.add_argument("provider",
                        help="provider name: 'mlx', 'ollama', or "
                             "'module.path:factory'")
        sp.add_argument("--model", default=None,
                        help="model id; defaults to a sensible per-provider pick")
        sp.add_argument("--config", default=None, metavar="PATH",
                        help="config file to update (default: ./.stargaterc)")
    if "browse" in handlers:
        br = sub.add_parser(
            "browse", help="render a static HTML index of the manifest")
        br.add_argument("-o", "--output", default="index.html", metavar="PATH",
                        help="output HTML path (default: %(default)s); "
                             "pass '-' for stdout")
        br.add_argument("--manifest", default=Config.manifest,
                        help="manifest to render (default: %(default)s)")
        br.add_argument("--tags-file", default=None,
                        help="path to the tags CSV (default: derived from --manifest)")
        br.add_argument("--title", default="Stargate archive",
                        help="page title (default: %(default)s)")
        br.add_argument("--config", default=None, metavar="PATH",
                        help="INI file under [stargate] whose values become defaults")
        _apply_config_file(br, argv or [])
    if "info" in handlers:
        nf = sub.add_parser(
            "info", help="show full record for one document by sha prefix or source")
        nf.add_argument("token", help="sha1 prefix (4+ hex chars) or exact source filename")
        nf.add_argument("--manifest", default=Config.manifest,
                        help="manifest to look up (default: %(default)s)")
        nf.add_argument("--output-dir", default=Config.output_dir,
                        help="directory the import run wrote to (default: %(default)s)")
        nf.add_argument("--tags-file", default=None,
                        help="path to the tags CSV (default: derived from --manifest)")
        nf.add_argument("--json", dest="json_out", action="store_true",
                        help="emit the record as JSON instead of plain text")
        nf.add_argument("--config", default=None, metavar="PATH",
                        help="INI file under [stargate] whose values become defaults")
        _apply_config_file(nf, argv or [])
    if "dedupe" in handlers:
        dd = sub.add_parser(
            "dedupe", help="find duplicate PDFs in a folder by sha1")
        dd.add_argument("input_dir", metavar="FOLDER",
                        help="folder to scan")
        dd.add_argument("--include", default=Config.include,
                        help="filename glob (default: %(default)s)")
        dd.add_argument("--apply", action="store_true",
                        help="delete duplicates (keeps the first by name); "
                             "default is a dry-run report")
        dd.add_argument("--json", dest="json_out", action="store_true",
                        help="emit the report as JSON instead of plain text")
        dd.add_argument("--config", default=None, metavar="PATH",
                        help="INI file under [stargate] whose values become defaults")
        _apply_config_file(dd, argv or [])
    if "export" in handlers:
        ex = sub.add_parser(
            "export", help="render a manifest as json/jsonl/markdown")
        ex.add_argument("--format", dest="fmt", default="jsonl",
                        choices=exporters.FORMATS,
                        help="output format (default: %(default)s)")
        ex.add_argument("--manifest", default=Config.manifest,
                        help="manifest to read (default: %(default)s)")
        ex.add_argument("-o", "--output", default=None, metavar="PATH",
                        help="write to PATH (default: stdout)")
        ex.add_argument("--config", default=None, metavar="PATH",
                        help="INI file under [stargate] whose values become defaults")
        _apply_config_file(ex, argv or [])
    if "tag" in handlers:
        tg = sub.add_parser(
            "tag", help="add/remove/list user tags on manifest rows")
        tg.add_argument("action", choices=("add", "remove", "list"),
                        help="what to do")
        tg.add_argument("rest", nargs="*",
                        help="for add/remove: <tag> <sha-or-source>...; "
                             "for list: optional <sha-or-source>")
        tg.add_argument("--manifest", default=Config.manifest,
                        help="manifest used to resolve sha prefixes/sources")
        tg.add_argument("--tags-file", default=None,
                        help="path to the tags CSV (default: derived from --manifest)")
        tg.add_argument("--json", dest="json_out", action="store_true",
                        help="emit machine-readable output")
        tg.add_argument("--config", default=None, metavar="PATH",
                        help="INI file under [stargate] whose values become defaults")
        _apply_config_file(tg, argv or [])
    if "serve" in handlers:
        sv = sub.add_parser(
            "serve", help="run the local web app (JSON API + React UI)")
        sv.add_argument("--host", default=server_mod.DEFAULT_HOST,
                        help="bind address (default: %(default)s); use 0.0.0.0 "
                             "to serve the LAN, which exposes the archive and "
                             "the ability to start runs -- pair it with --token")
        sv.add_argument("--port", type=int, default=server_mod.DEFAULT_PORT,
                        help="bind port (default: %(default)s); 0 picks a free one")
        sv.add_argument("--manifest", default=Config.manifest,
                        help="manifest the app reads and runs append to "
                             "(default: %(default)s)")
        sv.add_argument("--failures", default=Config.failures,
                        help="failures CSV (default: %(default)s)")
        sv.add_argument("-o", "--output-dir", default=Config.output_dir,
                        help="directory holding the renamed PDFs (default: %(default)s)")
        sv.add_argument("--index", default=Config.index, metavar="PATH",
                        help="SQLite index path (default: derived from --manifest)")
        sv.add_argument("--tags-file", default=None,
                        help="path to the tags CSV (default: derived from --manifest)")
        sv.add_argument("--static-dir", default=None, metavar="PATH",
                        help="built React bundle to serve (default: web/dist "
                             "next to the package)")
        sv.add_argument("--read-only", action="store_true",
                        help="refuse every mutating request: no imports, no tag edits")
        sv.add_argument("--no-imports", dest="imports_enabled",
                        action="store_false",
                        help="refuse to start import runs, but allow everything "
                             "else -- tags included. For a box with no model "
                             "behind it: --read-only would also freeze tagging, "
                             "which nothing about a missing GPU requires")
        sv.add_argument("--allow-restore", action="store_true",
                        help="accept a whole archive uploaded to /api/restore, "
                             "REPLACING this one. Independent of --read-only, and "
                             "the pair is the point: a box serving an archive "
                             "authored elsewhere refuses edits -- the next restore "
                             "would destroy them anyway -- while still accepting "
                             "the new archive from the machine that authors it")
        sv.add_argument("--token", default="",
                        help="bearer token accepted on API requests, for "
                             "scripts and curl; a person signs in instead, "
                             "which a non-loopback --host turns on by itself")
        sv.add_argument("--allow-host", dest="allow_hosts", action="append",
                        default=[], metavar="NAME",
                        help="Host header to accept besides loopback, e.g. the "
                             "LAN IP or hostname you browse to (repeatable); "
                             "setting it closes off DNS rebinding")
        sv.add_argument("--allow-origin", dest="allow_origins", action="append",
                        default=[], metavar="ORIGIN",
                        help="extra origin allowed to make changes, e.g. "
                             "https://stargate.example.com when a reverse "
                             "proxy fronts this server (repeatable)")
        sv.add_argument("--provider", default=Config.provider,
                        help="provider preselected in the import form "
                             "(default: %(default)s)")
        sv.add_argument("--model", default="",
                        help="model preselected in the import form "
                             "(default: the provider's default)")
        sv.add_argument("--input-dir", default="", metavar="FOLDER",
                        help="folder preselected in the import form")
        sv.add_argument("--log-level", default=Config.log_level,
                        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
                        help="console log level (default: %(default)s)")
        sv.add_argument("--log-file", default=None, help="also write logs to this file")
        sv.add_argument("--config", default=None, metavar="PATH",
                        help="INI file under [stargate] whose values become defaults")
        _apply_config_file(sv, argv or [])
    if "backup" in handlers:
        bk = sub.add_parser(
            "backup",
            help="write the whole archive to one file, for cloning it elsewhere")
        bk.add_argument("-O", "--output", default="stargate-backup.tar.gz",
                        metavar="FILE",
                        help="where to write the backup ('-' for stdout, so it "
                             "can be piped straight into another host's "
                             "`stargate restore -`) (default: %(default)s)")
        bk.add_argument("--manifest", default=Config.manifest,
                        help="manifest of the archive to back up (default: %(default)s)")
        bk.add_argument("--failures", default=Config.failures,
                        help="failures CSV (default: %(default)s)")
        bk.add_argument("-o", "--output-dir", default=Config.output_dir,
                        help="directory holding the renamed PDFs (default: %(default)s)")
        bk.add_argument("--index", default=Config.index, metavar="PATH",
                        help="SQLite index path (default: derived from --manifest)")
        bk.add_argument("--tags-file", default=None,
                        help="tags CSV (default: derived from --manifest)")
        bk.add_argument("--with-auth", action="store_true",
                        help="include auth.json. Off by default: a password hash "
                             "is not part of an archive's content, and a backup "
                             "usually moves between deployments that each keep "
                             "their own sign-in. Turn it on to clone a whole "
                             "deployment rather than an archive")
        bk.add_argument("--config", default=None, metavar="PATH",
                        help="INI file under [stargate] whose values become defaults")
        _apply_config_file(bk, argv or [])
    if "restore" in handlers:
        rs = sub.add_parser(
            "restore",
            help="replace this archive with one from a backup file")
        rs.add_argument("source", metavar="FILE",
                        help="backup to restore ('-' to read stdin)")
        rs.add_argument("--manifest", default=Config.manifest,
                        help="manifest to write (default: %(default)s)")
        rs.add_argument("--failures", default=Config.failures,
                        help="failures CSV to write (default: %(default)s)")
        rs.add_argument("-o", "--output-dir", default=Config.output_dir,
                        help="where the renamed PDFs go (default: %(default)s)")
        rs.add_argument("--index", default=Config.index, metavar="PATH",
                        help="SQLite index path (default: derived from --manifest)")
        rs.add_argument("--tags-file", default=None,
                        help="tags CSV (default: derived from --manifest)")
        rs.add_argument("--force", action="store_true",
                        help="replace an archive that is already here. Restoring "
                             "is wholesale, not a merge, so without this a "
                             "populated manifest stops the command rather than "
                             "being overwritten")
        rs.add_argument("--dry-run", action="store_true",
                        help="print the backup's header and exit, touching nothing")
        rs.add_argument("--with-auth", action="store_true",
                        help="also restore auth.json when the backup carries one")
        rs.add_argument("--config", default=None, metavar="PATH",
                        help="INI file under [stargate] whose values become defaults")
        _apply_config_file(rs, argv or [])
    if "undo" in handlers:
        un = sub.add_parser("undo", help="delete files copied during a previous run")
        un.add_argument("-o", "--output-dir", default=Config.output_dir,
                        help="directory the import run copied into (default: %(default)s)")
        un.add_argument("--manifest", default=Config.manifest,
                        help="manifest produced by the import run (default: %(default)s)")
        un.add_argument("--dry-run", action="store_true",
                        help="list what would be removed without touching disk")
        un.add_argument("--log-level", default=Config.log_level,
                        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
                        help="console log level (default: %(default)s)")
        un.add_argument("--log-file", default=None, help="also write logs to this file")
        un.add_argument("--config", default=None, metavar="PATH",
                        help="INI file under [stargate] whose values become defaults")
        _apply_config_file(un, argv or [])
    return p


def _configure_logging(level: str, log_file: Optional[str]) -> None:
    handlers: List[logging.Handler] = [logging.StreamHandler(sys.stderr)]
    if log_file:
        handlers.append(logging.FileHandler(log_file))
    logging.basicConfig(
        level=getattr(logging, level),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=handlers,
    )


def _load_prompt_template(path: Optional[str]) -> Optional[str]:
    if not path:
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            body = f.read()
    except OSError as e:
        raise SystemExit(f"cannot open prompt file {path!r}: {e}") from e
    if "{text}" not in body:
        raise SystemExit(f"prompt file {path!r} must contain the {{text}} placeholder")
    return body


def _args_to_config(args: argparse.Namespace) -> Config:
    return Config(
        input_dir=args.input_dir,
        output_dir=args.output_dir,
        provider=args.provider,
        model=args.model,
        max_pages=args.max_pages,
        workers=args.workers,
        manifest=args.manifest,
        failures=args.failures,
        template=args.template,
        categorize=args.categorize,
        dry_run=args.dry_run,
        resume=args.resume,
        log_level=args.log_level,
        log_file=args.log_file,
        include=args.include,
        exclude=args.exclude,
        max_file_size=args.max_file_size,
        prompt_template=_load_prompt_template(args.prompt_file),
        summary=args.summary,
        json_out=args.json_out,
        naming_style=args.naming_style,
        progress=args.progress,
        limit=args.limit,
        retry_failed=args.retry_failed,
        index=args.index,
        sidecars=args.sidecars,
        cas=args.cas,
    )


ARCHIVE_HINT = "no documents imported yet -- run `stargate import <folder>` first"


def _require_input_dir(value: Optional[str]) -> str:
    """Return a non-empty input folder or exit with a usage error."""
    if not value:
        raise SystemExit(
            "no input folder given -- pass one, e.g. `stargate import ~/pdfs`"
        )
    return value


def _require_archive(manifest_path: str) -> None:
    """Exit unless ``manifest_path`` exists and holds at least one row."""
    if not manifest_path or not os.path.exists(manifest_path) \
            or not manifest_mod.load(manifest_path):
        raise SystemExit(ARCHIVE_HINT)


@contextlib.contextmanager
def _event_writer(args: argparse.Namespace):
    """Yield an event hook for ``--events``, or ``None`` when it wasn't asked for.

    Kept as a context manager so a file destination is closed even if the run
    raises, and so the hook itself stays a plain callable that
    :func:`stargate.pipeline.run` can invoke without knowing about streams.
    """
    path = getattr(args, "events", None)
    if not path:
        yield None
        return
    try:
        writer = events.Writer.open(path)
    except OSError as e:
        raise SystemExit(f"cannot open events file {path!r}: {e}") from e
    try:
        yield writer.emit
    finally:
        writer.close()


def _import_docs(args: argparse.Namespace) -> int:
    _require_input_dir(args.input_dir)
    _configure_logging(args.log_level, args.log_file)
    cfg = _args_to_config(args)
    with _event_writer(args) as on_event:
        with providers.local_server(cfg):
            rows = run(cfg, on_event=on_event)
    if rows and all(r.get("status", "").startswith("error") for r in rows):
        return 1
    return 0


def _watch(args: argparse.Namespace) -> int:
    _require_input_dir(args.input_dir)
    _configure_logging(args.log_level, args.log_file)
    cfg = _args_to_config(args)
    log = logging.getLogger("stargate.watch")
    log.info("watching %s (interval=%ss)", cfg.input_dir, args.interval)
    runs = 0
    last_rows: list = []
    with _event_writer(args) as on_event, providers.local_server(cfg):
        try:
            while True:
                last_rows = run(cfg, on_event=on_event)
                runs += 1
                if args.once or (args.iterations and runs >= args.iterations):
                    break
                time.sleep(max(0.0, float(args.interval)))
        except KeyboardInterrupt:  # pragma: no cover - operator-driven exit
            log.info("stopped after %d iteration(s)", runs)
    if last_rows and all(r.get("status", "").startswith("error") for r in last_rows):
        return 1
    return 0


def _apply_config_file(parser: argparse.ArgumentParser, argv: List[str]) -> None:
    """Mutate ``parser`` defaults from a config file if one is found.

    Inspects ``argv`` for ``--config PATH`` first; falls back to the standard
    search path. Unknown keys are ignored so defaults stay safe.
    """
    explicit: Optional[str] = None
    it = iter(argv)
    for tok in it:
        if tok == "--config":
            explicit = next(it, None)
            break
        if tok.startswith("--config="):
            explicit = tok.split("=", 1)[1]
            break
    path = explicit or configfile.find_default()
    if not path:
        return
    parser.set_defaults(**configfile.load(path))


def _undo(args: argparse.Namespace) -> int:
    _require_archive(args.manifest)
    _configure_logging(args.log_level, args.log_file)
    stats = undo.revert(args.manifest, args.output_dir, dry_run=args.dry_run)
    logging.getLogger("stargate.undo").info(
        "undo: %d removed, %d missing, %d kept%s",
        stats["removed"], stats["missing"], stats["kept"],
        " (dry-run)" if args.dry_run else "",
    )
    return 0


def _verify(args: argparse.Namespace) -> int:
    _require_archive(args.manifest)
    if args.input_dir:
        _require_input_dir(args.input_dir)
    report = verify_mod.audit(args.manifest, args.input_dir, args.output_dir)
    if args.json_out:
        print(json.dumps(report, indent=2))
    else:
        print(verify_mod.render_text(report))
    drift = (
        len(report["source_missing"])  # type: ignore[arg-type]
        + len(report["output_missing"])  # type: ignore[arg-type]
        + len(report["sha_mismatch"])  # type: ignore[arg-type]
        + len(report.get("cas_mismatch", []))  # type: ignore[arg-type]
        + len(report.get("read_error", []))  # type: ignore[arg-type]
    )
    return 0 if drift == 0 else 1


def _stats(args: argparse.Namespace) -> int:
    report = stats_mod.compute(args.manifest, args.failures)
    if args.json_out:
        print(json.dumps(report, indent=2))
    else:
        print(stats_mod.render_text(report))
    return 0


def _set_provider(args: argparse.Namespace) -> int:
    provider = args.provider
    if provider not in providers.BUILTINS and ":" not in provider:
        raise SystemExit(
            f"unknown provider {provider!r}; choose from "
            f"{sorted(providers.BUILTINS)} or 'module.path:factory'"
        )
    model = args.model or default_model_for(provider)
    path = args.config or os.path.join(os.getcwd(), ".stargaterc")
    configfile.write(path, {"provider": provider, "model": model})
    print(f"wrote provider={provider} model={model} to {path}")
    return 0


def _browse(args: argparse.Namespace) -> int:
    _require_archive(args.manifest)
    tags_path = args.tags_file or tags_mod.default_path(args.manifest)
    if args.output == "-":
        print(browse_mod.render(args.manifest, tags_path=tags_path, title=args.title))
    else:
        browse_mod.write(args.manifest, args.output,
                         tags_path=tags_path, title=args.title)
    return 0


def _info(args: argparse.Namespace) -> int:
    _require_archive(args.manifest)
    rows = lookup.load_rows(args.manifest)
    try:
        row = lookup.resolve(rows, args.token)
    except LookupError as e:
        raise SystemExit(str(e))
    sha = row.get("sha1", "")
    tags_path = args.tags_file or tags_mod.default_path(args.manifest)
    record = {
        "source": row.get("source", ""),
        "renamed": row.get("renamed", ""),
        "sha1": sha,
        "category": row.get("category", ""),
        "model": row.get("model", ""),
        "status": row.get("status", ""),
        "tags": sorted(tags_mod.for_sha(tags_path, sha)),
    }
    renamed = row.get("renamed", "")
    if renamed and args.output_dir:
        from . import sidecar as sidecar_mod
        sidecar_path = sidecar_mod.path_for(args.output_dir, renamed)
        if os.path.exists(sidecar_path):
            try:
                record["sidecar"] = sidecar_mod.load(sidecar_path)
            except (OSError, ValueError):
                pass
    if args.json_out:
        print(json.dumps(record, indent=2, sort_keys=True))
    else:
        for key in ("source", "renamed", "sha1", "category", "model", "status"):
            print(f"{key:9} {record[key]}")
        print(f"{'tags':9} {', '.join(record['tags']) or '(none)'}")
        if "sidecar" in record:
            print("sidecar:")
            for k in sorted(record["sidecar"]):
                print(f"  {k}: {record['sidecar'][k]}")
    return 0


def _dedupe(args: argparse.Namespace) -> int:
    _require_input_dir(args.input_dir)
    buckets = dedupe_mod.scan(args.input_dir, args.include)
    removed = {"removed": 0, "missing": 0}
    if args.apply and buckets:
        removed = dedupe_mod.apply_removals(dedupe_mod.plan_removals(buckets))
    if args.json_out:
        payload = {
            "duplicates": [
                {"sha1": sha, "paths": paths} for sha, paths in sorted(buckets.items())
            ],
            "applied": bool(args.apply),
            "removed": removed["removed"],
            "missing": removed["missing"],
        }
        print(json.dumps(payload, indent=2))
    else:
        print(dedupe_mod.render_text(buckets, apply=args.apply))
        if args.apply and buckets:
            print(f"removed {removed['removed']} file(s), "
                  f"{removed['missing']} already missing")
    return 1 if buckets else 0


def _export(args: argparse.Namespace) -> int:
    _require_archive(args.manifest)
    if args.output:
        exporters.write(args.manifest, args.fmt, args.output)
        return 0
    body = exporters.render(args.manifest, args.fmt)
    print(body)
    return 0


def _tag(args: argparse.Namespace) -> int:
    _require_archive(args.manifest)
    rows = lookup.load_rows(args.manifest)
    tags_path = args.tags_file or tags_mod.default_path(args.manifest)
    if args.action == "list" and not args.rest:
        pairs = tags_mod.all_pairs(tags_path)
        if args.json_out:
            print(json.dumps([{"sha1": s, "tag": t} for s, t in pairs], indent=2))
        else:
            if not pairs:
                print("no tags")
            for sha, tag in pairs:
                print(f"{sha[:12]}  {tag}")
        return 0
    if args.action == "list":
        if len(args.rest) > 1:
            raise SystemExit("tag list takes at most one <sha-or-source> argument")
        token = args.rest[0]
        try:
            row = lookup.resolve(rows, token)
        except LookupError as e:
            raise SystemExit(str(e))
        sha = row.get("sha1", "")
        these = sorted(tags_mod.for_sha(tags_path, sha))
        if args.json_out:
            print(json.dumps({"sha1": sha, "tags": these}, indent=2))
        else:
            print(", ".join(these) if these else "(no tags)")
        return 0
    if len(args.rest) < 2:
        raise SystemExit(f"tag {args.action} requires <tag> <sha-or-source>...")
    tag_value, *tokens = args.rest
    changed: Dict[str, List[str]] = {}
    for token in tokens:
        try:
            row = lookup.resolve(rows, token)
        except LookupError as e:
            raise SystemExit(str(e))
        sha = row.get("sha1", "")
        if args.action == "add":
            after = tags_mod.add(tags_path, sha, [tag_value])
        else:
            after = tags_mod.remove(tags_path, sha, [tag_value])
        changed[sha] = sorted(after)
    if args.json_out:
        print(json.dumps(
            [{"sha1": s, "tags": t} for s, t in changed.items()], indent=2))
    else:
        for sha, after in changed.items():
            print(f"{sha[:12]}  {', '.join(after) if after else '(no tags)'}")
    return 0


def _serve(args: argparse.Namespace) -> int:
    _configure_logging(args.log_level, args.log_file)
    static_dir = args.static_dir
    if static_dir is None:
        static_dir = server_mod.default_static_dir()
    cfg = server_mod.ServerConfig(
        host=args.host,
        port=args.port,
        manifest=args.manifest,
        failures=args.failures,
        output_dir=args.output_dir,
        index=args.index,
        tags_file=args.tags_file or "",
        static_dir=static_dir,
        read_only=args.read_only,
        allow_restore=args.allow_restore,
        imports_enabled=args.imports_enabled,
        token=args.token,
        allow_hosts=list(args.allow_hosts or []),
        allow_origins=list(args.allow_origins or []),
        provider=args.provider,
        model=args.model,
        input_dir=args.input_dir,
    )
    return server_mod.serve(cfg)


def _query(args: argparse.Namespace) -> int:
    db_path = args.index or search.default_db_path(args.manifest)
    if not os.path.exists(db_path):
        raise SystemExit(ARCHIVE_HINT)
    hits = search.query(db_path, args.term, limit=args.limit)
    if args.json_out:
        print(json.dumps(hits, indent=2))
    else:
        print(search.render_text(hits))
    return 0 if hits else 1


def _backup_layout(args: argparse.Namespace) -> "backup.Layout":
    """The five archive paths, as this invocation names them."""
    return backup.Layout(
        manifest=args.manifest,
        failures=getattr(args, "failures", "") or "",
        tags=getattr(args, "tags_file", None) or tags_mod.default_path(args.manifest),
        index=getattr(args, "index", "") or search.default_db_path(args.manifest) or "",
        output_dir=args.output_dir,
    )


def _backup(args: argparse.Namespace) -> int:
    layout = _backup_layout(args)
    if not os.path.exists(layout.manifest):
        raise SystemExit(ARCHIVE_HINT)
    try:
        if args.output == "-":
            # To a pipe, which is why `write` streams: `stargate backup -o - |
            # ssh box 'stargate restore -'` never lands the archive on either
            # disk as a whole file.
            meta = backup.write(layout, sys.stdout.buffer, with_auth=args.with_auth)
        else:
            with open(args.output, "wb") as fh:
                meta = backup.write(layout, fh, with_auth=args.with_auth)
    except (backup.BackupError, OSError) as exc:
        raise SystemExit(f"backup failed: {exc}") from None
    if args.output != "-":
        size = os.path.getsize(args.output)
        print(f"wrote {args.output} ({meta['documents']} document(s), "
              f"{size / 1e6:.1f} MB)", file=sys.stderr)
    return 0


def _restore(args: argparse.Namespace) -> int:
    layout = _backup_layout(args)
    spooled = ""
    try:
        if args.source == "-":
            fd, spooled = tempfile.mkstemp(prefix="stargate-restore-")
            os.close(fd)
            backup.spool(sys.stdin.buffer, spooled)
            source = spooled
        else:
            source = args.source
        if not os.path.exists(source):
            raise SystemExit(f"no such backup: {source}")
        meta = backup.peek(source)
        if args.dry_run:
            print(json.dumps(meta, indent=2, sort_keys=True))
            return 0
        if os.path.exists(layout.manifest) and not args.force:
            raise SystemExit(
                f"{layout.manifest} already exists and restoring REPLACES it "
                f"wholesale.\nRe-run with --force if that is what you want, or "
                f"back this one up first:\n  stargate backup -O before-restore.tar.gz")
        meta = backup.restore(layout, source, with_auth=args.with_auth)
    except backup.BackupError as exc:
        raise SystemExit(f"restore failed: {exc}") from None
    finally:
        if spooled:
            try:
                os.remove(spooled)
            except OSError:
                pass
    print(f"restored {meta.get('documents', 0)} document(s) from a backup made "
          f"by stargate {meta.get('stargate_version', '?')}", file=sys.stderr)
    # Naming the check is the point: a restore that says "done" proves nothing,
    # and this is the command that does. The source folder is omitted on
    # purpose -- it never travelled.
    print(f"verify it:  stargate verify -o {layout.output_dir}", file=sys.stderr)
    return 0


HANDLERS: Dict[str, Callable[[argparse.Namespace], int]] = {
    "backup": _backup,
    "restore": _restore,
    "import": _import_docs,
    "watch": _watch,
    "undo": _undo,
    "stats": _stats,
    "verify": _verify,
    "query": _query,
    "tag": _tag,
    "export": _export,
    "dedupe": _dedupe,
    "info": _info,
    "browse": _browse,
    "serve": _serve,
    "set-provider": _set_provider,
}


def main(argv: Optional[List[str]] = None) -> int:
    if sys.platform.startswith("win"):
        raise SystemExit("stargate supports macOS (MLX) and Linux (Ollama) only")
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = _build_dispatcher(HANDLERS, argv)
    args = parser.parse_args(argv)
    return HANDLERS[args.command](args)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
