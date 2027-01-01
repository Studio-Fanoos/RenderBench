import json
import subprocess
import sys

import pytest

from renderbench.cli import EXIT_CHECKS, EXIT_ERROR, EXIT_OK, EXIT_REFUSED, build_parser, main

COMMANDS = [
    "version",
    "doctor",
    "inspect",
    "scenes",
    "bench",
    "estimate",
    "compare",
    "report",
    "reconcile",
    "pricing",
    "schema",
]


def test_all_design_commands_are_registered():
    parser = build_parser()
    sub = next(a for a in parser._actions if a.dest == "command")
    assert set(COMMANDS) <= set(sub.choices)


def test_module_entry_point_runs():
    out = subprocess.run(
        [sys.executable, "-m", "renderbench", "version"], capture_output=True, text=True, check=True
    )
    assert out.stdout.startswith("renderbench ")


def test_schema_command_prints_json(capsys):
    assert main(["schema", "manifest"]) == EXIT_OK
    assert json.loads(capsys.readouterr().out)["properties"]["schema"]["const"] == "renderbench/manifest"


def test_inspect_header(tmp_path, capsys):
    p = tmp_path / "product.blend"
    p.write_bytes(b"BLENDER17-01v0503" + b"\x00" * 64)
    assert main(["inspect", str(p), "--json"]) == EXIT_OK
    out = json.loads(capsys.readouterr().out)
    assert out["blender_version"] == "5.3"
    assert out["filename"] == "product.blend"  # basename only, no full path


def test_inspect_not_blend(tmp_path):
    p = tmp_path / "x.blend"
    p.write_bytes(b"hello")
    assert main(["inspect", str(p)]) == EXIT_CHECKS


def test_inspect_missing_file(tmp_path):
    assert main(["inspect", str(tmp_path / "nope.blend")]) == EXIT_ERROR


def test_pricing_show(capsys):
    assert main(["pricing", "show"]) == EXIT_OK
    out = capsys.readouterr().out
    assert "modal-2027-01-01" in out and "https://modal.com/pricing" in out and "L40S" in out


@pytest.mark.parametrize(
    "extra",
    [[], ["--budget", "1"], ["--paid"], ["--paid", "--budget", "100"]],
)
def test_bench_modal_refuses_without_explicit_money_flags(tmp_path, extra, capsys):
    p = tmp_path / "s.blend"
    p.write_bytes(b"BLENDER-v405")
    assert main(["bench", str(p), "--backend", "modal", *extra]) == EXIT_REFUSED
    assert "refused" in capsys.readouterr().err


def test_bench_bad_budget_is_refused(tmp_path):
    p = tmp_path / "s.blend"
    p.write_bytes(b"BLENDER-v405")
    assert main(["bench", str(p), "--backend", "modal", "--paid", "--budget", "-5"]) == EXIT_REFUSED


def test_bench_bad_frames_is_refused(tmp_path):
    p = tmp_path / "s.blend"
    p.write_bytes(b"BLENDER-v405")
    assert main(["bench", str(p), "--frames", "9-1"]) == EXIT_REFUSED


def test_paid_modal_run_never_starts_without_confirmation(tmp_path, monkeypatch, capsys):
    from renderbench.backends import modal_backend

    def no_gateway(*a, **k):
        raise AssertionError("Modal must not be contacted")

    monkeypatch.setattr(modal_backend, "GATEWAY", no_gateway)
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    p = tmp_path / "s.blend"
    p.write_bytes(b"BLENDER-v405")
    assert main(["bench", str(p), "--backend", "modal", "--paid", "--budget", "0.5"]) == EXIT_REFUSED
    assert "--yes" in capsys.readouterr().err
