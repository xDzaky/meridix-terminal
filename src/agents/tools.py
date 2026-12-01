"""Sandboxed Read-Only Agent Verification Tools (`src/agents/tools.py`).

Enforces strict path-containment isolation inside `config/` (mitigating CVE-2026-114106
path-traversal patterns referenced in PRD Section 4).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from src.core.config import CONFIG_DIR


class SandboxedConfigReader:
    """Read-only configuration inspector restricted strictly to `CONFIG_DIR`."""

    def __init__(self, allowed_root: Path = CONFIG_DIR) -> None:
        self._allowed_root = allowed_root.resolve()

    def read_yaml_safe(self, relative_filename: str) -> dict[str, Any]:
        if "/" in relative_filename or "\\" in relative_filename or ".." in relative_filename:
            raise PermissionError("Path traversal attempt blocked by sandbox policy.")
        candidate = (self._allowed_root / relative_filename).resolve()
        if not candidate.is_relative_to(self._allowed_root):
            raise PermissionError("Resolved path escapes sandbox root.")
        if candidate.suffix not in (".yaml", ".yml") or not candidate.is_file():
            raise FileNotFoundError(f"Sandboxed config not found: {relative_filename}")
        with candidate.open("r", encoding="utf-8") as handle:
            data = yaml.safe_load(handle)
        return data if isinstance(data, dict) else {}
