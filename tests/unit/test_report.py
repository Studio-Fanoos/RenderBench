import csv
import io
import re

from renderbench.report import to_csv, to_html, to_markdown


def _docs(warning="<script>alert(1)</script>"):
    manifest = {
        "run_id": "r1",
        "input": {"filename": "a<b>.blend", "sha256": "ab" * 32},
        "backend": {"name": "modal", "gpu": "L4"},
        "limits": {"paid": True, "budget_usd": "0.50"},
        "plan": {
            "configs": [
                {
                    "config_id": "cfg-a",
                    "role": "candidate",
                    "samples": 16,
                    "resolution": [64, 36],
                    "resolution_percentage": 100,
                    "device": "GPU",
                    "gpu": "L4",
                }
            ]
        },
    }
    result = {
        "run_id": "r1",
        "status": "completed",
        "stop_reason": None,
        "checks": {"blender_version_runtime": "5.3.1"},
        "cost_total": {
            "kind": "estimated",
            "amount_usd": "0.0100",
            "includes": ["render"],
            "excludes": ["image_build"],
        },
        "groups": [
            {
                "group": 0,
                "config_id": "cfg-a",
                "tasks": [0],
                "error": None,
                "timings_s": {"local_roundtrip": 9.0, "warmup_render": 1.0, "first_frame_excess": 0.2},
                "cost": {"kind": "estimated", "amount_usd": "0.0100"},
            }
        ],
        "tasks": [
            {
                "task_id": 0,
                "config_id": "cfg-a",
                "frame": 1,
                "repeat": 1,
                "group": 0,
                "cold": True,
                "status": "ok",
                "timings_s": {"render": 0.8, "save": 0.1},
                "output": {"file": "frames/cfg-a/f00001_r1.png", "sha256": "cd" * 32},
                "warnings": [],
                "cost": {"kind": "estimated", "amount_usd": "0.0100"},
            }
        ],
        "warnings": [warning],
        "quality": [],
    }
    return result, manifest


def test_html_escapes_everything_and_loads_nothing_external():
    result, manifest = _docs()
    page = to_html(result, manifest)
    assert "<script>" not in page and "&lt;script&gt;" in page
    assert "a&lt;b&gt;.blend" in page
    assert not re.search(r'(src|href)="(?!data:)', page)
    assert "not the invoice" in page and "image build: not in the budget" in page


def test_markdown_and_csv():
    result, manifest = _docs(warning="pipe | in text")
    md = to_markdown(result, manifest)
    assert "| cfg-a |" in md and "pipe \\| in text" in md
    rows = list(csv.DictReader(io.StringIO(to_csv(result))))
    assert rows[0]["config_id"] == "cfg-a" and rows[0]["render_s"] == "0.8"
