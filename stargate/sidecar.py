"""Per-PDF structured metadata written alongside each renamed file.

A sidecar is a JSON document with the same stem as the renamed PDF
(``Iran-Contra-Memo.pdf`` -> ``Iran-Contra-Memo.json``). It captures the
fields the pipeline already knows -- title/name/summary/date/type -- plus
provenance the manifest does not record: the model id, a hash of the prompt
template that produced it, the source filename, sha1, and a UTC timestamp.

Downstream tooling can read these alongside the PDFs without ever parsing
the manifest CSV; they make the archive self-describing.
"""
import hashlib
import json
import os
import time
from typing import Dict, Mapping, Optional

SCHEMA_VERSION = 1


def prompt_hash(template: str) -> str:
    """Stable identifier for the prompt template that produced a title."""
    return hashlib.sha1(template.encode("utf-8")).hexdigest()[:12]


def build(
    row: Mapping[str, str],
    parsed: Mapping[str, str],
    *,
    prompt_template: str,
    provider: str,
    timestamp: Optional[float] = None,
) -> Dict[str, object]:
    """Assemble the dict that gets serialised to disk."""
    ts = timestamp if timestamp is not None else time.time()
    return {
        "schema_version": SCHEMA_VERSION,
        "sha1": row.get("sha1", ""),
        "source": row.get("source", ""),
        "renamed": row.get("renamed", ""),
        "title": parsed.get("title", ""),
        "name": parsed.get("name", ""),
        "summary": parsed.get("summary", ""),
        "date": parsed.get("date", ""),
        "type": parsed.get("type", ""),
        "category": row.get("category", ""),
        "provider": provider,
        "model": row.get("model", ""),
        "prompt_sha1": prompt_hash(prompt_template),
        "ingested_at": int(ts),
    }


def path_for(output_dir: str, renamed_rel: str) -> str:
    """Return the absolute sidecar path for a manifest-relative renamed file."""
    full = os.path.join(output_dir, renamed_rel)
    stem, _ = os.path.splitext(full)
    return f"{stem}.json"


def write(path: str, payload: Mapping[str, object]) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, sort_keys=True)


def load(path: str) -> Dict[str, object]:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)
