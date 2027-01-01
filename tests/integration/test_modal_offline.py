"""The Modal adapter without Modal: a fake gateway runs groups with the fake Blender locally."""

import datetime as dt
import json
import sys
import uuid
from decimal import Decimal

import jsonschema
import pytest

from renderbench import __version__, bench
from renderbench.backends import modal_backend as mb
from renderbench.budget import BudgetStop, Ledger
from renderbench.cli import main
from renderbench.models import json_schema
from tests.fakes.fake_modal import FakeGateway, FunctionTimeoutError, billing_row, fake_sdk

SMALL = ["--resolution", "64x36", "--frames", "1-40", "--sample-frames", "3", "--seed", "1"]


@pytest.fixture
def fake_gateway(monkeypatch, fake_blender):
    FakeGateway.configure([str(fake_blender)])
    monkeypatch.setattr(mb, "GATEWAY", FakeGateway)
    return FakeGateway


def _bench(tmp_path, blend, *extra):
    out = tmp_path / f"runs-{uuid.uuid4().hex[:6]}"
    code = main(["bench", str(blend), "--backend", "modal", "--gpu", "T4", "--out", str(out), *SMALL, *extra])
    dirs = list(out.iterdir()) if out.exists() else []
    if not dirs:
        return code, None, None, None
    d = dirs[0]
    return (
        code,
        d,
        json.loads((d / "manifest.json").read_text(encoding="utf-8")),
        json.loads((d / "result.json").read_text(encoding="utf-8")),
    )


def test_dry_run_shows_worst_case_and_submits_nothing(tmp_path, fake_gateway, make_blend, capsys):
    code, run_dir, _, _ = _bench(tmp_path, make_blend(render_s=0.01), "--dry-run")
    out = capsys.readouterr().out
    assert code == 0 and run_dir is None and FakeGateway.last is None
    assert "worst case (RenderBench estimate):" in out
    assert "reserves a fixed 0.02 USD" in out and "not the invoice" in out
    assert "product.blend" in out  # the upload list


def test_paid_run_sends_only_plain_data_and_stays_in_budget(tmp_path, fake_gateway, make_blend, capsys):
    blend = make_blend(render_s=0.01)
    code, run_dir, manifest, result = _bench(
        tmp_path, blend, "--samples", "16", "--reference-samples", "64", "--paid", "--budget", "0.50", "--yes"
    )
    assert code == 0, result["warnings"]
    jsonschema.validate(manifest, json_schema("manifest"))
    jsonschema.validate(result, json_schema("result"))
    gw = FakeGateway.last
    assert gw.entered and gw.exited  # the ephemeral app was started and stopped
    assert len(gw.calls) == 2 and all(p["input"] == {"bytes": blend.read_bytes()} for _, _, p in gw.calls)
    assert manifest["uploads"] == [
        {"name": "product.blend", "size_bytes": blend.stat().st_size, "sha256": manifest["input"]["sha256"]}
    ]
    assert manifest["backend"]["image"]["sha256"] == mb.PINNED_BLENDER["5.3.1"][1]
    assert result["cost_total"]["kind"] == "estimated"
    assert Decimal(result["cost_total"]["amount_usd"]) < Decimal("0.50")
    assert all(g["cold"] for g in result["groups"])
    # the function timeout leaves room for Blender start, the warm-up and the tasks
    timeout = gw.calls[0][1]
    assert timeout >= bench.group_timeout(3, manifest["limits"]["task_timeout_s"])
    assert "estimated spend incl. image build allowance" in capsys.readouterr().out


def test_budget_too_small_is_refused_before_anything_starts(tmp_path, fake_gateway, make_blend, capsys):
    code, run_dir, _, _ = _bench(tmp_path, make_blend(), "--paid", "--budget", "0.05", "--yes")
    assert code == 2 and run_dir is None and FakeGateway.last is None
    assert "minimum task timeout" in capsys.readouterr().err


def test_budget_lowers_the_task_timeout(tmp_path, fake_gateway, make_blend, capsys):
    code, _, manifest, _ = _bench(tmp_path, make_blend(render_s=0.01), "--paid", "--budget", "0.15", "--yes")
    assert code == 0
    assert 30 <= manifest["limits"]["task_timeout_s"] < 600
    assert "task timeout lowered" in capsys.readouterr().out


def test_paid_run_without_terminal_needs_yes(tmp_path, fake_gateway, make_blend, capsys, monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    code, _, _, _ = _bench(tmp_path, make_blend(), "--paid", "--budget", "0.50")
    assert code == 2 and "--yes" in capsys.readouterr().err


def test_modal_errors_become_group_errors(tmp_path, fake_gateway, make_blend):
    FakeGateway.fail = {16: FunctionTimeoutError("took too long"), 32: RuntimeError("boom")}
    code, _, _, result = _bench(
        tmp_path, make_blend(), "--samples", "16,32,48", "--paid", "--budget", "0.50", "--yes"
    )
    errors = sorted(g["error"] for g in result["groups"] if g["error"])
    assert code == 4 and errors == ["modal_RuntimeError", "timeout"]
    assert result["status"] == "partial"


def test_ledger_stop_gives_exit_3(tmp_path, fake_blender, make_blend, monkeypatch):
    FakeGateway.configure([str(fake_blender)])
    from renderbench.plan import build_plan

    plan = build_plan(
        frames="1-3",
        sample_frames=None,
        seed=0,
        preset=None,
        samples="16,32",
        resolution="64x36",
        resolution_percentage=None,
        device="GPU",
        gpus=["T4"],
        repeat=1,
        reference_samples=None,
        frames_per_container=None,
    )
    blend = make_blend(render_s=0.01)
    payloads = [
        (
            i,
            {
                "input": {"path": str(blend)},
                "timeout_s": 30,
                "spec": {
                    "file_version": 503,
                    "config": plan.group_config(i).to_dict(),
                    "tasks": [{"task_id": t, "frame": plan.tasks[t].frame} for t in tasks],
                },
            },
        )
        for i, tasks in enumerate(plan.groups)
    ]
    # room for the first group only
    ledger = Ledger(
        Decimal("0.10"),
        {0: Decimal("0.05"), 1: Decimal("0.05")},
        lambda i, rt: Decimal("0.04"),
        allowance=Decimal("0.02"),
    )
    backend = mb.ModalBackend(FakeGateway("r", "5.3.1", {"T4": 60}, 1), parallel=1)
    manifest = bench.build_manifest(
        "r",
        plan,
        {"filename": "product.blend"},
        {"name": "modal"},
        {"paid": True, "budget_usd": "0.10"},
        None,
        [],
    )
    result, code = bench.run(plan, manifest, backend, payloads, tmp_path / "run", blend, guard=ledger)
    assert code == 3 and result["stop_reason"] == "budget" and result["status"] == "stopped"
    assert [t["status"] for t in result["tasks"]].count("not_run") == 3
    assert FakeGateway.last.exited


def test_gateway_maps_the_run_onto_restricted_functions(monkeypatch):
    sdk = fake_sdk()
    monkeypatch.setitem(sys.modules, "modal", sdk)
    monkeypatch.delenv("MODAL_ALLOW_PICKLE", raising=False)
    gw = mb.ModalGateway("2027-01-01T000000Z-abcd", "5.3.1", {"L4": 431.2, "T4": 300.0}, 3, scene_build=True)
    with gw:
        import os

        assert os.environ["MODAL_ALLOW_PICKLE"] == "0"
    rec = sdk.record
    assert rec["apps"] == [
        {
            "name": "renderbench-2027-01-01T000000Z-abcd",
            "include_source": False,
            "tags": {"renderbench_run": "2027-01-01T000000Z-abcd", "renderbench_version": __version__},
        }
    ]
    assert rec["runs"] == ["renderbench-2027-01-01T000000Z-abcd", "stopped"]
    fns = {f["name"]: f for f in rec["functions"]}
    assert set(fns) == {"render_l4", "render_t4", "build_scene"}
    for f in fns.values():
        assert f["restrict_modal_access"] and f["block_network"] and f["single_use_containers"]
        assert f["allow_pickle"] is False and f["serialized"] is True and f["retries"] == 0
        assert not f["generator"]
        assert f["cpu"] == (mb.CPU_CORES, mb.CPU_CORES) and f["memory"] == (mb.MEMORY_MIB, mb.MEMORY_MIB)
        assert f["scaledown_window"] == 2 and f["startup_timeout"] == 120 and f["max_containers"] == 3
    assert fns["render_l4"]["gpu"] == "L4" and fns["render_l4"]["timeout"] == 432
    assert fns["build_scene"].get("gpu") is None
    assert "MEMORY_GUARD_MIB" in fns["render_t4"]["code_names"] and mb.MEMORY_GUARD_MIB < mb.MEMORY_MIB
    steps = " ".join(str(s) for s in rec["image_steps"])
    assert "sha256sum -c" in steps and mb.PINNED_BLENDER["5.3.1"][1] in steps
    assert (
        "add_local_python_source" in steps
        and f"('debian_slim', '{sys.version_info.major}.{sys.version_info.minor}')" in steps
    )


def test_billed_cost_from_tagged_rows(monkeypatch):
    monkeypatch.setattr(mb, "GATEWAY", FakeGateway)
    hour = dt.datetime(2027, 1, 1, 10, tzinfo=dt.UTC)
    FakeGateway.rows = [billing_row("run-a", hour, "0.0123"), billing_row("run-b", hour, "9.99")]
    manifest = {"run_id": "run-a", "created_at": "2027-01-01T10:45:00Z"}
    result = {"finished_at": "2027-01-01T10:50:00Z"}
    early = mb.billed_cost(manifest, result, now=dt.datetime(2027, 1, 1, 10, 55, tzinfo=dt.UTC))
    assert early[0] is None and "after 2027-01-01 11:00 UTC" in early[1]
    FakeGateway.rows[0]["by_resource"] = {"T4": "0.0100", "CPU": "0.0023"}
    amount, note, by_resource = mb.billed_cost(
        manifest, result, now=dt.datetime(2027, 1, 1, 11, 5, tzinfo=dt.UTC)
    )
    assert amount == "0.0123" and "before credits" in note
    assert by_resource == {"CPU": "0.0023", "T4": "0.0100"}
    FakeGateway.rows = []
    assert mb.billed_cost(manifest, result, now=dt.datetime(2027, 1, 1, 12, tzinfo=dt.UTC))[0] is None


def test_billing_report_errors_are_reported_not_raised(monkeypatch):
    class NoReports:
        @staticmethod
        def billing_rows(start, end):
            raise PermissionError("billing reports need a Team plan")

    monkeypatch.setattr(mb, "GATEWAY", NoReports)
    amount, note, by_resource = mb.billed_cost(
        {"run_id": "r", "created_at": "2027-01-01T10:00:00Z"}, {}, now=dt.datetime(2027, 1, 2, tzinfo=dt.UTC)
    )
    assert amount is None and "Team plan" in note and by_resource is None


def test_apply_billed_allocates_over_groups_and_tasks():
    result = {
        "groups": [
            {"group": 0, "cost": {"kind": "estimated", "amount_usd": "0.03"}},
            {"group": 1, "cost": {"kind": "estimated", "amount_usd": "0.01"}},
        ],
        "tasks": [
            {"group": 0, "cost": {"kind": "estimated", "amount_usd": "0.03"}},
            {"group": 1, "cost": {"kind": "estimated", "amount_usd": "0.01"}},
        ],
        "cost_total": {"kind": "estimated", "amount_usd": "0.0400"},
    }
    bench.apply_billed(result, Decimal("0.02"), "test", {"T4": "0.015"})
    assert result["cost_total"]["kind"] == "billed" and result["cost_total"]["estimated_usd"] == "0.0400"
    assert [g["cost"]["amount_usd"] for g in result["groups"]] == ["0.015000", "0.005000"]
    assert result["tasks"][0]["cost"]["kind"] == "allocated"
    assert result["cost_total"]["by_resource"] == {"T4": "0.015"}
    assert "image_build" in result["cost_total"]["includes"]
    bench.apply_billed(result, Decimal("0.021"), "again")  # a second reconcile keeps the estimate
    assert result["cost_total"]["estimated_usd"] == "0.0400" and result["cost_total"]["amount_usd"] == "0.021"


def test_ledger_stop_raises_after_in_flight_groups_finish(fake_blender, make_blend):
    FakeGateway.configure([str(fake_blender)])
    ledger = Ledger(
        Decimal("0.05"),
        {0: Decimal("0.04"), 1: Decimal("0.04")},
        lambda i, rt: Decimal("0.0"),
        allowance=Decimal("0"),
    )
    backend = mb.ModalBackend(FakeGateway("r", "5.3.1", {None: 60}, 2), parallel=2)
    blend = make_blend(render_s=0.01)
    job = {
        "input": {"path": str(blend)},
        "timeout_s": 30,
        "spec": {"file_version": 503, "config": {"gpu": None, "samples": 16}, "tasks": []},
    }
    seen = []
    with pytest.raises(BudgetStop):
        for item in backend.run_groups([(0, job), (1, job)], ledger):
            seen.append(item[0])
    assert seen == [0]


def test_frames_beyond_the_inline_limit_are_withheld_not_failed(
    tmp_path, fake_gateway, make_blend, monkeypatch
):
    monkeypatch.setattr(mb, "OUTPUT_LIMIT_BYTES", 1)  # nothing fits: every frame is withheld
    args = ("--samples", "4", "--reference-samples", "64", "--paid", "--budget", "0.50", "--yes")
    code, _, _, result = _bench(tmp_path, make_blend(render_s=0.01), *args)
    assert code == 0, result["warnings"]
    jsonschema.validate(result, json_schema("result"))
    tasks = result["tasks"]
    assert all(t["status"] == "ok" and t["output"]["file"] is None for t in tasks)
    assert all(len(t["output"]["sha256"]) == 64 and t["output"]["checks"]["returned"] is False for t in tasks)
    assert any("not returned" in w for w in result["warnings"])
    assert all(q["frames"] == 0 for q in result["quality"])


def test_limit_output_keeps_frames_in_order_until_the_limit(monkeypatch):
    monkeypatch.setattr(mb, "OUTPUT_LIMIT_BYTES", 10)
    files = {"0": b"123456", "1": b"12345", "2": b"1"}
    out = mb.limit_output({"log": "x" * (mb.LOG_LIMIT_CHARS + 5), "files": files})
    assert out["files"] == {"0": b"123456", "2": b"1"} and set(out["withheld"]) == {"1"}
    assert out["withheld"]["1"]["size_bytes"] == 5 and out["log"].startswith("[log truncated")
