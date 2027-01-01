import io
import math

import numpy as np
import pytest
from PIL import Image

from renderbench.quality import check_output, luminance, psnr, ssim


def _png(arr: np.ndarray) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(arr).save(buf, format="PNG")
    return buf.getvalue()


def _ssim_reference(a, b):
    """Direct, unoptimised SSIM: explicit 11x11 Gaussian window at every valid position."""
    x, y = luminance(a), luminance(b)
    g = np.exp(-((np.arange(11) - 5) ** 2) / (2 * 1.5**2))
    w = np.outer(g, g)
    w /= w.sum()
    c1, c2 = 0.01**2, 0.03**2
    vals = []
    for i in range(x.shape[0] - 10):
        for j in range(x.shape[1] - 10):
            px, py = x[i : i + 11, j : j + 11], y[i : i + 11, j : j + 11]
            mx, my = (w * px).sum(), (w * py).sum()
            vx, vy = (w * px * px).sum() - mx * mx, (w * py * py).sum() - my * my
            cxy = (w * px * py).sum() - mx * my
            vals.append(((2 * mx * my + c1) * (2 * cxy + c2)) / ((mx * mx + my * my + c1) * (vx + vy + c2)))
    return float(np.mean(vals))


def test_ssim_matches_direct_implementation():
    rng = np.random.default_rng(3)
    a = rng.random((24, 30, 3))
    b = np.clip(a + rng.normal(0, 0.05, a.shape), 0, 1)
    assert ssim(a, b) == pytest.approx(_ssim_reference(a, b), abs=1e-9)


def test_ssim_properties():
    rng = np.random.default_rng(4)
    a = rng.random((32, 32, 3))
    b = np.clip(a + rng.normal(0, 0.1, a.shape), 0, 1)
    c = np.clip(a + rng.normal(0, 0.3, a.shape), 0, 1)
    assert ssim(a, a) == pytest.approx(1.0)
    assert ssim(a, b) == pytest.approx(ssim(b, a))
    assert ssim(a, b) > ssim(a, c)


def test_psnr():
    a = np.zeros((4, 4, 3))
    b = np.full((4, 4, 3), 0.1)
    assert psnr(a, a) == math.inf
    assert psnr(a, b) == pytest.approx(20.0)


def test_size_mismatch_raises():
    with pytest.raises(ValueError):
        psnr(np.zeros((4, 4, 3)), np.zeros((4, 5, 3)))


def test_check_output_cases():
    rng = np.random.default_rng(0)
    good = (rng.random((20, 30, 3)) * 255).astype(np.uint8)
    assert check_output(_png(good), (30, 20))["ok"]
    assert "size" in check_output(_png(good), (31, 20))["reason"]
    assert "black" in check_output(_png(np.zeros((20, 30, 3), np.uint8)), None)["reason"]
    assert "uniform" in check_output(_png(np.full((20, 30, 3), 128, np.uint8)), None)["reason"]
    rgba = np.zeros((20, 30, 4), np.uint8)
    rgba[..., :3] = 200
    assert "transparent" in check_output(_png(rgba), None)["reason"]
    assert check_output(b"not a png", None)["decodes"] is False
    assert check_output(None, None)["reason"] == "missing"
