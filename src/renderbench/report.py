"""Reports for a run: Markdown, self-contained HTML, CSV and JSON (DESIGN.md sections 5 and 11).

Both reports open with the answer: the cheapest setting that passes, what the whole job would
cost and take, and how sure that is. Every string that can come from a .blend, a file name or a
log is HTML-escaped. The HTML has no external assets, fonts or scripts; previews, difference maps
and the chart are embedded (data URIs and inline SVG), so one file works offline.
"""

from __future__ import annotations

import base64
import csv
import html
import io
import json
import math
import statistics
from decimal import Decimal
from pathlib import Path

from renderbench.estimate import cost_inputs, estimate, samples_from_run
from renderbench.models import check_document
from renderbench.quality import DIFF_FULL_SCALE, DIFF_RAMP, diff_heatmap, load_rgba, preview_jpeg, psnr, ssim

DEFAULT_THRESHOLDS = {"min_ssim": 0.98, "min_psnr_db": 38.0}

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
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, float):
        return f"{v:.{digits}f}"
    return str(v)


def config_name(cfg: dict, configs: list[dict]) -> str:
    """A readable name, e.g. "48 samples, T4"; resolution only when the configs differ in it."""
    parts = [f"{cfg['samples']} samples" if cfg.get("samples") else "scene samples"]
    parts.append(cfg.get("gpu") or ("CPU" if cfg.get("device") == "CPU" else cfg.get("device") or "GPU"))
    if len({tuple(c.get("resolution") or ()) for c in configs}) > 1:
        parts.append("x".join(map(str, cfg["resolution"])) if cfg.get("resolution") else "scene resolution")
    if len({c.get("resolution_percentage") for c in configs}) > 1:
        parts.append(f"{cfg.get('resolution_percentage') or 100} %")
    return ", ".join(parts)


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
                "name": config_name(cfg, manifest["plan"]["configs"]),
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
    ("setting", "name"),
    ("id", "config_id"),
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
    ("passes", "good_enough"),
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


def _usd(value: str | Decimal | None) -> str:
    """Dollars for display: cents from a dollar up, else hundredths of a cent (exact values stay in JSON)."""
    if value is None:
        return "-"
    d = Decimal(str(value))
    return f"${d.quantize(Decimal('0.01') if d >= 1 else Decimal('0.0001'))}"


def _n(count: int, noun: str) -> str:
    return f"{count} {noun}" + ("" if count == 1 else "s")


def _dur(seconds: float | None) -> str:
    if seconds is None:
        return "-"
    if seconds < 90:
        return f"{seconds:.0f} s"
    if seconds < 90 * 60:
        return f"{seconds / 60:.1f} min"
    return f"{seconds / 3600:.1f} h"


def job_frames(manifest: dict) -> tuple[int, str]:
    """Frames of the whole job: the range the sample was drawn from, else only the sampled frames."""
    from renderbench.frames import parse_frames

    rng = (manifest["plan"].get("frame_selection") or {}).get("range")
    if rng:
        try:
            return len(parse_frames(rng)), rng
        except ValueError:
            pass
    n = max(1, len(manifest["plan"].get("frames") or []))
    return n, "the sampled frames only (the run did not name a frame range)"


def summary(result: dict, manifest: dict) -> dict:
    """The answer at the top of every report: cheapest passing setting, whole-job estimate, certainty."""
    configs = manifest["plan"]["configs"]
    quality = {q["config_id"]: q for q in result.get("quality", [])}
    n_job, job_desc = job_frames(manifest)
    parallel = max(1, int(manifest["limits"].get("max_parallel") or 1))
    per_container = math.ceil(n_job / parallel)
    rows = []
    for cfg in configs:
        if cfg.get("role") != "candidate":
            continue
        cid = cfg["config_id"]
        try:
            rate, start, billed_s = cost_inputs(manifest, result, cid)
            est = estimate(result, manifest, cid, n_job, per_container, parallel, rate, start, billed_s)
        except Exception:  # noqa: BLE001 - a run without enough data still gets a report
            est = None
        renders = [
            t["timings_s"]["render"] for t in result["tasks"] if t["config_id"] == cid and t["status"] == "ok"
        ]
        rows.append(
            {
                "cfg": cfg,
                "name": config_name(cfg, configs),
                "quality": quality.get(cid),
                "estimate": est,
                "render_mean_s": statistics.fmean(renders) if renders else None,
            }
        )

    def price(row: dict) -> tuple:
        est = row["estimate"]
        if est and est.get("cost_usd"):
            return (0, Decimal(est["cost_usd"]["point"]))
        if est:
            return (1, Decimal(str(est["wall_s"]["point"])))
        return (2, Decimal(str(row["render_mean_s"] or 1e9)))

    rows.sort(key=price)
    checked = [r for r in rows if r["quality"]]
    passing = [r for r in checked if r["quality"].get("good_enough")]
    if passing:
        best, verdict = passing[0], "passes"
    elif checked:
        best = max(checked, key=lambda r: (r["quality"].get("psnr_db") or {}).get("min") or 0)
        verdict = "none_pass"
    else:
        best, verdict = (rows[0] if rows else None), "no_reference"
    thresholds = (checked[0]["quality"].get("thresholds") if checked else None) or DEFAULT_THRESHOLDS
    ref = next((c for c in configs if c.get("role") == "reference"), None)
    return {
        "rows": rows,
        "best": best,
        "verdict": verdict,
        "thresholds": thresholds,
        "reference": ref,
        "reference_name": config_name(ref, configs) if ref else None,
        "job": {"frames": n_job, "desc": job_desc, "parallel": parallel, "per_container": per_container},
        "backend": manifest["backend"]["name"],
    }


def answer_lines(sm: dict, result: dict) -> dict:
    """Plain-language answer: headline, job line, certainty, what "passes" means, run cost."""
    best, job = sm["best"], sm["job"]
    th = sm["thresholds"]
    out: dict = {
        "headline": "",
        "job": None,
        "certainty": None,
        "warnings": [],
        "passes": None,
        "run_cost": "",
    }
    if best is None:
        out["headline"] = "No candidate setting finished, so there is no answer for this run."
    elif sm["verdict"] == "passes":
        out["headline"] = f"Cheapest setting that passes: {best['name']}"
    elif sm["verdict"] == "none_pass":
        worst = (best["quality"].get("psnr_db") or {}).get("min")
        out["headline"] = f"No setting passed. Closest: {best['name']} (lowest PSNR {_fmt(worst, 2)} dB)"
    else:
        out["headline"] = f"No quality check (no reference setting). Cheapest setting: {best['name']}"
    est = best["estimate"] if best else None
    if est:
        plural = "container" if job["parallel"] == 1 else "containers"
        where = f"{job['frames']} frames ({job['desc']}), {job['parallel']} {plural} at once"
        wall = est["wall_s"]
        cost = est.get("cost_usd")
        if cost:
            text = f"Whole job, {where}: about {_usd(cost['point'])}"
            if cost.get("low") is not None:
                text += f" (between {_usd(cost['low'])} and {_usd(cost['high'])})"
        else:
            text = f"Whole job, {where}: no cost on this backend"
        text += f", and about {_dur(wall['point'])} from start to finish"
        if wall.get("low") is not None:
            text += f" ({_dur(wall['low'])} to {_dur(wall['high'])})"
        out["job"] = text + "."
        m = est["method"]
        basis = "list prices and " if cost else ""
        if m["name"] == "point-only":
            need = []
            if m["n_frames"] < 2:
                need.append("2 or more sampled frames")
            if m["n_overhead"] < 2:
                need.append("2 or more containers for this setting (--frames-per-container)")
            out["certainty"] = (
                f"Estimated from {basis}{_n(m['n_frames'], 'sampled frame')} in "
                f"{_n(m['n_overhead'], 'container')}. "
                f"No range: that needs {' and '.join(need)}; 5 or more sampled frames are recommended."
            )
        else:
            out["certainty"] = (
                f"Estimated from {basis}{m['n_frames']} sampled frames. If the assumptions hold, the real "
                "values fall in these ranges at least 90\u00a0% of the time."
                + (
                    " With fewer than 5 sampled frames, treat the ranges as rough."
                    if m["n_frames"] < 5
                    else ""
                )
            )
        out["warnings"] = list(est.get("warnings") or [])
    if sm["reference"] is not None:
        default = abs(th["min_ssim"] - 0.98) < 1e-9 and abs(th["min_psnr_db"] - 38.0) < 1e-9
        out["passes"] = (
            f"\u201cPasses\u201d means SSIM at least {th['min_ssim']} and PSNR at least "
            f"{th['min_psnr_db']:g} dB against the reference ({sm['reference_name']}) "
            "on every sampled frame. "
            + (
                "With these default thresholds that means no gross error; it does not mean the frames "
                "look the same."
                if default
                else "These thresholds were set for this run."
            )
        )
    cost = result["cost_total"]
    if cost.get("amount_usd") is None:
        out["run_cost"] = "This benchmark run: no cost recorded (free backend)."
    elif cost["kind"] == "billed":
        out["run_cost"] = f"This benchmark run: {_usd(cost['amount_usd'])}, billed by Modal (before credits)."
    else:
        out["run_cost"] = (
            f"This benchmark run: about {_usd(cost['amount_usd'])}, estimated from list prices and counted "
            "high on purpose; run renderbench reconcile after the hour has closed for the billed amount."
        )
    return out


def to_markdown(result: dict, manifest: dict) -> str:
    ans = answer_lines(summary(result, manifest), result)
    out = [f"# RenderBench: {_md(manifest['input']['filename'])}", "", f"Run `{result['run_id']}`", ""]
    paragraphs = [f"**{ans['headline']}**", ans["job"], ans["certainty"]]
    paragraphs += [f"Warning: {w}" for w in ans["warnings"]]
    paragraphs += [ans["passes"], ans["run_cost"]]
    for text in filter(None, paragraphs):
        out += [_md(text), ""]
    out += ["## Run", ""]
    out += [f"- {_md(line)}" for line in _header_lines(result, manifest)]
    out += ["", "## Settings", ""]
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
        "- `passes` uses the thresholds recorded in result.json; they are starting points, "
        "not perceptual claims."
    )
    return "\n".join(out) + "\n"


def _md(text: str) -> str:
    """Markdown-safe text: no table breaks, no raw HTML (a .blend or file name could carry tags)."""
    return html.escape(str(text), quote=False).replace("|", "\\|").replace("\n", " ")


def comparisons(result: dict, manifest: dict, run_dir: Path) -> list[dict]:
    """Per candidate: its worst returned frame against the reference, as previews and a difference map."""
    configs = {c["config_id"]: c for c in manifest["plan"]["configs"]}
    out = []
    for q in result.get("quality", []):
        ref = q.get("reference")
        if not ref:
            continue
        mine, theirs = _frames_of(result, run_dir, q["config_id"]), _frames_of(result, run_dir, ref)
        worst = None
        for frame in sorted(set(mine) & set(theirs)):
            a_bytes, b_bytes = mine[frame].read_bytes(), theirs[frame].read_bytes()
            a, b = load_rgba(a_bytes), load_rgba(b_bytes)
            if a.shape != b.shape:
                continue
            value = psnr(a, b)
            if worst is None or value < worst["psnr"]:
                worst = {
                    "frame": frame,
                    "psnr": value,
                    "a": a,
                    "b": b,
                    "a_bytes": a_bytes,
                    "b_bytes": b_bytes,
                }
        if worst is None:
            continue
        out.append(
            {
                "config": configs.get(q["config_id"], {"config_id": q["config_id"]}),
                "reference": configs.get(ref, {"config_id": ref}),
                "quality": q,
                "frame": worst["frame"],
                "frame_psnr": worst["psnr"],
                "candidate_jpeg": preview_jpeg(worst["a_bytes"]),
                "reference_jpeg": preview_jpeg(worst["b_bytes"]),
                "diff_png": diff_heatmap(worst["a"], worst["b"]),
            }
        )
    return out


def _data_uri(kind: str, data: bytes) -> str:
    return f"data:image/{kind};base64,{base64.b64encode(data).decode('ascii')}"


def chart_svg(sm: dict) -> str:
    """Inline SVG: whole-job cost (or time) against the lowest PSNR, with the pass line."""
    e = html.escape
    pts = []
    for r in sm["rows"]:
        q, est = r["quality"], r["estimate"]
        y = (q.get("psnr_db") or {}).get("min") if q else None
        if y is None or y == float("inf") or est is None:
            continue
        if est.get("cost_usd"):
            x, unit = float(est["cost_usd"]["point"]), "cost"
        else:
            x, unit = float(est["wall_s"]["point"]), "time"
        pts.append((x, float(y), r, unit))
    if len(pts) < 2:
        return ""
    unit = pts[0][3]
    w, h, left, right, top, bottom = 440, 230, 52, 26, 14, 40
    thr = float(sm["thresholds"]["min_psnr_db"])
    xs, ys = [p[0] for p in pts], [p[1] for p in pts] + [thr]
    xspan = (max(xs) - min(xs)) or max(xs) * 0.2 or 1.0
    xstep = _nice_step(xspan * 1.3)
    x0 = max(0.0, math.floor((min(xs) - xspan * 0.15) / xstep) * xstep)
    x1 = math.ceil((max(xs) + xspan * 0.15) / xstep) * xstep
    ystep = max(1.0, _nice_step(max(ys) - min(ys) + 2))
    y0, y1 = math.floor((min(ys) - 1) / ystep) * ystep, math.ceil((max(ys) + 1) / ystep) * ystep
    xdec = max(
        0, -math.floor(math.log10(xstep)) + (1 if xstep / 10 ** math.floor(math.log10(xstep)) == 2.5 else 0)
    )

    def sx(v: float) -> float:
        return left + (v - x0) / (x1 - x0) * (w - left - right)

    def sy(v: float) -> float:
        return top + (y1 - v) / (y1 - y0) * (h - top - bottom)

    parts = [
        f'<svg viewBox="0 0 {w} {h}" role="img" aria-label="whole-job {unit} against lowest PSNR">',
        f'<line class="axis" x1="{left}" y1="{h - bottom}" x2="{w - right}" y2="{h - bottom}"/>',
        f'<line class="axis" x1="{left}" y1="{top}" x2="{left}" y2="{h - bottom}"/>',
    ]
    v = y0
    while v <= y1 + 1e-9:
        parts.append(f'<text x="{left - 6}" y="{sy(v) + 4:.1f}" text-anchor="end">{v:g}</text>')
        v += ystep
    v = x0
    while v <= x1 + 1e-12:
        label = f"${v:.{xdec}f}" if unit == "cost" else _dur(v)
        parts.append(f'<text x="{sx(v):.1f}" y="{h - bottom + 16}" text-anchor="middle">{e(label)}</text>')
        v += xstep
    parts.append(
        f'<line class="thr" x1="{left}" y1="{sy(thr):.1f}" x2="{w - right}" y2="{sy(thr):.1f}"/>'
        f'<text x="{w - right}" y="{sy(thr) - 5:.1f}" text-anchor="end">pass line {thr:g} dB</text>'
    )
    xlabel = "whole-job cost (estimated)" if unit == "cost" else "whole-job time (estimated)"
    parts.append(f'<text x="{(left + w - right) / 2}" y="{h - 6}" text-anchor="middle">{xlabel}</text>')
    parts.append(
        f'<text x="14" y="{(top + h - bottom) / 2}" text-anchor="middle" '
        f'transform="rotate(-90 14 {(top + h - bottom) / 2})">lowest PSNR (dB)</text>'
    )
    # Label each point where it overlaps no other point or label: right, left, above, below.
    circles = [(sx(x), sy(y)) for x, y, _, _ in pts]
    boxes: list[tuple[float, float, float, float]] = []

    def free(box: tuple[float, float, float, float]) -> bool:
        x_a, y_a, x_b, y_b = box
        if any(x_a < c[0] + 6 and c[0] - 6 < x_b and y_a < c[1] + 6 and c[1] - 6 < y_b for c in circles):
            return False
        return not any(x_a < b[2] and b[0] < x_b and y_a < b[3] and b[1] < y_b for b in boxes)

    for (_x, _y, r, _), (cx, cy) in zip(pts, circles, strict=True):
        ok = bool(r["quality"].get("good_enough"))
        cls = "pt-pass" if ok else "pt-fail"
        label = f"{r['cfg']['samples']}" if r["cfg"].get("samples") else r["name"]
        tw = 7.0 * len(label)
        options = [
            (cx + 8, cy + 4, "start", (cx + 8, cy - 8, cx + 8 + tw, cy + 4)),
            (cx - 8, cy + 4, "end", (cx - 8 - tw, cy - 8, cx - 8, cy + 4)),
            (cx, cy - 9, "middle", (cx - tw / 2, cy - 21, cx + tw / 2, cy - 9)),
            (cx, cy + 19, "middle", (cx - tw / 2, cy + 7, cx + tw / 2, cy + 19)),
        ]
        tx, ty, anchor, box = next((o for o in options if free(o[3])), options[0])
        boxes.append(box)
        parts.append(
            f'<circle class="{cls}" cx="{cx:.1f}" cy="{cy:.1f}" r="5"><title>{e(r["name"])}</title></circle>'
            f'<text class="pt-label" x="{tx:.1f}" y="{ty:.1f}" text-anchor="{anchor}">{e(label)}</text>'
        )
    parts.append("</svg>")
    return "".join(parts)


def _nice_step(span: float, ticks: int = 4) -> float:
    """A round step (1, 2, 2.5 or 5 times a power of ten) giving about `ticks` intervals."""
    raw = span / ticks if span > 0 else 1.0
    base = 10 ** math.floor(math.log10(raw))
    return next(m * base for m in (1, 2, 2.5, 5, 10) if m * base >= raw)


def _ramp_css() -> str:
    stops = ", ".join(f"rgb{c} {x * 100:.0f}%" for x, c in DIFF_RAMP)
    return f"linear-gradient(90deg, {stops})"


CSS = """:root{color-scheme:light dark;--bg:#fafaf8;--fg:#1d1d1f;--muted:#64646a;--line:#e2e2de;
--card:#fff;--accent:#2f5d7c;--ok:#2e6b4f;--bad:#9a3b2e;--warn-bg:#fdf3e1;--warn-fg:#6e4600}
@media (prefers-color-scheme:dark){:root{--bg:#141416;--fg:#ececec;--muted:#a3a3a9;--line:#2e2e33;
--card:#1c1c1f;--accent:#9cc0d6;--ok:#86c9a6;--bad:#e8a193;--warn-bg:#2d2616;--warn-fg:#f0c878}}
*{box-sizing:border-box}html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--fg);
font:15px/1.55 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
main{max-width:56rem;margin:0 auto;padding:1.5rem 1rem 3rem}
h1{font-size:1.3rem;line-height:1.3;margin:0;overflow-wrap:anywhere}
h2{font-size:1.05rem;margin:2.25rem 0 .75rem}
p{margin:.5rem 0}.sub,.note,figcaption{color:var(--muted);font-size:.85rem}
.id{color:var(--muted);font:.75rem ui-monospace,SFMono-Regular,Menlo,monospace;white-space:nowrap}
.answer,.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:1rem 1.15rem}
.answer{margin-top:1rem}.answer .big{font-size:1.15rem;font-weight:600;margin:0 0 .5rem}
.warn{background:var(--warn-bg);color:var(--warn-fg);border-radius:8px;padding:.5rem .75rem;font-size:.9rem}
.card{margin:0 0 1rem}.card h3{font-size:.95rem;margin:0 0 .6rem}
.trio{display:grid;grid-template-columns:repeat(3,1fr);gap:.75rem;max-width:42rem}
figure{margin:0}img{display:block;width:100%;height:auto;border-radius:6px;background:var(--line)}
figcaption{margin-top:.3rem}.legend{margin-top:.4rem}
.bar{height:10px;border-radius:5px;border:1px solid var(--line)}
.ticks{display:flex;justify-content:space-between;font-size:.75rem;color:var(--muted)}
.chart{max-width:32rem}.chart svg{width:100%;height:auto;display:block}
svg text{fill:var(--muted);font:12px system-ui,sans-serif}svg .pt-label{fill:var(--fg)}
svg .axis{stroke:var(--line)}svg .thr{stroke:var(--muted);stroke-dasharray:4 4}
svg .pt-pass{fill:var(--accent)}svg .pt-fail{fill:var(--card);stroke:var(--bad);stroke-width:2}
.scroll{overflow-x:auto;border:1px solid var(--line);border-radius:10px;background:var(--card);
margin:.5rem 0 1rem}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums;font-size:.85rem}
th,td{padding:.45rem .65rem;text-align:left;border-bottom:1px solid var(--line);white-space:nowrap}
tr:last-child td{border-bottom:0}th{font-weight:600;color:var(--muted)}
.pass{color:var(--ok);font-weight:600}.fail{color:var(--bad);font-weight:600}
dl{display:grid;grid-template-columns:max-content 1fr;gap:.25rem 1rem;margin:0;font-size:.88rem}
dt{color:var(--muted)}dd{margin:0;overflow-wrap:anywhere}
details{margin:.5rem 0}summary{cursor:pointer;color:var(--accent)}
@media (prefers-color-scheme:dark){img.diff,.bar{filter:invert(1) hue-rotate(180deg)}}
@media (max-width:34rem){.trio{grid-template-columns:1fr 1fr}}
@media (max-width:30rem){dl{grid-template-columns:1fr}dd{margin-bottom:.4rem}}"""


def to_html(result: dict, manifest: dict, run_dir: Path | None = None) -> str:
    e = html.escape
    sm = summary(result, manifest)
    ans = answer_lines(sm, result)
    src = manifest["input"]
    parts = [
        "<!DOCTYPE html>",
        '<html lang="en"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>RenderBench: {e(src['filename'])}</title><style>{CSS}</style></head><body><main>",
        f"<h1>RenderBench: {e(src['filename'])}</h1>",
        f'<div class="sub">run <span class="id">{e(result["run_id"])}</span> on {e(sm["backend"])}'
        f", status {e(result['status'])}</div>",
        '<section class="answer">',
        f'<p class="big">{e(ans["headline"])}</p>',
    ]
    best = sm["best"]
    if best is not None:
        parts[-1] = parts[-1].replace("</p>", f' <span class="id">{e(best["cfg"]["config_id"])}</span></p>')
    for key in ("job", "certainty"):
        if ans[key]:
            parts.append(f"<p>{e(ans[key])}</p>")
    parts += [f'<p class="warn">{e(w)}</p>' for w in ans["warnings"]]
    if ans["passes"]:
        parts.append(f'<p class="note">{e(ans["passes"])}</p>')
    parts.append(f'<p class="note">{e(ans["run_cost"])}</p></section>')

    cards = comparisons(result, manifest, run_dir) if run_dir else []
    configs = manifest["plan"]["configs"]
    if not cards and any(q.get("reference") for q in result.get("quality", [])):
        parts.append(
            '<p class="note">No previews: the rendered frames are not in this run directory '
            "(not returned, or the directory was copied without them).</p>"
        )
    if cards:
        parts.append("<h2>Candidate next to reference</h2>")
        parts.append(
            '<p class="note">For each setting, the sampled frame where it differs most from the reference. '
            f"The difference map shows the brightness difference in levels of 255; "
            f"{round(DIFF_FULL_SCALE * 255)} or more shows strongest. Previews are downscaled; full frames "
            "are in the run directory.</p>"
        )
        levels = round(DIFF_FULL_SCALE * 255)
        for c in cards:
            q = c["quality"]
            ok = bool(q.get("good_enough"))
            name = config_name(c["config"], configs) if "samples" in c["config"] else c["config"]["config_id"]
            ref_name = config_name(c["reference"], configs) if "samples" in c["reference"] else ""
            verdict = '<span class="pass">passes</span>' if ok else '<span class="fail">does not pass</span>'
            parts += [
                '<div class="card">',
                f'<h3>{e(name)} <span class="id">{e(c["config"]["config_id"])}</span> \u00b7 {verdict}</h3>',
                f'<p class="note">Lowest over {_n(q.get("frames") or 0, "sampled frame")}: PSNR '
                f"{e(_fmt((q.get('psnr_db') or {}).get('min'), 2))} dB, SSIM "
                f"{e(_fmt((q.get('ssim') or {}).get('min'), 4))}. Shown: frame {c['frame']}.</p>",
                '<div class="trio">',
                f'<figure><img alt="{e(name)}, frame {c["frame"]}" '
                f'src="{_data_uri("jpeg", c["candidate_jpeg"])}"><figcaption>{e(name)}</figcaption></figure>',
                f'<figure><img alt="reference, frame {c["frame"]}" '
                f'src="{_data_uri("jpeg", c["reference_jpeg"])}">'
                f"<figcaption>Reference: {e(ref_name)}</figcaption></figure>",
                f'<figure><img class="diff" alt="difference map" src="{_data_uri("png", c["diff_png"])}">'
                "<figcaption>Difference"
                f'<div class="legend"><div class="bar" style="background:{_ramp_css()}"></div>'
                f'<div class="ticks"><span>none</span><span>{levels // 2}</span><span>{levels}+</span></div>'
                "</div></figcaption></figure>",
                "</div></div>",
            ]
    chart = chart_svg(sm)
    if chart:
        parts += [
            "<h2>Cost and quality</h2>",
            f'<div class="chart">{chart}</div>',
            '<p class="note">Each point is a setting, labelled with its samples. Filled: passes; '
            "open: does not pass. Higher is closer to the reference. Both axes are zoomed to the points.</p>",
        ]

    parts.append('<h2>Settings</h2><div class="scroll"><table><tr>')
    parts += [f"<th>{e(h)}</th>" for h, _ in CONFIG_COLUMNS]
    parts.append("</tr>")
    for row in config_rows(result, manifest):
        cells = []
        for _, k in CONFIG_COLUMNS:
            v = row[k]
            if k == "good_enough" and v is not None:
                cells.append(f'<td class="{"pass" if v else "fail"}">{e(_fmt(v))}</td>')
            elif k == "config_id":
                cells.append(f'<td class="id">{e(_fmt(v))}</td>')
            else:
                cells.append(f"<td>{e(_fmt(v))}</td>")
        parts.append("<tr>" + "".join(cells) + "</tr>")
    parts.append("</table></div>")
    if result["warnings"]:
        parts.append("<h2>Warnings</h2>")
        parts += [f'<p class="warn">{e(w)}</p>' for w in result["warnings"]]
    parts.append("<h2>Run</h2><dl>")
    for line in _header_lines(result, manifest):
        key, _, value = line.partition(": ")
        parts.append(f"<dt>{e(key)}</dt><dd>{e(value)}</dd>")
    parts.append("</dl>")
    parts.append('<details><summary>Container groups (seconds)</summary><div class="scroll"><table><tr>')
    cols = ["group", "setting", "tasks", *GROUP_COLUMNS, "cost USD", "error"]
    parts += [f"<th>{e(c.replace('_', ' '))}</th>" for c in cols]
    parts.append("</tr>")
    names = {c["config_id"]: config_name(c, configs) for c in configs}
    for g in result["groups"]:
        cells = [g["group"], names.get(g["config_id"], g["config_id"]), len(g["tasks"])]
        cells += [_fmt(g["timings_s"].get(c)) for c in GROUP_COLUMNS]
        cells += [g["cost"].get("amount_usd"), g["error"]]
        parts.append("<tr>" + "".join(f"<td>{e(_fmt(c))}</td>" for c in cells) + "</tr>")
    parts.append("</table></div></details>")
    parts.append(
        '<p class="note">Quality is measured on the 8-bit PNG output against the reference on the same '
        "device type. A difference smaller than the repeat noise cannot be told apart. Thresholds are "
        "starting points, not perceptual claims.</p>"
    )
    parts.append("</main></body></html>")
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
    """Returned frames of a config that are present in the run directory (first repeat only).

    Frames can be missing: not returned (Modal's result limit) or left out of a copied run.
    """
    out = {}
    for t in result["tasks"]:
        file = (t.get("output") or {}).get("file")
        if t["config_id"] == config_id and t["status"] == "ok" and t["repeat"] == 1 and file:
            path = run_dir / file
            if path.is_file():
                out[t["frame"]] = path
    return out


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
    "chart_svg",
    "comparisons",
    "config_name",
    "config_rows",
    "load_run",
    "render",
    "summary",
    "to_csv",
    "to_html",
    "to_markdown",
    "write_all",
]
