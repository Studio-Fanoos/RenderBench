"""A fake Blender that speaks the RenderBench runner contract, for tests without Blender.

It checks the command line like a guard (refuses to run without --disable-autoexec),
reads the task file and the work copy, and emits the same RB_EVENT lines as runner.py.
Behaviour comes from a JSON document stored in the fake .blend after its header, e.g.
b"BLENDER17-01v0503" + b'{"python_drivers": 2}'. Keys:

    render_s        seconds per frame (default 0.01), first frame adds warmup_extra_s
    warmup_extra_s  extra seconds for the first render in a process (default 0.02)
    missing         list of missing asset file names
    python_drivers  count of Python drivers (default 0)
    crash_at        task index at which the process exits with code 11
    hang_at         task index at which the process sleeps forever
    empty           true: write black images
    wrong_size      true: write images of the wrong size
    no_gpu          true: GPU requests fail

Environment: FAKE_BLENDER_VERSION (default 5.3.1).
Rendered images: a smooth frame-dependent pattern plus noise that shrinks with samples,
seeded by (frame, samples), so equal settings give bitwise identical files.
"""

import json
import os
import sys
import time

import numpy as np
from PIL import Image

PREFIX = "RB_EVENT "
T0 = time.monotonic()


def emit(event, **fields):
    fields.update(event=event, t=round(time.monotonic() - T0, 4))
    print(PREFIX + json.dumps(fields, sort_keys=True), flush=True)


def fail(code, message):
    emit("error", code=code, message=message)
    sys.exit(4)


def image(frame, samples, w, h, behaviour):
    if behaviour.get("empty"):
        return np.zeros((h, w, 3), dtype=np.uint8)
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    phase = frame * 0.05
    base = 0.5 + 0.25 * np.sin(x / max(w, 1) * 6.28 + phase)[..., None] * np.array([1.0, 0.8, 0.6])
    base = base + 0.2 * (y / max(h, 1))[..., None]
    rng = np.random.default_rng(frame * 100003 + samples)
    noise = rng.normal(0.0, 0.25 / np.sqrt(samples), size=(h, w, 3))
    return (np.clip(base + noise, 0, 1) * 255 + 0.5).astype(np.uint8)


def main():
    argv = sys.argv[1:]
    for flag in ("--background", "--factory-startup", "--disable-autoexec"):
        if flag not in argv:
            print(f"fake blender: refusing to run without {flag}", file=sys.stderr)
            sys.exit(97)
    if "--enable-autoexec" in argv or "-y" in argv:
        sys.exit(98)
    rest = argv[argv.index("--") + 1 :]
    script = argv[argv.index("--python") + 1]
    if not script.endswith("runner.py"):  # a built-in scene script: write a small fake .blend
        out = rest[rest.index("--out") + 1]
        with open(out, "wb") as fh:
            fh.write(b"BLENDER17-01v0503" + json.dumps({"scene_script": os.path.basename(script)}).encode())
        print(f"Saved: {out}", flush=True)
        stats = {
            "objects": 4,
            "materials": 2,
            "seed": 7,
            "frame_start": 1,
            "frame_end": 450,
            "fps": 30,
            "turntable_deg_at_halfway": 180.0,
        }
        emit("scene_built", blender_version=os.environ.get("FAKE_BLENDER_VERSION", "5.3.1"), **stats)
        return
    with open(rest[1], encoding="utf-8") as fh:
        spec = json.load(fh)

    version = os.environ.get("FAKE_BLENDER_VERSION", "5.3.1")
    major, minor, _ = (int(v) for v in version.split("."))
    print(f"Blender {version} (fake)\nRead prefs: /home/fakeuser/.config/blender/prefs", flush=True)
    emit("start", protocol=1, blender_version=version, version=[major, minor, 0])
    fv = spec.get("file_version")
    if fv and fv > major * 100 + minor and not spec.get("allow_version_mismatch"):
        fail("file_newer_than_runtime", f"file saved by {fv}")

    t = time.monotonic()
    with open(spec["blend"], "rb") as fh:
        raw = fh.read()
    start = raw.find(b"{")
    behaviour = json.loads(raw[start:].decode()) if start >= 0 else {}
    print(f"Read blend: {os.path.abspath(spec['blend'])}", flush=True)
    missing = [{"kind": "image", "name": n, "file": n} for n in behaviour.get("missing", [])]
    cfg = spec.get("config", {})
    base_w, base_h = cfg.get("resolution") or [64, 36]
    pct = cfg.get("resolution_percentage") or 100
    w, h = max(1, int(base_w * pct / 100)), max(1, int(base_h * pct / 100))
    emit(
        "loaded",
        load_s=round(time.monotonic() - t, 4),
        probe={
            "scene": "Scene",
            "scenes": ["Scene"],
            "engine": "CYCLES",
            "samples": 64,
            "resolution": [base_w, base_h],
            "resolution_percentage": 100,
            "frame_range": [1, 450],
            "fps": 30.0,
            "film_transparent": False,
            "denoise": False,
            "missing_assets": missing,
            "python_drivers": int(behaviour.get("python_drivers", 0)),
            "autorun_texts": 0,
        },
    )
    if missing and not spec.get("allow_missing_assets"):
        fail("missing_assets", "file refers to data that is neither packed nor present")
    tasks = spec.get("tasks", [])
    if not tasks:
        emit("done")
        return
    if cfg.get("device") == "GPU" and behaviour.get("no_gpu"):
        fail("no_gpu", "GPU requested but none found")
    emit("device", device=cfg.get("device", "CPU"), compute_type="NONE", devices=[])

    render_s = float(behaviour.get("render_s", 0.01))
    samples = int(cfg.get("samples") or 64)
    t1 = time.monotonic()
    time.sleep(render_s + float(behaviour.get("warmup_extra_s", 0.02)))
    emit("warmup_done", frame=tasks[0]["frame"], render_s=round(time.monotonic() - t1, 4))
    for i, task in enumerate(tasks):
        if behaviour.get("crash_at") == i:
            print("Segmentation fault (fake)", flush=True)
            sys.exit(11)
        if behaviour.get("hang_at") == i:
            time.sleep(3600)
        t1 = time.monotonic()
        time.sleep(render_s)
        t2 = time.monotonic()
        size = (w + 3, h) if behaviour.get("wrong_size") else (w, h)
        Image.fromarray(image(task["frame"], samples, size[0], size[1], behaviour)).save(task["output"])
        emit(
            "frame_done",
            task_id=task["task_id"],
            frame=task["frame"],
            render_s=round(t2 - t1, 4),
            save_s=round(time.monotonic() - t2, 4),
        )
    emit("done")


main()
