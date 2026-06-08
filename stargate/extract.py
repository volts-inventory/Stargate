"""PDF page rasterization and VL-driven transcription."""
import hashlib
import os
import tempfile
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .providers import Provider


def read_text(path: str, max_pages: int, provider: "Provider") -> str:
    """Rasterize the first ``max_pages`` of ``path`` and ask the VL provider
    to transcribe each page. Returns the joined transcript.
    """
    from pdf2image import convert_from_path  # lazy so unit tests don't require it

    with tempfile.TemporaryDirectory(prefix="stargate-ocr-") as tmp:
        images = convert_from_path(
            path,
            dpi=200,
            first_page=1,
            last_page=max_pages,
            fmt="png",
            output_folder=tmp,
            paths_only=True,
        )
        image_paths = [str(p) for p in images]
        return provider.transcribe(image_paths)


def content_hash(path: str, chunk_size: int = 1 << 20) -> str:
    """SHA-1 of the raw file bytes; used for dedup and resume."""
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(chunk_size), b""):
            h.update(chunk)
    return h.hexdigest()
