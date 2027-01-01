"""Run a benchmark: plan, manifest, execute groups on a backend, assemble the result.

Backends only execute groups; everything else (checks, costs, quality, files) happens here,
so local and Modal runs produce identical documents.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import platform
import secrets
import sys
from decimal import Decimal
from pathlib import Path

from renderbench import __version__
from renderbench.blendfile import BlendHeader
from renderbench.budget import BudgetStop
from renderbench.models import SCHEMA_VERSION
from renderbench.plan import Plan
from renderbench.quality import check_output, load_rgba, psnr, ssim
from renderbench.redact import Redactor

EXIT_OK, EXIT_BUDGET, EXIT_CHECKS = 0, 3, 4
STARTUP_ALLOWANCE_S = 90.0  # Blender start and opening the file, inside the group timeout
PACK_ADVICE = (
    "Only the .blend itself is used. In Blender: File > External Data > Pack Resources "
    "(and Make Local for linked libraries), save, and run again."
)


def new_run_id() -> str:
    now = dt.datetime.now(dt.UTC)
    return now.strftime("%Y-%m-%dT%H%M%SZ") + "-" + secrets.token_hex(2)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def group_timeout(n_tasks: int, task_timeout: float) -> float:
    """Execution limit for one group: Blender start and load, one warm-up frame, the tasks."""
    return STARTUP_ALLOWANCE_S + (n_tasks + 1) * task_timeout


def expected_size(cfg: dict, probe: dict | None) -> tuple[int, int] | None:
    base = cfg.get("resolution") or (probe or {}).get("resolution")
    pct = cfg.get("resolution_percentage") or (probe or {}).get("resolution_percentage") or 100
    if not base:
        return None
    return int(base[0] * pct / 100), int(base[1] * pct / 100)


def _environment() -> dict:
    deps = {}
    for name in ("numpy", "pillow", "modal"):
        try:
            from importlib.metadata import version

            deps[name] = version(name)
        except Exception:  # noqa: BLE001, S112 - optional packages
            continue
    return {
        "host_os": platform.platform(terse=True),
        "python": sys.version.split()[0],
        "renderbench_deps": deps,
    }


def build_manifest(
    run_id: str,
    plan: Plan,
    source: dict,
    backend: dict,
    limits: dict,
    pricing: dict | None,
    uploads: list[dict],
) -> dict:
    return {
        "schema": "renderbench/manifest",
        "schema_version": SCHEMA_VERSION,
        "run_id": run_id,
        "created_at": dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "tool": {"name": "renderbench", "version": __version__},
        "input": source,
        "plan": plan.to_dict(),
        "backend": backend,
        "limits": limits,
        "pricing": pricing,
        "uploads": uploads,
        "environment": _environment(),
    }


def source_info(
    path: Path | None, header: BlendHeader | None, builtin_scene: str | None, scene: str | None
) -> dict:
    if path is None:
        return {
            "filename": f"{builtin_scene}.blend",
            "sha256": None,
            "size_bytes": None,
            "header": None,
            "scene": scene,
            "builtin_scene": builtin_scene,
        }
    return {
        "filename": path.name,
        "sha256": sha256_file(path),
        "size_bytes": path.stat().st_size,
        "header": header.to_dict() if header else None,
        "scene": scene,
        "builtin_scene": None,
    }


def scene_manifest(name: str, raw: dict) -> dict:
    """Describe a generated built-in scene (DESIGN.md section 12)."""
    from renderbench.scenes import SCENES

    ev = next((e for e in raw["events"] if e.get("event") == "scene_built"), {})
    blend = raw["blend"]
    return {
        "scene": name,
        "description": SCENES[name],
        "script_sha256": raw["script_sha256"],
        "blender_version": ev.get("blender_version"),
        "seed": ev.get("seed"),
        "objects": ev.get("objects"),
        "materials": ev.get("materials"),
        "frame_start": ev.get("frame_start"),
        "frame_end": ev.get("frame_end"),
        "fps": ev.get("fps"),
        "turntable_deg_at_halfway": ev.get("turntable_deg_at_halfway"),
        "render": ev.get("render"),
        "blend_sha256": hashlib.sha256(blend).hexdigest(),
        "blend_size_bytes": len(blend),
        "license": "CC0-1.0",
        "note": "the script hash and statistics identify the scene; .blend bytes can differ between builds",
    }


def _events_by(raw: dict) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for ev in raw.get("events", []):
        out.setdefault(ev.get("event", "?"), []).append(ev)
    return out


def assemble(
    plan: Plan,
    manifest: dict,
    group_runs: list[tuple[int, dict, float]],
    run_dir: Path,
    cost_fn=None,
    stop_reason: str | None = None,
    source_unchanged: bool = True,
    min_ssim: float = 0.98,
    min_psnr: float = 38.0,
) -> tuple[dict, int]:
    """Turn raw group outcomes into the result document and frame files. Returns (result, exit code)."""
    redact = Redactor()
    groups, tasks, warnings = [], {}, []
    runtime_version, missing, probe_seen = None, [], None
    python_drivers = autorun = 0
    failed = False
    n_withheld = 0
    (run_dir / "logs").mkdir(parents=True, exist_ok=True)
    with (run_dir / "events.jsonl").open("w", encoding="utf-8") as ev_out:
        for index, raw, roundtrip in sorted(group_runs, key=lambda g: g[0]):
            (run_dir / "logs" / f"group-{index:03d}.log").write_text(
                redact(raw.get("log", "")), encoding="utf-8"
            )
            for ev in raw.get("events", []):
                ev_out.write(redact(json.dumps({"group": index, **ev}, sort_keys=True)) + "\n")
            evs = _events_by(raw)
            cfg = plan.group_config(index)
            start = (evs.get("start") or [{}])[0]
            loaded = (evs.get("loaded") or [{}])[0]
            probe = loaded.get("probe")
            runtime_version = start.get("blender_version", runtime_version)
            if probe:
                probe_seen = probe
                for m in probe.get("missing_assets", []):
                    label = f"{m.get('kind')}: {m.get('file')}"
                    if label not in missing:
                        missing.append(label)
                python_drivers = max(python_drivers, int(probe.get("python_drivers", 0)))
                autorun = max(autorun, int(probe.get("autorun_texts", 0)))
            errors = evs.get("error", [])
            for w in evs.get("warning", []):
                msg = f"{w.get('code')}: {w.get('message')}"
                if msg not in warnings:
                    warnings.append(msg)
            done = {ev["task_id"]: ev for ev in evs.get("frame_done", [])}
            warm = (evs.get("warmup_done") or [None])[0]
            first_id = plan.groups[index][0]
            excess = None
            if warm and first_id in done:
                excess = round(warm["render_s"] - done[first_id]["render_s"], 4)
            body = raw.get("container_body_s") or 0.0
            timings = {
                "queue_and_cold_start": round(max(0.0, roundtrip - body), 4),
                "blender_start": raw.get("blender_start_s"),
                "scene_load": loaded.get("load_s"),
                "warmup_render": warm["render_s"] if warm else None,
                "first_frame_excess": excess,
                "container_body": body,
                "local_roundtrip": round(roundtrip, 4),
            }
            if raw.get("scene_build_s") is not None:
                timings["scene_build"] = raw["scene_build_s"]
            error = None
            if raw.get("error"):
                error = raw["error"]
            elif errors:
                error = errors[0].get("code")
            elif raw.get("timed_out"):
                error = "timeout"
            elif raw.get("exit_code") not in (0, None):
                error = f"exit_code_{raw.get('exit_code')}"
            group_cost = cost_fn(cfg, roundtrip) if cost_fn else {"kind": "none", "amount_usd": None}
            size = expected_size(cfg.to_dict(), probe)
            render_sum = sum(done[t]["render_s"] for t in plan.groups[index] if t in done) or 1.0
            for tid in plan.groups[index]:
                task = plan.tasks[tid]
                ev = done.get(tid)
                data = raw.get("files", {}).get(str(tid))
                withheld = (raw.get("withheld") or {}).get(str(tid)) if not data else None
                if withheld:  # rendered, but not returned: Modal's inline limit (DESIGN.md section 7.3)
                    checks = {"ok": True, "returned": False, "size_bytes": withheld["size_bytes"]}
                    n_withheld += 1
                else:
                    checks = check_output(data, size)
                rel = None
                if data:
                    rel = Path("frames") / task.config_id / f"f{task.frame:05d}_r{task.repeat}.png"
                    (run_dir / rel).parent.mkdir(parents=True, exist_ok=True)
                    (run_dir / rel).write_bytes(data)
                ok = ev is not None and checks["ok"]
                failed = failed or not ok
                share = None
                if group_cost.get("amount_usd") is not None and ev:
                    share = (
                        Decimal(group_cost["amount_usd"]) * Decimal(str(ev["render_s"] / render_sum))
                    ).quantize(Decimal("0.000001"))
                tasks[tid] = {
                    "task_id": tid,
                    "config_id": task.config_id,
                    "frame": task.frame,
                    "repeat": task.repeat,
                    "group": index,
                    "cold": tid == first_id,
                    "status": "ok" if ok else "failed",
                    "timings_s": {"render": ev["render_s"], "save": ev["save_s"]} if ev else {},
                    "gpu": raw.get("gpu") or {"source": "unavailable"},
                    "output": {
                        "file": rel.as_posix() if rel else None,
                        "sha256": hashlib.sha256(data).hexdigest()
                        if data
                        else (withheld or {}).get("sha256"),
                        "checks": checks,
                    },
                    "warnings": [] if ok else [error or checks.get("reason") or "no output"],
                    "cost": {
                        "kind": group_cost["kind"],
                        "amount_usd": str(share) if share is not None else None,
                        "basis": group_cost.get("basis", {}),
                    },
                }
            failed = failed or error is not None
            groups.append(
                {
                    "group": index,
                    "config_id": cfg.config_id,
                    "tasks": plan.groups[index],
                    "cold": bool(raw.get("fresh_container", True)),
                    "exit_code": raw.get("exit_code"),
                    "error": error,
                    "error_message": errors[0].get("message") if errors else None,
                    "timings_s": timings,
                    "gpu": raw.get("gpu") or {"source": "unavailable"},
                    "device": (evs.get("device") or [{}])[0] or None,
                    "cost": group_cost,
                }
            )
    # tasks of groups that never ran (budget stop)
    for task in plan.tasks:
        if task.task_id not in tasks:
            tasks[task.task_id] = {
                "task_id": task.task_id,
                "config_id": task.config_id,
                "frame": task.frame,
                "repeat": task.repeat,
                "group": task.group,
                "cold": False,
                "status": "not_run",
                "timings_s": {},
                "output": {"file": None, "sha256": None, "checks": {}},
                "warnings": [stop_reason or "not run"],
                "cost": {"kind": "none", "amount_usd": None},
            }
    if python_drivers or autorun:
        warnings.append(
            f"scripts_disabled: this file contains {python_drivers} Python driver(s) and {autorun} auto-run "
            "text block(s); they were NOT run, so the render may differ from what the author intended"
        )
    if missing:
        warnings.append(f"missing_assets: {', '.join(missing)}. {PACK_ADVICE}")
    header = (manifest.get("input") or {}).get("header") or {}
    newer = any(g["error"] == "file_newer_than_runtime" for g in groups)
    if not source_unchanged:
        failed = True
        warnings.append("source_changed: the source .blend changed during the run")
    if n_withheld:
        warnings.append(
            f"output_limit: {n_withheld} frame(s) rendered but not returned; a container group's result must "
            "stay below Modal's 2 MiB inline limit. Timings are complete; quality uses returned frames only. "
            "Use fewer frames per container or a lower resolution to get every frame."
        )
    total = _total_cost(groups)
    result = {
        "schema": "renderbench/result",
        "schema_version": SCHEMA_VERSION,
        "run_id": manifest["run_id"],
        "status": "stopped"
        if stop_reason
        else (
            "failed"
            if failed and not any(t["status"] == "ok" for t in tasks.values())
            else ("partial" if failed else "completed")
        ),
        "stop_reason": stop_reason,
        "groups": groups,
        "tasks": [tasks[k] for k in sorted(tasks)],
        "checks": {
            "blender_version_runtime": runtime_version,
            "file_version": header.get("file_version"),
            "file_newer_than_runtime": newer,
            "missing_assets": missing,
            "python_drivers": python_drivers,
            "autorun_texts": autorun,
            "source_unchanged": source_unchanged,
            "scene": (probe_seen or {}).get("scene"),
        },
        "warnings": warnings,
        "cost_total": total,
        "quality": quality_summary(plan, [tasks[k] for k in sorted(tasks)], run_dir, min_ssim, min_psnr),
    }
    code = EXIT_BUDGET if stop_reason == "budget" else (EXIT_CHECKS if failed else EXIT_OK)
    return result, code


def _total_cost(groups: list[dict]) -> dict:
    kinds = {g["cost"]["kind"] for g in groups} or {"none"}
    amounts = [Decimal(g["cost"]["amount_usd"]) for g in groups if g["cost"].get("amount_usd") is not None]
    kind = kinds.pop() if len(kinds) == 1 else "estimated"
    return {
        "kind": kind,
        "amount_usd": str(sum(amounts, Decimal(0)).quantize(Decimal("0.0001"))) if amounts else None,
        "includes": ["container_startup", "render", "idle_scaledown"] if amounts else [],
        "excludes": ["image_build", "volume_storage", "egress"] if amounts else [],
    }


def quality_summary(
    plan: Plan, tasks: list[dict], run_dir: Path, min_ssim: float, min_psnr: float
) -> list[dict]:
    refs = [c for c in plan.configs if c.role == "reference"]
    out = []
    by_key = {
        (t["config_id"], t["frame"], t["repeat"]): t
        for t in tasks
        if t["status"] == "ok" and t["output"]["file"]
    }

    def img(cfg_id, frame, rep):
        t = by_key.get((cfg_id, frame, rep))
        return (
            (load_rgba((run_dir / t["output"]["file"]).read_bytes()), t["output"]["sha256"])
            if t
            else (None, None)
        )

    for cfg in plan.configs:
        if cfg.role != "candidate":
            continue
        ref = next((r for r in refs if r.gpu == cfg.gpu and r.device == cfg.device), None)
        entry: dict = {"config_id": cfg.config_id, "reference": ref.config_id if ref else None, "frames": 0}
        p_vals, s_vals, noise, identical = [], [], [], []
        for frame in plan.frames:
            a, a_hash = img(cfg.config_id, frame, 1)
            if a is None:
                continue
            if ref is not None:
                b, _ = img(ref.config_id, frame, 1)
                if b is not None and b.shape == a.shape:
                    p_vals.append(psnr(a, b))
                    s_vals.append(ssim(a, b))
            c, c_hash = img(cfg.config_id, frame, 2)
            if c is not None and c.shape == a.shape:
                identical.append(a_hash == c_hash)
                noise.append(psnr(a, c))
        entry["frames"] = len(p_vals)
        if p_vals:
            entry["psnr_db"] = {"mean": _num(sum(p_vals) / len(p_vals)), "min": _num(min(p_vals))}
            entry["ssim"] = {"mean": round(sum(s_vals) / len(s_vals), 5), "min": round(min(s_vals), 5)}
            entry["good_enough"] = min(s_vals) >= min_ssim and min(p_vals) >= min_psnr
            entry["thresholds"] = {"min_ssim": min_ssim, "min_psnr_db": min_psnr}
        if noise:
            entry["repeat_noise_psnr_db"] = _num(sum(noise) / len(noise))
            entry["bitwise_identical_repeats"] = all(identical)
        out.append(entry)
    return out


def _num(v: float) -> float | str:
    return "inf" if v == float("inf") else round(v, 3)


def write_json(path: Path, doc: dict) -> None:
    path.write_text(Redactor()(json.dumps(doc, indent=2, sort_keys=False)) + "\n", encoding="utf-8")


def print_plan(plan: Plan, manifest: dict, worst_case: str | None, notes: list[str]) -> None:
    print(
        f"run {manifest['run_id']} on {manifest['backend']['name']}: {len(plan.configs)} config(s), "
        f"{len(plan.tasks)} task(s) in {len(plan.groups)} container group(s), frames {plan.frames}"
    )
    for c in plan.configs:
        print(
            f"  {c.config_id} {c.role:<9} samples={c.samples or 'scene'} res={c.resolution or 'scene'} "
            f"pct={c.resolution_percentage or 'scene'} device={c.device} gpu={c.gpu or '-'}"
        )
    if manifest["uploads"]:
        print("uploads (nothing else leaves this machine):")
        for u in manifest["uploads"]:
            print(f"  {u['name']}  {u['size_bytes']} bytes  sha256 {u['sha256'][:16]}…")
    if worst_case is not None:
        print(f"worst case (RenderBench estimate): {worst_case} USD")
    for note in notes:
        print(f"note: {note}")


def run(
    plan: Plan,
    manifest: dict,
    backend,
    payloads: list[tuple[int, dict]],
    run_dir: Path,
    source_path: Path | None,
    guard=None,
    cost_fn=None,
    min_ssim: float = 0.98,
    min_psnr: float = 38.0,
) -> tuple[dict, int]:
    """Execute all groups, check the source hash, assemble and write manifest and result."""
    run_dir.mkdir(parents=True, exist_ok=True)
    write_json(run_dir / "manifest.json", manifest)
    before = sha256_file(source_path) if source_path else None
    group_runs: list[tuple[int, dict, float]] = []
    stop_reason = None
    try:
        for item in backend.run_groups(payloads, guard):
            group_runs.append(item)
    except BudgetStop:
        stop_reason = "budget"
    except KeyboardInterrupt:
        backend.cancel()
        stop_reason = "cancelled"
    unchanged = before is None or sha256_file(source_path) == before  # type: ignore[arg-type]
    result, code = assemble(
        plan,
        manifest,
        group_runs,
        run_dir,
        cost_fn=cost_fn,
        stop_reason=stop_reason,
        source_unchanged=unchanged,
        min_ssim=min_ssim,
        min_psnr=min_psnr,
    )
    result["finished_at"] = dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    write_json(run_dir / "result.json", result)
    write_reports(run_dir)
    return result, code


def write_reports(run_dir: Path) -> None:
    """Reports are built from the redacted files on disk, never from in-memory data."""
    from renderbench import report

    result, manifest = report.load_run(run_dir)
    report.write_all(run_dir, result, manifest)


def apply_billed(
    result: dict, billed_usd: Decimal, source: str, by_resource: dict[str, str] | None = None
) -> dict:
    """Replace estimated amounts with a billed total, allocated over groups and tasks.

    Groups get a share in proportion to their estimated amount (which is proportional to
    billable seconds at one rate); tasks keep their share of the group. Kind ``allocated``.
    Reconciling twice keeps the first estimate.
    """
    prior_estimate = result["cost_total"].get("estimated_usd")
    est = [Decimal(g["cost"]["amount_usd"]) for g in result["groups"] if g["cost"].get("amount_usd")]
    total_est = sum(est, Decimal(0))
    q = Decimal("0.000001")
    for g in result["groups"]:
        amount = g["cost"].get("amount_usd")
        if amount is None or total_est == 0:
            continue
        factor = billed_usd / total_est
        g["cost"] = {
            **g["cost"],
            "kind": "allocated",
            "amount_usd": str((Decimal(amount) * factor).quantize(q)),
        }
        for t in result["tasks"]:
            if t["group"] == g["group"] and t["cost"].get("amount_usd") is not None:
                t["cost"] = {
                    **t["cost"],
                    "kind": "allocated",
                    "amount_usd": str((Decimal(t["cost"]["amount_usd"]) * factor).quantize(q)),
                }
    result["cost_total"] = {
        **result["cost_total"],
        "kind": "billed",
        "amount_usd": str(billed_usd),
        "estimated_usd": prior_estimate or str(total_est.quantize(Decimal("0.0001"))),
        "source": source,
        # everything billed to the run's app: an image build that ran for it and egress included
        "includes": ["container_startup", "render", "idle_scaledown", "image_build", "egress"],
        "excludes": ["credits"],
    }
    if by_resource:
        result["cost_total"]["by_resource"] = by_resource
    return result


def print_summary(result: dict, run_dir: Path) -> None:
    ok = sum(1 for t in result["tasks"] if t["status"] == "ok")
    print(f"{result['status']}: {ok}/{len(result['tasks'])} frames ok, run directory {run_dir.name}")
    cost = result["cost_total"]
    if cost.get("amount_usd") is not None:
        print(f"cost: {cost['amount_usd']} USD ({cost['kind']})")
    for g in result["groups"]:
        if g["error"]:
            print(
                f"group {g['group']}: {g['error']}"
                + (f" ({g['error_message']})" if g["error_message"] else "")
            )
    for w in result["warnings"]:
        print(f"warning: {w}")
    for q in result["quality"]:
        if "ssim" in q:
            verdict = "good enough" if q["good_enough"] else "below threshold"
            print(
                f"{q['config_id']} vs {q['reference']}: SSIM min {q['ssim']['min']}, "
                f"PSNR min {q['psnr_db']['min']} dB -> {verdict}"
            )
