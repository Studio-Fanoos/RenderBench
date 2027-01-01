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
    assert "not the invoice" in page and "reserves a fixed 0.02 USD" in page


def test_markdown_and_csv():
    result, manifest = _docs(warning="pipe | in text")
    md = to_markdown(result, manifest)
    assert "| cfg-a |" in md and "pipe \\| in text" in md
    rows = list(csv.DictReader(io.StringIO(to_csv(result))))
    assert rows[0]["config_id"] == "cfg-a" and rows[0]["render_s"] == "0.8"


def _png(path, value):
    from PIL import Image

    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGBA", (48, 27), (value, value, value, 255)).save(path)


def test_html_answer_previews_and_hostile_file_name(tmp_path):
    hostile = '<img src=x onerror="alert(1)">.blend'
    cfg = {"samples": 16, "resolution": [48, 27], "resolution_percentage": 100, "device": "GPU", "gpu": "T4"}
    manifest = {
        "run_id": "r2",
        "input": {"filename": hostile, "sha256": "ab" * 32},
        "backend": {"name": "local", "gpu": None},
        "limits": {"paid": False, "max_parallel": 1},
        "plan": {
            "frames": [1],
            "frame_selection": {"range": "1-10"},
            "configs": [
                {**cfg, "config_id": "cfg-c", "role": "candidate"},
                {**cfg, "samples": 512, "config_id": "cfg-r", "role": "reference"},
            ],
        },
    }
    tasks, groups = [], []
    for i, (cid, value) in enumerate([("cfg-c", 120), ("cfg-r", 124)]):
        out = f"frames/{cid}/f00001_r1.png"
        _png(tmp_path / out, value)
        tasks.append(
            {
                "task_id": i,
                "config_id": cid,
                "frame": 1,
                "repeat": 1,
                "group": i,
                "cold": True,
                "status": "ok",
                "timings_s": {"render": 1.0 + i, "save": 0.1},
                "output": {"file": out, "sha256": "cd" * 32},
                "warnings": [],
            }
        )
        groups.append(
            {
                "group": i,
                "config_id": cid,
                "tasks": [i],
                "error": None,
                "timings_s": {"local_roundtrip": 5.0, "warmup_render": 1.0, "first_frame_excess": 0.0},
                "cost": {"kind": "none", "amount_usd": None},
            }
        )
    result = {
        "run_id": "r2",
        "status": "completed",
        "stop_reason": None,
        "checks": {"blender_version_runtime": "5.3.1"},
        "cost_total": {"kind": "none", "amount_usd": None, "includes": [], "excludes": []},
        "groups": groups,
        "tasks": tasks,
        "warnings": [],
        "quality": [
            {
                "config_id": "cfg-c",
                "reference": "cfg-r",
                "frames": 1,
                "psnr_db": {"mean": 40.0, "min": 40.0},
                "ssim": {"mean": 0.99, "min": 0.99},
                "good_enough": True,
                "thresholds": {"min_ssim": 0.98, "min_psnr_db": 38.0},
            }
        ],
    }
    page = to_html(result, manifest, tmp_path)
    assert "<img src=x" not in page and "&lt;img src=x onerror=&quot;alert(1)&quot;&gt;.blend" in page
    assert not re.search(r'(src|href)="(?!data:)', page), "everything must be embedded"
    assert "<script" not in page.lower() and "@import" not in page and "url(" not in page
    answer = page.index('class="answer"')
    assert page.index("Cheapest setting that passes: 16 samples, T4") > answer
    assert page.index("Cheapest setting that passes") < page.index("<table")
    assert "no gross error" in page
    assert page.count('src="data:image/jpeg;base64,') == 2 and 'class="diff"' in page
    assert ">True<" not in page and ">yes<" in page
    md = to_markdown(result, manifest)
    assert md.splitlines()[0].startswith("# RenderBench: ") and "<img src=x" not in md
    assert "**Cheapest setting that passes: 16 samples, T4**" in md


def test_html_without_frames_still_renders(tmp_path):
    result, manifest = _docs()
    result["quality"] = [
        {
            "config_id": "cfg-a",
            "reference": "cfg-a",
            "frames": 1,
            "psnr_db": {"mean": 40.0, "min": 40.0},
            "ssim": {"mean": 0.99, "min": 0.99},
            "good_enough": True,
            "thresholds": {"min_ssim": 0.98, "min_psnr_db": 38.0},
        }
    ]
    page = to_html(result, manifest, tmp_path)  # tmp_path holds no frames
    assert "No previews" in page and "data:image/jpeg" not in page
