"""Presets, optional renderbench.toml job file and flag merging (DESIGN.md section 4)."""

from __future__ import annotations

PRESETS: dict[str, dict[str, object]] = {
    "draft": {"resolution_percentage": 50, "samples": 16},
    "preview": {"resolution_percentage": 100, "samples": 32},
    "final": {"resolution_percentage": 100, "samples": 128},
    "reel-1080x1920": {"resolution": (1080, 1920), "resolution_percentage": 100, "samples": 48},
    "uhd-2160x3840": {"resolution": (2160, 3840), "resolution_percentage": 100, "samples": 64},
}
