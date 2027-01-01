"""Command-line interface.

Every command from DESIGN.md section 4. Heavy imports happen inside the commands so that
``renderbench --help`` stays fast and works without optional packages.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from renderbench import __version__
from renderbench.blendfile import NotABlendFile, read_header
from renderbench.budget import BudgetError, check_paid_gate
from renderbench.frames import FrameSpecError
from renderbench.models import SCHEMAS, json_schema
from renderbench.pricing import PricingError, load_bundled

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_REFUSED = 2
EXIT_BUDGET = 3
EXIT_CHECKS = 4

PAID_BACKENDS = {"modal"}


def _not_implemented(args: argparse.Namespace) -> int:
    print(f"renderbench {args.command}: not implemented yet (planned for phase 2)", file=sys.stderr)
    return EXIT_ERROR


def cmd_version(args: argparse.Namespace) -> int:
    print(f"renderbench {__version__}")
    return EXIT_OK


def cmd_schema(args: argparse.Namespace) -> int:
    print(json.dumps(json_schema(args.kind), indent=2))
    return EXIT_OK


def cmd_inspect(args: argparse.Namespace) -> int:
    path = Path(args.scene)
    if args.deep:
        return _inspect_deep(path, args)
    try:
        header = read_header(path)
    except FileNotFoundError:
        print(f"error: file not found: {path.name}", file=sys.stderr)
        return EXIT_ERROR
    except NotABlendFile as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_CHECKS
    out = {
        "filename": path.name,
        "size_bytes": path.stat().st_size,
        "header": header.to_dict(),
        "blender_version": header.blender_version,
    }
    if args.json:
        print(json.dumps(out, indent=2))
    else:
        print(f"file:             {path.name} ({out['size_bytes']} bytes)")
        print(f"saved by Blender: {header.blender_version or 'unknown (compressed; use --deep)'}")
        print(f"compression:      {header.compression}")
        if header.format_version is not None:
            print(
                f"header format:    {header.format_version}, {header.pointer_size}-byte pointers, "
                f"{header.endian} endian"
            )
    return EXIT_OK


def _inspect_deep(path: Path, args: argparse.Namespace) -> int:
    """Run the runner with zero frames: Blender opens the file (scripts off) and reports."""
    from renderbench.backends.local import BlenderNotFound, resolve_blender
    from renderbench.execute import execute_group

    try:
        header = read_header(path)
        cmd = resolve_blender(args.blender)
    except (FileNotFoundError, NotABlendFile, BlenderNotFound) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    spec = {"file_version": header.file_version, "allow_missing_assets": True, "tasks": []}
    raw = execute_group({"input": {"path": str(path)}, "spec": spec, "timeout_s": 300}, cmd)
    loaded = next((e for e in raw["events"] if e.get("event") == "loaded"), None)
    errors = [e for e in raw["events"] if e.get("event") == "error"]
    if errors or loaded is None:
        msg = errors[0].get("message") if errors else "Blender did not report"
        print(f"error: {msg}", file=sys.stderr)
        return EXIT_CHECKS
    print(json.dumps(loaded["probe"], indent=2))
    return EXIT_OK


def cmd_pricing(args: argparse.Namespace) -> int:
    try:
        table = load_bundled(provider=args.provider)
    except PricingError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    print(f"table {table.id}: {table.provider}, {table.currency} per second")
    print(f"retrieved {table.retrieved.isoformat()} from {table.source} ({table.age_days()} days ago)")
    if table.is_stale():
        print("warning: this table is older than 60 days; prices may have changed")
    for gpu, rate in sorted(table.gpu_per_second.items(), key=lambda kv: kv[1], reverse=True):
        print(f"  {gpu:<14} {rate}/s   {rate * 3600:.2f}/h")
    print(f"  {'CPU core':<14} {table.cpu_per_core_second}/s (min {table.cpu_min_cores} core)")
    print(f"  {'memory GiB':<14} {table.memory_per_gib_second}/s (min {table.memory_min_mib} MiB)")
    return EXIT_OK


def cmd_doctor(args: argparse.Namespace) -> int:
    """Report what RenderBench can use. Never starts Blender and never reads credentials."""
    import platform
    import shutil
    from importlib.metadata import version

    ok = True
    print(
        f"renderbench {__version__}, Python {platform.python_version()}, "
        f"numpy {version('numpy')}, pillow {version('pillow')}"
    )
    try:
        table = load_bundled()
        age = table.age_days()
        print(f"tariff table {table.id}: retrieved {table.retrieved.isoformat()} ({age} days ago)")
        if table.is_stale():
            print("warning: the tariff table is older than 60 days; prices may have changed")
    except PricingError as exc:
        ok = False
        print(f"error: {exc}")
    if args.backend == "local":
        from renderbench.backends.local import BlenderNotFound, resolve_blender
        from renderbench.redact import Redactor

        try:
            cmd = resolve_blender(args.blender)
            print(f"Blender: found at {Redactor()(cmd[0])} (the version is checked when a run starts)")
        except BlenderNotFound as exc:
            ok = False
            print(f"Blender: {exc}")
        smi = shutil.which("nvidia-smi")
        print(f"GPU metrics: {'nvidia-smi found' if smi else 'unavailable (no nvidia-smi)'}")
    else:
        from renderbench.backends.modal_backend import sdk_status

        st = sdk_status()
        if not st["installed"]:
            ok = False
            print("Modal SDK: not installed (install the extra: renderbench[modal])")
        else:
            print(f"Modal SDK: {st['version']}")
        print(f"Modal credentials: {st['credentials']} (contents are never read or shown)")
        ok = ok and st["credentials"] != "none found"
    return EXIT_OK if ok else EXIT_ERROR


def cmd_scenes(args: argparse.Namespace) -> int:
    from renderbench.bench import new_run_id, scene_manifest
    from renderbench.scenes import SCENES

    if args.action == "list":
        for name, text in SCENES.items():
            print(f"{name:<15} {text}")
        return EXIT_OK
    if not args.name or not args.out:
        print("error: scenes build needs NAME (or all) and --out DIR", file=sys.stderr)
        return EXIT_REFUSED
    names = list(SCENES) if args.name == "all" else [args.name]
    if any(n not in SCENES for n in names):
        print(f"error: unknown scene; known: {', '.join(SCENES)}", file=sys.stderr)
        return EXIT_REFUSED
    if args.backend == "modal":
        from renderbench.backends import modal_backend as mb
        from renderbench.budget import BudgetError, check_paid_gate
        from renderbench.report import GUARANTEE, IMAGE_BUILD

        try:
            gate = check_paid_gate(True, args.paid, args.budget, args.confirm_budget)
            worst = mb.scene_build_worst_case(len(names), load_bundled(provider="modal"))
        except (BudgetError, PricingError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return EXIT_REFUSED
        print(
            f"Modal: {len(names)} CPU container(s), one per scene, one at a time. "
            f"Worst case (RenderBench estimate): {worst} USD. {IMAGE_BUILD} {GUARANTEE}"
        )
        if not gate.allowed:
            print(f"refused: {gate.reason}", file=sys.stderr)
            return EXIT_REFUSED
        if worst > gate.budget_usd:
            print(
                f"refused: worst case {worst} USD is above the budget of {gate.budget_usd} USD",
                file=sys.stderr,
            )
            return EXIT_REFUSED
        if not args.yes:
            if not sys.stdin.isatty():
                print(
                    "refused: paid run without a terminal; add --yes after checking the plan", file=sys.stderr
                )
                return EXIT_REFUSED
            if input(f"Spend up to {worst} USD on Modal? [y/N] ").strip().lower() != "y":
                print("cancelled")
                return EXIT_REFUSED
        gateway = mb.GATEWAY(new_run_id(), mb.DEFAULT_BLENDER, {}, 1, scene_build=True)
    else:
        from renderbench.backends.local import BlenderNotFound, LocalScenes, resolve_blender

        try:
            gateway = LocalScenes(resolve_blender(args.blender))
        except BlenderNotFound as exc:
            print(f"error: {exc}", file=sys.stderr)
            return EXIT_ERROR
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    code = EXIT_OK
    with gateway as gw:
        for name in names:
            raw = gw.build_scene(name)
            if not raw["ok"]:
                print(f"{name}: build failed\n{raw['log'][-2000:]}", file=sys.stderr)
                code = EXIT_CHECKS
                continue
            (out / f"{name}.blend").write_bytes(raw["blend"])
            doc = scene_manifest(name, raw)
            (out / f"{name}.scene.json").write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
            print(
                f"{name}: {doc['objects']} objects, {doc['materials']} materials, "
                f"sha256 {doc['blend_sha256'][:16]}..."
            )
    return code


def _cost_inputs(manifest: dict, result: dict, config_id: str):
    """(rate per second, billed start range, this run's billed container seconds) for a config.

    The billed container seconds come from a reconciled bill's GPU share, when the run used
    one GPU type and the bill lists it; otherwise None.
    """
    pricing = manifest.get("pricing")
    if not pricing:
        return None, None, None
    from decimal import Decimal

    from renderbench.backends.modal_backend import BILLED_START_S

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


def cmd_estimate(args: argparse.Namespace) -> int:
    import math

    from renderbench.estimate import EstimateError, estimate, print_estimate
    from renderbench.frames import parse_frames
    from renderbench.models import SchemaVersionError
    from renderbench.report import load_run

    try:
        result, manifest = load_run(Path(args.run_dir))
        n = len(parse_frames(args.frames))
        ids = [c["config_id"] for c in manifest["plan"]["configs"] if c["role"] == "candidate"]
        if args.config:
            if args.config not in ids:
                raise ValueError(
                    f"config {args.config} is not a candidate in this run; candidates: {', '.join(ids)}"
                )
            cid = args.config
        elif len(ids) == 1:
            cid = ids[0]
        else:
            raise ValueError(f"this run has several configs; pass --config (one of {', '.join(ids)})")
        k = args.frames_per_container or math.ceil(n / args.parallel)
        rate, start, billed_s = _cost_inputs(manifest, result, cid)
        doc = estimate(result, manifest, cid, n, k, args.parallel, rate, start, billed_s)
    except (OSError, ValueError, FrameSpecError, EstimateError, SchemaVersionError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    print_estimate(doc)
    if args.output:
        Path(args.output).write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    return EXIT_OK


def cmd_compare(args: argparse.Namespace) -> int:
    from renderbench.models import SchemaVersionError
    from renderbench.report import compare, compare_markdown

    reference = None
    if args.reference:
        run, _, cfg = args.reference.rpartition(":")
        if not run or not cfg:
            print("error: --reference must be RUN_DIR:CONFIG", file=sys.stderr)
            return EXIT_REFUSED
        reference = (Path(run), cfg)
    try:
        rows = compare([Path(d) for d in args.run_dirs], reference)
    except (OSError, ValueError, SchemaVersionError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    print(compare_markdown(rows), end="")
    return EXIT_OK


def cmd_report(args: argparse.Namespace) -> int:
    from renderbench.models import SchemaVersionError
    from renderbench.report import load_run, render

    run_dir = Path(args.run_dir)
    try:
        result, manifest = load_run(run_dir)
    except (OSError, ValueError, SchemaVersionError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    text = render(args.format, result, manifest, run_dir)
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
    else:
        print(text, end="")
    return EXIT_OK


def cmd_reconcile(args: argparse.Namespace) -> int:
    from decimal import Decimal

    from renderbench import bench
    from renderbench.models import SchemaVersionError
    from renderbench.report import load_run

    run_dir = Path(args.run_dir)
    try:
        result, manifest = load_run(run_dir)
    except (OSError, ValueError, SchemaVersionError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    if manifest["backend"]["name"] != "modal":
        print(
            f"{manifest['backend']['name']} run: there is no billing data; "
            f"cost stays {result['cost_total']['kind']}"
        )
        return EXIT_OK
    from renderbench.backends.modal_backend import billed_cost

    amount, note, by_resource = billed_cost(manifest, result)
    if amount is None:
        print(f"billed cost not available: {note}; cost stays {result['cost_total']['kind']}")
        return EXIT_OK
    est = result["cost_total"].get("estimated_usd") or result["cost_total"].get("amount_usd")
    bench.apply_billed(result, Decimal(amount), note, by_resource)
    bench.write_json(run_dir / "result.json", result)
    bench.write_reports(run_dir)
    print(f"billed: {amount} USD (estimated was {est} USD); {note}")
    return EXIT_OK


def _source(args: argparse.Namespace) -> tuple[Path | None, object, str | None]:
    """Resolve the input: a .blend path (header read, never executed) or a built-in scene name."""
    if args.scene:
        from renderbench.scenes import SCENES

        if args.scene not in SCENES:
            raise ValueError(f"unknown built-in scene {args.scene!r}; known: {', '.join(SCENES)}")
        return None, None, args.scene
    path = Path(args.blend)
    if not path.is_file():
        raise FileNotFoundError(f"file not found: {path.name}")
    return path, read_header(path), None


def _payloads(plan, path: Path | None, header, builtin: str | None, args, task_timeout: float) -> list:
    from renderbench.bench import group_timeout

    jobs = []
    for index, task_ids in enumerate(plan.groups):
        cfg = plan.group_config(index)
        src = {"builtin_scene": builtin} if builtin else {"path": str(path)}
        spec = {
            "file_version": getattr(header, "file_version", None),
            "allow_version_mismatch": args.allow_version_mismatch,
            "allow_missing_assets": args.allow_missing_assets,
            "scene": args.scene_name,
            "config": cfg.to_dict(),
            "tasks": [{"task_id": t, "frame": plan.tasks[t].frame} for t in task_ids],
        }
        jobs.append(
            (index, {"input": src, "spec": spec, "timeout_s": group_timeout(len(task_ids), task_timeout)})
        )
    return jobs


def cmd_bench(args: argparse.Namespace) -> int:
    from renderbench import bench
    from renderbench.plan import PlanError, build_plan

    try:
        gate = check_paid_gate(
            backend_is_paid=args.backend in PAID_BACKENDS,
            paid_flag=args.paid,
            budget=args.budget,
            confirm_budget=args.confirm_budget,
            dry_run=args.dry_run,
        )
        path, header, builtin = _source(args)
        device = (args.device or ("gpu" if args.backend == "modal" else "cpu")).upper()
        gpus = (
            [g.strip() for g in args.gpu.split(",")]
            if args.gpu
            else (["L4"] if args.backend == "modal" else [None])
        )
        plan = build_plan(
            frames=args.frames,
            sample_frames=args.sample_frames,
            seed=args.seed,
            preset=args.preset,
            samples=args.samples,
            resolution=args.resolution,
            resolution_percentage=args.resolution_percentage,
            device=device,
            gpus=gpus,
            repeat=args.repeat,
            reference_samples=args.reference_samples,
            frames_per_container=args.frames_per_container,
        )
    except (FrameSpecError, BudgetError, PlanError, ValueError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_REFUSED
    except NotABlendFile as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_CHECKS
    if not gate.allowed:
        print(f"refused: {gate.reason}", file=sys.stderr)
        return EXIT_REFUSED
    if args.backend == "modal":
        return _bench_modal(args, plan, gate, path, header, builtin)

    task_timeout = args.timeout or 600.0
    run_id = bench.new_run_id()
    run_dir = Path(args.out) / run_id
    source = bench.source_info(path, header, builtin, args.scene_name)
    limits = {
        "paid": False,
        "budget_usd": None,
        "max_parallel": 1,
        "task_timeout_s": task_timeout,
        "retries": 0,
    }
    manifest = bench.build_manifest(run_id, plan, source, {"name": "local"}, limits, None, [])
    bench.print_plan(plan, manifest, None, [])
    if args.dry_run:
        print("dry run: nothing was rendered")
        return EXIT_OK
    from renderbench.backends.local import BlenderNotFound, LocalBackend, resolve_blender

    try:
        backend = LocalBackend(resolve_blender(args.blender))
    except BlenderNotFound as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    payloads = _payloads(plan, path, header, builtin, args, task_timeout)
    result, code = bench.run(
        plan, manifest, backend, payloads, run_dir, path, min_ssim=args.min_ssim, min_psnr=args.min_psnr
    )
    bench.print_summary(result, run_dir)
    return code


def _bench_modal(args, plan, gate, path, header, builtin) -> int:
    """Plan, preflight, confirm and run on Modal (DESIGN.md sections 7.3 and 7.4)."""
    from decimal import Decimal

    from renderbench import bench
    from renderbench.backends import modal_backend as mb
    from renderbench.budget import Ledger, preflight
    from renderbench.report import GUARANTEE, IMAGE_BUILD

    version = args.blender_version or mb.DEFAULT_BLENDER
    if version not in mb.PINNED_BLENDER:
        known = ", ".join(mb.PINNED_BLENDER)
        print(f"refused: no pinned tarball hash for Blender {version}; known: {known}", file=sys.stderr)
        return EXIT_REFUSED
    try:
        table = load_bundled(provider="modal")
        costs = mb.group_costs(plan, table, builtin is not None)
    except PricingError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_REFUSED
    requested = args.timeout or 600.0
    budget = gate.budget_usd
    pf = preflight(costs, budget if budget is not None else Decimal("1e9"), requested)
    run_id = bench.new_run_id()
    source = bench.source_info(path, header, builtin, args.scene_name)
    uploads = []
    if path is not None:
        uploads.append({"name": path.name, "size_bytes": source["size_bytes"], "sha256": source["sha256"]})
    backend_info = {
        "name": "modal",
        "gpu": ",".join(sorted({c.gpu or "none" for c in plan.configs})),
        "cpu_cores": mb.CPU_CORES,
        "memory_gib": mb.MEMORY_MIB / 1024,
        "region": None,
        "blender_version": version,
        "image": mb.image_info(version),
        "startup_timeout_s": mb.STARTUP_TIMEOUT_S,
        "scaledown_s": mb.SCALEDOWN_S,
    }
    limits = {
        "paid": budget is not None and not args.dry_run,
        "budget_usd": str(budget) if budget is not None else None,
        "max_parallel": args.parallel,
        "task_timeout_s": pf.task_timeout_s,
        "retries": 0,
    }
    pricing = {"table_id": table.id, "retrieved": table.retrieved.isoformat(), "source": table.source}
    manifest = bench.build_manifest(run_id, plan, source, backend_info, limits, pricing, uploads)
    notes = [IMAGE_BUILD, GUARANTEE]
    if builtin:
        notes.append(f"built-in scene {builtin}: generated inside the container, nothing is uploaded")
    if pf.lowered:
        notes.append(
            f"task timeout lowered from {requested:.0f} s to {pf.task_timeout_s:.0f} s to fit the budget"
        )
    if table.is_stale():
        notes.append(f"tariff table {table.id} is older than 60 days")
    bench.print_plan(plan, manifest, str(pf.worst_total_usd) if pf.ok else None, notes)
    if budget is not None and not pf.ok:
        print(f"refused: {pf.reason}", file=sys.stderr)
        return EXIT_REFUSED
    if args.dry_run:
        print("dry run: nothing was submitted")
        return EXIT_OK
    if not args.yes:
        if not sys.stdin.isatty():
            print("refused: paid run without a terminal; add --yes after checking the plan", file=sys.stderr)
            return EXIT_REFUSED
        if input(f"Spend up to {pf.worst_total_usd} USD on Modal? [y/N] ").strip().lower() != "y":
            print("cancelled")
            return EXIT_REFUSED
    timeouts = {c.gpu: 0.0 for c in plan.configs}
    for g in costs:
        gpu = plan.group_config(g.index).gpu
        timeouts[gpu] = max(timeouts[gpu], g.timeout_s(pf.task_timeout_s))
    cost_fn = mb.cost_function(table)
    ledger = Ledger(
        budget,
        pf.worst_by_group,
        lambda i, rt: Decimal(cost_fn(plan.group_config(i), rt)["amount_usd"]),
    )
    backend = mb.ModalBackend(mb.GATEWAY(run_id, version, timeouts, args.parallel), args.parallel)
    payloads = _payloads(plan, path, header, builtin, args, pf.task_timeout_s)
    run_dir = Path(args.out) / run_id
    result, code = bench.run(
        plan,
        manifest,
        backend,
        payloads,
        run_dir,
        path,
        guard=ledger,
        cost_fn=cost_fn,
        min_ssim=args.min_ssim,
        min_psnr=args.min_psnr,
    )
    bench.print_summary(result, run_dir)
    print(f"estimated spend incl. image build allowance: {ledger.spent} USD of {budget} USD")
    return code


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="renderbench",
        description="Benchmark Blender Cycles renders on cost, quality and reproducibility.",
    )
    parser.add_argument("--version", action="version", version=f"renderbench {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="COMMAND", required=True)

    p = sub.add_parser("version", help="print the version")
    p.set_defaults(func=cmd_version)

    p = sub.add_parser("doctor", help="check Blender, backend access and tariff table age")
    p.add_argument("--backend", choices=["local", "modal"], default="local")
    p.add_argument("--blender", metavar="PATH")
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("inspect", help="show what a .blend contains (header only unless --deep)")
    p.add_argument("scene", metavar="SCENE.blend")
    p.add_argument(
        "--deep", action="store_true", help="let Blender open the file (scripts stay disabled) and report"
    )
    p.add_argument("--blender", metavar="PATH")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_inspect)

    p = sub.add_parser("scenes", help="list or build the built-in product scenes")
    p.add_argument("action", choices=["list", "build"])
    p.add_argument("name", nargs="?")
    p.add_argument("--out", metavar="DIR")
    p.add_argument("--backend", choices=["local", "modal"], default="local")
    p.add_argument("--blender", metavar="PATH")
    p.add_argument("--paid", action="store_true", help="allow spending money (Modal)")
    p.add_argument("--budget", metavar="USD", help="maximum RenderBench estimate to spend")
    p.add_argument("--confirm-budget", action="store_true", help="required for budgets above 25 USD")
    p.add_argument("--yes", action="store_true", help="skip the prompt (the worst case is still shown)")
    p.set_defaults(func=cmd_scenes)

    p = sub.add_parser("bench", help="render sample frames and measure time, cost and quality")
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("blend", nargs="?", metavar="SCENE.blend")
    src.add_argument("--scene", metavar="NAME", help="built-in scene instead of a file")
    p.add_argument("--backend", choices=["local", "modal"], default="local")
    p.add_argument("--frames", metavar="SPEC", help="e.g. 1,120,240 or 1-450")
    p.add_argument("--sample-frames", type=int, metavar="N", help="stratified sample of N frames")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--frames-per-container", type=int, metavar="K")
    p.add_argument("--scene-name", metavar="NAME", help="scene inside the .blend (default: the active scene)")
    p.add_argument("--min-ssim", type=float, default=0.98)
    p.add_argument("--min-psnr", type=float, default=38.0)
    p.add_argument("--preset")
    p.add_argument("--samples", metavar="LIST", help="e.g. 16,32,48")
    p.add_argument("--resolution", metavar="WxH")
    p.add_argument("--resolution-percentage", type=int)
    p.add_argument("--device", choices=["cpu", "gpu"])
    p.add_argument("--gpu", metavar="TYPE[,TYPE]")
    p.add_argument("--repeat", type=int, default=1)
    p.add_argument("--reference-samples", type=int)
    p.add_argument("--out", metavar="DIR", default="runs")
    p.add_argument("--parallel", type=int, default=1)
    p.add_argument("--budget", metavar="USD")
    p.add_argument("--paid", action="store_true", help="allow a paid backend to spend money")
    p.add_argument("--confirm-budget", action="store_true", help="required for budgets above 25 USD")
    p.add_argument("--timeout", type=float, metavar="SECONDS")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--yes", action="store_true", help="skip the upload prompt (the list is still shown)")
    p.add_argument("--allow-version-mismatch", action="store_true")
    p.add_argument("--allow-missing-assets", action="store_true")
    p.add_argument("--blender", metavar="PATH")
    p.add_argument("--blender-version", metavar="X.Y.Z")
    p.set_defaults(func=cmd_bench)

    p = sub.add_parser("estimate", help="estimate price and duration of a whole job from a run")
    p.add_argument("run_dir", metavar="RUN_DIR")
    p.add_argument("--frames", required=True, metavar="SPEC")
    p.add_argument("--parallel", type=int, default=1)
    p.add_argument("--frames-per-container", type=int, help="default: frames spread evenly over --parallel")
    p.add_argument("--config", metavar="ID")
    p.add_argument("-o", "--output", metavar="PATH", help="also write the estimate document (JSON)")
    p.set_defaults(func=cmd_estimate)

    p = sub.add_parser("compare", help="compare runs on time, cost and image quality")
    p.add_argument("run_dirs", nargs="+", metavar="RUN_DIR")
    p.add_argument("--reference", metavar="RUN_DIR:CONFIG")
    p.set_defaults(func=cmd_compare)

    p = sub.add_parser("report", help="write a readable report for a run")
    p.add_argument("run_dir", metavar="RUN_DIR")
    p.add_argument("--format", choices=["html", "md", "json", "csv"], default="html")
    p.add_argument("-o", "--output", metavar="PATH")
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("reconcile", help="replace estimated cost with billed cost when available")
    p.add_argument("run_dir", metavar="RUN_DIR")
    p.set_defaults(func=cmd_reconcile)

    p = sub.add_parser("pricing", help="show the bundled tariff table")
    p.add_argument("action", choices=["show"])
    p.add_argument("--provider", default="modal")
    p.set_defaults(func=cmd_pricing)

    p = sub.add_parser("schema", help="print the JSON Schema of a document type")
    p.add_argument("kind", choices=sorted(SCHEMAS))
    p.set_defaults(func=cmd_schema)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
