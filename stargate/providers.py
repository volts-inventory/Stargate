"""Local AI provider backends for transcription and title generation.

Two providers ship: MLX (Apple Silicon, macOS default) and Ollama (Linux).
Both serve Gemma 4 E4B, which handles vision transcription and text titling
out of the same model. You can plug in your own backend by passing
``--provider module.path:factory`` where ``factory(cfg)`` returns an object
with ``transcribe(image_paths)`` and ``title_for(text, prompt_template)``.

Imports of ``mlx_vlm`` are deferred so a Linux user never has to install it.
"""
import base64
import importlib
import importlib.util
import json
import logging
import os
import shutil
import signal
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from contextlib import contextmanager
from typing import Callable, Iterable, Iterator, List, Optional, Protocol

from .config import Config

log = logging.getLogger(__name__)


class Provider(Protocol):
    def transcribe(self, image_paths: Iterable[str]) -> str: ...
    def title_for(self, text: str, prompt_template: str) -> str: ...


TRANSCRIBE_PROMPT = (
    "Transcribe every legible character on this page verbatim, preserving "
    "line breaks. Output only the transcription -- no commentary, no "
    "markdown fences. If the page is blank or fully redacted, return an "
    "empty string."
)


def _b64_png(path: str) -> str:
    with open(path, "rb") as f:
        return base64.b64encode(f.read()).decode("ascii")


class OllamaProvider:
    """Local Ollama HTTP API; the Linux default.

    Talks to ``http://localhost:11434`` by default; set ``OLLAMA_HOST`` to
    point at a different daemon. Uses ``/api/generate`` with the ``images``
    field for vision transcription.
    """

    def __init__(self, cfg: Config) -> None:
        host = os.environ.get("OLLAMA_HOST", "http://localhost:11434").rstrip("/")
        self._url = f"{host}/api/generate"
        self._model = cfg.model
        if not _is_local(_extract_hostname(host)):
            log.warning(
                "OLLAMA_HOST is set to a non-loopback address (%s); "
                "document text will be sent to that host",
                host,
            )

    def _generate(self, prompt: str, images: Optional[List[str]] = None) -> str:
        body = {"model": self._model, "prompt": prompt, "stream": False}
        if images:
            body["images"] = images
        req = urllib.request.Request(
            self._url,
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return data.get("response", "") or ""

    def transcribe(self, image_paths: Iterable[str]) -> str:
        parts: List[str] = []
        for p in image_paths:
            parts.append(self._generate(TRANSCRIBE_PROMPT, images=[_b64_png(p)]))
        return "\n\n".join(s for s in parts if s)

    def title_for(self, text: str, prompt_template: str) -> str:
        return self._generate(prompt_template.format(text=text))


class MLXProvider:
    """Apple Silicon local inference via ``mlx_vlm.server``; macOS default.

    Talks to an OpenAI-compatible MLX-VLM server at ``http://localhost:8080``
    (override with ``MLX_HOST``). The same Gemma 4 E4B model serves both
    image transcription (image_url content blocks) and text titling.
    """

    def __init__(self, cfg: Config) -> None:
        host = os.environ.get("MLX_HOST", "http://localhost:8080").rstrip("/")
        self._url = f"{host}/v1/chat/completions"
        self._model = cfg.model
        if not _is_local(_extract_hostname(host)):
            log.warning(
                "MLX_HOST is set to a non-loopback address (%s); "
                "document text will be sent to that host",
                host,
            )

    def _chat(self, content) -> str:
        payload = json.dumps({
            "model": self._model,
            "messages": [{"role": "user", "content": content}],
            "max_tokens": 4096,
            "stream": False,
        }).encode("utf-8")
        req = urllib.request.Request(
            self._url,
            data=payload,
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        choices = data.get("choices") or []
        if not choices:
            return ""
        return (choices[0].get("message") or {}).get("content", "") or ""

    def transcribe(self, image_paths: Iterable[str]) -> str:
        parts: List[str] = []
        for p in image_paths:
            content = [
                {"type": "text", "text": TRANSCRIBE_PROMPT},
                {"type": "image_url",
                 "image_url": {"url": f"data:image/png;base64,{_b64_png(p)}"}},
            ]
            parts.append(self._chat(content))
        return "\n\n".join(s for s in parts if s)

    def title_for(self, text: str, prompt_template: str) -> str:
        return self._chat(prompt_template.format(text=text))


BUILTINS = {
    "ollama": OllamaProvider,
    "mlx": MLXProvider,
}


def _load_custom(spec: str, cfg: Config) -> Provider:
    mod_name, _, attr = spec.partition(":")
    if not mod_name or not attr:
        raise ValueError(f"custom provider must be 'module:attr', got {spec!r}")
    module = importlib.import_module(mod_name)
    factory = getattr(module, attr)
    return factory(cfg)


def build(cfg: Config) -> Provider:
    """Return a provider instance for ``cfg.provider``.

    Accepts a built-in name (``mlx`` or ``ollama``) or a ``module.path:callable``
    spec where ``callable(cfg)`` returns a provider.
    """
    name = cfg.provider
    if name in BUILTINS:
        return BUILTINS[name](cfg)
    if ":" in name:
        return _load_custom(name, cfg)
    raise ValueError(
        f"unknown provider {name!r}; choose from {sorted(BUILTINS)} or 'module:attr'"
    )


# ---------------------------------------------------------------------------
# On-demand local-server lifecycle
# ---------------------------------------------------------------------------

@contextmanager
def local_server(cfg: Config) -> Iterator[None]:
    """Bring up the LLM daemon for ``cfg.provider`` for one CLI invocation.

    For ``mlx`` we start ``mlx_vlm.server``; for ``ollama`` we start
    ``ollama serve``. The daemon is launched as a detached background
    process only when nothing is already listening on the configured
    endpoint, and SIGTERM'd (then SIGKILL'd on timeout) when the context
    exits. If a daemon was already running we leave it alone.
    """
    proc: Optional[subprocess.Popen] = None
    name = ""
    if cfg.provider == "mlx":
        proc, name = _spawn_mlx_if_needed(cfg), "mlx_vlm.server"
    elif cfg.provider == "ollama":
        proc, name = _spawn_ollama_if_needed(cfg), "ollama serve"
    try:
        yield
    finally:
        if proc is not None:
            _stop(proc, name)


def _stop(proc: subprocess.Popen, name: str) -> None:
    log.info("stopping %s (pid=%d)", name, proc.pid)
    # Servers are spawned with start_new_session=True, so they lead their own
    # process group. Terminate the whole group so child inference workers are
    # not orphaned.
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
    except (ProcessLookupError, OSError):
        # Process already gone, or getpgid/killpg unavailable — fall back.
        proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        log.warning("%s pid=%d ignored SIGTERM; sending SIGKILL", name, proc.pid)
        proc.kill()
        proc.wait()


def _extract_hostname(raw: str) -> str:
    """Return the bare hostname from *raw*, handling both scheme-ful and scheme-less values.

    ``urllib.parse.urlparse`` requires a ``://`` separator to populate
    ``hostname``; a scheme-less string like ``evil.com:11434`` is parsed as a
    *path*, leaving ``hostname`` as ``None``.  To handle that case robustly we
    prepend a dummy scheme when ``://`` is absent, which forces urlparse to
    treat the value as an authority (host[:port]).
    """
    if "://" not in raw:
        parsed = urllib.parse.urlparse(f"dummy://{raw}")
    else:
        parsed = urllib.parse.urlparse(raw)
    return parsed.hostname or ""


def _is_local(host: str) -> bool:
    return host in {"", "localhost", "127.0.0.1", "::1"}


def _wait_for(
    proc: subprocess.Popen,
    alive: Callable[[], bool],
    name: str,
    log_path: str,
    timeout: float,
) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(
                f"{name} exited before serving (rc={proc.returncode}); "
                f"check {log_path}"
            )
        if alive():
            log.info("%s ready (pid=%d)", name, proc.pid)
            return
        time.sleep(0.5)
    _stop(proc, name)
    raise RuntimeError(
        f"{name} did not become ready within {timeout:.0f}s; check {log_path}"
    )


def _log_path(filename: str) -> str:
    log_dir = os.path.expanduser("~/.stargate/logs")
    os.makedirs(log_dir, exist_ok=True)
    return os.path.join(log_dir, filename)


# --- MLX -------------------------------------------------------------------

def _mlx_endpoint() -> str:
    return os.environ.get("MLX_HOST", "http://localhost:8080").rstrip("/")


def _mlx_alive(base_url: str, timeout: float = 1.0) -> bool:
    try:
        with urllib.request.urlopen(f"{base_url}/v1/models", timeout=timeout) as resp:
            return resp.status == 200
    except Exception:  # noqa: BLE001 - any failure means "not up yet"
        return False


def _spawn_mlx_if_needed(cfg: Config) -> Optional[subprocess.Popen]:
    base_url = _mlx_endpoint()
    if _mlx_alive(base_url):
        log.debug("mlx_vlm.server already responding at %s; leaving alone", base_url)
        return None

    parsed = urllib.parse.urlparse(base_url)
    if not _is_local(parsed.hostname or ""):
        raise RuntimeError(
            f"MLX_HOST points at {base_url} but nothing is listening; "
            "stargate only auto-starts the server on localhost"
        )

    if importlib.util.find_spec("mlx_vlm.server") is None:
        raise RuntimeError(
            "mlx-vlm is not installed; run ./install.sh or `pip install mlx-vlm`"
        )

    port = parsed.port or 8080
    log_path = _log_path("mlx.log")
    log.info("starting mlx_vlm.server (model=%s, port=%d); logs at %s",
             cfg.model, port, log_path)

    logfile = open(log_path, "ab", buffering=0)
    try:
        proc = subprocess.Popen(
            [sys.executable, "-m", "mlx_vlm.server",
             "--model", cfg.model,
             "--host", "127.0.0.1",
             "--port", str(port)],
            stdout=logfile,
            stderr=logfile,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
        )
    finally:
        # The child keeps its own dup; close the parent's copy now.
        logfile.close()
    _wait_for(proc, lambda: _mlx_alive(base_url, timeout=2.0),
              "mlx_vlm.server", log_path, timeout=300.0)
    return proc


# --- Ollama ----------------------------------------------------------------

def _ollama_endpoint() -> str:
    raw = os.environ.get("OLLAMA_HOST", "http://localhost:11434").rstrip("/")
    if "://" not in raw:
        raw = f"http://{raw}"
    return raw


def _ollama_alive(base_url: str, timeout: float = 1.0) -> bool:
    try:
        with urllib.request.urlopen(f"{base_url}/api/tags", timeout=timeout) as resp:
            return resp.status == 200
    except Exception:  # noqa: BLE001 - any failure means "not up yet"
        return False


def _spawn_ollama_if_needed(cfg: Config) -> Optional[subprocess.Popen]:
    base_url = _ollama_endpoint()
    if _ollama_alive(base_url):
        log.debug("ollama already responding at %s; leaving alone", base_url)
        return None

    parsed = urllib.parse.urlparse(base_url)
    if not _is_local(parsed.hostname or ""):
        raise RuntimeError(
            f"OLLAMA_HOST points at {base_url} but nothing is listening; "
            "stargate only auto-starts the server on localhost"
        )

    if shutil.which("ollama") is None:
        raise RuntimeError(
            "ollama is not installed; run ./install.sh or grab it from "
            "https://ollama.com/download"
        )

    log_path = _log_path("ollama.log")
    log.info("starting ollama serve (model=%s); logs at %s", cfg.model, log_path)

    logfile = open(log_path, "ab", buffering=0)
    try:
        proc = subprocess.Popen(
            ["ollama", "serve"],
            stdout=logfile,
            stderr=logfile,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
        )
    finally:
        # The child keeps its own dup; close the parent's copy now.
        logfile.close()
    _wait_for(proc, lambda: _ollama_alive(base_url, timeout=2.0),
              "ollama serve", log_path, timeout=60.0)
    return proc
