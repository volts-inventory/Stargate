"""Tests for the cost estimator."""
import json

from stargate import cost


def test_tokens_for_floor():
    assert cost.tokens_for(0) == 0
    assert cost.tokens_for(1) == 1
    assert cost.tokens_for(3) == 1
    assert cost.tokens_for(8) == 2
    assert cost.tokens_for(40) == 10


def test_lookup_unknown_returns_none():
    assert cost.lookup("totally-made-up-model") is None


def test_lookup_local_models_are_unpriced():
    assert cost.lookup("gemma4:e4b") is None
    assert cost.lookup("mlx-community/gemma-4-e4b-it-4bit") is None


def test_estimate_only_counts_ok_rows():
    rows = [
        {"status": "ok", "input_chars": 4000, "output_chars": 40},
        {"status": "ok", "input_chars": 8000, "output_chars": 80},
        {"status": "error: Boom", "input_chars": 9999, "output_chars": 9999},
        {"status": "dry-run", "input_chars": 1000, "output_chars": 100},
    ]
    rep = cost.estimate(rows, "gemma4:e4b")
    assert rep["rows"] == 2
    assert rep["input_tokens"] == cost.tokens_for(12000)
    assert rep["output_tokens"] == cost.tokens_for(120)
    assert rep["usd"] is None


def test_estimate_unknown_model_has_no_usd():
    rows = [{"status": "ok", "input_chars": 100, "output_chars": 10}]
    rep = cost.estimate(rows, "no-such-model")
    assert rep["usd"] is None


def test_env_override_extends_rates(monkeypatch):
    monkeypatch.setenv("STARGATE_RATES", json.dumps({"mymodel": [1.0, 2.0]}))
    assert cost.lookup("mymodel") == (1.0, 2.0)


def test_render_line_includes_money_or_unpriced():
    rep = cost.estimate([{"status": "ok", "input_chars": 4000, "output_chars": 40}],
                        "gemma4:e4b")
    line = cost.render_line(rep)
    assert "cost:" in line
    assert "tokens" in line
    assert "(unpriced)" in line
