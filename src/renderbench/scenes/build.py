# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2027 Studio Fanoos
"""Generate a built-in product scene inside Blender (DESIGN.md section 12).

Run by RenderBench as
    blender --background --factory-startup --disable-autoexec --python build.py -- --scene NAME --out FILE

Each scene is an original, light product shot: procedural materials only (no image textures,
no fonts, no external files), a 15-second turntable at 30 fps (450 frames), 1080x1920, Cycles
with 48 samples and a fixed seed. The generated .blend files are CC0.
"""

import json
import math
import sys

import bmesh
import bpy

SEED = 7
FRAMES = 450
FPS = 30
TARGET_Z = 0.45


def emit(event, **data):
    print("RB_EVENT " + json.dumps({"event": event, **data}), flush=True)


# ---------------------------------------------------------------- geometry helpers


def link(name, mesh, material=None, parent=None, location=(0.0, 0.0, 0.0)):
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    obj.location = location
    if material is not None:
        mesh.materials.append(material)
    if parent is not None:
        obj.parent = parent
    return obj


def lathe(name, profile, steps=96):
    """A solid of revolution around Z from (radius, height) points."""
    bm = bmesh.new()
    verts = [bm.verts.new((r, 0.0, z)) for r, z in profile]
    edges = [bm.edges.new((verts[i], verts[i + 1])) for i in range(len(verts) - 1)]
    bmesh.ops.spin(
        bm,
        geom=verts + edges,
        cent=(0.0, 0.0, 0.0),
        axis=(0.0, 0.0, 1.0),
        angle=2 * math.pi,
        steps=steps,
        use_merge=True,
        use_duplicate=False,
    )
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-6)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    for poly in mesh.polygons:
        poly.use_smooth = True
    return mesh


def tube_arc(name, center, major, minor, start, end, segments=40, ring=20):
    """Part of a torus in the XZ plane (a mug handle); open ends are sunk into the wall."""
    bm = bmesh.new()
    rows = []
    for i in range(segments + 1):
        u = start + (end - start) * i / segments
        cx, cz = center[0] + major * math.cos(u), center[2] + major * math.sin(u)
        row = []
        for j in range(ring):
            v = 2 * math.pi * j / ring
            off = minor * math.cos(v)
            row.append(bm.verts.new((cx + off * math.cos(u), minor * math.sin(v), cz + off * math.sin(u))))
        rows.append(row)
    for i in range(segments):
        for j in range(ring):
            a, b = rows[i][j], rows[i][(j + 1) % ring]
            c, d = rows[i + 1][(j + 1) % ring], rows[i + 1][j]
            bm.faces.new((a, b, c, d))
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    for poly in mesh.polygons:
        poly.use_smooth = True
    return mesh


def box(name, size, bevel=0.0):
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.scale(bm, vec=size, verts=bm.verts)
    bmesh.ops.translate(bm, vec=(0.0, 0.0, size[2] / 2), verts=bm.verts)
    if bevel:
        bmesh.ops.bevel(bm, geom=list(bm.edges), offset=bevel, segments=3, affect="EDGES", profile=0.5)
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    return mesh


def plane(name, half):
    bm = bmesh.new()
    vs = [bm.verts.new((x * half, y * half, 0.0)) for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
    bm.faces.new(vs)
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    return mesh


# ---------------------------------------------------------------- materials


def material(name, **inputs):
    mat = bpy.data.materials.new(name)
    if mat.node_tree is None:  # Blender versions where use_nodes still defaults to off
        mat.use_nodes = True
    bsdf = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    for key, value in inputs.items():
        bsdf.inputs[key].default_value = value
    return mat


def cardboard(name):
    """Procedural corrugated-cardboard look: wave bands plus fine noise, with bump."""
    mat = material(name, **{"Roughness": 0.85})
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    coord = nt.nodes.new("ShaderNodeTexCoord")
    noise = nt.nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 60.0
    noise.inputs["Detail"].default_value = 8.0
    wave = nt.nodes.new("ShaderNodeTexWave")
    wave.inputs["Scale"].default_value = 6.0
    wave.inputs["Distortion"].default_value = 1.5
    mix = nt.nodes.new("ShaderNodeMath")
    mix.operation = "MULTIPLY_ADD"
    mix.inputs[1].default_value = 0.35
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].color = (0.32, 0.19, 0.09, 1.0)
    ramp.color_ramp.elements[1].color = (0.62, 0.43, 0.24, 1.0)
    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.15
    nt.links.new(coord.outputs["Object"], noise.inputs["Vector"])
    nt.links.new(coord.outputs["Object"], wave.inputs["Vector"])
    nt.links.new(wave.outputs["Fac"], mix.inputs[0])
    nt.links.new(noise.outputs["Fac"], mix.inputs[2])
    nt.links.new(mix.outputs[0], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    nt.links.new(noise.outputs["Fac"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


# ---------------------------------------------------------------- stage: floor, lights, camera, turntable


def stage(scene):
    world = bpy.data.worlds.new("World")
    scene.world = world
    if world.node_tree is None:
        world.use_nodes = True
    bg = next(n for n in world.node_tree.nodes if n.type == "BACKGROUND")
    bg.inputs["Color"].default_value = (0.045, 0.047, 0.055, 1.0)
    bg.inputs["Strength"].default_value = 1.0

    target = bpy.data.objects.new("Target", None)
    scene.collection.objects.link(target)
    target.location = (0.0, 0.0, TARGET_Z)

    link(
        "Floor",
        plane("Floor", 10.0),
        material("Floor", **{"Base Color": (0.78, 0.77, 0.75, 1), "Roughness": 0.55}),
    )

    def light(name, kind, energy, location, size=None):
        data = bpy.data.lights.new(name, type=kind)
        data.energy = energy
        if size is not None:
            data.size = size
        obj = bpy.data.objects.new(name, data)
        scene.collection.objects.link(obj)
        obj.location = location
        track = obj.constraints.new("TRACK_TO")
        track.target, track.track_axis, track.up_axis = target, "TRACK_NEGATIVE_Z", "UP_Y"
        return obj

    light("Key", "AREA", 350.0, (-2.2, -2.4, 2.6), size=2.0)
    light("Fill", "AREA", 90.0, (2.6, -1.6, 1.4), size=3.0)
    light("Rim", "AREA", 220.0, (0.4, 2.8, 2.2), size=1.2)

    cam_data = bpy.data.cameras.new("Camera")
    cam_data.lens = 50.0
    cam = bpy.data.objects.new("Camera", cam_data)
    scene.collection.objects.link(cam)
    cam.location = (0.0, -4.6, 1.35)
    track = cam.constraints.new("TRACK_TO")
    track.target, track.track_axis, track.up_axis = target, "TRACK_NEGATIVE_Z", "UP_Y"
    scene.camera = cam

    turntable = bpy.data.objects.new("Turntable", None)
    scene.collection.objects.link(turntable)
    return turntable


def animate_turntable(turntable):
    """One full turn over 450 frames, linear, so frame 451 equals frame 1 (a seamless loop)."""
    bpy.context.preferences.edit.keyframe_new_interpolation_type = "LINEAR"
    turntable.rotation_euler = (0.0, 0.0, 0.0)
    turntable.keyframe_insert(data_path="rotation_euler", index=2, frame=1)
    turntable.rotation_euler = (0.0, 0.0, 2 * math.pi)
    turntable.keyframe_insert(data_path="rotation_euler", index=2, frame=FRAMES + 1)
    action = turntable.animation_data.action
    curves = getattr(action, "fcurves", None)
    if curves is None:  # layered actions (Blender 4.4+): curves live in channel bags
        curves = [
            fc
            for layer in action.layers
            for strip in layer.strips
            for bag in strip.channelbags
            for fc in bag.fcurves
        ]
    for fc in curves:
        for key in fc.keyframe_points:
            key.interpolation = "LINEAR"


# ---------------------------------------------------------------- the scenes


def ceramic_mug(turntable):
    glaze = material(
        "Glaze",
        **{
            "Base Color": (0.72, 0.24, 0.16, 1),
            "Roughness": 0.12,
            "Coat Weight": 0.6,
            "Coat Roughness": 0.05,
        },
    )
    profile = [(0.0, 0.0), (0.40, 0.0), (0.44, 0.02), (0.45, 0.06), (0.45, 0.93), (0.44, 0.96), (0.42, 0.97),
               (0.40, 0.96), (0.395, 0.93), (0.395, 0.12), (0.37, 0.09), (0.0, 0.09)]  # fmt: skip
    link("Mug", lathe("Mug", profile), glaze, turntable)
    handle = tube_arc("Handle", (0.43, 0.0, 0.50), 0.22, 0.045, -math.pi / 2, math.pi / 2)
    link("Handle", handle, glaze, turntable)


def glass_bottle(turntable):
    glass = material(
        "Glass",
        **{"Base Color": (0.86, 0.95, 0.88, 1), "Roughness": 0.02, "IOR": 1.45, "Transmission Weight": 1.0},
    )
    liquid = material(
        "Liquid",
        **{"Base Color": (0.85, 0.45, 0.12, 1), "Roughness": 0.0, "IOR": 1.33, "Transmission Weight": 1.0},
    )
    metal = material("Cap", **{"Base Color": (0.8, 0.8, 0.82, 1), "Metallic": 1.0, "Roughness": 0.25})
    outer = [(0.0, 0.0), (0.24, 0.0), (0.26, 0.02), (0.26, 0.62), (0.22, 0.72), (0.10, 0.82), (0.085, 0.86),
             (0.085, 1.02)]  # fmt: skip
    inner = [
        (0.075, 1.02),
        (0.075, 0.86),
        (0.09, 0.82),
        (0.21, 0.72),
        (0.25, 0.62),
        (0.25, 0.03),
        (0.0, 0.03),
    ]
    link("Bottle", lathe("Bottle", outer + inner), glass, turntable)
    fill = [(0.0, 0.032), (0.248, 0.032), (0.248, 0.55), (0.0, 0.55)]
    link("Liquid", lathe("Liquid", fill), liquid, turntable)
    cap = [(0.0, 0.99), (0.095, 0.99), (0.095, 1.08), (0.09, 1.09), (0.0, 1.09)]
    link("Cap", lathe("Cap", cap), metal, turntable)


def cardboard_box(turntable):
    shell = box("Box", (0.9, 0.6, 0.55), bevel=0.008)
    obj = link("Box", shell, cardboard("Cardboard"), turntable)
    obj.rotation_euler = (0.0, 0.0, math.radians(8))
    tape = material("Tape", **{"Base Color": (0.70, 0.55, 0.33, 1), "Roughness": 0.3, "Coat Weight": 0.4})
    strip = link("Tape", box("Tape", (0.92, 0.12, 0.004)), tape, obj)
    strip.location = (0.0, 0.0, 0.549)


SCENES = {"ceramic_mug": ceramic_mug, "glass_bottle": glass_bottle, "cardboard_box": cardboard_box}


def configure(scene):
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 48
    scene.cycles.seed = SEED
    scene.cycles.use_animated_seed = False
    scene.cycles.use_denoising = True
    scene.cycles.denoiser = "OPENIMAGEDENOISE"
    scene.render.resolution_x, scene.render.resolution_y = 1080, 1920
    scene.render.resolution_percentage = 100
    scene.render.fps = FPS
    scene.frame_start, scene.frame_end = 1, FRAMES
    scene.render.film_transparent = False
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.image_settings.color_depth = "8"


def main():
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    name = argv[argv.index("--scene") + 1]
    out = argv[argv.index("--out") + 1]
    if name not in SCENES:
        emit("error", code="unknown_scene", message=name)
        sys.exit(2)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    turntable = stage(scene)
    SCENES[name](turntable)
    animate_turntable(turntable)
    configure(scene)
    scene.frame_set(1 + FRAMES // 2)
    halfway = math.degrees(turntable.rotation_euler[2])
    scene.frame_set(1)
    bpy.ops.wm.save_as_mainfile(filepath=out, compress=False)
    emit(
        "scene_built",
        scene=name,
        blender_version=bpy.app.version_string,
        seed=SEED,
        objects=len(scene.objects),
        materials=len(bpy.data.materials),
        frame_start=scene.frame_start,
        frame_end=scene.frame_end,
        fps=FPS,
        turntable_deg_at_halfway=round(halfway, 3),
        render={
            "engine": "CYCLES",
            "samples": 48,
            "resolution": [1080, 1920],
            "denoiser": "OPENIMAGEDENOISE",
        },
    )


main()
