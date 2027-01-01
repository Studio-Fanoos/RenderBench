"""Reports for a run: Markdown, self-contained HTML, CSV and JSON (DESIGN.md sections 5 and 11).

Every string that can come from a .blend or a log is HTML-escaped. The HTML has no external
assets or scripts; difference heat maps are embedded as data URIs.
"""

from __future__ import annotations

import base64
import csv
import html
import io
import json
import statistics
from decimal import Decimal
from pathlib import Path

from renderbench.estimate import samples_from_run
from renderbench.models import check_document
from renderbench.quality import diff_heatmap, load_rgba, psnr, ssim

GUARANTEE = (
    "The budget bounds RenderBench's own worst-case estimate (tariff table, resources with "
    "limit = request, no region or non-preemptible surcharge, one attempt per group), not the invoice."
)
IMAGE_BUILD = (
    "Image build: Modal bills it to the run (about 0.002 USD for the Blender 5.3.1 image, measured "
    "2027-01-01). RenderBench cannot measure or stop a build, so the budget reserves a fixed 0.02 USD "
    "for it; a larger or slower build can cost more. reconcile shows the billed amount, build included."
)


def _fmt(v, digits: int = 3) -> str:
    if v is None:
        return "-"
    if isinstance(v, float):
        return f"{v:.{digits}f}"
    return str(v)


def config_rows(result: dict, manifest: dict) -> list[dict]:
    quality = {q["config_id"]: q for q in result.get("quality", [])}
    rows = []
    for cfg in manifest["plan"]["configs"]:
        cid = cfg["config_id"]
        tasks = [t for t in result["tasks"] if t["config_id"] == cid]
        renders = [t["timings_s"]["render"] for t in tasks if t["status"] == "ok"]
        overhead = samples_from_run(result, cid).wall_overhead
        costs = [
            Decimal(g["cost"]["amount_usd"])
            for g in result["groups"]
            if g["config_id"] == cid and g["cost"].get("amount_usd")
        ]
        q = quality.get(cid, {})
        rows.append(
            {
                "config_id": cid,
                "role": cfg.get("role"),
                "samples": cfg.get("samples") or "scene",
                "resolution": "x".join(map(str, cfg["resolution"])) if cfg.get("resolution") else "scene",
                "percentage": cfg.get("resolution_percentage") or "scene",
                "device": cfg.get("device"),
                "gpu": cfg.get("gpu") or "-",
                "frames_ok": f"{len(renders)}/{len(tasks)}",
                "render_mean_s": statistics.fmean(renders) if renders else None,
                "render_min_s": min(renders) if renders else None,
                "render_max_s": max(renders) if renders else None,
                "overhead_mean_s": statistics.fmean(overhead) if overhead else None,
                "cost_usd": str(sum(costs, Decimal(0))) if costs else None,
                "ssim_min": (q.get("ssim") or {}).get("min"),
                "ssim_mean": (q.get("ssim") or {}).get("mean"),
                "psnr_min_db": (q.get("psnr_db") or {}).get("min"),
                "psnr_mean_db": (q.get("psnr_db") or {}).get("mean"),
                "good_enough": q.get("good_enough"),
                "repeat_noise_psnr_db": q.get("repeat_noise_psnr_db"),
                "bitwise_identical_repeats": q.get("bitwise_identical_repeats"),
                "reference": q.get("reference"),
            }
        )
    return rows


CONFIG_COLUMNS = [
    ("config", "config_id"),
    ("role", "role"),
    ("samples", "samples"),
    ("resolution", "resolution"),
    ("%", "percentage"),
    ("device", "device"),
    ("GPU", "gpu"),
    ("frames ok", "frames_ok"),
    ("render s mean", "render_mean_s"),
    ("min", "render_min_s"),
    ("max", "render_max_s"),
    ("overhead s / container", "overhead_mean_s"),
    ("cost USD", "cost_usd"),
    ("SSIM min", "ssim_min"),
    ("SSIM mean", "ssim_mean"),
    ("PSNR min dB", "psnr_min_db"),
    ("PSNR mean dB", "psnr_mean_db"),
    ("good enough", "good_enough"),
    ("repeat noise PSNR dB", "repeat_noise_psnr_db"),
    ("bitwise identical repeats", "bitwise_identical_repeats"),
]
GROUP_COLUMNS = [
    "queue_and_cold_start",
    "blender_start",
    "scene_load",
    "warmup_render",
    "first_frame_excess",
    "container_body",
    "local_roundtrip",
]


def _header_lines(result: dict, manifest: dict) -> list[str]:
    backend = manifest["backend"]
    src = manifest["input"]
    cost = result["cost_total"]
    lines = [
        f"status: {result['status']}"
        + (f" (stopped: {result['stop_reason']})" if result["stop_reason"] else ""),
        f"backend: {backend['name']}" + (f", GPU {backend.get('gpu')}" if backend.get("gpu") else ""),
        f"Blender: {result['checks'].get('blender_version_runtime') or 'unknown'}",
        f"input: {src['filename']}" + (f" (sha256 {src['sha256'][:16]}...)" if src.get("sha256") else ""),
    ]
    if cost.get("amount_usd") is not None:
        lines.append(
            f"cost: {cost['amount_usd']} USD ({cost['kind']}); includes {', '.join(cost['includes'])}; "
            f"excludes {', '.join(cost['excludes'])}"
        )
    else:
        lines.append("cost: none recorded (free backend)")
    if manifest["limits"].get("paid"):
        lines.append(f"budget: {manifest['limits']['budget_usd']} USD. {GUARANTEE}")
        lines.append(IMAGE_BUILD)
    return lines


def to_markdown(result: dict, manifest: dict) -> str:
    out = [f"# RenderBench run {result['run_id']}", ""]
    out += [f"- {line}" for line in _header_lines(result, manifest)]
    out += ["", "## Configs", ""]
    out.append("| " + " | ".join(h for h, _ in CONFIG_COLUMNS) + " |")
    out.append("|" + "---|" * len(CONFIG_COLUMNS))
    for row in config_rows(result, manifest):
        out.append("| " + " | ".join(_md(_fmt(row[k])) for _, k in CONFIG_COLUMNS) + " |")
    out += ["", "## Container groups (seconds)", ""]
    cols = ["group", "config", "tasks", *GROUP_COLUMNS, "cost USD", "error"]
    out.append("| " + " | ".join(cols) + " |")
    out.append("|" + "---|" * len(cols))
    for g in result["groups"]:
        cells = [g["group"], g["config_id"], len(g["tasks"])]
        cells += [_fmt(g["timings_s"].get(c)) for c in GROUP_COLUMNS]
        cells += [g["cost"].get("amount_usd"), g["error"]]
        out.append("| " + " | ".join(_md(_fmt(c)) for c in cells) + " |")
    if result["warnings"]:
        out += ["", "## Warnings", ""]
        out += [f"- {_md(w)}" for w in result["warnings"]]
    out += ["", "## Notes", ""]
    out.append(
        "- Quality is measured on the 8-bit PNG output against the reference config on the same "
        "device type. A difference smaller than the repeat noise is not distinguishable."
    )
    out.append(
        "- `good enough` uses the thresholds recorded in result.json; they are starting points, "
        "not perceptual claims."
    )
    return "\n".join(out) + "\n"


def _md(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def heatmaps(result: dict, run_dir: Path) -> list[tuple[str, str, int, bytes]]:
    """(config, reference, frame, PNG) for the first frame each candidate shares with its reference."""
    files = {
        (t["config_id"], t["frame"]): t["output"]["file"]
        for t in result["tasks"]
        if t["status"] == "ok" and t["repeat"] == 1 and t["output"]["file"]
    }
    out = []
    for q in result.get("quality", []):
        ref = q.get("reference")
        if not ref:
            continue
        for (cid, frame), rel in sorted(files.items(), key=lambda kv: kv[0][1]):
            if cid == q["config_id"] and (ref, frame) in files:
                a = load_rgba((run_dir / rel).read_bytes())
                b = load_rgba((run_dir / files[(ref, frame)]).read_bytes())
                if a.shape == b.shape:
                    out.append((cid, ref, frame, diff_heatmap(a, b)))
                break
    return out


CSS = """body{font:14px/1.45 system-ui,sans-serif;margin:2rem;color:#1b1b1b;max-width:80rem}
table{border-collapse:collapse;margin:.5rem 0 1.5rem;font-variant-numeric:tabular-nums}
th,td{border:1px solid #ccc;padding:.25rem .5rem;text-align:left}th{background:#f2f2f2}
.warn{color:#8a4b00}figure{display:inline-block;margin:0 1rem 1rem 0}figcaption{font-size:12px}"""


def to_html(result: dict, manifest: dict, run_dir: Path | None = None) -> str:
    e = html.escape
    parts = [
        "<!DOCTYPE html>",
        '<html lang="en"><head><meta charset="utf-8">',
        f"<title>RenderBench run {e(result['run_id'])}</title><style>{CSS}</style></head><body>",
        f"<h1>RenderBench run {e(result['run_id'])}</h1><ul>",
    ]
    parts += [f"<li>{e(line)}</li>" for line in _header_lines(result, manifest)]
    parts.append("</ul><h2>Configs</h2><table><tr>")
    parts += [f"<th>{e(h)}</th>" for h, _ in CONFIG_COLUMNS]
    parts.append("</tr>")
    for row in config_rows(result, manifest):
        parts.append("<tr>" + "".join(f"<td>{e(_fmt(row[k]))}</td>" for _, k in CONFIG_COLUMNS) + "</tr>")
    parts.append("</table><h2>Container groups (seconds)</h2><table><tr>")
    cols = ["group", "config", "tasks", *GROUP_COLUMNS, "cost USD", "error"]
    parts += [f"<th>{e(c)}</th>" for c in cols]
    parts.append("</tr>")
    for g in result["groups"]:
        cells = [g["group"], g["config_id"], len(g["tasks"])]
        cells += [_fmt(g["timings_s"].get(c)) for c in GROUP_COLUMNS]
        cells += [g["cost"].get("amount_usd"), g["error"]]
        parts.append("<tr>" + "".join(f"<td>{e(_fmt(c))}</td>" for c in cells) + "</tr>")
    parts.append("</table>")
    if result["warnings"]:
        parts.append("<h2>Warnings</h2><ul>")
        parts += [f'<li class="warn">{e(w)}</li>' for w in result["warnings"]]
        parts.append("</ul>")
    maps = heatmaps(result, run_dir) if run_dir else []
    if maps:
        parts.append(
            "<h2>Difference to the reference</h2>"
            "<p>Brighter red means a larger difference (8x amplified).</p>"
        )
        for cid, ref, frame, png in maps:
            data = base64.b64encode(png).decode("ascii")
            parts.append(
                f'<figure><img alt="difference heat map" src="data:image/png;base64,{data}">'
                f"<figcaption>{e(cid)} vs {e(ref)}, frame {frame}</figcaption></figure>"
            )
    parts.append("</body></html>")
    return "\n".join(parts) + "\n"


TASK_COLUMNS = [
    "run_id", "task_id", "config_id", "frame", "repeat", "group", "cold", "status",
    "render_s", "save_s", "cost_kind", "cost_usd", "sha256", "warnings",
]  # fmt: skip


def to_csv(result: dict) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(TASK_COLUMNS)
    for t in result["tasks"]:
        w.writerow(
            [
                result["run_id"],
                t["task_id"],
                t["config_id"],
                t["frame"],
                t["repeat"],
                t["group"],
                t["cold"],
                t["status"],
                t["timings_s"].get("render"),
                t["timings_s"].get("save"),
                t["cost"]["kind"],
                t["cost"].get("amount_usd"),
                t["output"].get("sha256"),
                "; ".join(t["warnings"]),
            ]
        )
    return buf.getvalue()


def render(fmt: str, result: dict, manifest: dict, run_dir: Path) -> str:
    if fmt == "md":
        return to_markdown(result, manifest)
    if fmt == "html":
        return to_html(result, manifest, run_dir)
    if fmt == "csv":
        return to_csv(result)
    return json.dumps(result, indent=2) + "\n"


def write_all(run_dir: Path, result: dict, manifest: dict) -> None:
    (run_dir / "report.md").write_text(to_markdown(result, manifest), encoding="utf-8")
    (run_dir / "report.html").write_text(to_html(result, manifest, run_dir), encoding="utf-8")
    (run_dir / "results.csv").write_text(to_csv(result), encoding="utf-8", newline="")


def load_run(run_dir: Path) -> tuple[dict, dict]:
    """(result, manifest) of a run directory, after the schema version check."""
    result = json.loads((run_dir / "result.json").read_text("utf-8"))
    manifest = json.loads((run_dir / "manifest.json").read_text("utf-8"))
    check_document(result, "result")
    check_document(manifest, "manifest")
    return result, manifest


def _frames_of(result: dict, run_dir: Path, config_id: str) -> dict[int, Path]:
    return {
        t["frame"]: run_dir / t["output"]["file"]
        for t in result["tasks"]
        if t["config_id"] == config_id and t["status"] == "ok" and t["repeat"] == 1 and t["output"]["file"]
    }


def compare(run_dirs: list[Path], reference: tuple[Path, str] | None = None) -> list[dict]:
    """One row per run and config: time, cost and quality.

    Without ``reference`` each run's quality is against its own reference config. With
    ``reference`` (run directory and config id) every config is measured against that config's
    frames, matched by frame number; configs on another device type are flagged.
    """
    ref_frames: dict[int, Path] = {}
    ref_device = None
    if reference:
        ref_result, ref_manifest = load_run(reference[0])
        ids = {c["config_id"]: c for c in ref_manifest["plan"]["configs"]}
        if reference[1] not in ids:
            raise ValueError(f"config {reference[1]} is not in run {ref_result['run_id']}")
        ref_frames = _frames_of(ref_result, reference[0], reference[1])
        ref_device = ids[reference[1]]["device"]
    rows = []
    for d in run_dirs:
        result, manifest = load_run(d)
        devices = {c["config_id"]: c["device"] for c in manifest["plan"]["configs"]}
        for row in config_rows(result, manifest):
            out = {"run_id": result["run_id"], "backend": manifest["backend"]["name"], **row}
            if reference:
                p_vals, s_vals = [], []
                for frame, path in _frames_of(result, d, row["config_id"]).items():
                    if frame in ref_frames:
                        a, b = load_rgba(path.read_bytes()), load_rgba(ref_frames[frame].read_bytes())
                        if a.shape == b.shape:
                            p_vals.append(psnr(a, b))
                            s_vals.append(ssim(a, b))
                out["reference"] = f"{reference[0].name}:{reference[1]}"
                out["psnr_min_db"] = _inf(min(p_vals)) if p_vals else None
                out["ssim_min"] = round(min(s_vals), 5) if s_vals else None
                out["psnr_mean_db"] = _inf(sum(p_vals) / len(p_vals)) if p_vals else None
                out["ssim_mean"] = round(sum(s_vals) / len(s_vals), 5) if s_vals else None
                out["frames_compared"] = len(p_vals)
                out["cross_device"] = devices.get(row["config_id"]) != ref_device
            rows.append(out)
    return rows


def _inf(v: float) -> float | str:
    return "inf" if v == float("inf") else round(v, 3)


COMPARE_COLUMNS = [
    "run_id", "config_id", "role", "samples", "resolution", "device", "gpu", "frames_ok",
    "render_mean_s", "overhead_mean_s", "cost_usd", "reference", "ssim_min", "psnr_min_db",
    "repeat_noise_psnr_db",
]  # fmt: skip


def compare_markdown(rows: list[dict]) -> str:
    cols = COMPARE_COLUMNS + (["cross_device"] if any("cross_device" in r for r in rows) else [])
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for r in rows:
        lines.append("| " + " | ".join(_md(_fmt(r.get(c))) for c in cols) + " |")
    if any(r.get("cross_device") for r in rows):
        lines.append("")
        lines.append("cross_device: compared with a reference on another device type; noise patterns differ.")
    return "\n".join(lines) + "\n"


__all__ = [
    "compare",
    "compare_markdown",
    "config_rows",
    "heatmaps",
    "load_run",
    "render",
    "to_csv",
    "to_html",
    "to_markdown",
    "write_all",
]
