"""Token-approximate cost estimator for a rename run.

The pipeline tags each successful row with the character counts of the prompt
sent to the model and the title returned. This module turns those counts
into a rough token estimate (chars/4 -- close enough for capacity planning)
and, when the run's model is in the built-in rate table, an estimated USD
spend.

Rates are list prices in USD per million tokens, last refreshed against
public pricing pages in late 2025. They are intentionally conservative; the
goal is order-of-magnitude awareness, not exact billing. Override by setting
the ``STARGATE_RATES`` env var to a JSON object of ``{model: [in, out]}``.
"""
import json
import os
from typing import Dict, Iterable, Optional, Tuple

# Per-million-token USD prices. Local inference (mlx, ollama) is unpriced;
# override via ``STARGATE_RATES`` to add custom entries.
DEFAULT_RATES: Dict[str, Tuple[float, float]] = {}

CHARS_PER_TOKEN = 4


def _load_rates() -> Dict[str, Tuple[float, float]]:
    raw = os.environ.get("STARGATE_RATES")
    if not raw:
        return dict(DEFAULT_RATES)
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return dict(DEFAULT_RATES)
    out = dict(DEFAULT_RATES)
    for k, v in parsed.items():
        if isinstance(v, (list, tuple)) and len(v) == 2:
            out[k] = (float(v[0]), float(v[1]))
    return out


def tokens_for(chars: int) -> int:
    """Char-based token estimate; never returns less than 1 for non-empty text."""
    if chars <= 0:
        return 0
    return max(1, chars // CHARS_PER_TOKEN)


def lookup(model: str, rates: Optional[Dict[str, Tuple[float, float]]] = None) -> Optional[Tuple[float, float]]:
    """Best-effort rate lookup by substring; returns ``(in, out)`` or None."""
    table = rates if rates is not None else _load_rates()
    if not model:
        return None
    if model in table:
        return table[model]
    for key, rate in table.items():
        if key in model:
            return rate
    return None


def estimate(rows: Iterable[Dict[str, object]], model: str) -> Dict[str, object]:
    """Aggregate per-row char counts into tokens and (when known) USD."""
    in_chars = out_chars = 0
    counted = 0
    for r in rows:
        if not str(r.get("status", "")).startswith("ok"):
            continue
        in_chars += int(r.get("input_chars", 0) or 0)
        out_chars += int(r.get("output_chars", 0) or 0)
        counted += 1
    in_tok = tokens_for(in_chars)
    out_tok = tokens_for(out_chars)
    rate = lookup(model)
    if rate is None:
        usd = None
    else:
        in_rate, out_rate = rate
        usd = round((in_tok * in_rate + out_tok * out_rate) / 1_000_000, 4)
    return {
        "rows": counted,
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "model": model,
        "usd": usd,
    }


def render_line(report: Dict[str, object]) -> str:
    in_tok = int(report.get("input_tokens", 0))  # type: ignore[arg-type]
    out_tok = int(report.get("output_tokens", 0))  # type: ignore[arg-type]
    usd = report.get("usd")
    money = f"~${usd:.4f}" if isinstance(usd, (int, float)) else "(unpriced)"
    model = report.get("model") or "?"
    return (f"cost: ~{in_tok:,} input + ~{out_tok:,} output tokens, "
            f"{money} ({model})")
