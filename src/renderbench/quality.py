"""Output checks and image quality metrics on 8-bit PNGs (DESIGN.md sections 9 and 10)."""

from __future__ import annotations

import io
import math

import numpy as np
from PIL import Image

UNIFORM_STD = 0.5 / 255.0
BLACK_LIMIT = 0.99
_MAX_PIXELS = 16384 * 16384

Image.MAX_IMAGE_PIXELS = _MAX_PIXELS  # decompression bomb guard for untrusted PNGs


def load_rgba(data: bytes) -> np.ndarray:
    """Decode PNG bytes to float32 RGBA in [0, 1], shape (H, W, 4)."""
    with Image.open(io.BytesIO(data)) as img:
        img.load()
        arr = np.asarray(img.convert("RGBA"), dtype=np.float32) / 255.0
    return arr


def check_output(data: bytes | None, expected: tuple[int, int] | None) -> dict:
    """Checks for one rendered frame. ``ok`` is False for missing, broken or empty output."""
    if not data:
        return {"ok": False, "decodes": False, "reason": "missing"}
    try:
        arr = load_rgba(data)
    except Exception as exc:  # noqa: BLE001 - any decoder failure means broken output
        return {"ok": False, "decodes": False, "reason": f"does not decode ({type(exc).__name__})"}
    h, w = arr.shape[:2]
    rgb, alpha = arr[..., :3], arr[..., 3]
    checks = {
        "decodes": True,
        "width": w,
        "height": h,
        "size_matches": expected is None or (w, h) == tuple(expected),
        "uniform": bool(rgb.std() < UNIFORM_STD),
        "black_fraction": round(float((rgb.max(axis=2) == 0).mean()), 4),
        "transparent": bool(alpha.max() == 0),
    }
    reasons = []
    if not checks["size_matches"]:
        reasons.append(f"size {w}x{h}, expected {expected[0]}x{expected[1]}")  # type: ignore[index]
    if checks["transparent"]:
        reasons.append("fully transparent")
    elif checks["black_fraction"] > BLACK_LIMIT:
        reasons.append("more than 99% pure black")
    elif checks["uniform"]:
        reasons.append("uniform colour")
    checks["ok"] = not reasons
    checks["reason"] = "; ".join(reasons) or None
    return checks


def psnr(a: np.ndarray, b: np.ndarray) -> float:
    """PSNR in dB between two RGB(A) float images in [0, 1]; ``inf`` when identical."""
    if a.shape != b.shape:
        raise ValueError("images differ in size")
    mse = float(np.mean((a[..., :3].astype(np.float64) - b[..., :3].astype(np.float64)) ** 2))
    return math.inf if mse == 0 else 10.0 * math.log10(1.0 / mse)


def _gaussian(size: int = 11, sigma: float = 1.5) -> np.ndarray:
    x = np.arange(size, dtype=np.float64) - (size - 1) / 2
    k = np.exp(-(x**2) / (2 * sigma**2))
    return k / k.sum()


def _filter_valid(img: np.ndarray, k: np.ndarray) -> np.ndarray:
    n = len(k)
    h, w = img.shape
    rows = sum(k[i] * img[:, i : w - n + 1 + i] for i in range(n))
    return sum(k[i] * rows[i : h - n + 1 + i, :] for i in range(n))


def luminance(img: np.ndarray) -> np.ndarray:
    rgb = img[..., :3].astype(np.float64)
    return rgb @ np.array([0.2126, 0.7152, 0.0722])


def ssim(a: np.ndarray, b: np.ndarray) -> float:
    """Mean SSIM on Rec. 709 luminance, 11x11 Gaussian (sigma 1.5), K1=0.01, K2=0.03, range 1."""
    if a.shape != b.shape:
        raise ValueError("images differ in size")
    x, y = luminance(a), luminance(b)
    if min(x.shape) < 11:
        raise ValueError("images must be at least 11x11 for SSIM")
    k = _gaussian()
    c1, c2 = 0.01**2, 0.03**2
    mx, my = _filter_valid(x, k), _filter_valid(y, k)
    sxx = _filter_valid(x * x, k) - mx * mx
    syy = _filter_valid(y * y, k) - my * my
    sxy = _filter_valid(x * y, k) - mx * my
    num = (2 * mx * my + c1) * (2 * sxy + c2)
    den = (mx * mx + my * my + c1) * (sxx + syy + c2)
    return float(np.mean(num / den))


# Difference maps: absolute luminance difference, full colour at 32 of 255 levels (8x amplified).
DIFF_FULL_SCALE = 32 / 255
# A calm sequential ramp, light to dark: no difference stays near white.
DIFF_RAMP = ((0.0, (247, 247, 244)), (0.35, (190, 211, 222)), (0.7, (96, 140, 168)), (1.0, (31, 59, 87)))


def _ramp(t: np.ndarray) -> np.ndarray:
    xs = [x for x, _ in DIFF_RAMP]
    channels = [np.interp(t, xs, [c[i] for _, c in DIFF_RAMP]) for i in range(3)]
    return np.stack(channels, axis=-1).astype(np.uint8)


def diff_heatmap(a: np.ndarray, b: np.ndarray, max_side: int = 480) -> bytes:
    """PNG of where two images differ: |luminance difference| on a calm ramp, full at DIFF_FULL_SCALE."""
    d = np.clip(np.abs(luminance(a) - luminance(b)) / DIFF_FULL_SCALE, 0, 1)
    img = Image.fromarray(_ramp(d))
    img.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def preview_jpeg(data: bytes, max_side: int = 480) -> bytes:
    """A small JPEG preview of a rendered PNG, composited over mid grey where it is transparent."""
    with Image.open(io.BytesIO(data)) as img:
        img.load()
        rgba = img.convert("RGBA")
    back = Image.new("RGBA", rgba.size, (128, 128, 128, 255))
    rgb = Image.alpha_composite(back, rgba).convert("RGB")
    rgb.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    rgb.save(buf, format="JPEG", quality=88)
    return buf.getvalue()


__all__ = [
    "DIFF_FULL_SCALE",
    "DIFF_RAMP",
    "check_output",
    "diff_heatmap",
    "load_rgba",
    "luminance",
    "preview_jpeg",
    "psnr",
    "ssim",
]
