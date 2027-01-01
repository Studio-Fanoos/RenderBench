"""Backend interface (DESIGN.md section 7.1).

Both backends execute the same runner contract: a separate Blender process started with
``--background --factory-startup --disable-autoexec --python <runner.py>``, which prints
``RB_EVENT {json}`` lines. Only the place where that process runs and how bytes move differ.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any, Protocol

RUNNER_EVENT_PREFIX = "RB_EVENT "

BLENDER_SAFE_ARGS = ("--background", "--factory-startup", "--disable-autoexec")


class Backend(Protocol):
    name: str
    paid: bool

    def run_groups(
        self, jobs: list[tuple[int, dict]], ledger: Any | None
    ) -> Iterator[tuple[int, dict, float]]:
        """Execute groups; yield (group index, raw outcome, local round trip in seconds)."""
        ...

    def cancel(self) -> None: ...
