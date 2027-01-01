"""Local backend: runs Blender as a subprocess on this machine (DESIGN.md section 7.2).

Groups run one after another (parallel local renders would compete for the same device).
On the maintainer's Mac this backend is only exercised against the fake Blender in
``tests/fakes``; real Blender runs happen in CI and on Modal.
"""

from __future__ import annotations

import os
import shutil
import sys
import time
from collections.abc import Iterator
from pathlib import Path

from renderbench.backends.base import Capabilities
from renderbench.execute import execute_group

PLATFORM_DEFAULTS = {
    "darwin": ["/Applications/Blender.app/Contents/MacOS/Blender"],
    "win32": [r"C:\Program Files\Blender Foundation\Blender {v}\blender.exe"],
}


class BlenderNotFound(RuntimeError):
    pass


def resolve_blender(arg: str | None) -> list[str]:
    """Find the Blender executable: --blender, RENDERBENCH_BLENDER, PATH, platform default."""
    for candidate in (arg, os.environ.get("RENDERBENCH_BLENDER")):
        if candidate:
            if not Path(candidate).is_file():
                raise BlenderNotFound(f"Blender not found at the given path ({Path(candidate).name})")
            return [candidate]
    found = shutil.which("blender")
    if found:
        return [found]
    for pattern in PLATFORM_DEFAULTS.get(sys.platform, []):
        if "{v}" in pattern:
            base = Path(pattern).parent.parent
            if base.is_dir():
                for sub in sorted(base.glob("Blender */blender.exe"), reverse=True):
                    return [str(sub)]
        elif Path(pattern).is_file():
            return [pattern]
    raise BlenderNotFound("Blender not found: pass --blender PATH or set RENDERBENCH_BLENDER")


class LocalBackend:
    name = "local"
    paid = False

    def __init__(self, blender_cmd: list[str]):
        self.blender_cmd = blender_cmd

    def capabilities(self) -> Capabilities:
        return Capabilities(paid=False, gpu_metrics=shutil.which("nvidia-smi") is not None, billing=False)

    def run_groups(self, jobs: list[tuple[int, dict]], guard=None) -> Iterator[tuple[int, dict, float]]:
        for index, payload in jobs:
            t = time.monotonic()
            raw = execute_group(payload, self.blender_cmd)
            raw.setdefault("fresh_container", True)
            yield index, raw, time.monotonic() - t

    def cancel(self) -> None:
        """Nothing to cancel: groups run in the foreground and stop with the process."""

    def billed_cost(self, manifest: dict) -> None:
        return None
