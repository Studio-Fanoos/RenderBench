"""End to end: CLI -> plan -> local backend -> fake Blender -> result files."""

import json
import sys
import time
import uuid
from pathlib import Path

import jsonschema
import pytest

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
    result = json.loads((run_dir / "result.json").read_text(encoding="utf-8"))
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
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
    # margins are wide because sleep jitter on shared CI runners reaches ~0.2 s
    blend = make_blend(render_s=0.02, warmup_extra_s=0.8)
    code, _, _, result = _run(tmp_path, fake_blender, blend)
    assert code == 0
    group = result["groups"][0]
    assert group["timings_s"]["first_frame_excess"] >= 0.4
    renders = [t["timings_s"]["render"] for t in result["tasks"]]
    assert max(renders) < 0.4  # per-frame times do not include the excess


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
            text = f.read_text(encoding="utf-8")
            assert "X1X1X1" not in text
            assert home not in text
            assert str(tmp_path) not in text
    log = next((run_dir / "logs").iterdir()).read_text(encoding="utf-8")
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


def test_reports_estimate_compare_and_reconcile(tmp_path, fake_blender, make_blend, capsys):
    blend = make_blend(render_s=0.01)
    code, run_dir, _, result = _run(
        tmp_path,
        fake_blender,
        blend,
        "--samples",
        "16",
        "--reference-samples",
        "256",
        "--frames-per-container",
        "1",
    )
    assert code == 0
    for name in ("report.html", "report.md", "results.csv"):
        assert (run_dir / name).is_file()
    assert "data:image/png;base64," in (run_dir / "report.html").read_text(encoding="utf-8")  # heat map

    est = tmp_path / "estimate.json"
    assert main(["estimate", str(run_dir), "--frames", "1-450", "--parallel", "10", "-o", str(est)]) == 0
    doc = json.loads(est.read_text(encoding="utf-8"))
    jsonschema.validate(doc, json_schema("estimate"))
    assert doc["method"]["n_frames"] == 3 and doc["method"]["n_overhead"] == 3
    assert doc["job"]["frames_per_container"] == 45 and doc["cost_usd"] is None

    ref = next(
        c["config_id"]
        for c in json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))["plan"]["configs"]
        if c["role"] == "reference"
    )
    capsys.readouterr()
    assert main(["compare", str(run_dir), str(run_dir), "--reference", f"{run_dir}:{ref}"]) == 0
    table = capsys.readouterr().out
    rows = [line for line in table.splitlines() if line.startswith(f"| {result['run_id']} |")]
    assert len(rows) == 4 and "| inf |" in table  # two runs x two configs; reference vs itself

    assert main(["report", str(run_dir), "--format", "md"]) == 0
    assert "# RenderBench run" in capsys.readouterr().out
    assert main(["reconcile", str(run_dir)]) == 0
    assert "no billing data" in capsys.readouterr().out


def test_estimate_needs_config_when_ambiguous(tmp_path, fake_blender, make_blend, capsys):
    code, run_dir, _, _ = _run(tmp_path, fake_blender, make_blend(render_s=0.01), "--samples", "16,32")
    assert code == 0
    assert main(["estimate", str(run_dir), "--frames", "1-450"]) == 1
    assert "pass --config" in capsys.readouterr().err


def test_doctor_local(fake_blender, capsys, monkeypatch):
    monkeypatch.setenv("HOME", "/home/someone")
    assert main(["doctor", "--blender", str(fake_blender)]) == 0
    out = capsys.readouterr().out
    assert "Blender: found" in out and "tariff table modal-" in out
    assert main(["doctor", "--blender", "/nonexistent/blender"]) == 1


def test_doctor_modal_never_shows_credentials(capsys, monkeypatch, tmp_path):
    monkeypatch.setenv("MODAL_TOKEN_ID", "ak-planted-id")
    monkeypatch.setenv("MODAL_TOKEN_SECRET", "as-planted-secret")
    main(["doctor", "--backend", "modal"])
    out = capsys.readouterr().out
    assert "planted" not in out and "Modal credentials: token environment variables present" in out


def test_builtin_scene_build_and_bench(tmp_path, fake_blender, capsys):
    out = tmp_path / "scenes"
    assert main(["scenes", "build", "all", "--out", str(out), "--blender", str(fake_blender)]) == 0
    doc = json.loads((out / "glass_bottle.scene.json").read_text(encoding="utf-8"))
    assert doc["scene"] == "glass_bottle" and doc["license"] == "CC0-1.0" and doc["fps"] == 30
    assert doc["turntable_deg_at_halfway"] == 180.0
    assert (out / "glass_bottle.blend").read_bytes().startswith(b"BLENDER")
    runs = tmp_path / "runs"
    code = main(
        ["bench", "--scene", "cardboard_box", "--blender", str(fake_blender), "--out", str(runs), *SMALL]
    )
    assert code == 0
    result = json.loads(next(runs.iterdir()).joinpath("result.json").read_text(encoding="utf-8"))
    assert all(g["timings_s"]["scene_build"] is not None for g in result["groups"])


def test_modal_scene_build_offline(tmp_path, fake_blender, monkeypatch):
    from renderbench.backends import modal_backend
    from tests.fakes.fake_modal import FakeGateway

    FakeGateway.configure([str(fake_blender)])
    monkeypatch.setattr(modal_backend, "GATEWAY", FakeGateway)
    out = tmp_path / "scenes"
    FakeGateway.last = None
    base = ["scenes", "build", "ceramic_mug", "--backend", "modal", "--out", str(out)]
    assert main(base) == 2 and FakeGateway.last is None  # paid backend without --paid and --budget
    assert main([*base, "--paid", "--budget", "0.01", "--yes"]) == 2 and FakeGateway.last is None
    assert main([*base, "--paid", "--budget", "0.10", "--yes"]) == 0
    assert FakeGateway.last.scene_build and FakeGateway.last.exited
    assert (out / "ceramic_mug.scene.json").is_file()


def test_scene_build_worst_case_covers_every_billable_second():
    from decimal import Decimal

    from renderbench.backends import modal_backend as mb
    from renderbench.pricing import load_bundled

    table = load_bundled("modal-2027-01-01")
    rate = table.per_second(None, Decimal("4"), Decimal("8"))
    seconds = mb.STARTUP_TIMEOUT_S + mb.scene_build_timeout_s() + 10 + mb.SCALEDOWN_S
    assert mb.scene_build_worst_case(3, table) >= 3 * rate * Decimal(str(seconds)) + Decimal("0.02")


@pytest.mark.skipif(
    not sys.platform.startswith("linux"), reason="reads /proc (Linux, as in Modal containers)"
)
def test_memory_guard_stops_the_process_before_the_container_limit(tmp_path):
    from renderbench.execute import parse_events, run_process

    hog = [sys.executable, "-c", "import time; b = b'x' * (300 * 2**20); time.sleep(60)"]
    t = time.monotonic()
    code, timed_out, lines, _ = run_process(hog, tmp_path, 30, memory_limit_mib=100)
    assert time.monotonic() - t < 20 and not timed_out and code != 0
    errors = [e for e in parse_events(lines) if e.get("event") == "error"]
    assert errors and errors[0]["code"] == "memory_limit"
