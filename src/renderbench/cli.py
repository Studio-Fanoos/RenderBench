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
    if args.action == "check":
        print("renderbench pricing check: not implemented yet (phase 2)", file=sys.stderr)
        return EXIT_ERROR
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
        return _not_implemented(args)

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
    p.set_defaults(func=_not_implemented)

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
    p.set_defaults(func=_not_implemented)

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
    p.add_argument("--retries", type=int, default=0)
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--yes", action="store_true", help="skip the upload prompt (the list is still shown)")
    p.add_argument("--allow-version-mismatch", action="store_true")
    p.add_argument("--allow-missing-assets", action="store_true")
    p.add_argument("--record-paths", action="store_true")
    p.add_argument("--blender", metavar="PATH")
    p.add_argument("--blender-version", metavar="X.Y.Z")
    p.set_defaults(func=cmd_bench)

    p = sub.add_parser("estimate", help="estimate price and duration of a whole job from a run")
    p.add_argument("run_dir", metavar="RUN_DIR")
    p.add_argument("--frames", required=True, metavar="SPEC")
    p.add_argument("--parallel", type=int, default=1)
    p.add_argument("--frames-per-container", type=int, default=1)
    p.add_argument("--config", metavar="ID")
    p.set_defaults(func=_not_implemented)

    p = sub.add_parser("compare", help="compare runs on time, cost and image quality")
    p.add_argument("run_dirs", nargs="+", metavar="RUN_DIR")
    p.add_argument("--reference", metavar="RUN_DIR:CONFIG")
    p.add_argument("--min-ssim", type=float)
    p.add_argument("--min-psnr", type=float)
    p.set_defaults(func=_not_implemented)

    p = sub.add_parser("report", help="write a readable report for a run")
    p.add_argument("run_dir", metavar="RUN_DIR")
    p.add_argument("--format", choices=["html", "md", "json", "csv"], default="html")
    p.add_argument("-o", "--output", metavar="PATH")
    p.set_defaults(func=_not_implemented)

    p = sub.add_parser("reconcile", help="replace estimated cost with billed cost when available")
    p.add_argument("run_dir", metavar="RUN_DIR")
    p.set_defaults(func=_not_implemented)

    p = sub.add_parser("pricing", help="show the bundled tariff table or compare it with live rates")
    p.add_argument("action", choices=["show", "check"])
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
