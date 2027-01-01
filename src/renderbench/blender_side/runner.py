# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2027 Studio Fanoos
"""Runner executed inside Blender for every container group (phase 2).

Contract (DESIGN.md section 7.1): Blender is started with --background --factory-startup
--disable-autoexec --python runner.py -- --task-file tasks.json. The runner opens the work
copy with bpy.ops.wm.open_mainfile(load_ui=False, use_scripts=False), applies overrides,
renders the frames, writes PNGs and prints one "RB_EVENT {json}" line per event.
It never saves the .blend and never runs scripts from it.
"""
