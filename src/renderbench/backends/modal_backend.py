"""Modal backend: one ephemeral, tagged app per run (DESIGN.md section 7.3).

``ModalGateway`` is the only code that touches the ``modal`` package, which is an optional
extra imported lazily. Tests replace it with ``tests/fakes/fake_modal.py``. RenderBench never
reads Modal credential files or token values itself; the SDK does its own authentication.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import math
import os
import sys
import threading
import time
from collections.abc import Iterator
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from decimal import Decimal
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from renderbench.budget import BudgetStop, GroupCost

# Official Linux release tarballs with pinned hashes (download.blender.org, checked 2027-01-01).
PINNED_BLENDER = {
    "5.3.1": (
        "https://download.blender.org/release/Blender5.3/blender-5.3.1-linux-x64.tar.xz",
        "32949925325bb85ee4273ea4c05841aa7abad81c5549c1543409f6824bc182fe",
    ),
}
DEFAULT_BLENDER = "5.3.1"
BLENDER_PATH = "/opt/blender/blender"
CPU_CORES = 4.0  # request = limit, so the billed amount is known in advance
MEMORY_MIB = 8192
# A group's result must stay below Modal's 2 MiB inline limit: a larger result needs a blob upload,
# which restrict_modal_access forbids (AuthError 401 in phase 2; DESIGN.md section 18). Generators
# would stream it, but Modal refuses generators with allow_pickle=False. Frames beyond the limit are
# withheld: their timing, size and hash come back, their pixels do not.
OUTPUT_LIMIT_BYTES = 2 * 1024 * 1024 - 256 * 1024  # room for events and the log
LOG_LIMIT_CHARS = 64 * 1024
# Blender is stopped above this, so the container is never killed for memory (Modal would retry).
MEMORY_GUARD_MIB = MEMORY_MIB * 0.85
STARTUP_TIMEOUT_S = 120.0
SCALEDOWN_S = 2.0  # documented minimum
TRANSFER_MARGIN_S = 20.0
# What Blender needs in background mode; the same list the CI job uses with real Blender.
SYSTEM_PACKAGES = (
    "libx11-6", "libxi6", "libxxf86vm1", "libxfixes3", "libxrender1", "libxkbcommon0",
    "libsm6", "libice6", "libgl1", "libegl1", "xz-utils", "curl",
)  # fmt: skip
# The image's Python runs inside the function, outside Blender (writing inputs, reading
# outputs). It must match the caller's Python, because the function is sent with serialized=True.
PYTHON_VERSION = f"{sys.version_info.major}.{sys.version_info.minor}"
# Billed seconds per container beyond the time measured inside it (container start, idle
# window, shutdown). Observed, not documented: 9 runs with 33 containers on T4, 2027-01-01,
# Modal billing report against RenderBench's timings (DESIGN.md section 18.2).
BILLED_START_S = {
    "low": 0.0,
    "point": 1.5,
    "high": 8.4,
    "source": "observed on Modal T4, 2027-01-01: 0.1 to 8.4 s, median 1.5 s (DESIGN.md 18.2)",
}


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


def image_info(blender_version: str) -> dict:
    url, sha = PINNED_BLENDER[blender_version]
    return {"strategy": "blender-tarball", "blender_version": blender_version, "url": url, "sha256": sha}


def group_costs(plan, table, builtin: bool) -> list[GroupCost]:
    """Worst-case inputs per group. Groups on one GPU type share one function and its timeout."""
    from renderbench.bench import STARTUP_ALLOWANCE_S
    from renderbench.execute import SCENE_BUILD_TIMEOUT_S

    base = STARTUP_ALLOWANCE_S + (SCENE_BUILD_TIMEOUT_S if builtin else 0.0) + TRANSFER_MARGIN_S
    largest: dict[str | None, int] = {}
    for i, tasks in enumerate(plan.groups):
        gpu = plan.group_config(i).gpu
        largest[gpu] = max(largest.get(gpu, 0), len(tasks))
    cores, mem = Decimal(str(CPU_CORES)), Decimal(MEMORY_MIB) / 1024
    out = []
    for i in range(len(plan.groups)):
        gpu = plan.group_config(i).gpu
        rate = table.per_second(gpu, cores, mem)
        out.append(GroupCost(i, largest[gpu], rate, base, STARTUP_TIMEOUT_S, SCALEDOWN_S))
    return out


def scene_build_timeout_s() -> int:
    from renderbench.execute import SCENE_BUILD_TIMEOUT_S

    return math.ceil(SCENE_BUILD_TIMEOUT_S + TRANSFER_MARGIN_S)


def scene_build_worst_case(n_scenes: int, table) -> Decimal:
    """Worst case of building scenes on Modal: one CPU container per scene, plus the build allowance."""
    from decimal import ROUND_UP

    from renderbench.budget import CENT, IMAGE_BUILD_ALLOWANCE_USD, SLACK_S

    rate = table.per_second(None, Decimal(str(CPU_CORES)), Decimal(MEMORY_MIB) / 1024)
    seconds = STARTUP_TIMEOUT_S + scene_build_timeout_s() + SLACK_S + SCALEDOWN_S
    per_scene = (rate * Decimal(str(seconds))).quantize(CENT, rounding=ROUND_UP)
    return per_scene * n_scenes + IMAGE_BUILD_ALLOWANCE_USD


def cost_function(table):
    """Estimated cost of one group from its local round trip (DESIGN.md section 8.2)."""
    cores, mem = Decimal(str(CPU_CORES)), Decimal(MEMORY_MIB) / 1024

    def cost(cfg, roundtrip_s: float) -> dict:
        billable = roundtrip_s + SCALEDOWN_S
        rate = table.per_second(cfg.gpu, cores, mem)
        return {
            "kind": "estimated",
            "amount_usd": str((rate * Decimal(str(billable))).quantize(Decimal("0.000001"))),
            "billable_s": {"container": round(billable, 3)},
            "basis": {"pricing_table": table.id, "rate_per_s": str(rate)},
        }

    return cost


def limit_output(outcome: dict) -> dict:
    """Keep a group's result below the inline limit (runs in the container)."""
    log = outcome.get("log") or ""
    if len(log) > LOG_LIMIT_CHARS:
        outcome["log"] = "[log truncated to its last 64 KiB]\n" + log[-LOG_LIMIT_CHARS:]
    kept: dict[str, bytes] = {}
    withheld: dict[str, dict] = {}
    used = 0
    for name, data in (outcome.get("files") or {}).items():
        if used + len(data) <= OUTPUT_LIMIT_BYTES:
            kept[name] = data
            used += len(data)
        else:
            withheld[name] = {"sha256": hashlib.sha256(data).hexdigest(), "size_bytes": len(data)}
    outcome["files"], outcome["withheld"] = kept, withheld
    return outcome


class ModalGateway:
    """Thin wrapper around the Modal SDK. Functions are restricted; inputs and outputs are plain data."""

    def __init__(
        self,
        run_id: str,
        blender_version: str,
        timeouts: dict[str | None, float],
        max_containers: int,
        scene_build: bool = False,
    ):
        self.run_id = run_id
        self.blender_version = blender_version
        self.timeouts = timeouts
        self.max_containers = max_containers
        self.scene_build = scene_build
        self._ctx = None
        self._fns: dict = {}

    def _image(self, modal):
        url, sha = PINNED_BLENDER[self.blender_version]
        return (
            modal.Image.debian_slim(python_version=PYTHON_VERSION)
            .apt_install(*SYSTEM_PACKAGES)
            .run_commands(
                f"curl -fsSL -o /tmp/blender.tar.xz {url}",
                f"echo '{sha}  /tmp/blender.tar.xz' | sha256sum -c -",
                "mkdir -p /opt/blender && tar -xJf /tmp/blender.tar.xz -C /opt/blender --strip-components=1",
                "rm /tmp/blender.tar.xz",
            )
            .add_local_python_source("renderbench")
        )

    def __enter__(self) -> ModalGateway:
        os.environ["MODAL_ALLOW_PICKLE"] = "0"  # this process never unpickles anything from Modal
        import modal

        from renderbench import __version__

        app = modal.App(
            f"renderbench-{self.run_id}",
            tags={"renderbench_run": self.run_id, "renderbench_version": __version__},
            include_source=False,
        )
        image = self._image(modal)
        common = {
            "image": image,
            "serialized": True,
            "cpu": (CPU_CORES, CPU_CORES),
            "memory": (MEMORY_MIB, MEMORY_MIB),
            "startup_timeout": int(STARTUP_TIMEOUT_S),
            "max_containers": self.max_containers,
            "scaledown_window": int(SCALEDOWN_S),
            "block_network": True,
            "restrict_modal_access": True,
            "allow_pickle": False,
            "retries": 0,
            "single_use_containers": True,
        }
        for gpu, timeout in self.timeouts.items():

            def render(payload: dict) -> dict:
                from renderbench.backends.modal_backend import limit_output
                from renderbench.execute import execute_group

                return limit_output(execute_group(payload, [BLENDER_PATH], memory_limit_mib=MEMORY_GUARD_MIB))

            name = f"render_{(gpu or 'cpu').lower().replace('-', '_')}"
            self._fns[gpu] = app.function(name=name, gpu=gpu, timeout=math.ceil(timeout), **common)(render)
        if self.scene_build:

            def build(name: str) -> dict:
                from renderbench.execute import build_scene

                return build_scene(name, [BLENDER_PATH])

            timeout = scene_build_timeout_s()
            self._fns["build"] = app.function(name="build_scene", timeout=timeout, **common)(build)
        self._ctx = app.run(name=f"renderbench-{self.run_id}")
        self._ctx.__enter__()
        return self

    def call(self, gpu: str | None, payload: dict) -> dict:
        return self._fns[gpu].remote(payload)

    def build_scene(self, name: str) -> dict:
        return self._fns["build"].remote(name)

    def __exit__(self, *exc) -> None:
        if self._ctx is not None:
            ctx, self._ctx = self._ctx, None
            ctx.__exit__(*exc)  # stops the ephemeral app and everything still running in it

    @staticmethod
    def billing_rows(start: dt.datetime, end: dt.datetime) -> list[dict]:
        import modal

        rows = modal.Workspace.from_context().billing.report(
            start=start, end=end, resolution="h", tag_names=["renderbench_run"]
        )
        return [
            {
                "interval_start": r.interval_start,
                "cost": r.cost,
                "by_resource": {k: str(v) for k, v in (r.cost_by_resource or {}).items()},
                "tags": dict(r.tags),
            }
            for r in rows
        ]


GATEWAY = ModalGateway  # replaced by a fake in tests


def _error_outcome(exc: BaseException) -> dict:
    from renderbench.redact import redact_text

    name = type(exc).__name__
    code = "timeout" if "Timeout" in name else f"modal_{name}"
    return {
        "exit_code": None,
        "timed_out": code == "timeout",
        "error": code,
        "events": [],
        "log": redact_text(f"{name}: {exc}")[:4000],
        "files": {},
        "gpu": {"source": "unavailable"},
        "container_body_s": None,
    }


class ModalBackend:
    name = "modal"
    paid = True

    def __init__(self, gateway, parallel: int):
        self.gateway = gateway
        self.parallel = max(1, parallel)
        self._blend_cache: dict[str, bytes] = {}
        self._cancelled = threading.Event()

    def _remote_payload(self, payload: dict) -> dict:
        """Only the .blend bytes leave the machine, never a local path."""
        src = payload["input"]
        if "path" in src:
            data = self._blend_cache.get(src["path"])
            if data is None:  # read once per run, not once per group
                data = self._blend_cache[src["path"]] = Path(src["path"]).read_bytes()
            payload = {**payload, "input": {"bytes": data}}
        return payload

    def run_groups(self, jobs: list[tuple[int, dict]], ledger=None) -> Iterator[tuple[int, dict, float]]:
        def launch(index: int, payload: dict) -> tuple[int, dict, float]:
            t0 = time.monotonic()
            try:
                raw = gw.call(payload["spec"]["config"].get("gpu"), self._remote_payload(payload))
            except Exception as exc:  # noqa: BLE001 - every failure becomes a recorded group error
                raw = _error_outcome(exc)
            raw["fresh_container"] = True  # single-use containers: every group is a cold start
            roundtrip = time.monotonic() - t0
            if ledger is not None:
                ledger.settle(index, roundtrip)
            return index, raw, roundtrip

        stopped = None
        with self.gateway as gw, ThreadPoolExecutor(max_workers=self.parallel) as pool:
            pending: set[Future] = set()
            for index, payload in jobs:
                while len(pending) >= self.parallel:
                    done, pending = wait(pending, return_when=FIRST_COMPLETED)
                    for f in done:
                        yield f.result()
                if self._cancelled.is_set():
                    break
                try:
                    if ledger is not None:
                        ledger.reserve(index)
                except BudgetStop as exc:
                    stopped = exc
                    break
                pending.add(pool.submit(launch, index, payload))
            while pending:
                done, pending = wait(pending, return_when=FIRST_COMPLETED)
                for f in done:
                    yield f.result()
        if stopped is not None:
            raise stopped

    def cancel(self) -> None:
        self._cancelled.set()


def billed_cost(manifest: dict, result: dict | None = None, now: dt.datetime | None = None) -> tuple:
    """(amount, note, cost per resource) from Modal's hourly billing report, or (None, reason, None).

    The amount is everything billed to the run's app in those hours: container time, an image
    build that ran for it, and network egress, before credits.
    """
    now = now or dt.datetime.now(dt.UTC)
    start = dt.datetime.strptime(manifest["created_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.UTC)
    finished = (result or {}).get("finished_at") or manifest["created_at"]
    end_run = dt.datetime.strptime(finished, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.UTC)
    closes = end_run.replace(minute=0, second=0, microsecond=0) + dt.timedelta(hours=1)
    if now < closes:
        return None, f"Modal reports full hours only; try again after {closes:%Y-%m-%d %H:%M} UTC", None
    try:
        rows = GATEWAY.billing_rows(start.replace(minute=0, second=0, microsecond=0), closes)
    except Exception as exc:  # noqa: BLE001 - plan without billing reports, auth, network
        from renderbench.redact import redact_text

        return None, redact_text(f"billing report not available ({type(exc).__name__}: {exc})")[:300], None
    mine = [r for r in rows if r["tags"].get("renderbench_run") == manifest["run_id"]]
    if not mine:
        return (
            None,
            "no billing rows carry this run's tag (billing data can lag; reports are Team/Enterprise only)",
            None,
        )
    total = sum((Decimal(str(r["cost"])) for r in mine), Decimal(0))
    by_resource: dict[str, Decimal] = {}
    for r in mine:
        for k, v in (r.get("by_resource") or {}).items():
            by_resource[k] = by_resource.get(k, Decimal(0)) + Decimal(str(v))
    hours = sorted({r["interval_start"].strftime("%Y-%m-%d %H:00") for r in mine})
    note = f"Modal billing report, {len(mine)} row(s), hours {', '.join(hours)} UTC, before credits"
    return str(total), note, {k: str(v) for k, v in sorted(by_resource.items())}


__all__ = [
    "BILLED_START_S",
    "DEFAULT_BLENDER",
    "GATEWAY",
    "ModalBackend",
    "ModalGateway",
    "PINNED_BLENDER",
    "billed_cost",
    "cost_function",
    "group_costs",
    "image_info",
    "scene_build_worst_case",
    "sdk_status",
]
