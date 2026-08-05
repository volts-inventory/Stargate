"""HTTP layer for the Stargate web app.

``stargate browse`` already renders the archive as a static page. This module
is the other half: a small JSON API over the same durable state --
``manifest.csv``, the SQLite index, ``tags.csv``, ``failures.csv`` -- plus the
ability to start, watch, and cancel import runs. A React bundle (see ``web/``)
is served alongside it, so ``stargate serve`` is a complete local app rather
than an API you have to bring your own client to.

Everything is stdlib. Stargate ships with one runtime dependency and no
account, and a web UI is not a good reason to add a framework; a threaded
``http.server`` is an unglamorous but entirely adequate fit for one operator
on one machine.

**This server is a remote-control for a tool that reads folders you name and
writes renamed copies.** It is therefore built to be reachable only by you:

* it binds ``127.0.0.1`` unless told otherwise, and logs a warning when told
  otherwise;
* it rejects requests whose ``Host`` header is not the loopback address it is
  bound to, which is what stops a DNS-rebinding page from driving it;
* it rejects state-changing requests carrying a cross-origin ``Origin``, which
  is what stops an ordinary page in your browser from POSTing to it;
* it can require a bearer token (``--token``), and can be put in
  ``--read-only`` mode where every mutating route is refused.

Paths are the other half of the threat model. Documents are served only from
``output_dir`` and only after the resolved real path is confirmed to still be
inside it, so neither a crafted URL nor a tampered ``renamed`` column in the
manifest can read an arbitrary file.
"""
import hmac
import html
import json
import logging
import mimetypes
import os
import posixpath
import socket
import tempfile
import time
import urllib.parse
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional

from . import (
    __version__,
    auth as auth_mod,
    backup as backup_mod,
    events as events_mod,
    lookup,
    runs as runs_mod,
    search,
    sidecar as sidecar_mod,
    stats as stats_mod,
    tags as tags_mod,
    verify as verify_mod,
)
from .config import Config, PROVIDER_DEFAULT_MODELS, default_provider
from .naming import STYLES

log = logging.getLogger(__name__)

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
LOOPBACK = {"127.0.0.1", "::1", "localhost"}

# Only these live under output_dir and only these are ever served: the renamed
# PDFs and the optional JSON sidecars written beside them.
SERVABLE_SUFFIXES = {".pdf": "application/pdf", ".json": "application/json"}

# The sign-in endpoints. They live under /api/ so the Vite dev server proxies
# them, but they are routed ahead of the token check -- see _route_auth.
AUTH_ROUTES = {"/api/login", "/api/logout", "/api/password"}

# Served without a session: the sign-in pages themselves, and the icons and
# manifest a browser fetches to render them or to add a home-screen shortcut.
# All of it is fixed branding that reveals nothing about the archive.
PUBLIC_FILES = {
    "login.html", "change-password.html", "manifest.webmanifest",
    "favicon.ico", "icon.svg", "icon-180.png", "icon-192.png", "icon-512.png",
}

MAX_BODY_BYTES = 256 * 1024
MAX_PAGE_SIZE = 500
DEFAULT_PAGE_SIZE = 50


class ApiError(Exception):
    """An error with an HTTP status attached, raised by any handler."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


@dataclass
class ServerConfig:
    """Where the server reads state from, and what it is allowed to do."""

    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    manifest: str = Config.manifest
    failures: str = Config.failures
    output_dir: str = Config.output_dir
    index: str = ""
    tags_file: str = ""
    static_dir: str = ""
    read_only: bool = False
    # Restoring is a write, but it is not the same KIND of write as adding a
    # tag, so it does not travel with `read_only`. A server whose archive is
    # authored on another machine wants exactly this pair: refuse every edit,
    # because a local edit would be destroyed by the next restore anyway, while
    # still accepting a whole new archive from the machine that does the
    # authoring. Exempting restore from --read-only instead would make the
    # read-only badge in the UI a lie and let anyone signed in replace the
    # archive; requiring write mode for it would make the arrangement
    # impossible. So: off by default, and independent.
    allow_restore: bool = False
    # Imports alone, without the rest of read-only. A box that cannot run the
    # model -- no GPU, or no model server reachable from it -- should not offer
    # to start a run it will only fail, but there is nothing wrong with tagging
    # a document on it. `read_only` is the bigger hammer and refuses both; this
    # refuses only the half that needs a model.
    imports_enabled: bool = True
    token: str = ""
    # Host header values to accept in addition to loopback. Empty means "accept
    # any", which is the only workable default for a non-loopback bind: the
    # operator may reach the server by IP, by hostname, or through a proxy, and
    # guessing wrong would lock them out. Setting it turns Host into a
    # allowlist, which is what closes off DNS rebinding.
    allow_hosts: List[str] = field(default_factory=list)
    # Extra origins allowed to make state-changing requests, for the case where
    # something else (a reverse proxy on another name) fronts this server.
    allow_origins: List[str] = field(default_factory=list)
    # Defaults offered to the import form, so the UI opens on the same settings
    # the CLI would use.
    provider: str = field(default_factory=default_provider)
    model: str = ""
    input_dir: str = ""

    def resolved_index(self) -> str:
        return self.index or search.default_db_path(self.manifest) or ""

    def resolved_tags(self) -> str:
        return self.tags_file or tags_mod.default_path(self.manifest)

    def exposed(self) -> bool:
        """True when this server is reachable from outside the machine."""
        return self.host not in LOOPBACK

    def allowed_host_names(self) -> Optional[set]:
        """Host header names to accept, or ``None`` for "any".

        Loopback is always in the set: an operator on the box should be able to
        reach a LAN-bound server at ``localhost`` without listing it.
        """
        if not self.exposed():
            return set(LOOPBACK)
        if not self.allow_hosts:
            return None
        names = {h.strip().lower() for h in self.allow_hosts if h.strip()}
        return names | set(LOOPBACK)


def default_static_dir() -> str:
    """Where ``npm run build`` puts the bundle, relative to this package."""
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "web", "dist")


# --- helpers ----------------------------------------------------------------

def _int_param(params: Dict[str, List[str]], name: str, default: int,
               *, low: int = 0, high: Optional[int] = None) -> int:
    raw = (params.get(name) or [""])[0]
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ApiError(HTTPStatus.BAD_REQUEST, f"{name} must be an integer") from None
    if value < low:
        raise ApiError(HTTPStatus.BAD_REQUEST, f"{name} must be >= {low}")
    if high is not None and value > high:
        value = high
    return value


def _str_param(params: Dict[str, List[str]], name: str, default: str = "") -> str:
    return (params.get(name) or [default])[0]


def _bool_param(params: Dict[str, List[str]], name: str) -> bool:
    return _str_param(params, name).strip().lower() in {"1", "true", "yes", "on"}


def _host_name(raw: str) -> str:
    """Bare lowercase hostname from a Host header, port and brackets stripped."""
    raw = (raw or "").strip()
    if not raw:
        return "localhost"
    if raw.startswith("["):  # [::1]:8765
        return raw[1:].split("]", 1)[0].lower()
    return raw.rsplit(":", 1)[0].lower() if raw.count(":") == 1 else raw.lower()


def _same_origin(origin: str, host_header: str) -> bool:
    """True when ``origin`` names the same host:port the request was sent to.

    Comparing against the request's own Host is what makes the check work at
    any address without an allowlist. Default ports are normalised so
    ``http://box.lan`` and a ``Host: box.lan`` agree.
    """
    parsed = urllib.parse.urlparse(origin)
    if not parsed.hostname:
        return False
    default_port = {"http": 80, "https": 443}.get(parsed.scheme)
    origin_port = parsed.port or default_port
    host_port_raw = ""
    stripped = (host_header or "").strip()
    if stripped.startswith("["):
        _, _, rest = stripped.partition("]")
        host_port_raw = rest.lstrip(":")
    elif stripped.count(":") == 1:
        host_port_raw = stripped.rsplit(":", 1)[1]
    try:
        host_port = int(host_port_raw) if host_port_raw else default_port
    except ValueError:
        return False
    return (_host_name(host_header) == parsed.hostname.lower()
            and origin_port == host_port)


def _status_bucket(status: str) -> str:
    if status.startswith("error"):
        return "failed"
    if status == "dry-run":
        return "dry-run"
    return "ok"


# --- API --------------------------------------------------------------------

class Api:
    """Request handling with no HTTP in it, so it can be tested directly."""

    def __init__(self, cfg: ServerConfig,
                 manager: Optional[runs_mod.RunManager] = None) -> None:
        self.cfg = cfg
        self.runs = manager if manager is not None else runs_mod.RunManager()

    # -- read routes --

    def health(self) -> Dict[str, Any]:
        return {"status": "ok", "version": __version__}

    def config(self) -> Dict[str, Any]:
        cfg = self.cfg
        active = self.runs.active_run()
        return {
            "version": __version__,
            "read_only": cfg.read_only,
            # Separate from read_only on purpose -- see ServerConfig. The UI
            # needs both to decide what to offer: a read-only server that
            # accepts restores shows the upload and hides the tag editors.
            "allow_restore": cfg.allow_restore,
            # Separate from read_only, and narrower: "this box cannot run the
            # model" rather than "this box accepts no changes".
            "imports_enabled": cfg.imports_enabled,
            # So the UI knows whether to offer a sign-out. The API is already
            # gated by the time this is answered.
            "auth": auth_mod.enabled(),
            "paths": {
                "manifest": os.path.abspath(cfg.manifest),
                "failures": os.path.abspath(cfg.failures),
                "output_dir": os.path.abspath(cfg.output_dir),
                "index": os.path.abspath(cfg.resolved_index()) if cfg.resolved_index() else "",
                "tags": os.path.abspath(cfg.resolved_tags()),
                "cwd": os.getcwd(),
            },
            "archive_ready": os.path.exists(cfg.manifest),
            "defaults": {
                "provider": cfg.provider,
                "model": cfg.model or PROVIDER_DEFAULT_MODELS.get(cfg.provider, ""),
                "input_dir": cfg.input_dir,
                "output_dir": cfg.output_dir,
            },
            "choices": {
                "providers": sorted(PROVIDER_DEFAULT_MODELS),
                "provider_models": dict(PROVIDER_DEFAULT_MODELS),
                "naming_styles": sorted(STYLES),
                "run_options": sorted(runs_mod.OPTION_FLAGS),
            },
            "active_run": active.id if active is not None else None,
        }

    def documents(self, params: Dict[str, List[str]]) -> Dict[str, Any]:
        rows = lookup.load_rows(self.cfg.manifest)
        by_sha = tags_mod.load(self.cfg.resolved_tags())
        needle = _str_param(params, "q").strip().lower()
        category = _str_param(params, "category").strip()
        status = _str_param(params, "status").strip()
        tag = _str_param(params, "tag").strip()

        items: List[Dict[str, Any]] = []
        for row in rows:
            sha = row.get("sha1", "")
            doc_tags = sorted(by_sha.get(sha, set()))
            if needle and needle not in " ".join(
                    [row.get("source", ""), row.get("renamed", ""),
                     row.get("category", ""), " ".join(doc_tags)]).lower():
                continue
            if category and (row.get("category") or "") != category:
                continue
            if status and _status_bucket(row.get("status", "")) != status:
                continue
            if tag and tag not in doc_tags:
                continue
            items.append({**{k: row.get(k, "") for k in
                             ("source", "renamed", "sha1", "category", "model", "status")},
                          "tags": doc_tags})

        reverse = _str_param(params, "order", "asc").lower() == "desc"
        sort_key = _str_param(params, "sort", "source")
        if sort_key not in {"source", "renamed", "category", "status", "model"}:
            sort_key = "source"
        items.sort(key=lambda d: (d.get(sort_key) or "").lower(), reverse=reverse)

        total = len(items)
        offset = _int_param(params, "offset", 0)
        limit = _int_param(params, "limit", DEFAULT_PAGE_SIZE, low=1, high=MAX_PAGE_SIZE)
        return {
            "total": total,
            "offset": offset,
            "limit": limit,
            "items": items[offset:offset + limit],
            "facets": self._facets(rows, by_sha),
        }

    @staticmethod
    def _facets(rows: List[Dict[str, str]],
                by_sha: Dict[str, Any]) -> Dict[str, List[Dict[str, Any]]]:
        """Distinct filter values with counts, so the UI can build its dropdowns."""
        categories: Dict[str, int] = {}
        statuses: Dict[str, int] = {}
        for row in rows:
            cat = row.get("category") or ""
            if cat:
                categories[cat] = categories.get(cat, 0) + 1
            bucket = _status_bucket(row.get("status", ""))
            statuses[bucket] = statuses.get(bucket, 0) + 1
        tag_counts: Dict[str, int] = {}
        for these in by_sha.values():
            for t in these:
                tag_counts[t] = tag_counts.get(t, 0) + 1
        def _pairs(counts: Dict[str, int]) -> List[Dict[str, Any]]:
            return [{"value": k, "count": v} for k, v in sorted(counts.items())]
        return {
            "categories": _pairs(categories),
            "statuses": _pairs(statuses),
            "tags": _pairs(tag_counts),
        }

    def document(self, token: str) -> Dict[str, Any]:
        rows = lookup.load_rows(self.cfg.manifest)
        if not rows:
            raise ApiError(HTTPStatus.NOT_FOUND, "no documents imported yet")
        try:
            row = lookup.resolve(rows, urllib.parse.unquote(token))
        except LookupError as e:
            raise ApiError(HTTPStatus.NOT_FOUND, str(e)) from None
        sha = row.get("sha1", "")
        record: Dict[str, Any] = {
            k: row.get(k, "")
            for k in ("source", "renamed", "sha1", "category", "model", "status")
        }
        record["tags"] = sorted(tags_mod.for_sha(self.cfg.resolved_tags(), sha))
        renamed = row.get("renamed", "")
        record["file_url"] = f"/api/files/{urllib.parse.quote(renamed)}" if renamed else ""
        record["exists"] = bool(renamed) and os.path.isfile(
            os.path.join(self.cfg.output_dir, renamed))
        if renamed:
            path = sidecar_mod.path_for(self.cfg.output_dir, renamed)
            if os.path.exists(path):
                try:
                    record["sidecar"] = sidecar_mod.load(path)
                except (OSError, ValueError):
                    record["sidecar"] = None
        return record

    def search(self, params: Dict[str, List[str]]) -> Dict[str, Any]:
        term = _str_param(params, "q").strip()
        if not term:
            return {"term": "", "hits": [], "total": 0}
        db_path = self.cfg.resolved_index()
        if not db_path or not os.path.exists(db_path):
            raise ApiError(HTTPStatus.NOT_FOUND, "no search index yet -- import some PDFs first")
        limit = _int_param(params, "limit", 20, low=1, high=MAX_PAGE_SIZE)
        hits = search.query(db_path, term, limit=limit)
        by_sha = tags_mod.load(self.cfg.resolved_tags())
        for hit in hits:
            hit["tags"] = sorted(by_sha.get(hit.get("sha1", ""), set()))
        return {"term": term, "hits": hits, "total": len(hits)}

    def stats(self) -> Dict[str, Any]:
        report = stats_mod.compute(self.cfg.manifest, self.cfg.failures)
        report["tags"] = len({sha for sha, _ in tags_mod.all_pairs(self.cfg.resolved_tags())})
        return report

    def failures(self, params: Dict[str, List[str]]) -> Dict[str, Any]:
        rows = lookup.load_rows(self.cfg.failures)
        limit = _int_param(params, "limit", DEFAULT_PAGE_SIZE, low=1, high=MAX_PAGE_SIZE)
        offset = _int_param(params, "offset", 0)
        return {"total": len(rows), "offset": offset, "limit": limit,
                "items": rows[offset:offset + limit]}

    def verify(self, params: Dict[str, List[str]]) -> Dict[str, Any]:
        input_dir = _str_param(params, "input_dir").strip() or self.cfg.input_dir
        if not input_dir:
            raise ApiError(HTTPStatus.BAD_REQUEST,
                           "input_dir is required -- verify re-hashes the original PDFs")
        if not os.path.isdir(input_dir):
            raise ApiError(HTTPStatus.BAD_REQUEST, f"not a folder: {input_dir}")
        report = verify_mod.audit(self.cfg.manifest, input_dir, self.cfg.output_dir)
        drift = sum(len(report.get(k, [])) for k in
                    ("source_missing", "output_missing", "sha_mismatch",
                     "cas_mismatch", "read_error"))
        return {**report, "input_dir": input_dir, "drift": drift, "clean": drift == 0}

    def folders(self, params: Dict[str, List[str]]) -> Dict[str, Any]:
        """List sub-folders of ``path`` and count the PDFs in it.

        Backs the import form's folder picker. Only directory *names* and a
        count are returned -- never file contents -- and the caller could pass
        the same path straight to ``import`` anyway.
        """
        raw = _str_param(params, "path").strip() or os.getcwd()
        path = os.path.abspath(os.path.expanduser(raw))
        if not os.path.isdir(path):
            raise ApiError(HTTPStatus.NOT_FOUND, f"not a folder: {path}")
        dirs: List[str] = []
        pdfs = 0
        try:
            with os.scandir(path) as it:
                for entry in it:
                    try:
                        if entry.is_dir() and not entry.name.startswith("."):
                            dirs.append(entry.name)
                        elif entry.is_file() and entry.name.lower().endswith(".pdf"):
                            pdfs += 1
                    except OSError:
                        continue
        except PermissionError as e:
            raise ApiError(HTTPStatus.FORBIDDEN, f"cannot read {path}: {e}") from None
        parent = os.path.dirname(path)
        return {
            "path": path,
            "parent": parent if parent != path else "",
            "dirs": sorted(dirs),
            "pdf_count": pdfs,
        }

    # -- write routes --

    def _require_writable(self) -> None:
        if self.cfg.read_only:
            raise ApiError(HTTPStatus.FORBIDDEN, "server is running in read-only mode")

    def _require_imports(self) -> None:
        if not self.cfg.imports_enabled:
            raise ApiError(
                HTTPStatus.FORBIDDEN,
                "imports are turned off on this server; it has no model to run "
                "them with. Import on a machine that does and move the archive "
                "over with `stargate backup` / `stargate restore`.")

    def _require_restorable(self) -> None:
        if not self.cfg.allow_restore:
            raise ApiError(
                HTTPStatus.FORBIDDEN,
                "restoring is off; start the server with --allow-restore to accept "
                "a backup")

    # -- backup / restore --

    def backup_layout(self) -> "backup_mod.Layout":
        return backup_mod.Layout.from_config(self.cfg)

    def backup_meta(self, with_auth: bool = False) -> Dict[str, Any]:
        """The header the download would carry, without building the download.

        The UI asks for this before offering the button, so it can say how many
        documents are about to leave rather than presenting an unlabelled file.
        """
        layout = self.backup_layout()
        if not layout.manifest or not os.path.isfile(layout.manifest):
            raise ApiError(HTTPStatus.NOT_FOUND, "no archive here to back up")
        return backup_mod.meta_for(layout, with_auth=with_auth)

    def restore(self, src: str, *, with_auth: bool = False) -> Dict[str, Any]:
        """Replace this host's archive with the backup spooled at ``src``."""
        self._require_restorable()
        try:
            meta = backup_mod.restore(self.backup_layout(), src, with_auth=with_auth)
        except backup_mod.BackupError as exc:
            raise ApiError(HTTPStatus.BAD_REQUEST, str(exc)) from None
        # Nothing to invalidate afterwards: `search.query` opens the index file
        # per call and closes it again, so the next search reads whatever the
        # swap put there. That is worth knowing before anyone adds a cached
        # connection here -- it would survive a restore and answer from an
        # index that no longer exists on disk.
        return {"restored": True, "backup": meta}

    def _resolve_sha(self, token: str) -> str:
        rows = lookup.load_rows(self.cfg.manifest)
        try:
            return lookup.resolve(rows, urllib.parse.unquote(token)).get("sha1", "")
        except LookupError as e:
            raise ApiError(HTTPStatus.NOT_FOUND, str(e)) from None

    def add_tag(self, token: str, body: Dict[str, Any]) -> Dict[str, Any]:
        self._require_writable()
        tag = str(body.get("tag") or "").strip()
        if not tag:
            raise ApiError(HTTPStatus.BAD_REQUEST, "tag is required")
        sha = self._resolve_sha(token)
        after = tags_mod.add(self.cfg.resolved_tags(), sha, [tag])
        return {"sha1": sha, "tags": sorted(after)}

    def remove_tag(self, token: str, tag: str) -> Dict[str, Any]:
        self._require_writable()
        sha = self._resolve_sha(token)
        after = tags_mod.remove(self.cfg.resolved_tags(), sha, [urllib.parse.unquote(tag)])
        return {"sha1": sha, "tags": sorted(after)}

    def start_run(self, body: Dict[str, Any]) -> Dict[str, Any]:
        self._require_writable()
        # Checked after read_only so the stricter, more informative refusal
        # wins when both are set. `cancel_run` is deliberately NOT gated: a run
        # that is somehow in flight should always be stoppable.
        self._require_imports()
        input_dir = str(body.get("input_dir") or "").strip()
        if not input_dir:
            raise ApiError(HTTPStatus.BAD_REQUEST, "input_dir is required")
        input_dir = os.path.abspath(os.path.expanduser(input_dir))
        if not os.path.isdir(input_dir):
            raise ApiError(HTTPStatus.BAD_REQUEST, f"not a folder: {input_dir}")
        options = body.get("options") or {}
        if not isinstance(options, dict):
            raise ApiError(HTTPStatus.BAD_REQUEST, "options must be an object")
        command = str(body.get("command") or "import")
        # The server's own paths win, so a run always feeds the archive this
        # server is reading; a client cannot redirect writes elsewhere.
        options = {**options,
                   "manifest": self.cfg.manifest,
                   "failures": self.cfg.failures}
        options.setdefault("output_dir", self.cfg.output_dir)
        if self.cfg.index:
            options["index"] = self.cfg.index
        try:
            run = self.runs.start(input_dir, options, command=command)
        except runs_mod.RunBusy as e:
            raise ApiError(HTTPStatus.CONFLICT, str(e)) from None
        except ValueError as e:
            raise ApiError(HTTPStatus.BAD_REQUEST, str(e)) from None
        except OSError as e:
            raise ApiError(HTTPStatus.INTERNAL_SERVER_ERROR,
                           f"could not start run: {e}") from None
        self.cfg.input_dir = input_dir
        return run.snapshot()

    def list_runs(self) -> Dict[str, Any]:
        return {"items": [r.snapshot() for r in self.runs.list_runs()]}

    def get_run(self, run_id: str) -> Dict[str, Any]:
        try:
            return self.runs.get(run_id).snapshot(with_rows=True)
        except runs_mod.RunNotFound as e:
            raise ApiError(HTTPStatus.NOT_FOUND, str(e)) from None

    def cancel_run(self, run_id: str) -> Dict[str, Any]:
        self._require_writable()
        try:
            return self.runs.cancel(run_id).snapshot()
        except runs_mod.RunNotFound as e:
            raise ApiError(HTTPStatus.NOT_FOUND, str(e)) from None

    # -- file serving --

    def file_path(self, rel: str) -> str:
        """Resolve ``rel`` under ``output_dir``, refusing anything that escapes.

        Both the URL and the manifest's ``renamed`` column are untrusted, so
        the check is on the *resolved* path (symlinks included -- ``--cas``
        archives are full of them) rather than on the text of the path.
        """
        rel = urllib.parse.unquote(rel)
        if not rel or rel.startswith("/") or "\x00" in rel:
            raise ApiError(HTTPStatus.BAD_REQUEST, "bad file path")
        suffix = os.path.splitext(rel)[1].lower()
        if suffix not in SERVABLE_SUFFIXES:
            raise ApiError(HTTPStatus.FORBIDDEN,
                           "only .pdf documents and .json sidecars are served")
        root = os.path.realpath(self.cfg.output_dir)
        full = os.path.realpath(os.path.join(root, rel))
        if full != root and not full.startswith(root + os.sep):
            raise ApiError(HTTPStatus.FORBIDDEN, "path escapes the output directory")
        if not os.path.isfile(full):
            raise ApiError(HTTPStatus.NOT_FOUND, "no such file")
        return full


# --- HTTP -------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    """Routes HTTP onto :class:`Api`, and serves the React bundle."""

    protocol_version = "HTTP/1.1"
    server_version = f"stargate/{__version__}"
    api: Api  # injected by make_server

    # -- plumbing --

    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
        log.info("%s %s", self.address_string(), fmt % args)

    def _send(self, status: int, body: bytes, content_type: str,
              extra: Optional[Dict[str, str]] = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, payload: Any, status: int = HTTPStatus.OK) -> None:
        body = json.dumps(payload, default=str).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8",
                   {"Cache-Control": "no-store"})

    def _error(self, status: int, message: str) -> None:
        self._json({"error": message, "status": int(status)}, status)

    def _read_body(self) -> Dict[str, Any]:
        length = self.headers.get("Content-Length")
        if not length:
            return {}
        try:
            size = int(length)
        except ValueError:
            raise ApiError(HTTPStatus.BAD_REQUEST, "bad Content-Length") from None
        if size > MAX_BODY_BYTES:
            raise ApiError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "request body too large")
        raw = self.rfile.read(size) if size > 0 else b""
        if not raw:
            return {}
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise ApiError(HTTPStatus.BAD_REQUEST, "body must be JSON") from None
        if not isinstance(payload, dict):
            raise ApiError(HTTPStatus.BAD_REQUEST, "body must be a JSON object")
        return payload

    # -- guards --

    def _check_host(self) -> None:
        """Reject a Host header the operator hasn't said they'd use.

        A DNS-rebinding attack works by pointing an attacker-controlled name at
        the server's address so a browser will treat it as same-origin. Those
        requests still carry the attacker's hostname, so restricting Host
        breaks the attack.

        For a loopback bind that restriction is free -- the only valid names are
        the loopback ones. For an exposed bind it cannot be guessed, so it is
        opt-in via ``--allow-host``; a token protects an exposed server just as
        well, since the attacker's page cannot read one.
        """
        allowed = self.api.cfg.allowed_host_names()
        if allowed is None:
            return
        host = (self.headers.get("Host") or "").strip()
        if _host_name(host) not in allowed:
            raise ApiError(HTTPStatus.FORBIDDEN, f"unexpected Host header: {host!r}")

    def _check_origin(self) -> None:
        """Refuse a state-changing request that came from another origin.

        "Another origin" means genuinely another one -- not merely "not
        localhost". The comparison is against this request's own ``Host``, so
        the app works unchanged whether it is reached at ``127.0.0.1:8765``, at
        ``192.168.1.50:8765`` over the LAN, or through a proxy, while a page on
        any other site is still refused.
        """
        origin = (self.headers.get("Origin") or "").strip()
        if not origin or origin == "null":
            return  # non-browser client (curl, tests) or a same-origin form
        if origin.rstrip("/").lower() in {
                o.rstrip("/").lower() for o in self.api.cfg.allow_origins}:
            return
        if _same_origin(origin, self.headers.get("Host") or ""):
            return
        # A loopback origin is always us: the Vite dev server proxies to this
        # process, and a proxy hop can leave Host and Origin disagreeing.
        if (urllib.parse.urlparse(origin).hostname or "") in LOOPBACK:
            return
        raise ApiError(HTTPStatus.FORBIDDEN, f"cross-origin request from {origin}")

    def _check_token(self, params: Dict[str, List[str]]) -> None:
        """Require a signed-in session, or the token a script would send.

        The token path is unchanged and still satisfies this: it was always the
        way a script authenticated, and a browser login is no reason to break
        curl. What it is no longer is the way a PERSON gets in -- see auth.py.

        The static bundle is exempt here and gated in ``_gate_static`` instead,
        which serves the sign-in page rather than refusing: a browser cannot put
        a header on the ``<script>`` tags of the app shell, and refusing them
        would leave a protected server unable to render its own login form.
        """
        expected = self.api.cfg.token
        if expected:
            header = (self.headers.get("Authorization") or "").strip()
            supplied = header[7:].strip() if header.lower().startswith("bearer ") else ""
            if not supplied:
                # Kept for scripts that predate the cookie. A browser no longer
                # needs it: EventSource carries the session cookie by itself,
                # which is the whole reason the token had to travel in the query
                # string before.
                supplied = _str_param(params, "token")
            if _constant_time_eq(supplied, expected):
                return
        if not auth_mod.enabled():
            if expected:
                raise ApiError(HTTPStatus.UNAUTHORIZED, "missing or invalid token")
            return
        if auth_mod.valid_session(
                auth_mod.session_from_cookies(self.headers.get("Cookie"))):
            return
        raise ApiError(HTTPStatus.UNAUTHORIZED, "sign in")

    # -- sign-in -----------------------------------------------------------

    def _token_ok(self) -> bool:
        """Whether this request carries the configured bearer token."""
        expected = self.api.cfg.token
        if not expected:
            return False
        header = (self.headers.get("Authorization") or "").strip()
        supplied = header[7:].strip() if header.lower().startswith("bearer ") else ""
        return bool(supplied) and _constant_time_eq(supplied, expected)

    def _signed_in(self) -> bool:
        """Whether this request may see the app, by either credential."""
        if not auth_mod.enabled():
            return True
        return self._token_ok() or auth_mod.valid_session(
            auth_mod.session_from_cookies(self.headers.get("Cookie")))

    def _client_addr(self) -> str:
        return self.client_address[0] if self.client_address else "?"

    def _json_with_session(self, payload: Any) -> None:
        body = json.dumps(payload).encode("utf-8")
        self._send(HTTPStatus.OK, body, "application/json; charset=utf-8", {
            "Cache-Control": "no-store",
            "Set-Cookie": auth_mod.cookie_header(auth_mod.issue_session()),
        })

    def _login(self, body: Dict[str, Any]) -> None:
        client = self._client_addr()
        wait = auth_mod.throttled(client)
        if wait:
            # The same answer whatever the credentials were, so a blocked client
            # cannot use this to test a password.
            raise ApiError(HTTPStatus.TOO_MANY_REQUESTS,
                           f"too many attempts -- wait {wait}s")
        user = str(body.get("username", "")).strip()
        password = str(body.get("password", ""))
        if user != auth_mod.username() or not auth_mod.check_password(password):
            auth_mod.note_failure(client)
            # One message for both halves: naming which was wrong tells an
            # attacker which one to keep working on.
            raise ApiError(HTTPStatus.UNAUTHORIZED, "Wrong username or password.")
        auth_mod.clear_failures(client)
        self._json_with_session({"must_change": auth_mod.must_change()})

    def _change_password(self, body: Dict[str, Any]) -> None:
        if not auth_mod.check_password(str(body.get("current", ""))):
            auth_mod.note_failure(self._client_addr())
            raise ApiError(HTTPStatus.UNAUTHORIZED, "Current password is wrong.")
        ok, problem = auth_mod.set_password(str(body.get("new", "")))
        if not ok:
            raise ApiError(HTTPStatus.BAD_REQUEST, problem)
        # The change bumped the token version, so this request's own cookie is
        # already stale. Hand back a fresh one rather than bouncing to login.
        self._json_with_session({"ok": True})

    def _route_auth(self, method: str, path: str) -> None:
        """Serve the three sign-in endpoints, which sit outside the token gate."""
        if method != "POST":
            raise ApiError(HTTPStatus.METHOD_NOT_ALLOWED,
                           f"{method} not allowed here")
        if not auth_mod.enabled():
            raise ApiError(HTTPStatus.NOT_FOUND,
                           "this server is not password protected")
        if path == "/api/logout":
            return self._send(HTTPStatus.OK, b'{"ok":true}',
                              "application/json; charset=utf-8", {
                                  "Cache-Control": "no-store",
                                  "Set-Cookie": auth_mod.cookie_header("", max_age=0),
                              })
        body = self._read_body()
        if path == "/api/login":
            return self._login(body)
        # Changing the password is the one thing a must-change session may do,
        # and it proves itself with the current password rather than the cookie.
        return self._change_password(body)

    # -- dispatch --

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        self._dispatch("GET")

    def do_HEAD(self) -> None:  # noqa: N802
        self._dispatch("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._dispatch("POST")

    def do_DELETE(self) -> None:  # noqa: N802
        self._dispatch("DELETE")

    def do_OPTIONS(self) -> None:  # noqa: N802
        self._send(HTTPStatus.NO_CONTENT, b"", "text/plain",
                   {"Allow": "GET, HEAD, POST, DELETE, OPTIONS"})

    def _dispatch(self, method: str) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        path = posixpath.normpath(urllib.parse.unquote(parsed.path) or "/")
        params = urllib.parse.parse_qs(parsed.query)
        try:
            self._check_host()
            if method in {"POST", "DELETE"}:
                self._check_origin()
            if path in AUTH_ROUTES:
                # Ahead of _check_token: signing in is how a session is
                # obtained, so it cannot itself require one.
                self._route_auth(method, path)
            elif path.startswith("/api/"):
                self._check_token(params)
                self._route_api(method, path, params)
            elif method == "GET":
                self._serve_static(path)
            else:
                self._error(HTTPStatus.METHOD_NOT_ALLOWED, f"{method} not allowed here")
        except ApiError as e:
            self._error(e.status, e.message)
        except BrokenPipeError:  # pragma: no cover - client hung up mid-response
            log.debug("client disconnected during %s %s", method, path)
        except Exception as e:  # noqa: BLE001 - one bad request must not kill the server
            log.exception("unhandled error serving %s %s", method, path)
            self._error(HTTPStatus.INTERNAL_SERVER_ERROR, f"internal error: {e}")

    def _route_api(self, method: str, path: str,
                   params: Dict[str, List[str]]) -> None:
        api = self.api
        parts = [p for p in path.split("/") if p][1:]  # drop the leading "api"

        if method == "GET":
            if parts == ["health"]:
                return self._json(api.health())
            if parts == ["config"]:
                return self._json(api.config())
            if parts == ["stats"]:
                return self._json(api.stats())
            if parts == ["search"]:
                return self._json(api.search(params))
            if parts == ["verify"]:
                return self._json(api.verify(params))
            if parts == ["failures"]:
                return self._json(api.failures(params))
            if parts == ["folders"]:
                return self._json(api.folders(params))
            if parts == ["documents"]:
                return self._json(api.documents(params))
            if len(parts) == 2 and parts[0] == "documents":
                return self._json(api.document(parts[1]))
            if parts == ["runs"]:
                return self._json(api.list_runs())
            if len(parts) == 2 and parts[0] == "runs":
                return self._json(api.get_run(parts[1]))
            if len(parts) == 3 and parts[0] == "runs" and parts[2] == "events":
                return self._stream_events(parts[1])
            if len(parts) >= 2 and parts[0] == "files":
                return self._serve_document("/".join(parts[1:]))
            if parts == ["backup"]:
                return self._stream_backup(params)
            if parts == ["backup", "meta"]:
                return self._json(api.backup_meta(_bool_param(params, "auth")))

        if method == "POST":
            if parts == ["restore"]:
                return self._receive_restore(params)
            if parts == ["runs"]:
                return self._json(api.start_run(self._read_body()),
                                  HTTPStatus.ACCEPTED)
            if len(parts) == 3 and parts[0] == "runs" and parts[2] == "cancel":
                return self._json(api.cancel_run(parts[1]), HTTPStatus.ACCEPTED)
            if len(parts) == 3 and parts[0] == "documents" and parts[2] == "tags":
                return self._json(api.add_tag(parts[1], self._read_body()))

        if method == "DELETE":
            if len(parts) == 4 and parts[0] == "documents" and parts[2] == "tags":
                return self._json(api.remove_tag(parts[1], parts[3]))

        raise ApiError(HTTPStatus.NOT_FOUND, f"no route for {method} {path}")

    # -- backup / restore --

    def _stream_backup(self, params: Dict[str, List[str]]) -> None:
        """Send the archive as a chunked .tar.gz.

        Chunked rather than `_send`, which sets Content-Length from a body it
        already holds: an archive of a few thousand PDFs is gigabytes, and
        buffering one to announce its length would cost the box more memory
        than the box has. The size is genuinely unknown until the last byte is
        gzipped, so chunked transfer-encoding is not a shortcut here, it is the
        only honest answer.
        """
        with_auth = _bool_param(params, "auth")
        meta = self.api.backup_meta(with_auth)  # 404s before any bytes go out
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(meta["created_at"]))
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "application/gzip")
        self.send_header("Transfer-Encoding", "chunked")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Disposition",
                         f'attachment; filename="stargate-backup-{stamp}.tar.gz"')
        self.end_headers()
        if self.command == "HEAD":
            return
        try:
            for block in backup_mod.stream_pieces(self.api.backup_layout(),
                                                  with_auth=with_auth):
                self.wfile.write(b"%X\r\n" % len(block) + block + b"\r\n")
            self.wfile.write(b"0\r\n\r\n")
        except (BrokenPipeError, ConnectionResetError):
            # The browser cancelled the download. Nothing to clean up -- the
            # archive was only ever read.
            log.info("backup download cancelled by the client")
        except backup_mod.BackupError as exc:
            # The headers are already out, so there is no status left to send.
            # Ending the body without the terminating chunk is what tells the
            # client the file is incomplete, which is the truth.
            log.error("backup failed mid-stream: %s", exc)

    def _receive_restore(self, params: Dict[str, List[str]]) -> None:
        """Spool an uploaded backup to disk, then hand it to the Api.

        The body is the one request this server takes that cannot be read into
        memory, so it does not go through `_read_body`. It is written straight
        to a temp file beside the archive -- same filesystem, so the swap that
        follows is a rename rather than a copy -- and only then parsed.
        """
        self.api._require_restorable()
        length = self.headers.get("Content-Length")
        if not length:
            raise ApiError(HTTPStatus.LENGTH_REQUIRED,
                           "restore needs a Content-Length")
        try:
            size = int(length)
        except ValueError:
            raise ApiError(HTTPStatus.BAD_REQUEST, "bad Content-Length") from None
        if size <= 0:
            raise ApiError(HTTPStatus.BAD_REQUEST, "empty upload")

        root = os.path.dirname(os.path.abspath(self.api.cfg.manifest)) or "."
        os.makedirs(root, exist_ok=True)
        fd, spooled = tempfile.mkstemp(prefix=".stargate-upload-", dir=root)
        os.close(fd)
        try:
            landed = backup_mod.spool(self.rfile, spooled, limit=size)
            if landed != size:
                raise ApiError(HTTPStatus.BAD_REQUEST,
                               f"upload cut short: {landed} of {size} bytes")
            self._json(self.api.restore(spooled, with_auth=_bool_param(params, "auth")))
        finally:
            try:
                os.remove(spooled)
            except OSError:
                pass

    # -- documents --

    def _serve_document(self, rel: str) -> None:
        full = self.api.file_path(rel)
        suffix = os.path.splitext(full)[1].lower()
        try:
            with open(full, "rb") as f:
                body = f.read()
        except OSError as e:
            raise ApiError(HTTPStatus.NOT_FOUND, f"cannot read file: {e}") from None
        # Inline so the browser's PDF viewer can render it; the sandbox CSP and
        # nosniff keep a hostile file from acting as a page on this origin.
        self._send(HTTPStatus.OK, body, SERVABLE_SUFFIXES[suffix], {
            "Content-Disposition":
                f'inline; filename="{os.path.basename(full)}"',
            "Content-Security-Policy": "sandbox; default-src 'none'",
            "Cache-Control": "no-store",
        })

    # -- SSE --

    def _stream_events(self, run_id: str) -> None:
        """Stream a run's events as Server-Sent Events until it finishes."""
        try:
            stream = self.api.runs.stream(run_id)
        except runs_mod.RunNotFound as e:
            raise ApiError(HTTPStatus.NOT_FOUND, str(e)) from None
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Accel-Buffering", "no")
        # The response length is unknowable, so this connection ends the
        # keep-alive session rather than being framed.
        self.send_header("Connection", "close")
        self.close_connection = True
        self.end_headers()
        try:
            for event in stream:
                kind = event.get(events_mod.KIND, "message")
                if kind == "ping":
                    # A comment frame keeps proxies and idle timeouts at bay
                    # without the client having to handle a pseudo-event.
                    self.wfile.write(b": ping\n\n")
                else:
                    payload = json.dumps(event, default=str)
                    self.wfile.write(
                        f"event: {kind}\ndata: {payload}\n\n".encode("utf-8"))
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            log.debug("SSE client for %s disconnected", run_id)
        finally:
            stream.close()

    # -- static --

    def _gate_static(self, rel: str) -> str:
        """Swap the requested file for a sign-in page when one is owed.

        The bundle is gated here rather than in ``_check_token`` because a
        browser cannot put an Authorization header on the ``<script>`` tags of
        the app shell. Refusing them outright would leave a protected server
        unable to render its own login form, so an unauthenticated GET is
        answered with the form instead of a 401.
        """
        if not auth_mod.enabled() or rel in PUBLIC_FILES:
            return rel
        if not self._signed_in():
            return "login.html"
        # The forced change belongs to whoever signed in with the seeded
        # password. A caller holding the token never typed it and could not
        # complete the form, which asks for the current password.
        if auth_mod.must_change() and not self._token_ok():
            return "change-password.html"
        return rel

    def _serve_static(self, path: str) -> None:
        root = self.api.cfg.static_dir
        if not root or not os.path.isdir(root):
            return self._send(HTTPStatus.OK, _no_bundle_page(root),
                              "text/html; charset=utf-8")
        rel = self._gate_static(path.lstrip("/") or "index.html")
        full = os.path.realpath(os.path.join(os.path.realpath(root), rel))
        real_root = os.path.realpath(root)
        if full != real_root and not full.startswith(real_root + os.sep):
            raise ApiError(HTTPStatus.FORBIDDEN, "path escapes the static directory")
        if os.path.isdir(full):
            full = os.path.join(full, "index.html")
        if not os.path.isfile(full):
            # Single-page app: unknown non-asset paths are client-side routes.
            full = os.path.join(real_root, "index.html")
            if not os.path.isfile(full):
                raise ApiError(HTTPStatus.NOT_FOUND, "not found")
        try:
            with open(full, "rb") as f:
                body = f.read()
        except OSError:
            raise ApiError(HTTPStatus.NOT_FOUND, "not found") from None
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype == "application/javascript":
            ctype = f"{ctype}; charset=utf-8"
        # Vite fingerprints asset filenames, so they can be cached hard while
        # the entry document must always be revalidated.
        cache = ("public, max-age=31536000, immutable"
                 if "/assets/" in full.replace(os.sep, "/") else "no-cache")
        self._send(HTTPStatus.OK, body, ctype, {"Cache-Control": cache})


def _constant_time_eq(a: str, b: str) -> bool:
    """Compare two tokens without leaking their length difference by timing."""
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def _no_bundle_page(root: str) -> bytes:
    """Explain how to build the UI when only the API is available."""
    where = html.escape(root or "web/dist")
    return (
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        "<title>Stargate</title>"
        "<style>body{font-family:system-ui,sans-serif;margin:3em auto;max-width:40em;"
        "line-height:1.5;color:#111}code{background:#f4f4f5;padding:.15em .4em;"
        "border-radius:4px}</style></head><body>"
        "<h1>Stargate API is running</h1>"
        f"<p>The web UI has not been built yet — nothing at <code>{where}</code>.</p>"
        "<p>Build it once:</p>"
        "<pre><code>cd web\nnpm install\nnpm run build</code></pre>"
        "<p>Then reload this page. The JSON API is available now at "
        "<code>/api/config</code>, <code>/api/documents</code>, "
        "<code>/api/search?q=…</code>, and <code>/api/stats</code>.</p>"
        "</body></html>"
    ).encode("utf-8")


class Server(ThreadingHTTPServer):
    """Threaded so one slow request (an SSE stream) cannot block the rest."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, handler_cls, api: Api) -> None:
        self.api = api
        super().__init__(addr, handler_cls)

    def server_close(self) -> None:
        self.api.runs.shutdown()
        super().server_close()


def make_server(cfg: ServerConfig,
                manager: Optional[runs_mod.RunManager] = None) -> Server:
    """Build (but do not start) a server bound to ``cfg.host``/``cfg.port``."""
    api = Api(cfg, manager)
    handler = type("BoundHandler", (Handler,), {"api": api})
    try:
        httpd = Server((cfg.host, cfg.port), handler, api)
    except OSError as e:
        raise SystemExit(
            f"cannot bind {cfg.host}:{cfg.port}: {e}\n"
            "another stargate serve may already be running; try --port"
        ) from e
    # Reflect the real port back when the caller asked for an ephemeral one.
    cfg.port = httpd.server_address[1]
    return httpd


def serve(cfg: ServerConfig) -> int:
    """Run the server until interrupted. Returns a process exit code."""
    # The account file belongs with the archive it guards, so it moves with the
    # manifest and a container only has to persist the one directory.
    auth_mod.set_state_dir(os.path.dirname(os.path.abspath(cfg.manifest)))
    auth_mod.set_enabled(cfg.exposed())
    if auth_mod.enabled():
        auth_mod.ensure_seeded()
    httpd = make_server(cfg)
    if cfg.exposed():
        _warn_about_exposure(cfg)
    url = f"http://{_display_host(cfg.host)}:{cfg.port}/"
    log.info("stargate %s serving %s", __version__, url)
    log.info("manifest=%s output=%s%s", os.path.abspath(cfg.manifest),
             os.path.abspath(cfg.output_dir),
             " (read-only)" if cfg.read_only else "")
    # With a token, print the URL that carries it: the app stashes the token and
    # strips it from the address bar, so this is the only link you need.
    printable = f"{url}?token={urllib.parse.quote(cfg.token)}" if cfg.token else url
    print(f"Stargate web app: {printable}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        log.info("shutting down")
    finally:
        httpd.server_close()
    return 0


def _warn_about_exposure(cfg: ServerConfig) -> None:
    """Say plainly what binding off-loopback means, and what is still missing."""
    log.warning(
        "serving on %s, which is reachable from the network: anyone who can "
        "reach it can read your archive%s.", cfg.host,
        "" if cfg.read_only else " and start import runs that read and write files",
    )
    if auth_mod.enabled():
        if auth_mod.must_change():
            log.warning(
                "sign-in is on and still using the default password. Sign in "
                "as %s / %s and you will be made to change it before anything "
                "else opens.", auth_mod.username(), auth_mod.SEED_PASSWORD,
            )
        else:
            log.info("sign-in is on: open the URL below and sign in as %s.",
                     auth_mod.username())
    elif not cfg.token:
        log.warning(
            "STARGATE_AUTH turned the login off and no --token is set, so "
            "there is no authentication at all. Unset STARGATE_AUTH to get the "
            "login back, and/or pass --read-only to refuse every write.",
        )
    if cfg.allowed_host_names() is None:
        log.warning(
            "no --allow-host is set, so any Host header is accepted. Pass "
            "--allow-host <name-or-ip> (repeatable) with the address you "
            "actually browse to, to close off DNS rebinding.",
        )


def _display_host(host: str) -> str:
    """A host you can actually put in a URL, resolving wildcard binds."""
    if host in {"0.0.0.0", "::", ""}:
        lan = _lan_address()
        if lan:
            return f"[{lan}]" if ":" in lan else lan
        return DEFAULT_HOST
    try:
        socket.inet_pton(socket.AF_INET6, host)
        return f"[{host}]"
    except OSError:
        return host


def _lan_address() -> str:
    """This machine's primary outbound IP, for printing a usable URL.

    Connecting a UDP socket sends nothing; it just asks the routing table which
    local address would be used to reach the outside world. That is the address
    another machine on the LAN should aim at.
    """
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("192.0.2.1", 9))  # TEST-NET-1: reserved, never routed
        return sock.getsockname()[0]
    except OSError:
        return ""
    finally:
        sock.close()
