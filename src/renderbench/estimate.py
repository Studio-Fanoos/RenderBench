"""Whole-job estimate with an interval, from a benchmark run (DESIGN.md section 8.3).

Method ``t-interval-fpc-bonferroni``: a Student-t interval (95 %) on the mean warm render
time per frame, with finite population correction because a job is a finite set of frames,
and a Student-t interval (95 %) on the mean overhead per container start. The job bounds add
lower bounds and upper bounds; by Bonferroni the two together cover at least 90 %, under the
assumptions listed in every estimate.
"""

from __future__ import annotations

import datetime as dt
import math
import statistics
from decimal import ROUND_HALF_UP, Decimal

from renderbench.models import SCHEMA_VERSION

# two-sided 95 %: t(0.975, df) for df = 1..30 (standard tables)
T975 = [
    12.706, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365, 2.306, 2.262, 2.228,
    2.201, 2.179, 2.160, 2.145, 2.131, 2.120, 2.110, 2.101, 2.093, 2.086,
    2.080, 2.074, 2.069, 2.064, 2.060, 2.056, 2.052, 2.048, 2.045, 2.042,
]  # fmt: skip
Z975 = 1.959964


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


def samples_from_run(result: dict, config_id: str) -> tuple[dict[int, float], list[float]]:
    """Per sampled frame: mean warm render+save time over repeats. Per container: overhead.

    Overhead of one container = local round trip − scene build − warm-up render − the tasks'
    render and save times + the first-frame excess (clamped at 0). It holds queueing, container
    and Blender start, file load, shutdown and transfer: everything a real job pays per container.
    """
    per_frame: dict[int, list[float]] = {}
    for t in result["tasks"]:
        if t["config_id"] == config_id and t["status"] == "ok":
            per_frame.setdefault(t["frame"], []).append(t["timings_s"]["render"] + t["timings_s"]["save"])
    overhead = []
    by_id = {t["task_id"]: t for t in result["tasks"]}
    for g in result["groups"]:
        tm = g["timings_s"]
        if g["config_id"] != config_id or g["error"] or tm.get("warmup_render") is None:
            continue
        work = sum(
            by_id[i]["timings_s"]["render"] + by_id[i]["timings_s"]["save"]
            for i in g["tasks"]
            if by_id[i]["status"] == "ok"
        )
        o = (
            tm["local_roundtrip"]
            - (tm.get("scene_build") or 0.0)
            - tm["warmup_render"]
            - work
            + max(0.0, tm.get("first_frame_excess") or 0.0)
        )
        overhead.append(max(0.0, o))
    return {f: statistics.fmean(v) for f, v in per_frame.items()}, overhead


ASSUMPTIONS = [
    "the sampled frames represent the whole frame range",
    "frames are independent of each other",
    "same backend, GPU type, Blender version and render settings as the benchmark run",
    "no queueing for capacity (GPU concurrency is limited per plan, e.g. 10 on Modal Starter)",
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
    scaledown_s: float,
) -> dict:
    """Build an estimate document (schema renderbench/estimate)."""
    if n_frames < 1 or frames_per_container < 1 or parallel < 1:
        raise EstimateError("frames, frames per container and parallel must be at least 1")
    frames, overhead = samples_from_run(result, config_id)
    if not frames:
        raise EstimateError(f"config {config_id} has no successful frames in this run")
    if not overhead:
        raise EstimateError(f"config {config_id} has no complete container group in this run")
    n, m = len(frames), len(overhead)
    r, r_half = mean_interval(list(frames.values()), population=n_frames)
    o, o_half = mean_interval(overhead)
    containers = math.ceil(n_frames / frames_per_container)
    waves = math.ceil(containers / parallel)
    k = min(frames_per_container, n_frames)

    def billable(rv: float, ov: float) -> float:
        return containers * (max(0.0, ov) + scaledown_s) + n_frames * max(0.0, rv)

    def wall(rv: float, ov: float) -> float:
        return waves * (max(0.0, ov) + k * max(0.0, rv))

    interval = r_half is not None and o_half is not None
    if interval:
        name, confidence = "t-interval-fpc-bonferroni", 0.9
        label = "at least 90 % joint coverage under the stated assumptions"
        if n < 5:
            label = "low confidence (fewer than 5 sampled frames); " + label
        lo = (r - r_half, o - o_half)  # type: ignore[operator]
        hi = (r + r_half, o + o_half)  # type: ignore[operator]
    else:
        name, confidence = "point-only", None
        need = max(0, 2 - n), max(0, 2 - m)
        label = (
            f"no interval (too few samples): add {need[0]} sampled frame(s) and "
            f"{need[1]} container group(s); 5 or more frames are recommended"
        )
        lo = hi = None

    def rng(fn) -> dict:
        return {
            "point": round(fn(r, o), 2),
            "low": round(fn(*lo), 2) if lo else None,
            "high": round(fn(*hi), 2) if hi else None,
        }

    bill, wall_s = rng(billable), rng(wall)

    def money(seconds: float | None) -> str | None:
        if seconds is None or rate_per_s is None:
            return None
        return str((rate_per_s * Decimal(str(seconds))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))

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
            "overhead_s_per_container": {"mean": round(o, 4), "half_width": _r(o_half)},
            "containers": containers,
            "waves": waves,
            "scaledown_s": scaledown_s,
        },
        "billable_s": bill,
        "wall_s": wall_s,
        "cost_usd": None,
        "cost_kind": "none",
        "pricing": pricing,
        "assumptions": ASSUMPTIONS + ([f"list prices from {pricing['table_id']}"] if pricing else []),
    }
    if rate_per_s is not None:
        doc["cost_usd"] = {
            "point": money(bill["point"]),
            "low": money(bill["low"]),
            "high": money(bill["high"]),
        }
        doc["cost_kind"] = "estimated"
    return doc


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
    print("assumptions: " + "; ".join(doc["assumptions"]))


__all__ = [
    "ASSUMPTIONS",
    "EstimateError",
    "estimate",
    "mean_interval",
    "print_estimate",
    "samples_from_run",
    "t975",
]
