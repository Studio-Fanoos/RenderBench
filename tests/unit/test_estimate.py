import math
from decimal import Decimal

import jsonschema
import pytest

from renderbench.estimate import EstimateError, estimate, mean_interval, t975
from renderbench.models import json_schema


def test_t_quantiles():
    assert t975(1) == 12.706
    assert t975(30) == 2.042
    assert t975(40) == pytest.approx(2.0211, abs=2e-4)
    assert t975(120) == pytest.approx(1.9799, abs=2e-4)
    assert t975(10**6) == pytest.approx(1.95997, abs=1e-4)


def test_mean_interval_by_hand():
    values = [4.0, 5.0, 6.0]  # mean 5, sd 1
    mean, half = mean_interval(values)
    assert mean == 5 and half == pytest.approx(4.303 / math.sqrt(3))
    _, half_fpc = mean_interval(values, population=10)
    assert half_fpc == pytest.approx(4.303 / math.sqrt(3) * math.sqrt(7 / 9))
    _, whole = mean_interval(values, population=3)  # every frame sampled: no uncertainty left
    assert whole == 0
    assert mean_interval([4.0]) == (4.0, None)


def _result(renders, overheads, scaledown=0.0):
    """A minimal result document: one group per frame, all for config cfg-a."""
    tasks, groups = [], []
    for i, (r, o) in enumerate(zip(renders, overheads, strict=True)):
        tasks.append(
            {
                "task_id": i,
                "config_id": "cfg-a",
                "frame": i + 1,
                "repeat": 1,
                "group": i,
                "status": "ok",
                "timings_s": {"render": r, "save": 0.0},
            }
        )
        groups.append(
            {
                "group": i,
                "config_id": "cfg-a",
                "tasks": [i],
                "error": None,
                "timings_s": {"local_roundtrip": o + 2 * r, "warmup_render": r, "first_frame_excess": 0.0},
            }
        )
    return {"run_id": "run-x", "tasks": tasks, "groups": groups}


def test_estimate_point_and_interval_by_hand():
    result = _result([4.0, 5.0, 6.0], [10.0, 12.0, 14.0])
    doc = estimate(result, {"pricing": {"table_id": "t"}}, "cfg-a", 100, 10, 5, Decimal("0.001"), 2.0)
    jsonschema.validate(doc, json_schema("estimate"))
    # 10 containers x (12 + 2) + 100 x 5 = 640 s; 2 waves x (12 + 10 x 5) = 124 s
    assert doc["billable_s"]["point"] == 640.0
    assert doc["wall_s"]["point"] == 124.0
    assert doc["cost_usd"]["point"] == "0.64"
    r_half = 4.303 / math.sqrt(3) * math.sqrt(97 / 99)
    o_half = 4.303 * 2 / math.sqrt(3)
    assert doc["billable_s"]["low"] == pytest.approx(10 * (12 - o_half + 2) + 100 * (5 - r_half), abs=0.01)
    assert doc["billable_s"]["high"] == pytest.approx(10 * (12 + o_half + 2) + 100 * (5 + r_half), abs=0.01)
    assert doc["method"]["name"] == "t-interval-fpc-bonferroni" and doc["method"]["confidence"] == 0.9
    assert "low confidence" in doc["method"]["label"]


def test_estimate_without_enough_samples_is_point_only():
    doc = estimate(_result([4.0], [10.0]), {"pricing": None}, "cfg-a", 450, 45, 10, None, 0.0)
    jsonschema.validate(doc, json_schema("estimate"))
    assert doc["method"]["name"] == "point-only" and doc["billable_s"]["low"] is None
    assert doc["cost_usd"] is None and doc["cost_kind"] == "none"
    assert "too few samples" in doc["method"]["label"]


def test_estimate_refuses_unknown_config_and_bad_job():
    with pytest.raises(EstimateError):
        estimate(_result([4.0], [10.0]), {}, "cfg-b", 10, 1, 1, None, 0.0)
    with pytest.raises(EstimateError):
        estimate(_result([4.0], [10.0]), {}, "cfg-a", 0, 1, 1, None, 0.0)
