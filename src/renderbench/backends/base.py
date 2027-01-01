"""Backend interface (DESIGN.md section 7.1).

Both backends execute the same runner contract: a separate Blender process started with
``--background --factory-startup --disable-autoexec --python <runner.py>``, which prints
``RB_EVENT {json}`` lines. Only the place where that process runs and how files move differ.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Protocol

RUNNER_EVENT_PREFIX = "RB_EVENT "

BLENDER_SAFE_ARGS = ("--background", "--factory-startup", "--disable-autoexec")


@dataclass(frozen=True)
class Capabilities:
    paid: bool
    gpu_metrics: bool
    billing: bool
    max_parallel: int | None = None


@dataclass(frozen=True)
class Upload:
    name: str
    size_bytes: int
    sha256: str


@dataclass
class Preflight:
    ok: bool
    checks: dict[str, Any] = field(default_factory=dict)
    uploads: list[Upload] = field(default_factory=list)
    worst_case_usd: Decimal | None = None
    refusals: list[str] = field(default_factory=list)


class Backend(Protocol):
    name: str

    def capabilities(self) -> Capabilities: ...

    def preflight(self, plan: Any) -> Preflight: ...

    def run(self, plan: Any, guard: Any, sink: Any) -> Iterator[Any]: ...

    def cancel(self) -> None: ...

    def billed_cost(self, manifest: Any) -> Any | None: ...
