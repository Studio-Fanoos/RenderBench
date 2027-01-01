"""End to end with a real Blender. Runs in CI (Linux) only, never on the development Mac.

Set RENDERBENCH_BLENDER to the Blender executable to run these tests.
"""

import json
import os
import subprocess
from pathlib import Path

import pytest

from renderbench.blendfile import read_header
from renderbench.cli import main

BLENDER = os.environ.get("RENDERBENCH_BLENDER")
pytestmark = [
    pytest.mark.blender,
    pytest.mark.skipif(not BLENDER, reason="needs RENDERBENCH_BLENDER (CI only)"),
]
TINY = ["--resolution", "54x96", "--samples", "4", "--reference-samples", "16", "--device", "cpu"]


@pytest.fixture(scope="module")
def scenes(tmp_path_factory):
    out = tmp_path_factory.mktemp("scenes")
    assert main(["scenes", "build", "all", "--out", str(out)]) == 0
    return out


def _result(runs: Path) -> dict:
    return json.loads(next(runs.iterdir()).joinpath("result.json").read_text(encoding="utf-8"))


def test_scenes_build_with_expected_properties(scenes):
    for name in ("ceramic_mug", "glass_bottle", "cardboard_box"):
        doc = json.loads((scenes / f"{name}.scene.json").read_text(encoding="utf-8"))
        assert doc["blender_version"].startswith("5.3"), doc
        assert doc["objects"] >= 7 and doc["frame_end"] == 450 and doc["fps"] == 30
        assert doc["turntable_deg_at_halfway"] == pytest.approx(180.0, abs=0.01)  # one linear turn
        header = read_header(scenes / f"{name}.blend")
        assert header.compression == "none" and header.blender_version.startswith("5.3")


def test_deep_inspect_reports_a_clean_scene(scenes, capsys):
    capsys.readouterr()
    assert main(["inspect", str(scenes / "glass_bottle.blend"), "--deep"]) == 0
    probe = json.loads(capsys.readouterr().out)
    assert probe["missing_assets"] == [] and probe["python_drivers"] == 0 and probe["autorun_texts"] == 0
    assert probe["resolution"] == [1080, 1920] and probe["engine"] == "CYCLES"


def test_tiny_cpu_bench_on_a_builtin_scene(tmp_path):
    runs = tmp_path / "runs"
    code = main(
        ["bench", "--scene", "ceramic_mug", "--frames", "1,226", "--repeat", "2", "--out", str(runs), *TINY]
    )
    result = _result(runs)
    assert code == 0, result["warnings"]
    assert result["checks"]["blender_version_runtime"].startswith("5.3")
    assert all(t["output"]["checks"]["size_matches"] for t in result["tasks"])
    quality = result["quality"][0]
    assert quality["frames"] == 2 and 0 < quality["ssim"]["min"] <= 1
    assert "repeat_noise_psnr_db" in quality
    assert all(g["timings_s"]["warmup_render"] is not None for g in result["groups"])


def test_file_code_never_runs_and_missing_texture_is_reported(tmp_path):
    blend, marker = tmp_path / "tricky.blend", tmp_path / "EXECUTED"
    helper = Path(__file__).with_name("make_tricky_blend.py")
    subprocess.run(  # noqa: S603 - test helper with a fixed argument list
        [BLENDER, "--background", "--factory-startup", "--disable-autoexec", "--python", str(helper), "--",
         str(blend), str(marker)],
        check=True, capture_output=True, timeout=300,
    )  # fmt: skip
    marker.unlink(missing_ok=True)  # creating the driver may have evaluated it once
    runs = tmp_path / "runs"
    code = main(["bench", str(blend), "--frames", "1", "--out", str(runs), *TINY])
    result = _result(runs)
    assert code == 4  # missing assets fail the run unless allowed
    assert not marker.exists(), "code from the .blend was executed"
    assert result["checks"]["python_drivers"] == 1 and result["checks"]["autorun_texts"] == 1
    joined = " ".join(result["warnings"])
    assert "scripts_disabled" in joined and "missing_texture.png" in joined and "Pack Resources" in joined
    assert "/nonexistent" not in joined  # basenames only
    runs2 = tmp_path / "runs2"
    assert (
        main(["bench", str(blend), "--frames", "1", "--allow-missing-assets", "--out", str(runs2), *TINY])
        == 0
    )
    assert not marker.exists()
