"""Best-effort parsing of the title string returned by the model into fields
usable by the `--template` and `--categorize` features.
"""
import re
from typing import Dict

_DATE_SHORT = re.compile(r"\b(\d{2})[_\-/](\d{2})\b")
_DATE_LONG = re.compile(r"\b(\d{4})[_\-/](\d{2})\b")

_KINDS = (
    "report", "memo", "letter", "telegram", "transcript",
    "brief", "manual", "log", "study", "minutes", "cable",
)

Parsed = Dict[str, str]


def _extract_date(text: str) -> str:
    """Return a normalized ``YYYY_MM``/``YY_MM`` date found in ``text``, or ""."""
    if not text:
        return ""
    m_long = _DATE_LONG.search(text)
    if m_long:
        return f"{m_long.group(1)}_{m_long.group(2)}"
    m_short = _DATE_SHORT.search(text)
    if m_short:
        return f"{m_short.group(1)}_{m_short.group(2)}"
    return ""


def parse(raw: str) -> Parsed:
    """Return a dict with `title`, `name`, `summary`, `date`, `type` keys.

    The model is prompted for a hyphen-delimited title; when it complies we
    pull the parts apart, when it doesn't we still fall back to sensible
    values so `--template` never crashes.
    """
    raw = (raw or "").strip()
    parts = [p.strip() for p in raw.split(" - ") if p.strip()]
    out: Parsed = {"title": raw, "name": "", "summary": "", "date": "", "type": ""}
    if parts:
        out["name"] = parts[0]
    if len(parts) >= 2:
        out["summary"] = parts[1]
    if len(parts) >= 3:
        out["date"] = parts[-1]
    # Prefer a date in the trailing segment; only scan the whole string when the
    # trailing segment carries no date, so a stray year in the body cannot win.
    trailing = parts[-1] if parts else ""
    out["date"] = _extract_date(trailing) or _extract_date(raw) or out["date"]
    lower = raw.lower()
    for kind in _KINDS:
        if kind in lower:
            out["type"] = kind.capitalize()
            break
    return out


def render(template: str, parsed: Parsed) -> str:
    """Format `template` with parsed fields. Unknown placeholders fall back
    to the original title so a typo in the template never aborts a run.
    """
    try:
        return template.format(**parsed)
    except (KeyError, IndexError):
        return parsed["title"]
