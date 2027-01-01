# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2027 Studio Fanoos
"""Test helper run inside Blender: a .blend that tries to run code and misses a texture.

    blender -b --factory-startup --disable-autoexec --python make_tricky_blend.py -- OUT MARKER

If RenderBench ever executes the driver or the text block, MARKER appears on disk.
"""

import sys

import bpy

out, marker = sys.argv[sys.argv.index("--") + 1 :][:2]
scene = bpy.context.scene
cube = bpy.data.objects["Cube"]
fcurve = cube.driver_add("location", 0)
fcurve.driver.type = "SCRIPTED"
fcurve.driver.expression = f"(open({marker!r}, 'w').write('driver') and 0) or 0"
text = bpy.data.texts.new("autorun.py")
text.write(f"open({marker!r}, 'w').write('text block')\n")
text.use_module = True
img = bpy.data.images.new("tex", 4, 4)
img.source = "FILE"
img.filepath = "/nonexistent/renderbench/missing_texture.png"
mat = bpy.data.materials.new("M")
if mat.node_tree is None:
    mat.use_nodes = True
node = mat.node_tree.nodes.new("ShaderNodeTexImage")
node.image = img
cube.data.materials.append(mat)
scene.render.engine = "CYCLES"
bpy.ops.wm.save_as_mainfile(filepath=out, compress=False)
