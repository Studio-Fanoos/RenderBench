"""Whole-job estimate with an interval, from a benchmark run (DESIGN.md section 8.3).

Method ``t-interval-fpc-bonferroni``: a Student-t interval (95 %) on the mean warm render
time per frame, with finite population correction because a job is a finite set of frames,
and a Student-t interval (95 %) on the mean overhead per container. The job bounds add lower
bounds and upper bounds; by Bonferroni the two together cover at least 90 %, under the
assumptions listed in every estimate.

Cost and wall time use different overheads. Cost uses the overhead measured inside the
container plus the part of the container start that the provider bills, an observed range
with its source; waiting for capacity is not billed and stays out. Wall time uses the whole
local round trip, so it includes the container start and any wait seen in the benchmark run.
"""

from __future__ import annotations

import datetime as dt
import math
import statistics
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from renderbench.models import SCHEMA_VERSION

# two-sided 95 %: t(0.975, df) for df = 1..30 (standard tables)
T975 = [
    12.706, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365, 2.306, 2.262, 2.228,
    2.201, 2.179, 2.160, 2.145, 2.131, 2.120, 2.110, 2.101, 2.093, 2.086,
    2.080, 2.074, 2.069, 2.064, 2.060, 2.056, 2.052, 2.048, 2.045, 2.042,
]  # fmt: skip
Z975 = 1.959964

# A container start above this points to waiting for capacity; cold starts on Modal T4 took
# 5 to 12 s in the phase 2 runs (DESIGN.md section 18).
QUEUE_HINT_S = 30.0


class EstimateError(ValueError):
    pass


def t975(df: int) -> float:
    """t quantile for a two-sided 95 % interval; Cornish-Fisher expansion above df 30."""
    if df < 1:
        raise ValueError("df must be at least 1")
    if df <= 30:
        return T975[df - 1]
    z = Z975
    return (
        z
        + (z**3 + z) / (4 * df)
        + (5 * z**5 + 16 * z**3 + 3 * z) / (96 * df**2)
        + (3 * z**7 + 19 * z**5 + 17 * z**3 - 15 * z) / (384 * df**3)
    )


def mean_interval(values: list[float], population: int | None = None) -> tuple[float, float | None]:
    """(mean, half width) of a 95 % t-interval; FPC when the population size is given."""
    n = len(values)
    mean = statistics.fmean(values)
    if n < 2:
        return mean, None
    half = t975(n - 1) * statistics.stdev(values) / math.sqrt(n)
    if population is not None:
        half *= math.sqrt(max(0, population - n) / (population - 1)) if population > 1 else 0.0
    return mean, half


@dataclass(frozen=True)
class Samples:
    frames: dict[int, float]  # sampled frame -> mean warm render + save time over repeats
    wall_overhead: list[float]  # per container, from the local round trip (start and wait included)
    inside_overhead: list[float]  # per container, measured inside the container
    starts: list[float]  # per container: local round trip minus the time inside the container
    inside_total_s: float  # time inside the container summed over every complete group of the run
    groups_total: int  # complete groups of the run, all configs


def samples_from_run(result: dict, config_id: str) -> Samples:
    """Per sampled frame: mean warm render+save time over repeats. Per container: overheads.

    Wall overhead of one container = local round trip − scene build − warm-up render − the
    tasks' render and save times + the first-frame excess (clamped at 0). It holds queueing,
    container and Blender start, file load, shutdown and transfer. The inside overhead is the
    same with the time inside the container in place of the local round trip: no queueing, no
    container start, no transfer.
    """
    per_frame: dict[int, list[float]] = {}
    for t in result["tasks"]:
        if t["config_id"] == config_id and t["status"] == "ok":
            per_frame.setdefault(t["frame"], []).append(t["timings_s"]["render"] + t["timings_s"]["save"])
    wall, inside, starts = [], [], []
    inside_total, groups_total = 0.0, 0
    by_id = {t["task_id"]: t for t in result["tasks"]}
    for g in result["groups"]:
        tm = g["timings_s"]
        if g["error"] or tm.get("warmup_render") is None:
            continue
        body = tm.get("container_body") or tm["local_roundtrip"]
        inside_total += body
        groups_total += 1
        if g["config_id"] != config_id:
            continue
        work = sum(
            by_id[i]["timings_s"]["render"] + by_id[i]["timings_s"]["save"]
            for i in g["tasks"]
            if by_id[i]["status"] == "ok"
        )
        fixed = (tm.get("scene_build") or 0.0) + tm["warmup_render"] + work
        excess = max(0.0, tm.get("first_frame_excess") or 0.0)
        wall.append(max(0.0, tm["local_roundtrip"] - fixed + excess))
        inside.append(max(0.0, body - fixed + excess))
        starts.append(max(0.0, tm["local_roundtrip"] - body))
    return Samples(
        frames={f: statistics.fmean(v) for f, v in per_frame.items()},
        wall_overhead=wall,
        inside_overhead=inside,
        starts=starts,
        inside_total_s=inside_total,
        groups_total=groups_total,
    )


ASSUMPTIONS = [
    "the sampled frames represent the whole frame range",
    "frames are independent of each other",
    "same backend, GPU type, Blender version and render settings as the benchmark run",
    "cost: waiting for capacity is not billed; the billed part of each container start lies "
    "in the observed range given in the inputs",
    "wall time: container starts and waits like those in the benchmark run "
    "(GPU concurrency is limited per plan, e.g. 10 on Modal Starter)",
    "no retries",
    "wall time ignores the download of the rendered frames",
]


def estimate(
    result: dict,
    manifest: dict,
    config_id: str,
    n_frames: int,
    frames_per_container: int,
    parallel: int,
    rate_per_s: Decimal | None,
    billed_start: dict | None = None,
    billed_container_s: float | None = None,
) -> dict:
    """Build an estimate document (schema renderbench/estimate).

    ``billed_start``: the billed seconds per container beyond the time measured inside it, as
    ``{"low", "point", "high", "source"}`` (an observed range, not a probability); None for a
    backend without billing. ``billed_container_s``: this run's own billed container seconds
    from the provider's bill, when known; it adds one observation to that range and becomes
    the point value.
    """
    if n_frames < 1 or frames_per_container < 1 or parallel < 1:
        raise EstimateError("frames, frames per container and parallel must be at least 1")
    smp = samples_from_run(result, config_id)
    if not smp.frames:
        raise EstimateError(f"config {config_id} has no successful frames in this run")
    if not smp.wall_overhead:
        raise EstimateError(f"config {config_id} has no complete container group in this run")
    n, m = len(smp.frames), len(smp.wall_overhead)
    r, r_half = mean_interval(list(smp.frames.values()), population=n_frames)
    o_in, oi_half = mean_interval(smp.inside_overhead)
    o_wall, ow_half = mean_interval(smp.wall_overhead)
    containers = math.ceil(n_frames / frames_per_container)
    waves = math.ceil(containers / parallel)
    k = min(frames_per_container, n_frames)

    start = dict(billed_start or {"low": 0.0, "point": 0.0, "high": 0.0, "source": "no billing"})
    if billed_container_s is not None and smp.groups_total:
        own = max(0.0, (billed_container_s - smp.inside_total_s) / smp.groups_total)
        start = {
            "low": min(start["low"], own),
            "point": own,
            "high": max(start["high"], own),
            "source": f"{start['source']}; this run's own bill: {own:.2f} s per container",
        }

    def billable(rv: float, ov: float, sv: float) -> float:
        return containers * (max(0.0, ov) + sv) + n_frames * max(0.0, rv)

    def wall(rv: float, ov: float) -> float:
        return waves * (max(0.0, ov) + k * max(0.0, rv))

    interval = r_half is not None and oi_half is not None and ow_half is not None
    if interval:
        name, confidence = "t-interval-fpc-bonferroni", 0.9
        label = (
            "at least 90 % joint coverage of the measured parts under the stated assumptions; "
            "the billed part of the container start is an observed range"
        )
        if n < 5:
            label = "low confidence (fewer than 5 sampled frames); " + label
        bill = {
            "point": round(billable(r, o_in, start["point"]), 2),
            "low": round(billable(r - r_half, o_in - oi_half, start["low"]), 2),  # type: ignore[operator]
            "high": round(billable(r + r_half, o_in + oi_half, start["high"]), 2),  # type: ignore[operator]
        }
        wall_s = {
            "point": round(wall(r, o_wall), 2),
            "low": round(wall(r - r_half, o_wall - ow_half), 2),  # type: ignore[operator]
            "high": round(wall(r + r_half, o_wall + ow_half), 2),  # type: ignore[operator]
        }
    else:
        name, confidence = "point-only", None
        need = max(0, 2 - n), max(0, 2 - m)
        label = (
            f"no interval (too few samples): add {need[0]} sampled frame(s) and "
            f"{need[1]} container group(s); 5 or more frames are recommended"
        )
        bill = {"point": round(billable(r, o_in, start["point"]), 2), "low": None, "high": None}
        wall_s = {"point": round(wall(r, o_wall), 2), "low": None, "high": None}

    warnings = []
    if smp.starts and max(smp.starts) > QUEUE_HINT_S:
        warnings.append(
            f"container starts of up to {max(smp.starts):.0f} s in this run point to waiting for "
            "capacity: the wall time includes that wait, the cost does not (it is not billed); "
            "another run may wait longer or not at all"
        )

    # cents for jobs of a dollar or more, otherwise hundredths of a cent, the same for all three
    step = Decimal("0.01")
    if rate_per_s is not None and rate_per_s * Decimal(str(bill["point"])) < 1:
        step = Decimal("0.0001")

    def money(seconds: float | None) -> str | None:
        if seconds is None or rate_per_s is None:
            return None
        return str((rate_per_s * Decimal(str(seconds))).quantize(step, rounding=ROUND_HALF_UP))

    pricing = manifest.get("pricing")
    doc = {
        "schema": "renderbench/estimate",
        "schema_version": SCHEMA_VERSION,
        "run_id": result["run_id"],
        "config_id": config_id,
        "created_at": dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "job": {"frames": n_frames, "frames_per_container": frames_per_container, "parallel": parallel},
        "method": {
            "name": name,
            "confidence": confidence,
            "n_frames": n,
            "n_overhead": m,
            "label": label,
        },
        "inputs": {
            "render_s_per_frame": {"mean": round(r, 4), "half_width": _r(r_half)},
            "inside_overhead_s_per_container": {"mean": round(o_in, 4), "half_width": _r(oi_half)},
            "wall_overhead_s_per_container": {"mean": round(o_wall, 4), "half_width": _r(ow_half)},
            "container_start_s": {
                "min": round(min(smp.starts), 2),
                "max": round(max(smp.starts), 2),
            },
            "billed_start_s_per_container": {
                "low": round(start["low"], 2),
                "point": round(start["point"], 2),
                "high": round(start["high"], 2),
                "source": start["source"],
            },
            "containers": containers,
            "waves": waves,
        },
        "billable_s": bill,
        "wall_s": wall_s,
        "cost_usd": None,
        "cost_kind": "none",
        "pricing": pricing,
        "assumptions": ASSUMPTIONS + ([f"list prices from {pricing['table_id']}"] if pricing else []),
        "warnings": warnings,
    }
    if rate_per_s is not None:
        doc["cost_usd"] = {
            "point": money(bill["point"]),
            "low": money(bill["low"]),
            "high": money(bill["high"]),
        }
        doc["cost_kind"] = "estimated"
    return doc


def cost_inputs(manifest: dict, result: dict, config_id: str):
    """(rate per second, billed start range, this run's billed container seconds) for a config.

    The billed container seconds come from a reconciled bill's GPU share, when the run used
    one GPU type and the bill lists it; otherwise None.
    """
    pricing = manifest.get("pricing")
    if not pricing:
        return None, None, None
    from renderbench.backends.modal_backend import BILLED_START_S
    from renderbench.pricing import load_bundled

    cfg = next(c for c in manifest["plan"]["configs"] if c["config_id"] == config_id)
    b = manifest["backend"]
    table = load_bundled(pricing["table_id"], provider=b["name"])
    rate = table.per_second(cfg.get("gpu"), Decimal(str(b["cpu_cores"])), Decimal(str(b["memory_gib"])))
    billed_s = None
    total = result.get("cost_total") or {}
    gpus = {c.get("gpu") for c in manifest["plan"]["configs"]}
    if total.get("kind") == "billed" and len(gpus) == 1:
        gpu = gpus.pop()
        share = (total.get("by_resource") or {}).get(gpu or "")
        if share is not None:
            billed_s = float(Decimal(share) / table.gpu_rate(gpu))
    return rate, BILLED_START_S, billed_s


def _r(v: float | None) -> float | None:
    return None if v is None else round(v, 4)


def print_estimate(doc: dict) -> None:
    job, m = doc["job"], doc["method"]
    print(
        f"job: {job['frames']} frames, {job['frames_per_container']} per container, "
        f"{job['parallel']} in parallel ({doc['inputs']['containers']} containers, "
        f"{doc['inputs']['waves']} wave(s)); config {doc['config_id']}"
    )
    print(f"method: {m['name']}, {m['n_frames']} sampled frame(s), {m['n_overhead']} container start(s)")
    print(f"        {m['label']}")

    def line(label: str, d: dict | None, unit: str) -> None:
        if d is None:
            print(f"{label:<10} not available (no tariff for this backend)")
        elif d["low"] is None:
            print(f"{label:<10} {d['point']} {unit} (point estimate only)")
        else:
            print(f"{label:<10} {d['point']} {unit}  [{d['low']} .. {d['high']}]")

    line("billable", doc["billable_s"], "s")
    line("wall time", doc["wall_s"], "s")
    line("cost", doc["cost_usd"], f"USD ({doc['cost_kind']})")
    st = doc["inputs"]["billed_start_s_per_container"]
    print(
        f"billed start per container: {st['low']} to {st['high']} s, point {st['point']} s ({st['source']})"
    )
    for w in doc.get("warnings", []):
        print(f"warning: {w}")
    print("assumptions: " + "; ".join(doc["assumptions"]))


__all__ = [
    "ASSUMPTIONS",
    "QUEUE_HINT_S",
    "EstimateError",
    "Samples",
    "cost_inputs",
    "estimate",
    "mean_interval",
    "print_estimate",
    "samples_from_run",
    "t975",
]
