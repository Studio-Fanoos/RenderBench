"""End to end: CLI -> plan -> local backend -> fake Blender -> result files."""

import json
import uuid
from pathlib import Path

import jsonschema

from renderbench.cli import main
from renderbench.models import json_schema

SMALL = ["--resolution", "64x36", "--frames", "1-40", "--sample-frames", "3", "--seed", "1"]


def _run(tmp_path, fake_blender, blend, *extra):
    out = tmp_path / f"runs-{uuid.uuid4().hex[:6]}"
    code = main(
        [
            "bench",
            str(blend),
            "--backend",
            "local",
            "--blender",
            str(fake_blender),
            "--out",
            str(out),
            *SMALL,
            *extra,
        ]
    )
    run_dirs = list(out.iterdir()) if out.exists() else []
    if not run_dirs:
        return code, None, None, None
    run_dir = run_dirs[0]
    result = json.loads((run_dir / "result.json").read_text())
    manifest = json.loads((run_dir / "manifest.json").read_text())
    return code, run_dir, manifest, result


def test_normal_run_produces_valid_documents(tmp_path, fake_blender, make_blend):
    blend = make_blend(render_s=0.01)
    original = blend.read_bytes()
    code, run_dir, manifest, result = _run(
        tmp_path, fake_blender, blend, "--samples", "16,64", "--reference-samples", "1024", "--repeat", "2"
    )
    assert code == 0, result["warnings"]
    jsonschema.validate(manifest, json_schema("manifest"))
    jsonschema.validate(result, json_schema("result"))
    assert result["status"] == "completed"
    assert blend.read_bytes() == original and result["checks"]["source_unchanged"]
    assert len(result["tasks"]) == 3 * 2 * 2 + 3  # two candidates x 2 repeats + reference once
    assert all((run_dir / t["output"]["file"]).is_file() for t in result["tasks"])
    assert result["checks"]["blender_version_runtime"] == "5.3.1"
    assert manifest["input"]["filename"] == "product.blend"


def test_first_frame_excess_is_container_overhead(tmp_path, fake_blender, make_blend):
    blend = make_blend(render_s=0.02, warmup_extra_s=0.15)
    code, _, _, result = _run(tmp_path, fake_blender, blend)
    assert code == 0
    group = result["groups"][0]
    assert group["timings_s"]["first_frame_excess"] >= 0.1
    renders = [t["timings_s"]["render"] for t in result["tasks"]]
    assert max(renders) < 0.1  # per-frame times do not include the excess


def test_quality_against_reference(tmp_path, fake_blender, make_blend):
    blend = make_blend()
    code, _, _, result = _run(
        tmp_path, fake_blender, blend, "--samples", "4,256", "--reference-samples", "4096", "--repeat", "2"
    )
    assert code == 0
    q = {e["config_id"]: e for e in result["quality"]}
    low, high = sorted(q.values(), key=lambda e: e["psnr_db"]["mean"])
    assert high["psnr_db"]["mean"] > low["psnr_db"]["mean"]
    assert high["ssim"]["mean"] > low["ssim"]["mean"]
    assert low["good_enough"] is False
    assert high["bitwise_identical_repeats"] is True and high["repeat_noise_psnr_db"] == "inf"


def test_crash_is_reported_and_other_output_kept(tmp_path, fake_blender, make_blend):
    code, _, _, result = _run(tmp_path, fake_blender, make_blend(crash_at=1))
    assert code == 4
    assert result["groups"][0]["error"] == "exit_code_11"
    statuses = [t["status"] for t in result["tasks"]]
    assert statuses[0] == "ok" and "failed" in statuses


def test_hang_is_killed_by_timeout(tmp_path, fake_blender, make_blend, monkeypatch):
    monkeypatch.setattr("renderbench.bench.STARTUP_ALLOWANCE_S", 1.0)
    code, _, _, result = _run(tmp_path, fake_blender, make_blend(hang_at=0), "--timeout", "0.5")
    assert code == 4
    assert result["groups"][0]["error"] == "timeout"


def test_empty_and_wrong_size_output_fail_checks(tmp_path, fake_blender, make_blend):
    code, _, _, result = _run(tmp_path, fake_blender, make_blend(empty=True))
    assert code == 4 and "black" in result["tasks"][0]["output"]["checks"]["reason"]
    code, _, _, result = _run(tmp_path, fake_blender, make_blend("b.blend", wrong_size=True))
    assert code == 4 and "size" in result["tasks"][0]["output"]["checks"]["reason"]


def test_missing_assets_refused_with_pack_advice(tmp_path, fake_blender, make_blend):
    code, _, _, result = _run(tmp_path, fake_blender, make_blend(missing=["wood.png"]))
    assert code == 4
    assert result["checks"]["missing_assets"] == ["image: wood.png"]
    assert any("Pack Resources" in w for w in result["warnings"])


def test_newer_file_is_refused_before_opening(tmp_path, fake_blender, make_blend):
    code, _, _, result = _run(tmp_path, fake_blender, make_blend(version=b"0600"))
    assert code == 4
    assert result["checks"]["file_newer_than_runtime"] is True


def test_newer_file_allowed_with_flag(tmp_path, fake_blender, make_blend):
    code, _, _, _ = _run(tmp_path, fake_blender, make_blend(version=b"0600"), "--allow-version-mismatch")
    assert code == 0


def test_python_drivers_give_scripts_disabled_warning(tmp_path, fake_blender, make_blend):
    code, _, _, result = _run(tmp_path, fake_blender, make_blend(python_drivers=2))
    assert code == 0
    assert any(w.startswith("scripts_disabled") and "NOT run" in w for w in result["warnings"])


def test_no_paths_user_or_secrets_in_run_directory(tmp_path, fake_blender, make_blend, monkeypatch):
    monkeypatch.setenv("MODAL_TOKEN_SECRET", "as-" + "X1" * 12)
    code, run_dir, _, _ = _run(tmp_path, fake_blender, make_blend())
    assert code == 0
    home = str(Path.home())
    for f in run_dir.rglob("*"):
        if f.suffix in {".json", ".jsonl", ".log"}:
            text = f.read_text()
            assert "X1X1X1" not in text
            assert home not in text
            assert str(tmp_path) not in text
    log = next((run_dir / "logs").iterdir()).read_text()
    assert "<work>" in log  # the fake prints its absolute work path, which must be replaced


def test_dry_run_renders_nothing(tmp_path, fake_blender, make_blend, capsys):
    code, run_dir, _, _ = _run(tmp_path, fake_blender, make_blend(), "--dry-run")
    assert code == 0 and run_dir is None
    assert "dry run" in capsys.readouterr().out


def test_blender_never_started_without_safe_flags(tmp_path, fake_blender, make_blend, monkeypatch):
    monkeypatch.setattr("renderbench.execute.BLENDER_SAFE_ARGS", ("--background",))
    code, _, _, result = _run(tmp_path, fake_blender, make_blend())
    assert code == 4  # the fake refuses to run without --disable-autoexec
    assert result["groups"][0]["error"] == "exit_code_97"


def test_deep_inspect(tmp_path, fake_blender, make_blend, capsys):
    blend = make_blend(python_drivers=1, missing=["x.png"])
    assert main(["inspect", str(blend), "--deep", "--blender", str(fake_blender)]) == 0
    probe = json.loads(capsys.readouterr().out)
    assert probe["python_drivers"] == 1 and probe["missing_assets"][0]["file"] == "x.png"
