"""Render a manifest to a self-contained static HTML page.

The output is a single HTML file with an embedded table and a
client-side filter input. It has no JS dependencies and ships with all
state inline so it can be served from a static host, emailed as an
attachment, or opened from the local filesystem.

Designed for sharing the archive's *index* (titles, categories, tags),
not the documents themselves -- the linked filenames are relative to
``output_dir`` so the page works when dropped next to the renamed PDFs.
"""
import csv
import html
import os
import urllib.parse
from typing import Dict, List, Set

from . import tags as tags_mod

_DEFAULT_TITLE = "Stargate archive"
_STYLE = (
    "body{font-family:system-ui,sans-serif;margin:2em;color:#111;}"
    "h1{margin-top:0;}"
    "input{font-size:1em;padding:0.4em 0.6em;width:100%;max-width:30em;"
    "margin-bottom:1em;border:1px solid #ccc;border-radius:4px;}"
    "table{border-collapse:collapse;width:100%;font-size:0.95em;}"
    "th,td{border-bottom:1px solid #eee;padding:0.4em 0.6em;text-align:left;"
    "vertical-align:top;}"
    "th{background:#fafafa;position:sticky;top:0;}"
    "tr:hover{background:#f5f8ff;}"
    ".tag{display:inline-block;background:#eef;color:#225;border-radius:3px;"
    "padding:0 0.4em;margin-right:0.2em;font-size:0.85em;}"
    ".muted{color:#888;}"
)
_SCRIPT = (
    "const q=document.getElementById('q');"
    "const rows=document.querySelectorAll('tbody tr');"
    "q.addEventListener('input',()=>{"
    "const v=q.value.toLowerCase();"
    "rows.forEach(r=>{r.style.display="
    "r.textContent.toLowerCase().includes(v)?'':'none';});});"
)


def _read(manifest_path: str) -> List[Dict[str, str]]:
    if not manifest_path or not os.path.exists(manifest_path):
        return []
    with open(manifest_path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def render(manifest_path: str, tags_path: str = "", title: str = _DEFAULT_TITLE) -> str:
    """Return a complete HTML document listing every row in the manifest."""
    rows = _read(manifest_path)
    by_sha = tags_mod.load(tags_path) if tags_path else {}
    body = [
        "<!doctype html>",
        '<html lang="en"><head>',
        '<meta charset="utf-8">',
        f"<title>{html.escape(title)}</title>",
        f"<style>{_STYLE}</style>",
        "</head><body>",
        f"<h1>{html.escape(title)}</h1>",
        f'<p class="muted">{len(rows)} document(s)</p>',
        '<input id="q" placeholder="filter by any column...">',
        "<table><thead><tr>",
        "<th>Source</th><th>Renamed</th><th>Category</th>"
        "<th>Model</th><th>Status</th><th>Tags</th>",
        "</tr></thead><tbody>",
    ]
    for row in rows:
        body.append(_row_html(row, by_sha))
    body.append("</tbody></table>")
    body.append(f"<script>{_SCRIPT}</script>")
    body.append("</body></html>")
    return "\n".join(body)


def _is_safe_href(value: str) -> bool:
    """Return True only when *value* is a safe relative path with no URI scheme.

    ``urllib.parse.urlparse`` sets ``.scheme`` for strings like
    ``javascript:...`` or ``data:...``, so we reject anything that has one.
    Plain relative paths (e.g. ``Renamed-1.pdf``) parse to an empty scheme.

    We also reject protocol-relative URLs such as ``//evil.com/page``:
    ``urlparse`` leaves their scheme empty but populates ``netloc``, and
    browsers follow them off-site.  We therefore additionally reject any value
    whose ``netloc`` is non-empty or that starts (after stripping whitespace)
    with ``//``.
    """
    parsed = urllib.parse.urlparse(value)
    return not parsed.scheme and not parsed.netloc and not value.lstrip().startswith("//")


def _row_html(row: Dict[str, str], by_sha: Dict[str, Set[str]]) -> str:
    sha = row.get("sha1", "")
    renamed = row.get("renamed", "")
    if renamed:
        escaped = html.escape(renamed)
        if _is_safe_href(renamed):
            renamed_cell = f'<a href="{escaped}">{escaped}</a>'
        else:
            # Non-relative URI (e.g. javascript:, data:) — render text only.
            renamed_cell = escaped
    else:
        renamed_cell = '<span class="muted">-</span>'
    tag_cells = "".join(
        f'<span class="tag">{html.escape(t)}</span>'
        for t in sorted(by_sha.get(sha, set()))
    ) or '<span class="muted">-</span>'
    return (
        "<tr>"
        f"<td>{html.escape(row.get('source', ''))}</td>"
        f"<td>{renamed_cell}</td>"
        f"<td>{html.escape(row.get('category', '') or '-')}</td>"
        f"<td>{html.escape(row.get('model', ''))}</td>"
        f"<td>{html.escape(row.get('status', ''))}</td>"
        f"<td>{tag_cells}</td>"
        "</tr>"
    )


def write(manifest_path: str, output_path: str, *, tags_path: str = "",
          title: str = _DEFAULT_TITLE) -> None:
    page = render(manifest_path, tags_path=tags_path, title=title)
    parent = os.path.dirname(output_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(page)
        if not page.endswith("\n"):
            f.write("\n")
