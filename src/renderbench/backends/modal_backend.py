"""Modal backend: one ephemeral, tagged app per run (DESIGN.md section 7.3).

The ``modal`` package is an optional extra and is imported lazily, so the CLI works without
it. RenderBench never reads Modal credential files or token values itself.
"""

from __future__ import annotations

import os
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path


def sdk_status() -> dict:
    """Whether the Modal SDK is installed and whether credentials exist (names only, never values)."""
    try:
        sdk = version("modal")
    except PackageNotFoundError:
        sdk = None
    config = Path(os.environ.get("MODAL_CONFIG_PATH") or Path.home() / ".modal.toml")
    if "MODAL_TOKEN_ID" in os.environ and "MODAL_TOKEN_SECRET" in os.environ:
        credentials = "token environment variables present"
    elif config.is_file():
        credentials = "config file present"
    else:
        credentials = "none found"
    return {"installed": sdk is not None, "version": sdk, "credentials": credentials}


def billed_cost(manifest: dict) -> tuple[str | None, str]:
    """Billed amount for a run from Modal's billing report, or (None, reason)."""
    return None, "not implemented yet"
