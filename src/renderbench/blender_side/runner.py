# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2027 Studio Fanoos
"""Runner executed inside Blender for one container group.

Started by RenderBench as:
    blender --background --factory-startup --disable-autoexec --python runner.py -- --task-file tasks.json

It uses only the standard library and bpy (RenderBench is not installed inside Blender).
It refuses files newer than the running Blender, opens the work copy with scripts disabled,
reports what it finds, renders one warm-up frame, renders the tasks, saves PNGs and prints
one "RB_EVENT {json}" line per event. It never saves the .blend and never runs its scripts.
"""

import json
import os
import sys
import time

import bpy

PREFIX = "RB_EVENT "
T0 = time.monotonic()
GPU_TYPES = ("OPTIX", "CUDA", "HIP", "METAL", "ONEAPI")


def emit(event, **fields):
    fields.update(event=event, t=round(time.monotonic() - T0, 4))
    sys.stdout.write(PREFIX + json.dumps(fields, sort_keys=True) + "\n")
    sys.stdout.flush()


def fail(code, message, **extra):
    emit("error", code=code, message=message, **extra)
    sys.stdout.flush()
    os._exit(4)  # skip Blender's own shutdown, nothing to save


def _missing(datablocks, kind):
    out = []
    for block in datablocks:
        path = getattr(block, "filepath", "") or ""
        if not path or path.startswith("<") or getattr(block, "packed_file", None):
            continue
        if kind == "image" and block.source not in {"FILE", "SEQUENCE", "TILED", "MOVIE"}:
            continue
        lib = getattr(block, "library", None)
        absolute = bpy.path.abspath(path, library=lib)
        if kind == "image" and block.source == "TILED":
            absolute = absolute.replace("<UDIM>", "1001")
        if not os.path.exists(absolute):
            out.append({"kind": kind, "name": block.name, "file": os.path.basename(path)})
    return out


def probe(scene):
    missing = []
    missing += _missing(bpy.data.images, "image")
    missing += _missing(bpy.data.fonts, "font")
    missing += _missing(bpy.data.sounds, "sound")
    missing += _missing(bpy.data.volumes, "volume")
    missing += _missing(bpy.data.movieclips, "movieclip")
    missing += _missing(bpy.data.libraries, "library")

    python_drivers = 0
    collections = (
        bpy.data.objects,
        bpy.data.meshes,
        bpy.data.materials,
        bpy.data.node_groups,
        bpy.data.worlds,
        bpy.data.scenes,
        bpy.data.lights,
        bpy.data.cameras,
        bpy.data.shape_keys,
        bpy.data.curves,
    )
    for coll in collections:
        for block in coll:
            # embedded node trees (materials, worlds, lights) carry their own drivers
            for owner in (block, getattr(block, "node_tree", None)):
                anim = getattr(owner, "animation_data", None)
                if anim is None:
                    continue
                for fcurve in anim.drivers:
                    drv = fcurve.driver
                    if drv.type == "SCRIPTED" and not drv.is_simple_expression:
                        python_drivers += 1
    autorun_texts = sum(1 for t in bpy.data.texts if t.use_module)

    r = scene.render
    return {
        "scene": scene.name,
        "scenes": [s.name for s in bpy.data.scenes],
        "engine": r.engine,
        "samples": getattr(scene.cycles, "samples", None),
        "resolution": [r.resolution_x, r.resolution_y],
        "resolution_percentage": r.resolution_percentage,
        "frame_range": [scene.frame_start, scene.frame_end],
        "fps": r.fps / r.fps_base,
        "film_transparent": r.film_transparent,
        "denoise": bool(getattr(scene.cycles, "use_denoising", False)),
        "missing_assets": missing,
        "python_drivers": python_drivers,
        "autorun_texts": autorun_texts,
    }


def setup_device(scene, device):
    if device != "GPU":
        scene.cycles.device = "CPU"
        return {"device": "CPU", "compute_type": "NONE", "devices": []}
    prefs = bpy.context.preferences.addons["cycles"].preferences
    for kind in GPU_TYPES:
        try:
            prefs.compute_device_type = kind
        except TypeError:
            continue
        prefs.refresh_devices()
        gpus = [d for d in prefs.devices if d.type == kind]
        if gpus:
            for d in prefs.devices:
                d.use = d.type == kind
            scene.cycles.device = "GPU"
            return {"device": "GPU", "compute_type": kind, "devices": [d.name for d in gpus]}
    fail("no_gpu", "GPU requested but Cycles found no usable GPU; not falling back to CPU")


def configure(scene, cfg):
    if scene.render.engine != "CYCLES":
        emit("warning", code="engine_changed", message=f"engine {scene.render.engine} changed to CYCLES")
        scene.render.engine = "CYCLES"
    if cfg.get("samples"):
        scene.cycles.samples = int(cfg["samples"])
    if cfg.get("resolution"):
        scene.render.resolution_x, scene.render.resolution_y = (int(v) for v in cfg["resolution"])
    if cfg.get("resolution_percentage"):
        scene.render.resolution_percentage = int(cfg["resolution_percentage"])
    denoiser = cfg.get("denoiser", "scene")
    if denoiser == "off":
        scene.cycles.use_denoising = False
    elif denoiser in ("OPENIMAGEDENOISE", "OPTIX"):
        scene.cycles.use_denoising = True
        scene.cycles.denoiser = denoiser
    settings = scene.render.image_settings
    settings.file_format = "PNG"
    settings.color_depth = "8"
    settings.color_mode = "RGBA" if scene.render.film_transparent else "RGB"
    return setup_device(scene, cfg.get("device", "CPU"))


def render_to(scene, frame, path):
    scene.frame_set(frame)
    t1 = time.monotonic()
    bpy.ops.render.render(write_still=False, scene=scene.name)
    t2 = time.monotonic()
    if path:
        bpy.data.images["Render Result"].save_render(filepath=path, scene=scene)
    t3 = time.monotonic()
    return t2 - t1, t3 - t2


def main():
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    if len(argv) != 2 or argv[0] != "--task-file":
        fail("usage", "expected -- --task-file PATH")
    with open(argv[1], encoding="utf-8") as fh:
        spec = json.load(fh)

    version = bpy.app.version
    emit("start", protocol=1, blender_version=bpy.app.version_string, version=list(version))
    runtime_file_version = version[0] * 100 + version[1]
    file_version = spec.get("file_version")
    if file_version and file_version > runtime_file_version and not spec.get("allow_version_mismatch"):
        fail("file_newer_than_runtime", f"file saved by {file_version}, runtime is {runtime_file_version}")

    t = time.monotonic()
    bpy.ops.wm.open_mainfile(filepath=spec["blend"], load_ui=False, use_scripts=False)
    load_s = time.monotonic() - t
    scene = bpy.data.scenes[spec["scene"]] if spec.get("scene") else bpy.context.scene
    info = probe(scene)
    emit("loaded", load_s=round(load_s, 4), probe=info)
    if info["missing_assets"] and not spec.get("allow_missing_assets"):
        fail("missing_assets", "file refers to data that is neither packed nor present")

    tasks = spec.get("tasks", [])
    if not tasks:
        emit("done")
        return
    device = configure(scene, spec.get("config", {}))
    emit("device", **device)

    first = tasks[0]
    render_s, _ = render_to(scene, first["frame"], None)
    emit("warmup_done", frame=first["frame"], render_s=round(render_s, 4))
    for task in tasks:
        render_s, save_s = render_to(scene, task["frame"], task["output"])
        emit(
            "frame_done",
            task_id=task["task_id"],
            frame=task["frame"],
            render_s=round(render_s, 4),
            save_s=round(save_s, 4),
        )
    emit("done")


try:
    main()
except SystemExit:
    raise
except Exception as exc:  # report, then exit non-zero
    fail("runner_exception", f"{type(exc).__name__}: {exc}")
sys.stdout.flush()
os._exit(0)
