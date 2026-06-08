import logging

import pytest

from stargate import providers
from stargate.config import Config


def test_build_dispatches_to_builtins():
    assert providers.BUILTINS["mlx"] is providers.MLXProvider
    assert providers.BUILTINS["ollama"] is providers.OllamaProvider


def test_build_custom_module_attr_loads():
    cfg = Config(provider="tests.fake_provider:build")
    p = providers.build(cfg)
    assert p.cfg is cfg
    assert p.title_for("hello world stuff", "ignored: {text}") == "Fake Title for hello wo"


def test_build_rejects_unknown_provider():
    with pytest.raises(ValueError, match="unknown provider"):
        providers.build(Config(provider="nope"))


def test_build_rejects_bad_spec():
    with pytest.raises(ValueError, match="module:attr"):
        providers.build(Config(provider=":nofactory"))


# ---------------------------------------------------------------------------
# QUAL-5: Callable annotation imports cleanly and is the right type
# ---------------------------------------------------------------------------

def test_callable_annotation_is_typing_callable():
    """Callable must be imported from typing and used (not a quoted string)."""
    from typing import Callable
    import inspect
    hints = providers._wait_for.__annotations__
    assert hints.get("alive") is Callable[[], bool]


# ---------------------------------------------------------------------------
# SEC-4: Non-loopback host triggers a warning
# ---------------------------------------------------------------------------

def test_ollama_non_local_host_emits_warning(monkeypatch, caplog):
    monkeypatch.setenv("OLLAMA_HOST", "http://192.168.1.10:11434")
    with caplog.at_level(logging.WARNING, logger="stargate.providers"):
        providers.OllamaProvider(Config())
    assert any("non-loopback" in r.message for r in caplog.records)


def test_mlx_non_local_host_emits_warning(monkeypatch, caplog):
    monkeypatch.setenv("MLX_HOST", "http://10.0.0.5:8080")
    with caplog.at_level(logging.WARNING, logger="stargate.providers"):
        providers.MLXProvider(Config())
    assert any("non-loopback" in r.message for r in caplog.records)


def test_ollama_localhost_no_warning(monkeypatch, caplog):
    monkeypatch.setenv("OLLAMA_HOST", "http://localhost:11434")
    with caplog.at_level(logging.WARNING, logger="stargate.providers"):
        providers.OllamaProvider(Config())
    assert not any("non-loopback" in r.message for r in caplog.records)


def test_mlx_localhost_no_warning(monkeypatch, caplog):
    monkeypatch.setenv("MLX_HOST", "http://127.0.0.1:8080")
    with caplog.at_level(logging.WARNING, logger="stargate.providers"):
        providers.MLXProvider(Config())
    assert not any("non-loopback" in r.message for r in caplog.records)


# ---------------------------------------------------------------------------
# SEC-4 (extended): scheme-less hosts must also trigger warnings
# ---------------------------------------------------------------------------

def test_ollama_schemeless_non_local_host_warns(monkeypatch, caplog):
    """OLLAMA_HOST=evil.com:11434 (no scheme) must trigger a non-loopback warning."""
    monkeypatch.setenv("OLLAMA_HOST", "evil.com:11434")
    with caplog.at_level(logging.WARNING, logger="stargate.providers"):
        providers.OllamaProvider(Config())
    assert any("non-loopback" in r.message for r in caplog.records)


def test_ollama_schemeless_non_local_no_port_warns(monkeypatch, caplog):
    """OLLAMA_HOST=evil.com (no scheme, no port) must trigger a non-loopback warning."""
    monkeypatch.setenv("OLLAMA_HOST", "evil.com")
    with caplog.at_level(logging.WARNING, logger="stargate.providers"):
        providers.OllamaProvider(Config())
    assert any("non-loopback" in r.message for r in caplog.records)


def test_mlx_schemeless_non_local_host_warns(monkeypatch, caplog):
    """MLX_HOST=remote.example.com:8080 (no scheme) must trigger a non-loopback warning."""
    monkeypatch.setenv("MLX_HOST", "remote.example.com:8080")
    with caplog.at_level(logging.WARNING, logger="stargate.providers"):
        providers.MLXProvider(Config())
    assert any("non-loopback" in r.message for r in caplog.records)


def test_ollama_loopback_with_scheme_no_warning(monkeypatch, caplog):
    """http://127.0.0.1:11434 must remain silent (loopback, with scheme)."""
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:11434")
    with caplog.at_level(logging.WARNING, logger="stargate.providers"):
        providers.OllamaProvider(Config())
    assert not any("non-loopback" in r.message for r in caplog.records)


def test_mlx_non_loopback_with_scheme_warns(monkeypatch, caplog):
    """http://evil.com (with scheme) must trigger a non-loopback warning."""
    monkeypatch.setenv("MLX_HOST", "http://evil.com")
    with caplog.at_level(logging.WARNING, logger="stargate.providers"):
        providers.MLXProvider(Config())
    assert any("non-loopback" in r.message for r in caplog.records)


# ---------------------------------------------------------------------------
# CONC-5 / fd-leak: note on integration tests
# ---------------------------------------------------------------------------
# Full integration tests for _stop (killpg) and fd-leak in _spawn_*_if_needed
# would require actually spawning real subprocess trees (mlx_vlm or ollama),
# which are not installed in the test environment. The fixes are verified by
# code review: _stop uses os.killpg(os.getpgid(proc.pid), signal.SIGTERM) with
# a (ProcessLookupError, OSError) fallback, and logfile.close() is called in a
# finally block immediately after Popen succeeds.


def test_pipeline_uses_configured_provider(monkeypatch, tmp_path):
    """End-to-end sanity check: _init_worker + _process invoke the provider."""
    from stargate import pipeline

    src = tmp_path / "a.pdf"
    src.write_bytes(b"%PDF-1.4 fake bytes")
    monkeypatch.setattr(
        pipeline.extract, "read_text",
        lambda path, max_pages, provider: "the text",
    )
    cfg = Config(
        input_dir=str(tmp_path),
        output_dir=str(tmp_path / "out"),
        manifest=str(tmp_path / "m.csv"),
        provider="tests.fake_provider:build",
        dry_run=True,
        resume=False,
    )
    pipeline._init_worker(cfg)
    row = pipeline._process((str(src), "abc123"))
    assert row["status"] == "dry-run"
    assert row["renamed"].startswith("Fake Title")
