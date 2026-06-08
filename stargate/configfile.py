"""Optional config file support.

Stargate looks for an INI-style file at, in order:

  1. the path supplied via ``--config``
  2. ``./.stargaterc`` in the current working directory
  3. ``~/.stargaterc`` in the user's home

Values live under a ``[stargate]`` section and become the *defaults* for the
``import`` command; explicit CLI flags still win. Booleans accept the usual
truthy spellings (``true``, ``yes``, ``on``, ``1``); ints are parsed when the
target field is typed as ``int``. The source ``input_dir`` is intentionally
*not* configurable -- it is always passed as a positional folder argument.
"""
import configparser
import dataclasses
import os
from typing import Any, Dict, Optional

from .config import Config

SECTION = "stargate"


def find_default() -> Optional[str]:
    """Return the first existing default config path, or None."""
    for candidate in (os.path.join(os.getcwd(), ".stargaterc"),
                      os.path.expanduser("~/.stargaterc")):
        if os.path.isfile(candidate):
            return candidate
    return None


def _coerce(value: str, target_type: Any) -> Any:
    if target_type is bool:
        return value.strip().lower() in {"1", "true", "yes", "on"}
    if target_type is int:
        return int(value)
    return value


def load(path: str) -> Dict[str, Any]:
    """Read ``path`` and return a dict of ``Config`` field -> typed value.

    Unknown keys are ignored so a stale file never crashes a run.
    Malformed values raise SystemExit with a friendly message.
    """
    try:
        parser = configparser.ConfigParser()
        with open(path, "r", encoding="utf-8") as f:
            parser.read_file(f)
        if not parser.has_section(SECTION):
            return {}
        by_name = {f.name: f.type for f in dataclasses.fields(Config)}
        out: Dict[str, Any] = {}
        for key, raw in parser.items(SECTION):
            field_name = key.replace("-", "_")
            if field_name not in by_name:
                continue
            # The input folder is always an explicit positional argument; it is
            # deliberately not configurable here so a run never reads a "hidden"
            # default directory.
            # prompt_template is set via --prompt-file (which reads a file);
            # storing raw template text in the config file is not supported.
            # json_out is a per-invocation output path (mapped from --json on
            # several subcommands); a .stargaterc value would silently force
            # JSON mode on every run, so it is excluded as a config default.
            if field_name in {"input_dir", "prompt_template", "json_out"}:
                continue
            out[field_name] = _coerce(raw, by_name[field_name])
        return out
    except (configparser.Error, ValueError, OSError) as e:
        raise SystemExit(f"config file {path!r}: {e}") from e


def write(path: str, updates: Dict[str, Any]) -> None:
    """Set keys in ``path``'s ``[stargate]`` section, preserving the rest.

    Reads the file if it exists, applies ``updates``, and writes it back.
    Values are stringified -- callers pass typed values; configparser
    serialises everything as text.
    """
    try:
        parser = configparser.ConfigParser()
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8") as f:
                parser.read_file(f)
        if not parser.has_section(SECTION):
            parser.add_section(SECTION)
        for key, value in updates.items():
            parser.set(SECTION, key, str(value))
        with open(path, "w", encoding="utf-8") as f:
            parser.write(f)
    except (configparser.Error, ValueError, OSError) as e:
        raise SystemExit(f"config file {path!r}: {e}") from e
