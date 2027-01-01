"""Structural rules from DESIGN.md sections 11 and 14."""

import ast
from pathlib import Path

import renderbench
from renderbench.backends.base import BLENDER_SAFE_ARGS

PKG = Path(renderbench.__file__).parent
GPL_DIRS = {"blender_side", "scenes"}


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text("utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module.split(".")[0])
    return names


def test_mit_part_never_imports_bpy():
    for path in PKG.rglob("*.py"):
        rel = path.relative_to(PKG)
        if rel.parts[0] in GPL_DIRS:
            continue
        assert "bpy" not in _imports(path), f"{rel} imports bpy but is MIT-licensed"


def test_gpl_files_carry_spdx_header():
    for d in GPL_DIRS:
        for path in (PKG / d).rglob("*.py"):
            assert "SPDX-License-Identifier: GPL-3.0-or-later" in path.read_text("utf-8").splitlines()[0]


def test_blender_is_always_started_without_autoexec():
    assert "--disable-autoexec" in BLENDER_SAFE_ARGS
    assert "--factory-startup" in BLENDER_SAFE_ARGS
    assert "--enable-autoexec" not in BLENDER_SAFE_ARGS


def test_scene_list_matches_the_generator():
    import ast

    from renderbench.execute import scene_script_path
    from renderbench.scenes import SCENES

    tree = ast.parse(scene_script_path("ceramic_mug").read_text(encoding="utf-8"))
    generator = next(
        n.value
        for n in tree.body
        if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "SCENES"
    )
    assert sorted(k.value for k in generator.keys) == sorted(SCENES)


def test_committed_scene_manifests_match_the_generator():
    """docs/scenes holds the manifests built by CI with real Blender; rebuild them when build.py changes."""
    import hashlib
    import json

    from renderbench.execute import scene_script_path
    from renderbench.scenes import SCENES

    script = hashlib.sha256(scene_script_path("ceramic_mug").read_bytes()).hexdigest()
    docs = PKG.parents[1] / "docs" / "scenes"
    for name in SCENES:
        doc = json.loads((docs / f"{name}.scene.json").read_text(encoding="utf-8"))
        assert doc["script_sha256"] == script, f"{name}: rebuild the manifests (CI artifact scene-manifests)"
        assert doc["blender_version"] == "5.3.1" and doc["frame_end"] == 450
