"""Local backend: runs Blender as a subprocess on this machine (DESIGN.md section 7.2).

Phase 2. On the development Mac this backend is exercised only against the fake Blender in
``tests/fakes``; real Blender runs happen in CI and on Modal.
"""

from __future__ import annotations

from renderbench.backends.base import Capabilities


class LocalBackend:
    name = "local"

    def capabilities(self) -> Capabilities:
        return Capabilities(paid=False, gpu_metrics=False, billing=False)

    def preflight(self, plan):  # pragma: no cover - phase 2
        raise NotImplementedError

    def run(self, plan, guard, sink):  # pragma: no cover - phase 2
        raise NotImplementedError

    def cancel(self) -> None:  # pragma: no cover - phase 2
        raise NotImplementedError

    def billed_cost(self, manifest):
        return None
