"""Filename sanitization and collision resolution."""
import os
import re
import shutil

INVALID = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')
WHITESPACE = re.compile(r"\s+")
MAX_LEN = 120

STYLES = ("default", "kebab", "snake", "title")
_NON_ALNUM = re.compile(r"[^A-Za-z0-9]+")


def apply_style(name: str, style: str) -> str:
    """Transform a sanitized name into one of the supported casing styles.

    ``default`` returns ``name`` unchanged. ``kebab``/``snake`` collapse runs of
    non-alphanumeric characters into a single ``-``/``_`` and lowercase the
    result. ``title`` applies title-case while leaving separators alone.
    """
    if not name or style == "default":
        return name
    if style == "title":
        return name.title()
    sep = "-" if style == "kebab" else "_"
    out = _NON_ALNUM.sub(sep, name).strip(sep).lower()
    return out or "Unclassifiable"


def sanitize(name: str) -> str:
    """Strip characters that are unsafe across Linux/macOS/Windows filesystems."""
    if not name:
        return "Unclassifiable"
    name = INVALID.sub(" ", name)
    name = WHITESPACE.sub(" ", name).strip(" .")
    name = name[:MAX_LEN]
    return name or "Unclassifiable"


def unique_path(directory: str, stem: str, ext: str = ".pdf") -> str:
    """Return a path inside `directory` that does not already exist.

    Appends ` (2)`, ` (3)` ... when needed so two PDFs with the same generated
    title do not silently overwrite each other.
    """
    candidate = os.path.join(directory, f"{stem}{ext}")
    if not os.path.exists(candidate):
        return candidate
    i = 2
    while True:
        candidate = os.path.join(directory, f"{stem} ({i}){ext}")
        if not os.path.exists(candidate):
            return candidate
        i += 1


def copy_unique(source: str, directory: str, stem: str, ext: str = ".pdf") -> str:
    """Copy ``source`` into ``directory`` under a collision-free name, race-safely.

    Tries ``stem``, ``stem (2)``, ``stem (3)`` ... claiming each candidate with an
    exclusive create (``O_CREAT|O_EXCL``) so two concurrent workers producing the
    same stem can never overwrite each other -- the loser simply advances to the
    next candidate. Returns the absolute path that was created and written.
    """
    os.makedirs(directory, exist_ok=True)
    i = 1
    while True:
        suffix = "" if i == 1 else f" ({i})"
        candidate = os.path.join(directory, f"{stem}{suffix}{ext}")
        try:
            fd = os.open(candidate, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except FileExistsError:
            i += 1
            continue
        try:
            with os.fdopen(fd, "wb") as dst, open(source, "rb") as src:
                shutil.copyfileobj(src, dst)
        except BaseException:
            # Do not leave a zero-byte/partial file claiming the name on failure.
            try:
                os.unlink(candidate)
            except OSError:
                pass
            raise
        return candidate
