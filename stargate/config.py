"""Runtime configuration shared between the CLI and the pipeline."""
import sys
from dataclasses import dataclass
from typing import Optional

DEFAULT_TEMPLATE = "{title}"


def default_provider() -> str:
    """MLX on macOS, Ollama on Linux. Stargate does not support Windows."""
    return "mlx" if sys.platform == "darwin" else "ollama"


# Per-provider default model. Gemma 4 E4B is Google's April 2026 edge-4B
# release; it handles both vision transcription and text titling.
PROVIDER_DEFAULT_MODELS = {
    "mlx": "mlx-community/gemma-4-e4b-it-4bit",
    "ollama": "gemma4:e4b",
}


def default_model_for(provider: str) -> str:
    """Sensible default model for ``provider``; falls back to the OS default."""
    return PROVIDER_DEFAULT_MODELS.get(provider, default_model())


def default_model() -> str:
    """Pair a sensible default model with :func:`default_provider`."""
    return PROVIDER_DEFAULT_MODELS[default_provider()]


@dataclass
class Config:
    # Source folder of PDFs to import. There is no default: the CLI takes it as
    # a positional argument so a run always points at an explicit folder.
    input_dir: str = ""
    output_dir: str = "./final"
    model: str = default_model()
    max_pages: int = 6
    workers: int = 0  # 0 -> auto (cpu_count // 4, min 1)
    manifest: str = "manifest.csv"
    failures: str = "failures.csv"
    template: str = DEFAULT_TEMPLATE
    categorize: bool = False
    dry_run: bool = False
    resume: bool = True
    log_level: str = "INFO"
    log_file: Optional[str] = None
    # Input filtering and prompt customization.
    include: str = "*.pdf"
    exclude: str = ""
    max_file_size: int = 0  # bytes; 0 disables the cap
    prompt_template: Optional[str] = None  # resolved from --prompt-file by the CLI
    # End-of-run reporting.
    summary: bool = False
    json_out: Optional[str] = None
    # Filename casing applied after sanitize: default | kebab | snake | title.
    naming_style: str = "default"
    # Stream a single-line progress indicator to stderr while running.
    progress: bool = False
    # AI backend: 'mlx' (macOS default), 'ollama' (Linux default), or
    # 'module:attr' for a custom plug-in.
    provider: str = default_provider()
    # Cap the number of files processed in a single run (0 = no cap).
    limit: int = 0
    # Skip the input scan and reprocess rows from ``failures`` instead.
    retry_failed: bool = False
    # SQLite full-text index path; empty string disables indexing.
    # ``""`` means "derive from manifest", set to ``"off"`` to skip entirely.
    index: str = ""
    # Write a {stem}.json sidecar next to each renamed PDF.
    sidecars: bool = False
    # Content-addressed output: store files under output_dir/{sha[:2]}/{sha}.pdf
    # plus a friendly symlink at output_dir/by-title/{stem}.pdf.
    cas: bool = False
