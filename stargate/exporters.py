"""Export a manifest to portable formats (JSON, JSONL, Markdown).

The rename pipeline writes a CSV manifest for streamability; this module
turns that CSV into shapes downstream tools want: a single JSON array, a
newline-delimited JSON stream, or a Markdown table for pasting into
write-ups. Output is deterministic so diffs across exports stay legible.
"""
import csv
import json
import os
from typing import Dict, Iterable, List

FORMATS = ("json", "jsonl", "md")

_MD_COLUMNS = ("source", "renamed", "category", "model", "status", "sha1")


def _read(path: str) -> List[Dict[str, str]]:
    if not path or not os.path.exists(path):
        return []
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def render(manifest_path: str, fmt: str) -> str:
    """Return the serialised manifest in ``fmt``.

    ``fmt`` is one of ``json`` (pretty array), ``jsonl`` (one row per line),
    or ``md`` (GitHub-flavoured table). Unknown formats raise ``ValueError``.
    """
    if fmt not in FORMATS:
        raise ValueError(f"unknown export format {fmt!r}; choose from {FORMATS}")
    rows = _read(manifest_path)
    if fmt == "json":
        return json.dumps(rows, indent=2)
    if fmt == "jsonl":
        return "\n".join(json.dumps(r, sort_keys=True) for r in rows)
    return _render_markdown(rows)


def _render_markdown(rows: Iterable[Dict[str, str]]) -> str:
    header = "| " + " | ".join(_MD_COLUMNS) + " |"
    divider = "| " + " | ".join("---" for _ in _MD_COLUMNS) + " |"
    lines = [header, divider]
    for r in rows:
        cells = [_md_cell(r.get(col, "")) for col in _MD_COLUMNS]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def _md_cell(value: str) -> str:
    """Escape pipes so a value never breaks the table layout."""
    return (value or "").replace("|", "\\|")


def write(manifest_path: str, fmt: str, out_path: str) -> None:
    body = render(manifest_path, fmt)
    parent = os.path.dirname(out_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(body)
        if not body.endswith("\n"):
            f.write("\n")
