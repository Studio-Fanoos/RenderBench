"""Modal backend: one ephemeral, tagged app per run (DESIGN.md section 7.3).

Phase 2. The ``modal`` package is an optional extra and is imported lazily inside methods,
so the CLI works without it. RenderBench never reads Modal credential files itself.
"""

from __future__ import annotations

from renderbench.backends.base import Capabilities


class ModalBackend:
    name = "modal"

    def capabilities(self) -> Capabilities:
        return Capabilities(paid=True, gpu_metrics=True, billing=True)

    def preflight(self, plan):  # pragma: no cover - phase 2
        raise NotImplementedError

    def run(self, plan, guard, sink):  # pragma: no cover - phase 2
        raise NotImplementedError

    def cancel(self) -> None:  # pragma: no cover - phase 2
        raise NotImplementedError

    def billed_cost(self, manifest):  # pragma: no cover - phase 2
        raise NotImplementedError
